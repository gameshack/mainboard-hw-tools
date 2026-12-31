# SPDX-License-Identifier: MPL-2.0
"""Sapphire: which sensor is on which input of the board's NCT5583D (AM5 boards).

The hardware monitor page in Setup has one small function per sensor. It fills a record: number of the text (2 bytes), kind (1 byte: 1 voltage,
2 temperature, 3 fan), at 8 the value. This file follows these functions (x86.py) against a pretended chip that answers 40 to everything, then 100.
The registers read are the input, and the two values give the factor. The small corrections the BIOS adds (+12V 100 mV, +5V 32 mV, +3.3V 20 mV,
memory 12 mV) are left out, LibreHardwareMonitor shows the plain value.

The module SMFPei sets the fan curves. It calls one routine per output, with the bank of the output's registers in dl.

The NCT5583D has the ID 0xD42A, which LibreHardwareMonitor calls NCT6796D-R. Sapphire's boards with other chips aren't read: README.md says why."""
import re
import struct

import x86
from bios import SMBIOS, Sensor, lines, texts

MAKER = "Sapphire"
SERVER = "https://cdn.sapphiretech.global/assets/bios/"
SETUP = "899407d7"
CHIP = "NCT5583D"
RECORD = 0x10000000                                                 # a made-up address: where a sensor's function puts its values
KINDS = {1: "voltage", 2: "temperature", 3: "fan"}
BANKS = {1: 0, 2: 1, 3: 2, 8: 3, 9: 4, 10: 5, 11: 6}                # bank of an output's registers: its number in LibreHardwareMonitor
SUPPLIES = {CHIP: {2: "AVCC", 7: "+3V Standby", 8: "CMOS Battery"}}
BUILT_IN = {}
LABELS = {CHIP: "NCT6796DR"}
MARKER = re.compile(rb"\xc6\x41\x02[\x01-\x03]")                     # mov byte ptr [rcx + 2], kind


def board_names(mods):
    """Maker and board are next to each other in the SMBIOS table: SAPPHIRE, SAPPHIRE NITRO+ B650M WIFI."""
    return sorted({n.decode().strip() for m in mods if m.guid == SMBIOS for n in re.findall(rb"\0SAPPHIRE\0(SAPPHIRE [ -~]{3,50})\0", m.body)})


def outputs(mods):
    """The outputs that get a fan curve."""
    best = []
    for body in (m.body for m in mods if m.name == "SMFPei"):
        calls = {}                                                  # mov dl, bank; mov ecx, ...; call routine
        for m in re.finditer(rb"\xb2([\x01-\x0b])(?:\x8b\xce)?\xe8(....)", body, re.S):
            calls.setdefault(m.end() + struct.unpack("<i", m[2])[0], []).append(BANKS.get(m[1][0]))
        best = max([best, *(banks for banks in calls.values() if None not in banks)], key=len)
    return sorted(best)


def functions(setup, words):
    """[(kind, text, registers, slope)]"""
    rows = []
    for _, address, size, at in x86.sections(setup):
        for hit in MARKER.finditer(setup, at, at + size):
            start = max(setup.rfind(end, max(at, hit.start() - 48), hit.start()) for end in (b"\xcc", b"\xc3")) + 1 or hit.start()
            values = []
            for answer in (40, 100):
                machine = x86.Machine(setup, lambda register: answer)
                try:
                    machine.call(address + start - at, RECORD)
                except x86.Stop:
                    break
                values.append(machine.load(RECORD + 8, 8))
            text = machine.load(RECORD, 2)
            if len(values) == 2 and machine.reads and text in words:
                rows.append((KINDS[setup[hit.end() - 1]], text, list(dict.fromkeys(machine.reads)), (values[1] - values[0]) / 60))
    return rows


def place(kind, registers):
    """(input, note) in LibreHardwareMonitor."""
    first = registers[0]
    if kind == "voltage":
        return first - 0x480, ""
    if kind == "fan":
        number = first - 0x4C0 >> 1
        return 6 if number == 7 else number, ""
    if first == 0x409:                                              # the CPU's own reading, which the chip also has as SMBUSMASTER0
        return 8, ""
    return None, f"register {first:03X} passes on another input, the BIOS doesn't say which"


def read(mods):
    """{chip: [Sensor]}"""
    setup = max((m.body for m in mods if m.guid.hex.startswith(SETUP) and m.body[:2] == b"MZ"), key=len, default=b"")
    if not setup or not board_names(mods) or not any(m.name == CHIP + "PeiInit" for m in mods):
        return {}
    page = lines(setup, texts(setup))
    out = []
    for kind, text, registers, slope in functions(setup, page):
        name, visible = page[text]
        if visible:
            where, note = place(kind, registers)
            out.append(Sensor(kind, re.sub(r" (Speed|Temperature|temperature)$", "", name), where, slope / 8 if kind == "voltage" else None, note))
    fans = {s.input: s.name for s in out if s.kind == "fan"}
    return {CHIP: out + [Sensor("control", fans[n], n) for n in outputs(mods) if n in fans]}


# ------------------------------------------------------------------ the same names in LibreHardwareMonitor's words
NAMES = {"CPU Vcore": "Vcore", "Memory Voltage": "DIMM", "CPU_FAN": "CPU Fan", "AIO_PUMP": "AIO Pump"}


def in_lhm(kind, name, names, chip):
    """What the sensor is called in LibreHardwareMonitor."""
    if m := re.fullmatch(r"(CHA|CPU)_FAN(\d)", name):
        return f"{'Chassis' if m[1] == 'CHA' else 'CPU'} Fan #{m[2]}"
    return NAMES.get(name, name)


def explained(kind, place, found, chip):
    """Entries that LibreHardwareMonitor has and the BIOS doesn't."""
    return "the BIOS sets no fan curve for this output" if kind == "control" else ""
