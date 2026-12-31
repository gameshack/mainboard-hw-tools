# SPDX-License-Identifier: MPL-2.0
"""Gigabyte: which sensor is on which input of the board's ITE chips.

The module GenericComponentSmmEntry has a table with one row per sensor: the chip, the input on that chip, what it is (voltage, temperature,
fan), the number of a text, and for voltages the function that turns the raw value into millivolts. The texts are in the module Setup.
The chips are called "first" and "second" here. The table doesn't name them, and LibreHardwareMonitor has the same settings for all chips in
one place. Boards of the 100 series, AM4 and newer have this table.
"""
import collections
import re
import struct

from bios import SMBIOS, Sensor, texts

try:
    import capstone                                                 # only for the voltage factors
except ImportError:
    capstone = None

MAKER = "Gigabyte"
SERVER = "https://mb.download.gigabyte.com/FileList/BIOS/"
KINDS = {1: "voltage", 2: "temperature", 3: "fan"}
COMPARED = ("voltage", "temperature", "fan")                        # the table doesn't say which output belongs to a fan
TOLERANCE = 0.01                                                    # of the voltage factors
FIRST, SECOND = "first chip", "second chip"
LABELS = {FIRST: "IT8689E", SECOND: "IT8792E"}                      # one of the chips that share their settings in SuperIOHardware.cs
SUPPLIES = {FIRST: {7: "+3V Standby", 8: "CMOS Battery", 9: "AVCC3"}, SECOND: {7: "+3V Standby", 8: "CMOS Battery", 9: "AVCC3"}}
BUILT_IN = {}


def _names(table):
    """The board names in AMI's SMBIOS table (structures of type 2, string 5 in LibreHardwareMonitor's words: Product)."""
    at, out = 16, []
    while at + 4 <= len(table):
        kind, length = table[at], table[at + 1]
        end = table.find(b"\0\0", at + length)
        if length < 4 or end < 0:
            break
        texts = table[at + length:end].split(b"\0")
        if kind == 2 and length > 5 and 0 < table[at + 5] <= len(texts):
            out.append(texts[table[at + 5] - 1].decode("latin-1").strip())
        at = end + 2
    return out


class Image:
    """A 64-bit PE image: reads by address."""

    def __init__(self, body):
        pe = struct.unpack_from("<I", body, 0x3C)[0]
        count, optional = struct.unpack_from("<H", body, pe + 6)[0], struct.unpack_from("<H", body, pe + 20)[0]
        self.parts = []
        for i in range(count):
            va, size, raw = struct.unpack_from("<III", body, pe + 24 + optional + 40 * i + 12)
            self.parts.append((va, body[raw:raw + size]))

    def read(self, fmt, at):
        for va, data in self.parts:
            if at is not None and va <= at and at + struct.calcsize(fmt) <= va + len(data):
                return struct.unpack_from(fmt, data, at - va)
        return None

    def pointer(self, at):
        v = self.read("<Q", at)
        return v[0] if v and self.read("<Q", v[0]) else None


def descriptor(m, at):
    """(functions, rows, number of the text) of a sensor, or None if there is none at this address."""
    p = m.read("<3Q", at) if at and not at & 7 else None
    text = m.read("<I", p[2]) if p else None
    if not text or not 0 < text[0] < 0x10000 or not m.read("<Q", p[0]) or not m.pointer(p[1]):
        return None
    return p[0], p[1], text[0]


def find_table(m):
    """The longest list of (sensor number, descriptor) pairs that ends with a number above all others."""
    best = (4, None)
    for va, data in m.parts:
        words = struct.unpack_from(f"<{len(data) // 8}Q", data)
        i = 0
        while i + 1 < len(words):
            j, top = i, 0
            while j + 1 < len(words) and words[j] < 0x400 and descriptor(m, words[j + 1]):
                top, j = max(top, words[j]), j + 2
            if (j - i) // 2 > best[0] and j < len(words) and top < words[j] & 0xFFFFFFFF < 0x400 and words[j] & 0xFFFFFFFF >= 0x80:
                best = ((j - i) // 2, va + 8 * i)
            i = j if j > i + 2 else i + 1
    return best


def millivolts(m, at, raw=100_000):
    """What the function at this address makes of a raw value: its few arithmetic instructions are followed on paper. rdx points
    to the value. None if it does anything else."""
    part = {n: n for n in ("rax", "rcx", "rdx", "r8", "r9", "r10", "r11")}
    part.update(eax="rax", ecx="rcx", edx="rdx", r8d="r8", r9d="r9", r10d="r10", r11d="r11")
    regs, pointers, value = dict.fromkeys(part.values(), 0), {"rdx"}, raw
    code = next((d[at - va:at - va + 96] for va, d in m.parts if va <= at < va + len(d)), b"")

    def get(x):
        if hit := re.fullmatch(r"dword ptr \[(\w+)\]", x):
            return value if part.get(hit[1]) in pointers else None
        if hit := re.fullmatch(r"\[(\w+)(?: \+ (\w+)(?:\*(\d))?)?\]", x):
            index = regs[part[hit[2]]] if hit[2] in part else int(hit[2] or "0", 0)
            return regs[part[hit[1]]] + index * int(hit[3] or 1)
        return None if part.get(x) in pointers else regs[part[x]] if x in part else int(x, 0) if re.fullmatch(r"-?(0x)?[0-9a-f]+", x) else None

    for _, _, op, args in capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64).disasm_lite(code, at):
        a = [x.strip() for x in args.split(",")] if args else []
        if op == "ret":
            return value
        if op in ("nop", "int3"):
            continue
        if op == "mov" and a[0] in part and part.get(a[1]) in pointers:
            pointers.add(part[a[0]])
            continue
        if op == "mov" and a[0].startswith("dword ptr") and part.get(a[0][11:-1]) in pointers:
            if (value := get(a[1])) is None:
                return None
            continue
        if op == "mul":
            if (x := get(a[0])) is None or "rax" in pointers:
                return None
            product = (regs["rax"] & 0xFFFFFFFF) * (x & 0xFFFFFFFF)
            regs["rax"], regs["rdx"] = product & 0xFFFFFFFF, product >> 32
            pointers -= {"rax", "rdx"}
            continue
        if a[0] not in part:
            return None
        old, new = get(a[0]), [get(x) for x in a[1:]]
        if op == "xor" and a[0] == a[1]:
            result = 0
        elif None in new or op not in ("mov", "lea", "imul", "add", "sub", "shr", "shl") or old is None and op not in ("mov", "lea") and len(a) < 3:
            return None
        else:
            result = {"mov": lambda: new[0], "lea": lambda: new[0], "imul": lambda: new[0] * (new[1] if len(new) > 1 else old), "add": lambda: old + new[0],
                      "sub": lambda: old - new[0], "shr": lambda: (old & 0xFFFFFFFF) >> new[0], "shl": lambda: old << new[0]}[op]()
        regs[part[a[0]]] = result & 0xFFFFFFFF
        pointers.discard(part[a[0]])
    return None


def board_names(mods):
    return [n for m in mods if m.guid == SMBIOS for n in _names(m.body)]


def read(mods):
    """{chip: [Sensor]}"""
    for module in mods:
        if module.name != "GenericComponentSmmEntry":
            continue
        m = Image(module.body)
        count, at = find_table(m)
        if at is None:
            continue
        rows = []
        for i in range(count):
            number, where = m.read("<I4xQ", at + 16 * i)
            functions, lines, text = descriptor(m, where)
            for k in range(8):
                line = m.pointer(lines + 8 * k)
                v = m.read("<QI", line) if line else None
                if not v or v[0] & 0xFF == 0xFE:
                    break
                if kind := KINDS.get(v[1] >> 4 & 15):
                    convert = m.pointer(m.pointer(functions) + 8) if kind == "voltage" else None
                    rows.append((number, v[1] & 15, kind, v[0], text, millivolts(m, convert) if convert and capstone else None))
        words = max((texts(s.body) for s in mods if s.name == "Setup"), key=lambda t: sum(r[4] in t for r in rows), default={})
        core = next(r for r in rows if r[0] == 0)                   # sensor 0 is the CPU core voltage: it is on the first chip
        out, seen = collections.defaultdict(list), set()
        for _, chip, kind, n, text, mv in sorted(rows, key=lambda r: r[0]):
            if (chip, kind, n) in seen:
                continue
            seen.add((chip, kind, n))
            step = core[5] if chip == core[1] else 1_100_000        # the second chip counts in steps of 11 mV
            name = re.sub(" Temperature$" if kind == "temperature" else " Speed$" if kind == "fan" else "$^", "", words.get(text, f"text {text}"))
            note = ""
            if chip != core[1] and kind == "fan" and n > 2:
                note = "LibreHardwareMonitor doesn't read the third chip"
            elif kind == "voltage" and n > 9:
                note = "LibreHardwareMonitor doesn't read this input"
            out[FIRST if chip == core[1] else SECOND].append(Sensor(kind, name, None if note else n, round(mv / step, 3) if mv and step else None, note))
        return out
    return {}


VOLTAGES = {
    "CPU VCORE": "Vcore", "INTERNAL CPU VCORE": "Vcore", "P-CORE/E-CORE VOLTAGE": "Vcore", "CPU VCORE0": "Vcore #1", "CPU VCORE1": "Vcore #2",
    "CPU VCORE SOC": "Vcore SoC", "VCORE SOC": "Vcore SoC", "CPU VCORE MISC": "Vcore Misc", "CPU VAXG": "iGPU VAXG", "CPU VCCSA": "CPU System Agent",
    "CPU VCCIN AUX": "CPU Input Auxiliary", "CPU VDDP": "VDDP", "DRAM VOLTAGE": "DIMM", "VDD2 CPU": "CPU VDD2", "CPU MESH VOLTAGE": "CPU Mesh", "CHIPSET CORE": "Chipset Core", "CHIPSET CORE 2.5V": "Chipset Core +2.5V",
    "PCH 1.8V": "PCH +1.8V", "PCH 0.82V": "PCH +0.82V", "CPU VDD18": "CPU VDD 1.8V", "CPU VDD18 S5": "CPU VDD 1.8V S5",
    "PM VCC18": "PM VCC 1.8V", "PM VDD1V": "PM VDD 1V", "PM_CLDO12": "PM CLDO 1.2V", "PM_2V5": "PM 2.5V"}
TEMPERATURES = {
    "SYSTEM 1": "System #1", "SYSTEM 2": "System #2", "2ND SYSTEM": "System #2", "VRM_TEMP1": "VRM MOS #1", "VRM_TEMP2": "VRM MOS #2", "VSOC MOS": "VSoC MOS",
    "PCIEX16": "PCIe x16", "PCIEX8": "PCIe x8", "PCIEX4": "PCIe x4", "PCIEX4_1": "PCIe x4 #1", "PCIEX16_1": "PCIe x16 #1", "PCIEX16_2": "PCIe x16 #2",
    "EC_TEMP": "External", "EC_TEMP1": "External #1", "EC_TEMP2": "External #2"}
FANS = {"SYSTEM": "System Fan", "SYS": "System Fan", "PT": "PCH Fan", "PCH": "PCH Fan", "CPU OPT": "CPU Optional Fan", "MOS": "MOS Fan", "HPWR": "HPWR Fan", "MOS FAN1": "MOS Fan #1"}
# where LibreHardwareMonitor's name differs from the table on purpose: (name in the table, name in LHM): why
ON_PURPOSE = {
    ("DRAM Voltage", "CPU System Agent"): "Setup's health page shows CPU VCCSA",
    ("DRAM Voltage", "VCCFAFIVRA"): "Setup's health page shows VCCFAFIVRA",
    ("SYS_FAN3", "PCH Fan"): "Setup calls this header PCH_FAN",
    ("SYS_FAN2", "PCH Fan"): "Setup calls this header PCH_FAN",
    ("CPU VRIN", "CPU System Agent"): "CPUs of the 100 series have no VRIN; owners read 1.07 to 1.31 V",
    ("CPU Vcore", "CPU VRIN"): "VRIN with all CPUs of the X299 but two"}
REVISIONS = {"X570 AORUS XTREME", "A620M GAMING X", "B650M H", "B650M S2H"}
# words that LibreHardwareMonitor uses on boards it has known for longer: what they are called on the new ones
OLD_WORDS = {
    "igpu": "iGPU VAXG", "vaxg": "iGPU VAXG", "cpu vccgt": "iGPU VAXG", "igpu vagx": "iGPU VAXG", "vsoc": "Vcore SoC", "cpu vcore": "Vcore", "cpu vcore soc": "Vcore SoC", "cpu nb/soc": "Vcore SoC",
    "ddr": "DIMM", "vddq": "DIMM", "dram": "DIMM", "cpu vddio memory": "DIMM", "cpu vddio": "DIMM", "vccio": "CPU VCCIO", "vccsa": "CPU System Agent", "vddp": "VDDP", "cpu vddp": "VDDP",
    "ddr vtt": "DDR VTT A/B", "ddrvtt ab": "DDR VTT A/B", "dimm a/b vtt": "DDR VTT A/B", "ddr vpp": "DDR VPP A/B", "ddrvpp ab": "DDR VPP A/B", "dimm i/o": "CPU VDD2",
    "chipset": "PCH", "chipset core": "PCH Core", "chipset +1.8v": "PCH +1.8V", "chipset +0.82v": "PCH +0.82V", "vrm": "VRM MOS", "system": "System #1",
    "system fan": "System Fan #1", "ec": "External #1", "pcie x4 #1": "PCIe x4", "vcore misc": "Vcore Misc", "cpu misc": "Vcore Misc"}


def translate(kind, name):
    text = re.sub(r"\s+", " ", name).strip()
    upper = text.upper()
    if kind == "voltage":
        if m := re.fullmatch(r"DRAM CHANNEL (\S+) VOLTAGE", upper):
            return f"DIMM {m[1]}"
        if m := re.fullmatch(r"DDR(VPP|VTT) (?:CHANNEL )?([A-F/]+)(?: VOLTAGE)?", upper):
            return f"DDR {m[1]} {m[2]}"
        return VOLTAGES.get(upper, text)
    if kind == "temperature":
        return TEMPERATURES.get(re.sub(r"^PCIE X", "PCIEX", upper).replace("EC_TEMP ", "EC_TEMP"), text)
    text = re.sub(r"\s+", " ", upper.replace("_", " "))
    pump = " / Pump" if "PUMP" in text else ""
    text = re.sub(r"\s*/?\s*PUMP( FAN)?$", "", text)
    if m := re.fullmatch(r"(?:SYS FAN|SYSTEM FAN|SYSTEM|FAN) ?(\d(?:A/B|[AB])?)(?: FAN)?|(\d)(?:ST|ND|RD|TH) SYSTEM FAN", text):
        return f"System Fan #{m[1] or m[2]}{pump}"
    text = re.sub(r" FAN$", "", text)
    return FANS.get(text, text + " Fan") + (pump if text != "CPU OPT" else "")


def plain(name):
    """One word for each meaning, for boards that LibreHardwareMonitor has known for longer."""
    text = re.sub(r" / pump$", "", name.lower())
    return OLD_WORDS.get(text, text).lower()


def in_lhm(kind, name, names, chip):
    return translate(kind, name)


def alike(kind, want, shown):
    """A board with two pairs of DIMM slots can have the pair in LibreHardwareMonitor's name."""
    return kind == "voltage" and want == "DIMM" and bool(re.fullmatch(r"dimm [a/bc]+", shown.lower()))


def on_purpose(sensor, found, chip, board):
    if board in REVISIONS and found and re.fullmatch(r"(Voltage|Temperature) #\d+", found.name):
        return "revisions with this name have different sensors here, and LibreHardwareMonitor can't tell them apart"
    return ON_PURPOSE.get((sensor.name, found.name), "") if found else ""
