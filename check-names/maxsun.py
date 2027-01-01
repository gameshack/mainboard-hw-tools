# SPDX-License-Identifier: MPL-2.0
"""Maxsun: which sensor is on which input of the board's IT8613E, IT8625E, NCT5584D or NCT5585D.

Two kinds of boards:
- IT8613E, and the MS-H610M ECO X1 with its NCT5585D: AMI's hardware monitor page has the names, registers and factors (ami.py).
- the others: Maxsun's own interface has them (maxsun_ui.py). AMI's page is still in these files, but on some boards nobody adapted it to the board.
Three boards with an IT8613E have both. AMI's page shows more there, and what both show is the same.

The fan outputs of the boards with AMI's page are in one of three modules. SioDxeInit has a table, CPU fan first: control register (16h, 17h, 1Eh) and
the five registers of the fan curve. SkSmartFanCtrlPei calls one routine per output, with the output's number in cl. OemPei of the MS-H610M ECO X1
writes to register 3 of the output's bank.

The NCT5584D and NCT5585D have the ID 0xD42A, which LibreHardwareMonitor calls NCT6796D-R."""
import re
import struct

import ami
import maxsun_ui
from bios import Sensor, lines, texts

MAKER = "Maxsun"
BY_HAND = "https://download.maxsun.com.cn:8443/"                     # this server refuses scripts
SETUPS = {"IT8613PEIINIT": "IT8613E", "IT8625PEIINIT": "IT8625E", "NCT5584DPEIINIT": "NCT5584D", "NCT5585DPEIINIT": "NCT5585D"}
STEP = {"IT8613E": 11, "IT8625E": 11, "NCT5584D": 8, "NCT5585D": 8}  # mV
SUPPLIES = {"IT8613E": {7: "+3V Standby", 8: "CMOS Battery", 9: "+3.3V"},
            **dict.fromkeys(("NCT5584D", "NCT5585D"), {2: "AVCC", 3: "3VCC", 7: "+3V Standby", 8: "CMOS Battery"})}
BUILT_IN = {}
LABELS = {"NCT5584D": "NCT6796DR", "NCT5585D": "NCT6796DR"}
# register: number in LibreHardwareMonitor
ITE = {"voltage": {**{0x20 + n: n for n in range(9)}, 0x2F: 9}, "temperature": {0x29: 0, 0x2A: 1, 0x2B: 2, 0x2C: 3},
       "fan": {0x0D: 0, 0x0E: 1, 0x0F: 2, 0x80: 3, 0x82: 4, 0x93: 5}, "control": {0x15: 0, 0x16: 1, 0x17: 2, 0x1E: 3, 0x1F: 4, 0x92: 5}}
NUVOTON = {"voltage": {0x480 + n: n for n in range(16)}, "temperature": {0x491: 1, 0x490: 2, 0x492: 3, 0x493: 4, 0x494: 5, 0x495: 6},
           "fan": {0x4B0: 0, 0x4B2: 1, 0x4B4: 2, 0x4B6: 3, 0x4B8: 4, 0x4BA: 5, 0x4CC: 6},
           "control": {0x103: 0, 0x203: 1, 0x303: 2, 0x803: 3, 0x903: 4, 0xA03: 5, 0xB03: 6}}
PLACES = {"IT8613E": ITE, "IT8625E": {**ITE, "voltage": {0x20 + n: n for n in range(7)}}, "NCT5584D": NUVOTON, "NCT5585D": NUVOTON}


def board_names(mods):
    return ami.board_names(mods, b"(?:MAXSUN|Maxsun)")


def outputs(mods):
    """The registers of the outputs that the BIOS sets, on the boards with AMI's page."""
    for body in (m.body for m in mods if m.name == "SioDxeInit"):
        if (at := body.find(bytes.fromhex("16 68 69 6A 6B 6C"))) > 0:
            out = []
            while at + 6 <= len(body) and body[at] in ITE["control"] and body[at + 1:at + 6] == bytes(range(body[at + 1], body[at + 1] + 5)):
                out.append(body[at])
                at += 6
            return out
    for body in (m.body for m in mods if m.name == "SkSmartFanCtrlPei"):
        calls = {}                                                  # mov cl, output; the settings are copied to the stack; call routine
        for m in re.finditer(rb"\xb1([\x01-\x05])\xa5\xa5\x66\xa5\xa4\xe8(....)", body, re.S):
            calls.setdefault(m.end() + struct.unpack("<i", m[2])[0], []).append(list(ITE["control"])[m[1][0] - 1])
        return max(calls.values(), key=len, default=[])
    for body in (m.body for m in mods if m.name == "OemPei"):       # mov dl, 3; mov cl, bank; call
        return list(dict.fromkeys(m[1][0] << 8 | 3 for m in re.finditer(rb"\xb2\x03\xb1([\x01-\x03\x08-\x0b])\xe8", body)))
    return []


def note(register):
    if register in (0x027, 0x150):
        return f"register {register:03X} passes on another input, the BIOS doesn't say which"
    return f"LibreHardwareMonitor doesn't read register {register:03X}"


def interface_of(mods):
    """Maxsun's own interface, or None."""
    interface = maxsun_ui.Interface(mods)
    return interface if interface.fields and interface.messages else None


def drawn(mods, chip, interface):
    """([Sensor], [output]) of Maxsun's own interface."""
    fans = interface.fans(mods, bank_of(chip))
    found = interface.values(bank_of(chip)) + [("fan", name, registers, 0) for name, registers, _ in fans]
    return sensors_of(chip, found), [next(r for r in registers if r in PLACES[chip]["control"]) for _, _, registers in fans]


def written(mods, chip):
    """([Sensor], [output]) of AMI's page."""
    if not (setup := ami.setup_of(mods)):
        return [], []
    page = lines(setup, texts(setup))
    return sensors_of(chip, [(kind, page[text][0], registers, slope) for kind, text, registers, slope in ami.functions(setup, page) if page[text][1]]), outputs(mods)


def bank_of(chip):
    return (0x06,) if chip.startswith("IT") else ()                 # an ITE chip's register for the bank, not a reading


def sensors_of(chip, found):
    """[(kind, name, registers, slope)] as [Sensor]"""
    out = {}
    for kind, name, registers, slope in found:
        places = PLACES[chip][kind]
        register = next((r for r in registers if r in places), next(r for r in registers if r not in bank_of(chip)))
        where = places.get(register)
        name = re.sub(r"(?<=\w) (Speed|Voltage|temperature)$", "", name)
        factor = slope / STEP[chip] if kind == "voltage" else None
        out.setdefault((kind, register), Sensor(kind, name, where, factor, "" if where is not None else note(register)))
    return list(out.values())


def chip_in(mods):
    return next((SETUPS[m.name.upper()] for m in mods if m.name.upper() in SETUPS), None)


def read(mods):
    """{chip: [Sensor]}"""
    chip = chip_in(mods)
    if not chip or not board_names(mods):
        return {}
    interface = None if chip == "IT8613E" else interface_of(mods)
    sensors, controls = drawn(mods, chip, interface) if interface else written(mods, chip)
    names = {s.input: s.name for s in sensors if s.kind == "fan"}
    return {chip: [*sensors, *(Sensor("control", names[n], n) for n in (PLACES[chip]["control"][r] for r in controls) if n in names)]} if sensors else {}


def pages(mods):
    """{chip: (sensors of AMI's page, sensors of Maxsun's own interface)}, or why there is nothing to compare."""
    chip, interface = chip_in(mods), interface_of(mods)
    if not interface:
        return "This BIOS has no graphical page that the script knows."
    return {chip: (written(mods, chip)[0], drawn(mods, chip, interface)[0])}


# ------------------------------------------------------------------ the same names in LibreHardwareMonitor's words
NAMES = {"cpu vcore": "Vcore", "core": "Vcore", "dimm vcore": "DIMM", "memory vddio": "DIMM", "vddio mem": "DIMM", "vddio mem s3": "DIMM",
         "nb vcore": "CPU SoC", "nb": "CPU SoC", "soc": "CPU SoC", "soc run": "CPU SoC", "vccio": "CPU VCCIO",
         "sa": "CPU System Agent", "vccsa": "CPU System Agent",
         "vdd2": "CPU VDD2", "vccprim": "PCH Primary",
         "vcc1.8v proc": "CPU 1.8V", "1.8v proc ddr": "CPU 1.8V DDR", "1.8v am5": "+1.8V", "1.8v alw": "+1.8V Standby",
         "12": "+12V", "12v": "+12V", "5vcc": "+5V", "5": "+5V", "5v": "+5V", "5v vs": "+5V", "5v dual": "+5V Dual",
         "3.3": "+3.3V", "3.3v": "+3.3V", "3v": "+3.3V", "3vcc": "+3.3V", "vcc3v": "+3.3V", "vsb3v": "+3V Standby",
         "3vsb": "+3V Standby", "vbat": "CMOS Battery",
         "core temp": "CPU", "socket temp": "CPU Socket", "power temp": "VRM", "board temp": "System", "sys temp": "System",
         "cpu fan": "CPU Fan", "sys fan": "System Fan", "pump": "Pump Fan"}


def in_lhm(kind, name, names, chip):
    """What the sensor is called in LibreHardwareMonitor."""
    if kind == "voltage" and name == "CPU":
        return "Vcore"
    if kind == "temperature" and name == "SYS":
        return "System"
    words = name.lower().replace("_", " ")
    if m := re.fullmatch(r"sys ?fan ?(\d)", words):
        return f"System Fan #{m[1]}"
    return NAMES.get(words, name)


def explained(kind, place, found, chip):
    """Entries that LibreHardwareMonitor has and the BIOS doesn't."""
    if kind == "temperature" and place == 0:
        return "LibreHardwareMonitor's own name for the reading that the CPU sends to the chip"
    return "the BIOS has an output here, but no fan on its page" if kind == "control" else ""
