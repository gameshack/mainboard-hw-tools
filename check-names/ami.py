# SPDX-License-Identifier: MPL-2.0
"""AMI's own hardware monitor page, as Sapphire and Maxsun use it: which registers and factors belong to the names on it.

Setup has one small function per sensor. It fills a record: number of the text (2 bytes), kind (1 byte: 1 voltage, 2 temperature, 3 fan), at 8 the
value. This file follows these functions (x86.py) against a pretended chip that answers 40 to everything, then 100. The registers read are the
input, and the two values give the factor. Setup's pages say what the text is called and whether it is shown."""
import re

import x86
from bios import SMBIOS

SETUP = "899407d7"
RECORD = 0x10000000                                                 # a made-up address: where a sensor's function puts its values
KINDS = {1: "voltage", 2: "temperature", 3: "fan"}
MARKER = re.compile(rb"\xc6\x41\x02[\x01-\x03]")                     # mov byte ptr [rcx + 2], kind


def setup_of(mods):
    return max((m.body for m in mods if m.guid.hex.startswith(SETUP) and m.body[:2] == b"MZ"), key=len, default=b"")


def board_names(mods, maker):
    """Maker and board are next to each other in the SMBIOS table: MAXSUN, MS-eSport B650ITX."""
    return sorted({n.decode().strip() for m in mods if m.guid == SMBIOS for n in re.findall(rb"\0" + maker + rb"\0([ -~]{4,60})\0", m.body)})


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
