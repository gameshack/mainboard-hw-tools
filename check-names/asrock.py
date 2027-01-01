# SPDX-License-Identifier: MPL-2.0
"""ASRock and NZXT (whose BIOS is ASRock's): which sensor is on which input of the board's NCT679x, NCT5573D, NCT6776F, NCT6683D or NCT6686D.

There is no table with the inputs. The page "H/W Monitor" in Setup is filled by program code, in two forms:
- one long function reads all inputs and hands each value to a display routine: value in rcx, kind in dl (1 voltage, 3 fan, 4 temperature, older
  boards 2), number of the text in r8, decimals in r9
- one small function per sensor. A list has their addresses, and right behind it are 24 bytes per sensor with text (2), kind (2), decimals (8)
On many boards with a B250, H270, Z270 or X299 chipset the fans are in two tables: 54 bytes per fan, with the two registers of its speed (bank 4) at
byte 34, and the numbers of the texts in the same order.

This file follows that code (x86.py) against a pretended chip that answers 40 to everything, then 100. The registers read before a value is shown
are the input, and the two values give the factor. The names are the ones on the page.

Some registers only pass on a temperature that the chip's setup has selected. The module NCT...PeiInit writes these selections, in one of three ways:
from a table [index, and, or], with one call per register, or straight through the ports.
The outputs that control the fans come from the BIOS's fan settings (asrock_outputs.py), and the second page with fans from asrock_ui.py.
Many boards from AM4 and LGA1700 and most older ones don't have their own name in the BIOS. For these, boards.csv or --board gives it."""
import re
import struct

import asrock_outputs
import asrock_ui
import x86
from bios import Sensor, lines, texts

MAKER = "ASRock"
SERVER = "https://download.asrock.com/BIOS/"
SETUP = "899407d7"
RECORD, LOADED = 0x10000000, 0x60000000                             # made-up addresses: where a sensor's function puts its value, what pointers in the module point to
KINDS = {1: "voltage", 3: "fan", 4: "temperature"}
ONLY_DRAWN = "only the graphical page has it"
FAN_ROW = 0x36                                                      # see fan_tables
SUPPLIES = {chip: {2: "AVCC", 3: "+3.3V", 7: "+3V Standby", 8: "CMOS Battery"} for chip in ("NCT679x", "NCT6776F")}
BUILT_IN = {"NCT6683D": {0: 12, 1: 5, 4: 2}, "NCT6686D": {0: 12, 1: 5, 4: 2}}           # LibreHardwareMonitor multiplies these inputs in Nct677X.cs
# the names of the chips in LibreHardwareMonitor. NCT679x: one of those that share their settings in SuperIOHardware.cs
LABELS = {"NCT679x": "NCT6796D", "NCT5585D": "NCT6796DR", "second NCT55xx": "NCT6796DR", "its NCT5585D": "NCT5585D", "NCT5567D": "NCT6793D"}
# where LibreHardwareMonitor has these temperatures. The last three depend on the chip
PLACES = {"PECI0": 0, "CPUTIN": 1, "SYSTIN": 2, "AUXTIN0": 3, "AUXTIN1": 4, "AUXTIN2": 5, "AUXTIN3": 6, "TSENSOR": "TSENSOR", "SMBUSMASTER0": "SMBUSMASTER0"}
ALSO = {"TSENSOR": (24, 7), "SMBUSMASTER0": (8, 9, 17)}             # their numbers, on boards that LibreHardwareMonitor had before. Its "TSENSOR" (8) is AUXTIN4
SOURCES = {0x490: "SYSTIN", 0x491: "CPUTIN", 0x492: "AUXTIN0", 0x493: "AUXTIN1", 0x494: "AUXTIN2", 0x495: "AUXTIN3", 0x4A2: "TSENSOR",
           0x409: "SMBUSMASTER0"}                                   # 409 is the CPU's own reading, which the chip also has as SMBUSMASTER0
# registers that pass on what is selected in another one, and the numbers of the sources
SELECTED = {0x027: 0x621, 0x150: 0x622, 0x250: 0x623, 0x670: 0xC26, 0x672: 0xC27, 0x674: 0xC28, 0x676: 0xC29}
NUMBERS = {1: "SYSTIN", 2: "CPUTIN", 3: "AUXTIN0", 6: "AUXTIN3", 8: "SMBUSMASTER0", 16: "PECI0"}
NUMBERS_6776 = {1: 3, 2: 1, 3: 2, 12: 0}                            # the same for the NCT6776F, and where LibreHardwareMonitor has them
START = re.compile(rb"[\xc3\xcc](?:\x66?\x90|\xcc|\x0f\x1f[\x00\x40\x44].{0,2}?)*(?=\x48\x8b\xc4|\x48\x89[\x4c\x54\x5c\x6c\x74]|\x40[\x53-\x57]|"
                   rb"\x48\x83\xec|\x48\x81\xec|\x4c\x8b\xdc|[\x53-\x57]\x48|\x4c\x89|\x44\x88|\x88)", re.S)       # how functions begin


def board_names(mods):
    """The module iFlashPei has "@B650M-HDV/M.2"."""
    names = {n.decode() for m in mods if m.name == "iFlashPei" for n in re.findall(rb"@([ -~]{3,59})", m.body) if re.search(rb"\d", n)}
    return sorted(names)


def maker_of(name):
    return "NZXT" if re.match(r"N[579] ", name) else MAKER


class Page(x86.Machine):
    """Follows the long function and notes which registers it read before each call of the display routine."""
    routine = None

    def follow(self, start, pointers, words, limit=40000):
        self.reset()
        self.registers[2], found, back, address = RECORD, [], [], start
        for where, value in pointers.items():
            self.store(where, value, 8)
        for _ in range(limit):
            i = self.instruction(address)
            if i.mnemonic == "ret":
                if not back:
                    break
                address = back.pop()[0]
            elif i.mnemonic == "call":
                target = self.called(i, words, found)
                if target is None or len(back) > 3:
                    self.registers[0], address = 0, i.address + i.size
                else:
                    back.append((i.address + i.size, list(self.registers)))
                    address = target
            else:
                try:
                    address = self.step(i)
                except x86.Stop:                                    # a routine that isn't understood counts as "did nothing"
                    if not back:
                        raise
                    address, self.registers = back.pop()
                    self.registers[0] = 0
        return found

    def called(self, i, words, found):
        """Adds (text, kind, value, registers) if this call shows a sensor. Otherwise returns the address to go on at, or None to skip the call."""
        try:
            target = self.get(i, i.operands[0])
        except x86.Stop:
            target = None
        text, kind, read = self.registers[8] & 0xFFFF, self.registers[3] & 255, tuple(dict.fromkeys(self.reads))
        if read and text in words and kind not in KINDS and (kind := self.kind_of(words[text])):
            found.append((text, kind, 0, read))                     # older boards: kind 2, and some fans through a second routine
            self.reads = []
            return None
        if read and kind in KINDS and (text in words or target is not None and target == self.routine):
            if text in words:
                self.routine = target
                found.append((text, kind, self.registers[2] & 0xFFFFFFFF, read))
            self.reads = []                                         # a text that isn't on a page: only forget its registers
            return None
        if target is not None:
            try:
                self.place(target)
            except x86.Stop:
                return None
        return target

    def kind_of(self, text):
        """The kind by the text, if the registers read last are that kind's."""
        last = [r & 0xFFFF for r in self.reads[-2:]]
        if re.search("Fan|FAN|PUMP|Pump", text) and all(0x4C0 <= r <= 0x4CF or 0x656 <= r <= 0x65F or 0x140 <= r <= 0x15F and self.reads[-1] >= x86.SECOND_CHIP for r in last):
            return 3
        return 4 if "Temperature" in text and last[-1] in (0x027, 0x40A, 0x490, 0x491, 0x492, 0x493, 0x494, 0x495, 0x151, 0x671, 0x4A2) else 0


def chip(answer):
    return lambda register: 0 if register >> 8 == 0x104 else answer          # page 4 of the NCT668x: settings, not readings


def line_through(low, high):
    """(slope, value at 0) from the values for 40 and 100."""
    low, high = x86.signed(low & 0xFFFFFFFF, 32), x86.signed(high & 0xFFFFFFFF, 32)
    return (high - low) / 60, low - 40 * (high - low) / 60


def long_function(setup, words):
    """First form. [(kind, text, registers, slope, offset)]"""
    _, first, size, at = x86.sections(setup)[0]
    code = setup[at:at + size]
    starts = [m.end() for m in START.finditer(code)] + [size]
    calls = {}
    for m in re.finditer(b"\xe8", code[:-5]):
        calls.setdefault(m.start() + 5 + struct.unpack_from("<i", code, m.start() + 1)[0], []).append(m.start())
    second = set()                                                  # calls of the routines that read the NCT668x (port A20)
    for m in re.finditer(rb"[\xb8-\xbf]\x20\x0a\0\0", code):
        if near := [t for t in calls if 0 <= t <= m.start() < t + 0x160]:
            second.update(calls[max(near)])
    weight = {start: code[start:end].count(0xEE) + 4 * sum(start <= c < end for c in second) for start, end in zip(starts, starts[1:])}
    order = []                                                      # functions with many port writes (EE is out dx, al)
    for start in sorted((s for s, w in weight.items() if w >= 20), key=lambda s: -weight[s]):
        k = starts.index(start)
        order += [start, *starts[max(0, k - 3):k][::-1]]            # START also matches inside a function, then one of the three before is the real one
    rows, helper = [], x86.Machine(setup, None)
    for start in order:
        if len(rows) >= 12:
            break
        try:
            pointers = {}
            for i in helper.decoder.disasm(setup[at + start:at + start + 120], first + start):
                for o in i.operands:
                    if i.mnemonic == "mov" and o.type == x86.x86.X86_OP_MEM and o.mem.base and i.reg_name(o.mem.base) == "rip":
                        pointers[i.address + i.size + o.mem.disp] = LOADED + 4096 * len(pointers)
            runs = []
            for answer in (40, 100):
                page = Page(setup, chip(answer))
                page.follow(first + start, pointers, words)         # the first time it only finds the display routine
                runs.append(page.follow(first + start, pointers, words))
        except x86.Stop:
            continue
        have = {row[1] for row in rows}
        rows += [(a[1], a[0], b[3], *line_through(a[2], b[2])) for a, b in zip(*runs) if a[0] == b[0] and a[0] not in have]
    return rows


def small_functions(setup, words):
    """Second form. [(kind, text, registers, slope, offset)]"""
    parts, rows = x86.sections(setup), []
    _, first, size, _ = parts[0]

    def is_code(at):
        return at + 8 <= len(setup) and first <= struct.unpack_from("<Q", setup, at)[0] < first + size

    def sensor(at):
        if at + 24 > len(setup):
            return None
        text, kind, zero, zero2, decimals = struct.unpack_from("<HHIQQ", setup, at)
        return (text, kind) if kind in KINDS and text and zero == zero2 == 0 and decimals < 4 else None
    for _, _, length, at in parts[1:]:
        end, at = at + length, at + 7 & ~7
        while at < end - 8:
            count = 0
            while is_code(at + 8 * count):
                count += 1
            if count < 2:
                at += 8 * (count + 1)
                continue
            behind = at + 8 * count
            while behind < at + 8 * count + 16 and setup[behind:behind + 8] == bytes(8):
                behind += 8
            for k in range(count):
                if not (known := sensor(behind + 24 * k)):
                    break
                text, kind = known
                values = []
                for answer in (40, 100) if text in words else ():
                    machine = x86.Machine(setup, chip(answer))
                    try:
                        machine.call(struct.unpack_from("<Q", setup, at + 8 * k)[0], RECORD)
                    except x86.Stop:
                        break
                    values.append(machine.load(RECORD, 8))
                if len(values) == 2 and machine.reads:
                    rows.append((kind, text, tuple(dict.fromkeys(machine.reads)), *line_through(*values)))
            at += 8 * count
    return rows


def fan_tables(setup, words):
    """The fans of a page with two tables. [(kind, text, registers, slope, offset)]"""
    best = []
    for hit in re.finditer(rb"[\xc0\xc2\xc4\xc6\xc8\xca\xcc\xce](?=[\xc1\xc3\xc5\xc7\xc9\xcb\xcd\xcf])", setup):
        at, found = hit.start(), []
        while at + 1 < len(setup) and setup[at] & 0xF1 == 0xC0 and setup[at + 1] == setup[at] + 1 and setup[at] not in found:
            found.append(setup[at])
            at += FAN_ROW
        if len(found) > max(2, len(best)):
            best = found
    fans = {number for number, text in words.items() if re.search("(?i)(fan|pump).* speed$", text)}
    first = re.compile(b"|".join(re.escape(struct.pack("<H", number)) for number in sorted(fans)) or b"(?!)", re.S)
    lists = []
    for hit in first.finditer(setup) if best else ():
        numbers = struct.unpack_from(f"<{len(best)}H", setup, hit.start()) if hit.start() + 2 * len(best) <= len(setup) else ()
        if numbers and fans.issuperset(numbers) and len(set(numbers)) == len(numbers):
            lists.append(numbers)
    return [(3, number, (0x400 | low, 0x401 | low), 0, 0) for number, low in zip(lists[0], best)] if len(set(lists)) == 1 else []


def from_table(body):
    """AM5, Intel 600 series and newer: mov al,[esi+table] ... cmp esi,length. Entries are [index, and, or], index 4E is the bank."""
    shift, bank = struct.unpack_from("<Q", body, 16)[0] + struct.unpack_from("<H", body, 6)[0] - 40, 0
    for hit in re.finditer(rb"\x8a\x86(....)", body, re.S):
        at, length = struct.unpack("<I", hit[1])[0] - shift, re.search(rb"\x83\xfe(.)\x72", body[hit.start():hit.start() + 64], re.S)
        for k in range(at, at + length[1][0], 3) if length and 0 <= at < len(body) else ():
            index, _, value = body[k:k + 3]
            if index == 0x4E:
                bank = value & 15
            else:
                yield bank << 8 | index, value & 31


def from_calls(body):
    """X99, 400 and 500 series: push value, push index, push bank (or mov dl,bank), or mov dl,index, mov cl,bank, push value."""
    for hit in re.finditer(rb"(?:\x6a(.)|\x68(.)\0\0\0)\x6a([\x21-\x23\x26-\x29])(?:\x6a|\xb2)([\x06\x0c])", body, re.S):
        yield hit[4][0] << 8 | hit[3][0], (hit[1] or hit[2])[0] & 31
    for hit in re.finditer(rb"\xb2([\x21-\x23\x26-\x29])\xb1([\x06\x0c])\x6a(.)", body, re.S):
        yield hit[2][0] << 8 | hit[1][0], hit[3][0] & 31


def from_ports(body):
    """100 to 300 series: mov al,index, out dx,al, then the value by add al,d or mov al,value or and/or. The bank was written before, by or al,n or mov al,n."""
    for hit in re.finditer(rb"\xb0([\x21-\x23\x26-\x29])\xee(?:\x66?\x8b.|\x42|\x83\xc2\x01){1,2}(?:\x04(.)|\xb0(.)|\x24.\x0c(.))\xee", body, re.S):
        value = hit[1][0] + hit[2][0] if hit[2] else (hit[3] or hit[4])[0]
        banks = list(re.finditer(rb"\x0c([\x01-\x0f])\xee|\x24[\xf0\x70\x80]\xee|\xb0([\x00-\x0f\x80-\x8f])\xee", body[max(0, hit.start() - 400):hit.start()], re.S))
        bank = (banks[-1][1] or banks[-1][2] or b"\0")[0] & 15 if banks else 0
        yield bank << 8 | hit[1][0], value & 31


def selections(mods):
    """{selection register: number of the source}. A second chip (NCT5567D, NCT5583D) has a setup of its own, only the first one's counts."""
    setups = [m for m in mods if re.fullmatch(r"NCT\w+PeiInit", m.name) and not m.name.startswith(("NCT3933", "NCT668"))]
    first = [m for m in setups if m.name in ("NCT6791DPeiInit", "NCT6796DPeiInit")]
    out = {}
    for m in first or setups:
        for way in (from_ports, from_calls, from_table):
            out.update({register: value for register, value in way(m.body) if register in SELECTED.values()})
    return out


def place_679x(kind, name, registers, selected, intel):
    """(input, note) in LibreHardwareMonitor."""
    if kind == "fan":
        if len(registers) < 2 or not 0x4C0 <= registers[-2] <= 0x4CF:
            return None, f"LibreHardwareMonitor doesn't read a fan at register {registers[-1]:03X}"
        number = (registers[-2] - 0x4C0) // 2
        return (6 if number == 7 else number) if 0 <= number <= 7 else None, ""
    if kind == "voltage":
        number = registers[-1] - 0x480
        return (number, "") if 0 <= number <= 14 else (None, f"LibreHardwareMonitor doesn't read register {registers[-1]:03X}")
    first = registers[-1] if registers[-1] in SOURCES else registers[0]
    if first in SOURCES:
        return PLACES[SOURCES[first]], ""
    if (number := selected.get(SELECTED.get(first))) in NUMBERS:
        return PLACES[NUMBERS[number]], ""
    if first == 0x027:                                              # nothing selected: owners of an A320M-HDV and a B450 Pro4 found SYSTIN there
        return PLACES["SYSTIN"], ""
    if first == 0x150 and intel and name == "CPU":                  # PECI 0 is the CPU itself, and the selection wherever it was found
        return PLACES["PECI0"], ""
    return None, f"register {first:03X} passes on another input, the BIOS doesn't say which"


def place_6776(kind, registers, selected):
    if kind == "fan":
        return next(((r - 0x656) // 2 for r in registers if 0x656 <= r <= 0x65F), None), ""
    if kind == "voltage":
        number = registers[-1] - 0x020
        return (number, "") if 0 <= number <= 6 else (None, f"LibreHardwareMonitor doesn't read register {registers[-1]:03X}")
    number = selected.get(SELECTED.get(registers[0]), 1 if registers[0] == 0x027 else None)
    return (NUMBERS_6776[number], "") if number in NUMBERS_6776 else (None, f"register {registers[0]:03X} passes on another input, the BIOS doesn't say which")


def place_668x(kind, registers):
    first, last = registers[0] & 0xFFFF, registers[-1] & 0xFFFF
    if kind == "fan":
        return (registers[-2] & 0xFFFF) - 0x140 >> 1, ""
    if kind == "temperature":
        return first - 0x100 >> 1, ""
    return (last - 0x120 >> 1, "") if 0x120 <= last <= 0x130 else (None, f"LibreHardwareMonitor doesn't read register {last:03X}")


def chips_of(mods):
    """(the NCT679x or similar, the NCT668x), by the modules that set them up. Boards have one of them or both."""
    main = next((name for name, start in (("NCT679x", "NCT679"), ("NCT5585D", "NCT5585D"), ("NCT6776F", ("NCT5573", "NCT6776")))
                 if any(m.name.startswith(start) for m in mods)), "NCT679x")
    return main, "NCT6686D" if any(m.name.startswith("NCT6686D") for m in mods) else "NCT6683D"


def another(mods):
    """The NCT55xx next to an NCT679x. To LibreHardwareMonitor an NCT5567D is an NCT6793D; the others have the same ID as the main chip."""
    return "NCT5567D" if any(m.name.startswith("NCT5567D") for m in mods) else "second NCT55xx"


def read(mods):
    """{chip: [Sensor]}"""
    setup = max((m.body for m in mods if m.guid.hex.startswith(SETUP) and m.body[:2] == b"MZ"), key=len, default=b"")
    if not setup or not any(m.name.startswith(("ASRock", "iFlashPei", "iFlashDxeBin")) for m in mods):
        return {}
    page = lines(setup, texts(setup))
    words = {number: text for number, (text, _) in page.items()}
    rows = long_function(setup, words)
    rows += [r for r in small_functions(setup, words) if r[1] not in {x[1] for x in rows}]
    if not any(kind == 3 for kind, *_ in rows):
        rows += fan_tables(setup, words)
    selected = selections(mods)
    intel = not any(m.name.startswith("Amd") for m in mods)
    main, second = chips_of(mods)
    unnamed = [r for r in rows if r[0] == 3 and [x & 0xFFFF for x in r[2][:2]] == [0x4C2, 0x4C3] and len(r[2]) == 4 and r[2][0] < x86.SECOND_CHIP]
    out = {}
    if unnamed and not any(words[r[1]].startswith("CPU Fan 1") for r in rows):          # small AM4 boards: its text wasn't followed
        out[main] = [Sensor("fan", "CPU Fan 1", 1)]
    for kind, text, registers, slope, offset in rows:
        name, visible = page[text]
        if not visible:                                             # read, but not on this board's page
            continue
        name, kind = re.sub(r" (Speed|Voltage|voltage|Temperature)$", "", name).strip(), KINDS[kind]
        if registers[0] >= x86.SECOND_CHIP and not (kind == "fan" and registers[-1] < x86.SECOND_CHIP):          # the last registers are the fan's
            where, note = place_668x(kind, registers)
            factor, which = slope / 16, second                      # steps of 16 mV
        else:
            registers = [x & 0xFFFF for x in registers]
            where, note = place_6776(kind, registers, selected) if main == "NCT6776F" else place_679x(kind, name, registers, selected, intel)
            factor, which = slope / 8, main                         # steps of 8 mV
        if kind == "temperature" and where is not None and slope:   # tenths of a degree. Older boards show it in another way, slope is 0 there
            if abs(slope / 10 - 1) > 0.02:
                note = f"the BIOS shows {slope / 10:g} times this"
            if offset:
                where, note = None, f"the BIOS adds {offset / 10:g} degrees, LibreHardwareMonitor can't"
        out.setdefault(which, []).append(Sensor(kind, name, where, factor if kind == "voltage" else None, note))
    for which, sensors in controls(mods, setup, out, main, second).items():
        out.setdefault(which, []).extend(sensors)
    return out


def header(name):
    """What is left to compare of a fan's name: the page's CHA_FAN1 is "Chassis Fan 1" in the settings."""
    name = re.sub(r"[^A-Z0-9]", "", re.sub(r"\(.*\)", "", name.upper())).replace("WATERPUMP", "WPUMP")
    name = name.replace("CHAFAN", "CHASSISFAN").replace("SYSFAN", "SYSTEMFAN")
    name = re.sub(r"^CPUOPT(IONAL)?(FAN)?(WPUMP)?$", "CPUOPT", re.sub(r"^VRFAN", "VRMFAN", name))
    return re.sub(r"(?<=FAN)1$", "", re.sub(r"^(AIOPUMP|WPUMP)FAN$", r"\1", name))


def controls(mods, setup, found, main, second):
    """{chip: [Sensor]} of the outputs, from the fan settings. An output gets the name that the page has for the fan."""
    out, pages_names = {}, {header(s.name): s.name for sensors in found.values() for s in sensors if s.kind == "fan"}
    inputs = {(chip, s.name): s.input for chip, sensors in found.items() for s in sensors if s.kind == "fan"}
    lines, extra = asrock_outputs.outputs(mods, setup), another(mods)
    ports = {line[2] for line in lines} - {0xA20}
    first = 0x295 if 0x295 in ports else min(ports, default=0)      # a board's only chip can be at another port
    for place, names, port, number in lines:
        chip = second if port == 0xA20 else main if port == first else extra
        fans = [pages_names[header(n)] for n in names if header(n) in pages_names]
        if m := re.fullmatch(r"(.* )1 ?& ?2", names[0]):            # one setting for two headers
            fans = [pages_names[header(m[1] + n)] for n in "12" if header(m[1] + n) in pages_names]
        if not fans and chip not in (extra, "NCT5585D"): # maybe the header isn't there, the page shows no speed for it
            out.setdefault(chip, []).append(Sensor("control", names[0], None, note=f"output {number}, but the page shows no speed for this header"))
            continue
        twins = {n for p, others, where, n in lines if others == names and p != place and where == port}
        if fans and number != inputs.get((chip, fans[0])) in twins: # some pages have the settings of two boards
            out.setdefault(chip, []).append(Sensor("control", fans[0], None, note=f"output {number} has another setting with this name"))
            continue
        for name in dict.fromkeys(fans or names[:1]):
            out.setdefault(chip, []).append(Sensor("control", name, number))
    if other := out.get(extra):                                     # the text page doesn't have the fans of a second NCT55xx
        names = {header(s.name): s.name for s in other}
        for name, chip, register in asrock_ui.fans(mods):
            if chip and header(name) in names:
                other.append(Sensor("fan", names[header(name)], input_of(register), note=ONLY_DRAWN))
    return out


def input_of(register):
    """The number of the input with this fan register."""
    if register >= x86.SECOND_CHIP:
        return (register & 0xFFFF) - 0x140 >> 1
    number = register - (0x656 if register >= 0x656 else 0x4C0) >> 1
    return 6 if number == 7 else number


def pages(mods):
    """{chip: (sensors of the text page, sensors of the graphical page)}, or why there is nothing to compare. Only the fans: the graphical page's
    temperatures and voltages aren't read."""
    (main, second), drawn = chips_of(mods), {}
    for name, chip, register in asrock_ui.fans(mods):
        which = second if register >= x86.SECOND_CHIP else another(mods) if chip else main
        drawn.setdefault(which, []).append(Sensor("fan", name, input_of(register)))
    if not drawn:
        return "The script finds no fan speeds on the graphical page of this BIOS."
    written = read(mods)
    return {chip: ([s for s in written.get(chip, []) if s.kind == "fan" and s.note != ONLY_DRAWN], sensors) for chip, sensors in drawn.items()}


# ------------------------------------------------------------------ the same names in LibreHardwareMonitor's words
VOLTAGES = {
    "CPU Vcore": "Vcore", "VCore": "Vcore", "+ 12.00V": "+12V", "12V": "+12V", "+ 5.00V": "+5V", "5V": "+5V", "+ 3.30V": "+3.3V", "3.3V": "+3.3V",
    "DRAM": "DIMM", "Vmemory": "DIMM", "VDD_CPU": "CPU VDD", "VDDP": "CPU VDDP", "CPU VDDCR_SOC": "CPU SoC", "CPU_VDDCR_SOC": "CPU SoC",
    "VDDCR_SOC": "CPU SoC", "PREM_VDDCR_SOC": "Auxiliary SoC", "Vcore NB": "CPU SoC", "VDD_MISC": "VDD Misc", "+1.8V PROC": "CPU 1.8V",
    "+1.05V PROC": "CPU 1.05V", "+0.82V PCH": "Chipset 0.82V", "+1.05V PCH": "Chipset 1.05V", "+1.05V_PCH": "Chipset 1.05V",
    "+1.05V_PCH voltage": "Chipset 1.05V", "PCH": "Chipset 1.05V", "+1.05V_ALW": "+1.05V Standby", "+1.05V_RUN": "+1.05V",
    "VCCIN_AUX": "CPU Input Auxiliary", "VCCIN AUX": "CPU Input Auxiliary", "VCCSA": "CPU System Agent", "ATX+5VSB": "+5V Standby",
    "ATX5VSB": "+5V Standby", "VCCSFR": "CPU PLL", "CPU Vcore Input": "CPU Input", "VCCIO": "CPU VCCIO", "VCCIO Memory": "CPU VCCIO Memory",
    "VCCST": "CPU VCCST", "PCH +1.0": "Chipset 1.0V", "DRAM VPP": "DIMM VPP", "DRAM AB": "DIMM A/B", "DRAM CD": "DIMM C/D", "+ 1.05V": "+1.05V",
    "+1.8": "+1.8V", "CPU PLL2": "CPU PLL #2", "CPU Standby 1": "CPU Standby", "VDD2": "CPU VDD2",
    # only in ASRock's program (asrock_tool.py)
    "CPU Standby 2": "CPU Standby #2", "CPU Standby 3": "CPU Standby #3", "+1.8VSB": "+1.8V Standby", "+VCC1.8V": "+1.8V", "VCC PLL": "CPU VCC PLL",
    "VCCPLL OC": "CPU VCC PLL OC", "+VNNAON": "CPU VNNAON", "ATOM 0": "CPU Atom #0", "ATOM 1": "CPU Atom #1", "RING": "CPU Ring", "GT": "CPU Graphics",
    "Vcore0": "Vcore #1", "Vcore1": "Vcore #2", "VDD 18 S5": "CPU VDD 1.8V S5", "VDD 33 SUS": "CPU VDD 3.3V Suspend"}
FANS = {
    "AIO_PUMP Fan": "AIO Pump", "AIO_PUMP": "AIO Pump", "W_PUMP": "Water Pump", "SB_FAN1": "Chipset Fan", "SB FAN": "Chipset Fan",
    "MOS FAN 1": "MOS Fan", "MOS Fan 1": "MOS Fan", "VRM Fan 1": "VRM Fan", "CPU Fan 2(M.2 Fan)": "CPU Fan #2", "CPU_FAN": "CPU Fan",
    "MOS FAN": "MOS Fan", "CPU_OPT/W_PUMP": "CPU Optional Fan/Water Pump", "MOS Fan 2": "MOS Fan #2", "VR Fan 1": "VRM Fan", "SB Fan": "Chipset Fan"}
TEMPERATURES = {
    "M/B": "Motherboard", "SB": "Chipset", "T_SENSOR1": "T_Sensor #1", "T_SENSOR2": "T_Sensor #2", "T_SENSOR3": "T_Sensor #3", "VR": "VRM", "M2_1": "M.2 #1",
    "M2_2": "M.2 #2", "M2_3": "M.2 #3",
    "MOS Temperature 1": "MOS", "MOS Temperature 2": "MOS #2", "VRM1": "VRM #1", "VRM2": "VRM #2"}


def in_lhm(kind, name, names, chip):
    """What the sensor is called in LibreHardwareMonitor."""
    if kind == "voltage":
        return VOLTAGES.get(name, name)
    if kind == "temperature":
        return TEMPERATURES.get(re.sub(r"^(M/B) Temperature \d$", r"\1", name), name)
    if m := re.fullmatch(r"(Chassis|CPU) F(?:an|AN) (\d)", name):
        return f"{m[1]} Fan #{m[2]}"
    if m := re.fullmatch(r"(?:SYS_FAN|System Fan )(\d)", name):          # NZXT
        return f"System Fan #{m[1]}"
    if m := re.fullmatch(r"NZXT[_ ]8-PIN(\d)", name):
        return f"NZXT 8-Pin #{m[1]}"
    return FANS.get(name, name)


def plain(name):
    """The same sensor has several names, depending on who added the board."""
    name = re.sub(r"^chassis #", "chassis fan #", name.lower())
    name = re.sub(r"^cpu ?#?(?=\d)", "cpu fan #", name)
    name = {"vrm mos": "mos", "pump fan": "aio pump", "mos fan #1": "mos fan"}.get(name, name)
    name = re.sub(r"^(cpu fan|chassis fan|t_sensor) #1$", r"\1", re.sub(r"^thermistor sensor", "t_sensor", name))
    name = re.sub(r"^\+1\.05v? (?:alw|always-on|standby)$", "+1.05v standby", name)
    return {"cpu core": "cpu", "cpu pump": "cpu fan #2", "cpu fan #2 / pump": "cpu fan #2", "cpu i/o": "cpu vccio", "chipset 1.05v": "chipset",
            "soc": "cpu soc", "vcore soc": "cpu soc", "cpu nb/soc": "cpu soc", "cpu misc": "vdd misc", "vcore misc": "vdd misc", "+1.8v": "cpu vdd 1.8v",
            "southbridge": "chipset", "southbridge fan": "chipset fan", "sb fan": "chipset fan"}.get(name, name)


def chip_of(chip, board):
    """Boards with settings for one chip only. An NCT6683D and an NCT6686D look the same here, and the others are chips that LibreHardwareMonitor knows by the board."""
    special = {"X570 Phantom Gaming-ITX/TB3": {"NCT6686D": "NCT6683D"}, "B650M-HDV/M.2": {"NCT679x": "NCT6796DS"}, "X870E Nova WiFi": {"NCT679x": "NCT6796DS", "second NCT55xx": "its NCT5585D"}}
    return special.get(board, {}).get(chip, chip)


def on_purpose(sensor, found, chip, board):
    if chip == "NCT5585D":
        if sensor.kind == "fan":
            return "this reader mixes up the fans of the second chip. The graphical page, ASRock's program and an owner's settings for the Z790 Taichi have it like this"
        return "this reader mixes up the fans of the second chip. ASRock's program and an owner's settings for the Z790 Taichi have it like this"
    if chip == "NCT679x" and sensor.name == "+12V" and board in ("A520M TW", "A520M/ac"):
        return "ASRock's program has it here, but for the A520M-HDV and B550M-HDV it differs from the BIOS"
    return ""


def explained(kind, place, found, chip):
    """Entries that LibreHardwareMonitor has and the BIOS page doesn't."""
    if kind == "control":
        return "the script found no fan setting for this output"
    return ""
