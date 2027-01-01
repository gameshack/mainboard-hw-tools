# SPDX-License-Identifier: MPL-2.0
"""Maxsun's newer boards have their own BIOS interface. The module UI draws it and reads the sensor chip itself, and its texts are in AMITSE.

The interface has a list of fields, 32 bytes each: 0, 0, text (0 for a value), 0x69, 0x3E9, line, field, running number. A value and its text are
next to each other and have the same line number. Each value has a message, and each message a function that reads the chip and writes the text for
the screen. On AMD boards a table lists message, field and function. On Intel boards loops over the fields write the messages, and a switch picks the
function. This file follows both with x86.py. The functions get 40 and then 100 as the chip's answer, and the two texts give the factor.

A fan's message stands for a fan number. SkSmartFanProtocol has the functions for these numbers: the sixth reads the speed, the ninth sets the fan
curve. The interface has more fan fields than the boards have fans. Only those with a curve are taken."""
import re
import struct

import x86
from bios import graphical_modules, texts

UI = "a2df5376-c2ed-49c0-90ff-8b173b0fd066"
FAN_NUMBERS = {0x9C6D: 1, 0x9C6E: 3, 0x9C6F: 4, 0x9C70: 5, 0x9C71: 6, 0x9C72: 2}          # message: fan number
MESSAGES = range(0x9C6D, 0x9CA0)
SPEED, CURVE = 5, 8                                                 # places in SkSmartFanProtocol's list of functions
MADE_UP = 0x40000000                                                # what skipped functions return
ROOM = 0x30000000                                                   # a made-up address for what a function fills in
# what the first instruction of a function looks like, after the end of the one before
START = re.compile(rb"[\xcc\xc3](?=\x48\x89[\x4c\x54\x5c\x6c\x74\x7c]\x24|\x48\x8b\xc4|\x40[\x53-\x57]|\x48[\x81\x83]\xec|\x4c\x8b\xdc|\x4c\x89.\x24"
                   rb"|[\x53\x55])", re.S)
WRITES_MESSAGE = re.compile(rb"\xc7[\x40-\x47]\x04[\x6d-\x9f]\x9c\0\0")                     # mov dword ptr [register + 4], message
# lea eax, [rdx - first]; cmp eax, count; ja; lea r8, [rip + x]; movzx eax, byte ptr [r8 + rax + A]; mov ecx, dword ptr [r8 + rax*4 + B]
SWITCH = re.compile(rb"\x8d\x82(....)\x3d(....)\x0f\x87....\x4c\x8d\x05....(?:\x48\x98)?[\x41\x42]?\x0f\xb6\x84\x00(....)[\x41\x42]\x8b\x8c\x80(....)", re.S)
IMM, REG, MEM = (getattr(x86.x86, "X86_OP_" + x, None) for x in ("IMM", "REG", "MEM")) if x86.capstone else (None,) * 3


class Machine(x86.Machine):
    """calls: what was handed to other functions. writes: registers of the chip that were written."""
    def reset(self):
        super().reset()
        self.calls, self.writes, self.wide_registers = [], [], {}

    def follow(self, address, deep=False, watch=None, limit=40000):
        """Follows a function until it returns. With deep also the functions that it calls directly."""
        back, returned = [], MADE_UP
        for _ in range(limit):
            i = self.instruction(address)
            if watch:
                watch(i)
            if i.mnemonic in ("ret", "repz ret"):
                if not back:
                    return
                address = back.pop()
            elif i.mnemonic == "call":
                self.calls.append([self.register(r) for r in ("rcx", "r8", "r9")] + [self.load(self.registers[7] + 32 + 8 * k, 8) for k in range(4)])
                address += i.size
                if deep and i.operands[0].type == IMM:
                    back.append(address)
                    address = i.operands[0].imm
                else:
                    returned += 0x1000
                    self.registers[0] = returned
            else:
                address = self.step(i)
        raise x86.Stop("too long")

    def step(self, i):
        m, o = i.mnemonic, i.operands
        if m == "jmp" and o[0].type == REG:
            return self.get(i, o[0])
        if m == "rdmsr":                                            # the CPU's own temperature, in case that the chip has none
            self.set_register("eax", 0)
            self.set_register("edx", 0)
        elif m in ("xorps", "pxor", "movups", "movaps", "movdqu", "movdqa", "movsd", "movq"):
            name, size = [i.reg_name(x.reg) if x.type == REG else "" for x in o], 8 if m in ("movsd", "movq") else 16
            if m in ("xorps", "pxor"):
                if name[0] != name[1]:
                    raise x86.Stop(m)
                self.wide_registers[name[0]] = 0
            elif name[0]:
                self.wide_registers[name[0]] = self.wide_registers.get(name[1], 0) if name[1] else self.load(self.address(i, o[1]), size)
            else:
                self.store(self.address(i, o[0]), self.wide_registers.get(name[1], 0), size)
        else:
            return super().step(i)
        return i.address + i.size

    def read_port(self, port):
        if 0xA00 <= port <= 0xA1F:                                  # these boards also have the registers 480h to 49Fh here
            self.reads.append(0x480 + port - 0xA00)
            return self.chip(self.reads[-1])
        return super().read_port(port)

    def write_port(self, port, value):
        index = self.ports.get(port - 1)
        if index is not None and index != 0x4E and port > 0xFF:
            self.writes.append((self.bank & 15) << 8 | index)
        else:
            super().write_port(port, value)

    def shown(self):
        """(format, number) that was handed to the function that makes the text."""
        for _, place, *values in self.calls:
            text = ""
            while 0x1000 < place < MADE_UP and (c := self.load(place, 2)) and len(text) < 40:
                text += chr(c)
                place += 2
            if text.startswith("%d"):
                out = text
                for value in values:
                    out = re.sub(r"%0?(\d*)d", lambda x: str(x86.signed(value & 0xFFFFFFFF, 32)).zfill(int(x[1] or 0)), out, count=1)
                return text, float(re.match(r"-?[\d.]+", out)[0])
        return None


class Interface:
    def __init__(self, mods):
        self.body = next((m.body for m in mods if str(m.guid) == UI), b"")
        words = texts(next(iter(graphical_modules(mods)), b"")) if self.body else {}
        (size, self.code_at, raw, at), (_, _, data_size, data_at) = x86.sections(self.body)[:2] if self.body else ((0,) * 4,) * 2
        self.code, self.data = self.body[at:at + min(size, raw)], self.body[data_at:data_at + data_size]
        self.fields = []                                            # (field, line, text or None)
        for at in range(0, len(self.data) - 31, 8):
            r = struct.unpack_from("<8I", self.data, at)
            if r[0] == r[1] == 0 and r[3:5] == (0x69, 0x3E9) and 0 < r[5] < 0x3000 and 0 < r[6] < 0x3000:
                self.fields.append((r[6], r[5], words.get(r[2], "") if r[2] else None))
        self.place = {field: n for n, (field, _, _) in enumerate(self.fields)}
        self.messages, self.functions = {}, {}                      # {field: message}, {message: function}
        self.from_table()
        self.from_loops()
        self.from_switch()

    def text(self, field, direction):
        """The text on the field's line: before a value (-1), after a fan's speed (1)."""
        at = self.place[field]
        line = self.fields[at][1]
        while 0 <= (at := at + direction) < len(self.fields) and self.fields[at][1] == line:
            if self.fields[at][2] is not None:
                return self.fields[at][2].strip()
        return ""

    def from_table(self):
        for at in range(0, len(self.data) - 31, 8):
            message, field, function, *rest = struct.unpack_from("<IIQQQ", self.data, at)
            if message in MESSAGES and field in self.place and self.code_at <= function < self.code_at + len(self.code) and rest == [0, 0]:
                self.messages[field], self.functions[message] = message, function

    def from_loops(self):
        """A loop takes a field's number from the data and writes the message for it."""
        starts = set()
        for hit in WRITES_MESSAGE.finditer(self.code):
            starts.update([x.end() for x in START.finditer(self.code, max(0, hit.start() - 6000), hit.start())][-1:])
        for start in sorted(starts):
            machine, last = Machine(self.body, lambda register: 0), [None]
            _, data_at, size, _ = machine.sections[1]

            def watch(i):
                if i.mnemonic != "mov" or len(i.operands) != 2:
                    return
                to, what = i.operands
                if to.type == REG and to.size == 4 and what.type == MEM and data_at <= (at := machine.address(i, what)) < data_at + size:
                    last[0] = machine.load(at, 4)
                elif what.type == IMM and what.imm in MESSAGES and last[0] in self.place:
                    self.messages.setdefault(last[0], what.imm)
            try:
                machine.follow(self.code_at + start, watch=watch)
            except x86.Stop:
                pass

    def from_switch(self):
        for hit in SWITCH.finditer(self.code):
            first = -struct.unpack("<i", hit[1])[0]
            if not 0x9C00 <= first < 0xA000:
                continue
            count, numbers, addresses = (struct.unpack("<I", hit[k])[0] for k in (2, 3, 4))
            for k in range(count + 1):
                at = struct.unpack_from("<I", self.code, addresses - self.code_at + 4 * self.code[numbers - self.code_at + k])[0]
                if self.code_at <= at < self.code_at + len(self.code):
                    if self.code[at - self.code_at] == 0xE8:        # call, function
                        at += 5 + struct.unpack_from("<i", self.code, at - self.code_at + 1)[0]
                    self.functions.setdefault(first + k, at)

    def values(self, ignore=()):
        """[(kind, name, registers, slope)]. The slope is in mV or degrees for one step of the chip."""
        out = []
        for field, message in sorted(self.messages.items(), key=lambda x: (x[1], x[0])):
            if message in FAN_NUMBERS or message not in self.functions:
                continue
            got = []
            for answer in (40, 100):
                machine = Machine(self.body, lambda register: 0 if register in ignore else answer)
                try:
                    machine.follow(self.functions[message], limit=2500)
                except x86.Stop:
                    pass
                got.append((machine.shown(), machine.calls, [r for r in dict.fromkeys(machine.reads) if r not in ignore]))
            (low, before, _), (high, after, registers) = got
            if not low or not high or not registers:
                continue
            # MS-Challenger B850M-B: a function in between lowers the memory voltage by 40 or 120 mV. What it gets is the plain value
            slope = (high[1] - low[1]) * 1000 / 60 if "v" in low[0].lower() else (high[1] - low[1]) / 60
            if not slope:
                slope = (after[0][0] - before[0][0]) / 60
            out.append(("voltage" if "v" in low[0].lower() else "temperature", self.text(field, -1), registers, slope))
        return out

    def fans(self, mods, ignore=()):
        """[(name, registers of the speed, registers of the curve)]"""
        body = next((m.body for m in mods if m.name == "SkSmartFanProtocol"), b"")
        if not body:
            return []
        (code_size, code_at, _, _), (_, _, size, at) = x86.sections(body)[:2]
        list_ = struct.unpack_from(f"<{size // 8}Q", body, at)
        first = next((k for k in range(len(list_) - 9) if all(code_at <= x < code_at + code_size for x in list_[k:k + 9])), None)
        out = {}
        for field, message in sorted(self.messages.items()):
            number = FAN_NUMBERS.get(message)
            if first is None or number is None or number in out:
                continue
            speed, curve = Machine(body, lambda register: 33), Machine(body, lambda register: 33)
            for machine, function in ((speed, SPEED), (curve, CURVE)):
                machine.set_register("rcx", number)
                machine.set_register("rdx", ROOM)
                machine.set_register("r8", ROOM + 0x100)
                machine.set_register("r9", ROOM + 0x200)
                for k in range(16):
                    machine.store(ROOM + k, 1, 1)
                try:
                    machine.follow(list_[first + function], deep=True)
                except x86.Stop:
                    pass
            writes = [r for r in dict.fromkeys(curve.writes) if r not in ignore]
            if writes:
                out[number] = (self.text(field, 1), [r for r in dict.fromkeys(speed.reads) if r not in ignore], writes)
        return [out[n] for n in sorted(out)]
