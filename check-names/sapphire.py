# SPDX-License-Identifier: MPL-2.0
"""Sapphire: which sensor is on which input of the board's Nuvoton chip (AM5 boards).

ami.py reads the names, registers and factors from the hardware monitor page. The small corrections the BIOS adds (+12V 100 mV, +5V 32 mV,
+3.3V 20 mV, memory 12 mV) are left out, LibreHardwareMonitor shows the plain value.

The module SMFPei sets the fan curves. It calls one routine per output, with the bank of the output's registers in dl.

The NCT5583D has the ID 0xD42A, which LibreHardwareMonitor calls NCT6796D-R.

The NITRO+ B650I WIFI (7D771 in its BIOS) has other names, inputs and factors than the rest. Its BIOS doesn't say which NCT679x it has: the module that
sets up the chip is called NCT6796D, but register 4A2 of "VREG Temperature" is only known from the NCT6798D and NCT6799D. So it is compared as an
NCT6798D. Its fan outputs are in the module TrixxMSmm, the BIOS's part of Sapphire's program TriXX: it compares the number of a fan (cmp dword ptr [r10])
and then puts the bank of its output in cl.

Sapphire's other boards aren't read: README.md says why."""
import re
import struct

import ami
from bios import Sensor, lines, texts

MAKER = "Sapphire"
SERVER = "https://cdn.sapphiretech.global/assets/bios/"
BY_HAND = "https://media.cdn.sapphiretech.com.cn/"                  # the robots.txt of this server asks scripts to stay away
CHIP = "NCT5583D"
OTHER = "NCT679x"                                                   # the NITRO+ B650I WIFI
BANKS = {1: 0, 2: 1, 3: 2, 8: 3, 9: 4, 10: 5, 11: 6}                # bank of an output's registers: its number in LibreHardwareMonitor
SUPPLIES = {CHIP: {2: "AVCC", 7: "+3V Standby", 8: "CMOS Battery"}}
BUILT_IN = {}
LABELS = {CHIP: "NCT6796DR", OTHER: "NCT6798D"}
PLACES = {0x490: 2, 0x491: 1, 0x493: 4, 0x409: 9, 0x4A2: 24}        # temperatures of the NITRO+ B650I WIFI


def board_names(mods):
    return ami.board_names(mods, b"SAPPHIRE")


def outputs(mods):
    """The outputs that get a fan curve."""
    best = []
    for body in (m.body for m in mods if m.name == "SMFPei"):
        calls = {}                                                  # mov dl, bank; mov ecx, ...; call routine
        for m in re.finditer(rb"\xb2([\x01-\x0b])(?:\x8b\xce)?\xe8(....)", body, re.S):
            calls.setdefault(m.end() + struct.unpack("<i", m[2])[0], []).append(BANKS.get(m[1][0]))
        best = max([best, *(banks for banks in calls.values() if None not in banks)], key=len)
    return sorted(best)


def trixx_outputs(mods):
    """The outputs that TriXX can set."""
    found = set()
    for body in (m.body for m in mods if m.name == "TrixxMSmm"):
        for m in re.finditer(rb"\x41\x83\x3a[\x01-\x07].{0,12}?(?:\x0f\x85(....)|\x75(.))", body, re.S):
            end = m.end() + (struct.unpack("<i", m[1])[0] if m[1] else m[2][0])         # jne: behind the part for this fan
            if body[end - 2:end - 1] == b"\xb1" and body[end - 1] in BANKS:              # mov cl, bank
                found.add(BANKS[body[end - 1]])
    return sorted(found)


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
    setup = ami.setup_of(mods)
    boards, modules = board_names(mods), {m.name for m in mods}
    other = boards == ["7D771"]
    if not setup or not boards or not (other or CHIP + "PeiInit" in modules):
        return {}
    page = lines(setup, texts(setup))
    out = []
    for kind, text, registers, slope in ami.functions(setup, page):
        name, visible = page[text]
        if visible:
            where, note = (PLACES.get(registers[0]), "") if other and kind == "temperature" else place(kind, registers)
            out.append(Sensor(kind, re.sub(r" (Speed|Temperature|temperature)$", "", name), where, slope / 8 if kind == "voltage" else None, note))
    fans = {s.input: s.name for s in out if s.kind == "fan"}
    return {OTHER if other else CHIP: out + [Sensor("control", fans[n], n) for n in (trixx_outputs if other else outputs)(mods) if n in fans]}


# ------------------------------------------------------------------ the same names in LibreHardwareMonitor's words
NAMES = {"CPU Vcore": "Vcore", "Memory Voltage": "DIMM", "CPU_FAN": "CPU Fan", "AIO_PUMP": "AIO Pump",
         # NITRO+ B650I WIFI
         "CPU Core Voltage": "Vcore", "CPU SoC Voltage": "CPU SoC", "CPU VDDIO MEM Voltage": "CPU VDDIO Memory", "CPU MISC Voltage": "CPU Misc",
         "B650 Voltage": "Chipset", "VCC3V": "+3.3V", "+3.3VSB": "+3.3V Standby", "VSB3V": "+3V Standby", "+5VSB": "+5V Standby", "VBAT": "CMOS Battery",
         "CPU Package 1": "CPU Package #1", "CPU Package 2": "CPU Package #2", "VREG": "VRM", "SYSFAN": "System Fan", "CPUFAN": "CPU Fan"}


def in_lhm(kind, name, names, chip):
    """What the sensor is called in LibreHardwareMonitor."""
    if m := re.fullmatch(r"(CHA|CPU)_FAN(\d)", name):
        return f"{'Chassis' if m[1] == 'CHA' else 'CPU'} Fan #{m[2]}"
    return NAMES.get(name, name)


def explained(kind, place, found, chip):
    """Entries that LibreHardwareMonitor has and the BIOS doesn't."""
    return "the BIOS sets no fan curve for this output" if kind == "control" else ""
