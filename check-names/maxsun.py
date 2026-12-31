# SPDX-License-Identifier: MPL-2.0
"""Maxsun: which sensor is on which input of the board's IT8613E.

ami.py reads the names, registers and factors from the hardware monitor page. One step of the chip is 11 mV.
The fan outputs are in one of two modules. SioDxeInit has a table, CPU fan first: control register (16h, 17h, 1Eh) and the five registers of the
fan curve. SkSmartFanCtrlPei calls one routine per output, with the output's number in cl.

Maxsun's boards with other chips aren't read: README.md says why."""
import re
import struct

import ami
from bios import Sensor, lines, texts

MAKER = "Maxsun"
BY_HAND = True                                                      # the server refuses scripts, so check.py only shows the links
CHIP = "IT8613E"
STEP = 11                                                           # mV
VOLTAGES = {**{0x20 + n: n for n in range(9)}, 0x2F: 9}             # register: number in LibreHardwareMonitor
TEMPERATURES = {0x29: 0, 0x2A: 1, 0x2B: 2, 0x2C: 3}
FANS = {0x0D: 0, 0x0E: 1, 0x0F: 2, 0x80: 3, 0x82: 4}
OUTPUTS = {0x15: 0, 0x16: 1, 0x17: 2, 0x1E: 3, 0x1F: 4}
SUPPLIES = {CHIP: {7: "+3V Standby", 8: "CMOS Battery", 9: "+3.3V"}}
BUILT_IN = {}
LABELS = {}


def board_names(mods):
    return ami.board_names(mods, b"MAXSUN")


def outputs(mods):
    """The outputs that the BIOS sets, 0 is the chip's first one."""
    for body in (m.body for m in mods if m.name == "SioDxeInit"):
        if (at := body.find(bytes.fromhex("16 68 69 6A 6B 6C"))) > 0:
            out = []
            while at + 6 <= len(body) and body[at] in OUTPUTS and body[at + 1:at + 6] == bytes(range(body[at + 1], body[at + 1] + 5)):
                out.append(OUTPUTS[body[at]])
                at += 6
            return out
    for body in (m.body for m in mods if m.name == "SkSmartFanCtrlPei"):
        calls = {}                                                  # mov cl, output; the settings are copied to the stack; call routine
        for m in re.finditer(rb"\xb1([\x01-\x05])\xa5\xa5\x66\xa5\xa4\xe8(....)", body, re.S):
            calls.setdefault(m.end() + struct.unpack("<i", m[2])[0], []).append(m[1][0] - 1)
        return max(calls.values(), key=len, default=[])
    return []


def read(mods):
    """{chip: [Sensor]}"""
    setup = ami.setup_of(mods)
    if not setup or not board_names(mods) or not any(m.name == "IT8613PeiInit" for m in mods):
        return {}
    page = lines(setup, texts(setup))
    out = []
    for kind, text, registers, slope in ami.functions(setup, page):
        name, visible = page[text]
        places = {"voltage": VOLTAGES, "temperature": TEMPERATURES, "fan": FANS}[kind]
        where = next((places[r] for r in registers if r in places), None)
        if visible:
            out.append(Sensor(kind, re.sub(r" (Speed|Voltage|temperature)$", "", name), where, slope / STEP if kind == "voltage" else None,
                              "" if where is not None else "LibreHardwareMonitor doesn't read this register"))
    fans = {s.input: s.name for s in out if s.kind == "fan"}
    return {CHIP: out + [Sensor("control", fans[n], n) for n in outputs(mods) if n in fans]}


# ------------------------------------------------------------------ the same names in LibreHardwareMonitor's words
NAMES = {"CPU VCore": "Vcore", "DIMM Vcore": "DIMM", "Memory VDDIO": "DIMM", "5VCC": "+5V", "VCC3V": "+3.3V", "VSB3V": "+3V Standby",
         "VBAT": "CMOS Battery", "NB Vcore": "CPU SoC", "NB": "CPU SoC", "SYS Fan1": "System Fan #1", "SYS Fan2": "System Fan #2"}


def in_lhm(kind, name, names, chip):
    """What the sensor is called in LibreHardwareMonitor."""
    if kind == "voltage" and name == "CPU":
        return "Vcore"
    return NAMES.get(name, name)


def explained(kind, place, found, chip):
    """Entries that LibreHardwareMonitor has and the BIOS doesn't."""
    return "the BIOS has an output here, but no fan on its page" if kind == "control" else ""
