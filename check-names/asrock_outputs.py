# SPDX-License-Identifier: MPL-2.0
"""Which output of the chip each fan setting of an ASRock or NZXT BIOS controls.

Setup's pages have a question "CPU Fan 1 Setting" for each header, and the answer has a fixed place in the variable "Setup". When the computer starts, a
small program in the BIOS (NCT679xPeiInit, FanTuningPei and others) reads the variable and writes the fan curves to the chip. This file follows that
program with a pretended chip and a made-up variable, once as it is and then with one fan's setting changed. The output whose registers change is the
fan's output. Nothing of this reaches the computer's own chip or BIOS.

The number of an output doesn't have to be the number of the fan's speed input: on most X99 boards CHA_FAN3 has input 2 and output 4."""
import re
import struct

import x86
from bios import questions, texts

PROGRAMS = re.compile(r"NCT\w+PeiInit|FanTuningPei")
VARIABLE = bytes.fromhex("f56eb82ab5ec3441b5563854ca1fe1b4")        # EFI_PEI_READ_ONLY_VARIABLE2_PPI: its first function reads a variable
NOT_FOUND, END = 0x8000000E, 0x7FFF0000
SERVICES, READER, OTHER = 0x70000000, 0x70001000, 0x70002000        # made-up addresses of functions that the program calls through pointers
TABLES, HEAP = 0x50000000, 0x50010000
BANKS = {1: 0, 2: 1, 3: 2, 8: 3, 9: 4, 10: 5, 11: 6}                # NCT679x: the bank of an output's registers, and its number in LibreHardwareMonitor
PAUSE = 0xED
CONFIGURATION = (0x2E, 0x4E)                                        # ports of the chips' configuration registers
ANSWERS = {0x20: 0xD4, 0x21: 0x28, 0x30: 1, 0x60: 2, 0x61: 0x90}    # what a chip says there: its ID, switched on, ports from 290
ENOUGH = 5                                                          # a curve has more registers than this. One or two can change for another reason


class Program(x86.Machine):
    """A 32-bit program from the first phase of the BIOS."""
    def __init__(self, body):
        if body[:2] == b"VZ":                                       # a shorter header than usual (TE): the places in the file are moved
            machine, count, _, stripped, self.entry = struct.unpack_from("<HBBHI", body, 2)
            base, table, moved = struct.unpack_from("<Q", body, 16)[0], 40, 40 - stripped
        else:
            pe = struct.unpack_from("<I", body, 60)[0]
            (machine, count), (self.entry,), (base,) = struct.unpack_from("<HH", body, pe + 4), struct.unpack_from("<I", body, pe + 40), struct.unpack_from("<I", body, pe + 52)
            table, moved = pe + 24 + struct.unpack_from("<H", body, pe + 20)[0], 0
        if machine != 0x14C:
            raise x86.Stop("not a 32-bit program")
        self.body, self.sections, self.setup = body, [], b""
        for i in range(count):
            size, address, length, at = struct.unpack_from("<4I", body, table + 40 * i + 8)
            self.sections.append((size, base + address, length, at + moved))
        self.entry += base
        self.decoder = x86.decoder(32)
        self.decoder.detail = True
        self.known = {}
        self.reset()

    def reset(self):
        super().reset()
        self.index, self.banks, self.written, self.later, self.heap, self.asked = {}, {}, {}, [], HEAP, set()
        self.clock = self.timer = self.events = 0
        self.store(TABLES, SERVICES, 4)
        self.store(TABLES + 4, TABLES, 4)

    def load(self, address, size):
        if address not in self.memory:
            if SERVICES <= address < OTHER + 0x1000:                # a list of functions: each place holds its own address
                return address
            for _, start, length, at in self.sections:
                if start <= address < start + length:
                    return int.from_bytes(self.body[at + address - start:at + address - start + size], "little")
        return sum(self.memory.get(address + k, 0) << 8 * k for k in range(size))

    def store(self, address, value, size):
        self.events += 1
        super().store(address, value, size)

    def push(self, value, size=4):
        self.set_register("esp", self.register("esp") - size)
        self.store(self.register("esp"), value, size)

    def pop(self, size=4):
        value = self.load(self.register("esp"), size)
        self.set_register("esp", self.register("esp") + size)
        return value

    def start(self, setup):
        """Runs the program with this content of the variable Setup. Returns {(port, register): value} of everything written to the chips."""
        self.reset()
        self.setup = setup
        self.function(self.entry, TABLES + 0x800, TABLES)
        for function, notice in self.later[:6]:                     # parts that wait until something else is ready
            self.function(function, TABLES, notice, OTHER)
        return dict(self.written)

    def function(self, address, *arguments, limit=200000):
        """Runs one function until it returns, or until it stands still: some programs stop in an endless loop when the rest of the computer is missing."""
        self.set_register("esp", x86.STACK)
        for value in reversed(arguments):
            self.push(value)
        self.push(END)
        before, i = None, None
        for _ in range(limit):
            if address == END:
                return
            if i and address <= i.address:                          # back to an earlier place, and nothing is different from the last time
                now = (address, self.events, tuple(self.registers))
                if now == before:
                    return
                before = now
            i = self.instruction(address)
            m, o, after = i.mnemonic, i.operands, i.address + i.size
            if m == "call" or m == "jmp" and o[0].type != x86.x86.X86_OP_IMM:
                address = self.get(i, o[0]) & 0xFFFFFFFF
                if m == "call":
                    self.push(after)
                if SERVICES <= address < OTHER + 0x1000:
                    self.set_register("eax", self.service(address))
                    address = self.pop()
            elif m == "ret":
                address = self.pop()
                if o:
                    self.set_register("esp", self.register("esp") + o[0].imm)
            else:
                address = self.more(i) or self.step(i)
        raise x86.Stop("too long")

    def more(self, i):
        """What a 32-bit program does in another way, or x86.py doesn't know. The address of the next instruction, or None."""
        m, o, after = i.mnemonic, i.operands, i.address + i.size
        if m == "push":
            self.push(self.get(i, o[0]), max(o[0].size, 2))
        elif m == "pop":
            self.put(i, o[0], self.pop(o[0].size))
        elif m in ("pushfd", "pushf"):
            self.push(0, 4 if m == "pushfd" else 2)
        elif m in ("popfd", "popf"):
            self.pop(4 if m == "popfd" else 2)
        elif m == "leave":
            self.set_register("esp", self.register("ebp"))
            self.set_register("ebp", self.pop())
        elif m == "jecxz":
            return after if self.register("ecx") else o[0].imm
        elif m in ("bts", "btr"):
            value, bit = self.get(i, o[0]), 1 << self.get(i, o[1]) % (8 * o[0].size)
            self.compared = (0, int(bool(value & bit)), 32)
            self.put(i, o[0], value | bit if m == "bts" else value & ~bit)
        elif m == "shrd":
            count = self.get(i, o[2]) & 31
            self.put(i, o[0], (self.get(i, o[1]) << 32 | self.get(i, o[0])) >> count & 0xFFFFFFFF)
        elif re.fullmatch(r"(rep )?(movs|stos)[bwd]", m):
            size = {"b": 1, "w": 2, "d": 4}[m[-1]]
            for _ in range(self.register("ecx") if m.startswith("rep") else 1):
                value = self.load(self.register("esi"), size) if "movs" in m else self.register("eax")
                self.store(self.register("edi"), value, size)
                self.set_register("edi", self.register("edi") + size)
                if "movs" in m:
                    self.set_register("esi", self.register("esi") + size)
            if m.startswith("rep"):
                self.set_register("ecx", 0)
        elif m in ("repe cmpsb", "repne cmpsb"):                    # compares two places
            self.compared = (0, 0, 8)
            while self.register("ecx"):
                self.compared = (self.load(self.register("esi"), 1), self.load(self.register("edi"), 1), 8)
                for name, step in (("esi", 1), ("edi", 1), ("ecx", -1)):
                    self.set_register(name, self.register(name) + step)
                if (self.compared[0] == self.compared[1]) != (m == "repe cmpsb"):
                    break
        elif m in ("cpuid", "rdmsr"):
            for name in ("eax", "edx") if m == "rdmsr" else ("eax", "ebx", "ecx", "edx"):
                self.set_register(name, 0)
        elif m == "sidt":                                           # the services' address is right in front of the table whose address this gives
            self.store(self.address(i, o[0]) + 2, TABLES + 8, 4)
        elif m not in ("sti", "wrmsr", "wbinvd"):
            return None
        return after

    def argument(self, n):
        return self.load(self.register("esp") + 4 + 4 * n, 4)

    def service(self, address):
        """The functions of the BIOS that the program calls. 0 means: done."""
        if address == SERVICES + 0x20:                              # LocatePpi(services, guid, number, where to put the description, where to put the address)
            if self.argument(2):                                    # there is one of everything
                return NOT_FOUND
            guid = bytes(self.load(self.argument(1) + k, 1) for k in range(16))
            if self.argument(4):
                self.store(self.argument(4), READER if guid == VARIABLE else OTHER, 4)
        elif address == SERVICES + 0x24:                            # NotifyPpi(services, list): call these functions later
            for at in range(self.argument(1), self.argument(1) + 96, 12):
                self.later.append((self.load(at + 8, 4), at))
                if self.load(at, 4) >> 31:
                    break
        elif address == SERVICES + 0x4C:                            # AllocatePool(services, size, where to put the address)
            self.store(self.argument(2), self.heap, 4)
            self.heap += self.argument(1) + 15 & ~15
        elif address == SERVICES + 0x2C:                            # GetBootMode and others that only give a number
            return NOT_FOUND
        elif address == READER:                                     # GetVariable(this, name, guid, attributes, size, where to put it)
            name = bytes(self.load(self.argument(1) + k, 1) for k in range(12)).decode("utf-16-le", "replace")
            if name != "Setup\0":
                return NOT_FOUND
            self.asked.add("Setup")
            for k in range(self.load(self.argument(4), 4)):
                self.memory[self.argument(5) + k] = self.setup[k] if k < len(self.setup) else 0
        return 0

    def write_port(self, port, value):
        """An NCT668x has page, index and data at A20 to A22. The others have an index and the data after it, with the bank in index 4E."""
        if port == 0xA22:
            self.written[0xA20, self.index.get(0xA20, 0) << 8 | self.index.get(0xA21, 0)] = value
        elif port - 1 in self.index and port not in CONFIGURATION and port != 0xA21:
            chip, register = port - 1, self.index[port - 1]
            if register == 0x4E and chip not in CONFIGURATION:
                self.banks[chip] = value & 15
            elif chip not in CONFIGURATION:
                self.written[chip, self.banks.get(chip, 0) << 8 | register] = value
        else:
            self.index[port] = value

    def read_port(self, port):
        self.events += 1
        if port == PAUSE and self.register("ecx") > 1:              # read ecx times, only to lose time
            self.set_register("ecx", 1)
        if port == 0xA22:
            return self.written.get((0xA20, self.index.get(0xA20, 0) << 8 | self.index.get(0xA21, 0)), 0)
        if port - 1 in self.index and port not in CONFIGURATION:
            chip, register = port - 1, self.index[port - 1]
            if chip in CONFIGURATION:
                return ANSWERS.get(register, 0)
            return self.banks.get(chip, 0) if register == 0x4E else self.written.get((chip, self.banks.get(chip, 0) << 8 | register), 0)
        self.timer += 0x10001                                       # a clock has to move on, or waiting loops never end
        return self.timer & 0xFFFFFFFF


def output(port, register):
    """The output that a register belongs to, or None."""
    if port == 0xA20:                                               # NCT668x: the curves start at B00, 18 apart
        return (register - 0xB00) // 0x18 if 0xB00 <= register < 0xBC0 else None
    return BANKS.get(register >> 8)


def settings(setup):
    """{place in the variable: names} of the questions that choose a fan's curve. Many headers have two, CPU Fan 2 Setting and Water Pump Setting, and the
    page shows the one that fits what is connected. Then only the header's own name counts."""
    out = {}
    for text, place, variable, hidden in questions(setup, texts(setup)):
        m = re.fullmatch(r"(?i)((?!.*(?:type|control|step|temp|switch|duty|speed|target|tolerance|stop|allow|tuning|boost)).*(?:fan|pump|opt\b|8-pin).*?) ?(?:setting|mode)", text)
        if m and variable == "Setup" and not hidden[0]:
            names = out.setdefault(place, [])
            if m[1] not in names:
                names.append(m[1])
    return {place: [n for n in names if n != "Water Pump"] or names for place, names in out.items()}


def outputs(mods, setup):
    """[(place of the setting, its names, port of the chip, output)]"""
    found, places = {}, settings(setup)
    near = [b - a for a, b in zip(sorted(places), sorted(places)[1:]) if b - a > 7]
    size = min([14, *near])                                         # bytes per fan
    for body in dict.fromkeys(m.body for m in mods if PROGRAMS.fullmatch(m.name) and m.body[:2] in (b"MZ", b"VZ")):
        try:
            program = Program(body)
            usual = program.start(bytes(0x2000))
            if not program.asked:
                continue
            for place in places:
                changed = {}
                for value in (5, 1, 4, 3, 2, 6):                    # the curve's kind has another number on each generation
                    variable = bytearray(0x2000)
                    variable[place:place + size] = bytes([value]) * size
                    now = program.start(bytes(variable))
                    for key in usual.keys() | now.keys():
                        if usual.get(key) != now.get(key) and output(*key) is not None:
                            changed.setdefault((key[0], output(*key)), set()).add(key)
                    if any(len(keys) > ENOUGH for keys in changed.values()):
                        break
                for where, keys in changed.items():
                    if len(keys) >= ENOUGH:
                        found[place, where] = (place, places[place], *where)
        except x86.Stop:
            continue
    return [found[key] for key in sorted(found)]
