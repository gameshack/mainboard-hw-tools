# SPDX-License-Identifier: MPL-2.0
"""Sapphire: which sensor is on which input of the board's Nuvoton chip.

The BIOS has two monitor pages. ami.py reads the names, registers and factors from the text page. The graphical page (module AMITSE) is a program of
its own: one function gives the speed of fan 0 to 4, another one the voltages, each by a number. x86.py follows both with every number.

Where the two differ, the graphical page counts: on the AM5 boards the text page calls the inputs 4C4 and 4CA CHA_FAN2 and CPU_FAN2 or CPU_FAN3, the
graphical one CHA_FAN3 and CHA_FAN2. The fan settings agree with the graphical page (SMFPei gives the output of 4CA the curve of "CHA_FAN2 Mode
Setting"), and the boards have one header for a CPU fan and three for chassis fans. On the PURE X870A WIFI 7 the text page also has the wrong input
for CPU_FAN, and the fan warning at start-up checks the same input as the graphical page. On the NITRO+ X870EA the text page has other names for four
fans and made-up factors.

The small corrections the BIOS adds (+12V 100 mV, +5V 32 mV, +3.3V 20 mV, memory 12 mV) are left out, LibreHardwareMonitor shows the plain value.

Fan outputs: on AM5 boards the module SMFPei sets the fan curves. It calls one routine per output, with the bank of the output's registers in dl. On
AM4 boards Setup does it itself, with the bank in a register that is or'ed into index 4E.

The NCT5583D has the ID 0xD42A, which LibreHardwareMonitor calls NCT6796D-R. The NCT5532D has the same ID as the NCT6779D.

The NITRO+ B650I WIFI (7D771 in its BIOS) and B550I (7D752) are from another maker and have other names, inputs and factors. Like on the NITRO+ X870EA
their BIOS doesn't say which NCT679x it is: the module that sets up the chip is called NCT6796D, but register 4A2 of "VREG Temperature" on the B650I is
only known from the NCT6798D and NCT6799D. So these boards are compared as an NCT6798D. The fan outputs of the two small boards are in the module
TrixxMSmm or TrixxM, the BIOS's part of Sapphire's program TriXX: it compares the number of a fan (cmp dword ptr [r10]) and then puts the bank of its
output in cl.

The B450M-E isn't read: README.md says why."""
import collections
import re
import struct

import ami
import x86
from bios import Sensor, graphical_modules, lines, texts

MAKER = "Sapphire"
SERVER = "https://cdn.sapphiretech.global/assets/bios/"
BY_HAND = "https://media.cdn.sapphiretech.com.cn/"                  # the robots.txt of this server asks scripts to stay away
CHIP = "NCT5583D"
OTHER = "NCT679x"                                                   # NITRO+ X870EA, B650I and B550I
CHIPS = {"NCT5583D": CHIP, "NCT6793D": "NCT6793D", "NCT5532D": "NCT5532D", "NCT6796D": OTHER}       # by the module that sets up the chip
OTHER_MAKER = ("7D771", "7D752")                                    # NITRO+ B650I WIFI and B550I
BANKS = {1: 0, 2: 1, 3: 2, 8: 3, 9: 4, 10: 5, 11: 6}                # bank of an output's registers: its number in LibreHardwareMonitor
SUPPLIES = {chip: {2: "AVCC", 3: "+3.3V", 7: "+3V Standby", 8: "CMOS Battery"} for chip in CHIPS.values()}
BUILT_IN = {}
LABELS = {CHIP: "NCT6796DR", OTHER: "NCT6798D", "NCT5532D": "NCT6779D"}
PLACES = {0x490: 2, 0x491: 1, 0x492: 3, 0x493: 4, 0x494: 5, 0x495: 6, 0x496: 8, 0x4A2: 24}          # temperatures
UNNAMED = range(0x490, 0x496)                                       # on AM5 boards: shown on the NITRO+ X870EA, but as "CPU Temperature" and "System temperature3"
CPU = {CHIP: 8, OTHER: 9, "NCT6793D": 17}                           # register 409, the CPU's own reading, which the chip also has as SMBUSMASTER0
# the graphical page: fans and voltages by number. The text page has other names for NOT_USED. 6 and 7 are the chip's own
FANS = ("CPU_FAN", "AIO_PUMP", "CHA_FAN1", "CHA_FAN2", "CHA_FAN3")
VOLTAGES = {1: "+12V", 2: "+5V", 4: "Memory Voltage", 5: "+3.3V", 9: "CPU Vcore"}
NOT_USED = {3: "PCH 1.05V", 8: "VTT"}
FAN_PAGE = re.compile(rb"\x55\x48\x8b\xec\x48\x83\xec.\x48\x83\xf9\x05\x75")       # push rbp; mov rbp, rsp; sub rsp, n; cmp rcx, 5; jne
VOLTAGE_PAGE = re.compile(rb"\x48\x83\xfb\x09\x0f\x87....\x0f\x84", re.S)             # cmp rbx, 9; ja; je


def board_names(mods):
    return ami.board_names(mods, b"SAPPHIRE")


def voltage(body, address, number, answer):
    """(register, millivolts) of one case of the voltage page: followed up to the call that writes the number, with volts in edx and the rest in r8d."""
    machine = x86.Machine(body, lambda register: answer)
    machine.set_register("rbx", number)
    machine.set_register("rbp", x86.STACK + 0x1000)
    for _ in range(300):
        i = machine.instruction(address)
        if i.mnemonic != "call":
            address = machine.step(i)
        elif machine.reads:
            return machine.reads[0], machine.register("edx") * 1000 + machine.register("r8d")
        else:
            machine.run(machine.get(i, i.operands[0]))
            address += i.size
    raise x86.Stop("too long")


def graphical(mods, voltages=VOLTAGES):
    """[Sensor] of the graphical page's fans and voltages."""
    out = []
    for body in graphical_modules(mods):
        for _, address, size, at in x86.sections(body):
            for hit in FAN_PAGE.finditer(body, at, at + size):
                for number, name in enumerate(FANS):
                    machine = x86.Machine(body, lambda register: 1)
                    machine.call(address + hit.start() - at, number)
                    out.append(Sensor("fan", name, place("fan", machine.reads), None, ""))
            for hit in VOLTAGE_PAGE.finditer(body, at, at + size):
                for number, name in voltages.items():
                    (register, low), (_, high) = (voltage(body, address + hit.start() - at, number, answer) for answer in (40, 100))
                    out.append(Sensor("voltage", name, place("voltage", [register]), (high - low) / 60 / 8, ""))
    return out


def outputs(mods):
    """The outputs that get a fan curve."""
    best = []
    for body in (m.body for m in mods if m.name == "SMFPei"):
        calls = {}                                                  # mov dl, bank; mov ecx, ...; call routine
        for m in re.finditer(rb"\xb2([\x01-\x0b])(?:\x8b\xce)?\xe8(....)", body, re.S):
            calls.setdefault(m.end() + struct.unpack("<i", m[2])[0], []).append(BANKS.get(m[1][0]))
        best = max([best, *(banks for banks in calls.values() if None not in banks)], key=len)
    return sorted(best)


def setup_outputs(setup):
    """The outputs that Setup sets itself: in one long function, with mov al, 4E; out; ...; or al, register before every access."""
    places = [m.start() for m in re.finditer(rb"\xb0\x4e", setup)]
    groups = [[p for p in places if 0 <= p - first < 0x3000] for first in places]
    group = max(groups, key=len, default=[])
    if len(group) < 50:
        return []
    start = setup.rfind(b"\xcc\xcc", 0, group[0]) + 2
    code = setup[start:group[-1] + 64]
    constants, used, selects = {}, collections.Counter(), 0
    for i in x86.decoder(64).disasm(code, start):
        target, _, value = i.op_str.partition(", ")
        if i.mnemonic == "mov" and re.fullmatch(r"(0x)?[0-9a-f]", value) and "[" not in target:
            constants[re.sub(r"(?<=\d)[bdw]$", "", target)] = int(value, 16)
        if i.mnemonic == "mov" and target == "al" and value == "0x4e":
            selects = 9                                             # the bank follows within nine instructions
        elif selects:
            selects -= 1
            if i.mnemonic == "or" and target == "al":
                used[constants.get(value.rstrip("b"))] += 1
                selects = 0
    return sorted(BANKS[bank] for bank, count in used.items() if bank in BANKS and count > 20)


def trixx_outputs(mods):
    """The outputs that TriXX can set."""
    found = set()
    for body in (m.body for m in mods if m.name in ("TrixxMSmm", "TrixxM")):
        for m in re.finditer(rb"\x41\x83\x3a[\x01-\x07].{0,12}?(?:\x0f\x85(....)|\x75(.))", body, re.S):
            end = m.end() + (struct.unpack("<i", m[1])[0] if m[1] else m[2][0])         # jne: behind the part for this fan
            if body[end - 2:end - 1] == b"\xb1" and body[end - 1] in BANKS:              # mov cl, bank
                found.add(BANKS[body[end - 1]])
    return sorted(found)


def place(kind, registers):
    """The input's number in LibreHardwareMonitor."""
    if kind == "voltage":
        return registers[0] - 0x480
    number = registers[0] - 0x4C0 >> 1
    return 6 if number == 7 else number


def temperature(register, chip):
    """(input, note)"""
    if register == 0x409:
        return CPU.get(chip), "" if chip in CPU else "LibreHardwareMonitor doesn't read SMBUSMASTER0 of the NCT6779D"
    return PLACES.get(register), "" if register in PLACES else f"register {register:03X} passes on another input, the BIOS doesn't say which"


def chip_in(mods):
    modules = {m.name for m in mods}
    return next((chip for name, chip in CHIPS.items() if name + "PeiInit" in modules), None)


def text_page(setup, chip):
    """[(Sensor, shown, first register)]"""
    page, out = lines(setup, texts(setup)), []
    for kind, text, registers, slope in ami.functions(setup, page):
        name, visible = page[text]
        where, note = temperature(registers[0], chip) if kind == "temperature" else (place(kind, registers), "")
        out.append((Sensor(kind, re.sub(r" (Speed|Temperature|temperature)$", "", name), where, slope / 8 if kind == "voltage" else None, note), visible, registers[0]))
    return out


def read(mods):
    """{chip: [Sensor]}"""
    setup, boards, chip = ami.setup_of(mods), board_names(mods), chip_in(mods)
    if not setup or not boards or not chip or boards == ["SAPPHIRE B450M-E"]:
        return {}
    drawn = graphical(mods)
    out = [s for s, visible, register in text_page(setup, chip) if visible and (not drawn or s.kind == "temperature" and register not in UNNAMED)]
    out += drawn
    fans = {s.input: s.name for s in out if s.kind == "fan"}
    driven = trixx_outputs(mods) if set(boards) & set(OTHER_MAKER) else outputs(mods) or setup_outputs(setup)
    return {chip: out + [Sensor("control", fans[n], n) for n in driven if n in fans]}


def pages(mods):
    """{chip: (sensors of the text page, sensors of the graphical page)}, or why there is nothing to compare."""
    chip, drawn = chip_in(mods), graphical(mods, {**VOLTAGES, **NOT_USED})
    if not drawn:
        return "This BIOS has no graphical page that the script knows."
    written = text_page(ami.setup_of(mods), chip)
    return {chip: ([s for s, visible, _ in written if visible and s.kind != "temperature"], drawn)}


# ------------------------------------------------------------------ the same names in LibreHardwareMonitor's words
NAMES = {"CPU Vcore": "Vcore", "Memory Voltage": "DIMM", "CPU_FAN": "CPU Fan", "AIO_PUMP": "AIO Pump", "CHA_FAN": "Chassis Fan",
         # NITRO+ B650I WIFI and B550I
         "VCORE": "Vcore", "CPUSOC": "CPU SoC", "CPU VDD18": "CPU 1.8V", "+1.05V_S5": "+1.05V Standby",
         "CPU Core Voltage": "Vcore", "CPU SoC Voltage": "CPU SoC", "CPU VDDIO MEM Voltage": "CPU VDDIO Memory", "CPU MISC Voltage": "CPU Misc",
         "B650 Voltage": "Chipset", "VCC3V": "+3.3V", "+3.3VSB": "+3.3V Standby", "VSB3V": "+3V Standby", "+5VSB": "+5V Standby", "VBAT": "CMOS Battery",
         "CPU Package 1": "CPU Package #1", "CPU Package 2": "CPU Package #2", "VREG": "VRM", "SYSFAN": "System Fan", "CPUFAN": "CPU Fan"}


def in_lhm(kind, name, names, chip):
    """What the sensor is called in LibreHardwareMonitor."""
    if name == "CHA_FAN" and "CHA_FAN2" in names:
        name = "CHA_FAN1"
    if m := re.fullmatch(r"(CHA|CPU)_FAN(\d)", name):
        return f"{'Chassis' if m[1] == 'CHA' else 'CPU'} Fan #{m[2]}"
    return NAMES.get(name, name)


def explained(kind, place, found, chip):
    """Entries that LibreHardwareMonitor has and the BIOS doesn't."""
    return "the BIOS sets no fan curve for this output" if kind == "control" else ""
