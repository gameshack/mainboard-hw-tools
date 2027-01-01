# SPDX-License-Identifier: MPL-2.0
"""ASRock's and NZXT's graphical page ("FAN-Tastic Tuning"): which fans it names, and which input it reads for each.

The module AMITSE has a table with 8 bytes per fan: number (4), text (2), 0 (2). How a number becomes a register differs:
- a function gets the fan's number and reads the speed
- a function gets the row's place in the table (many boards with an Intel 100 to 300 series chipset)
- or the code that takes the number from the table chooses the register itself (many boards with an Intel 300 series chipset, AM4 or AM5).
This file tries them near the code that uses the table, and follows it (x86.py) with each fan. The right one reads a fan register, and another one for
nearly every fan."""
import contextlib
import re
import struct

import x86
from bios import graphical_modules, texts

SPEEDS = (*range(0x4C0, 0x4D0), *range(0x656, 0x660), *range(x86.SECOND_CHIP | 0x140, x86.SECOND_CHIP | 0x160))       # NCT679x, NCT6776F, NCT668x


class Reader(x86.Machine):
    """found is the first fan register that the code asked for: (port of the chip, register)."""
    def reset(self):
        super().reset()
        self.found = None

    def read_port(self, port):
        before = len(self.reads)
        value = super().read_port(port)
        if self.found is None and len(self.reads) > before and self.reads[-1] in SPEEDS:
            self.found = port - 1, self.reads[-1]
        return value

    def speed(self, address, number):
        """What the function reads for this number, or None. Some functions have the number as the second or third argument."""
        self.reset()
        for register in ("rcx", "rdx", "r8"):
            self.set_register(register, number)
        self.run(address, 900)
        return self.found

    def drawn(self, address, table, rows, number, start=None):
        """The same for code that takes the number from the table: every row gets this number. With start, the function's instructions before this code run
        first, without jumps and calls: some of them set registers that the code needs."""
        self.reset()
        while start and start < address:
            i = self.instruction(start)
            start += i.size
            if i.mnemonic[0] != "j" and i.mnemonic not in ("call", "ret"):
                with contextlib.suppress(x86.Stop):
                    self.step(i)
        for row in range(rows):
            self.store(table + 8 * row, number, 4)
        back = []
        for _ in range(400):
            i = self.instruction(address)
            if i.mnemonic == "call":
                try:
                    target = self.get(i, i.operands[0])
                    self.place(target)
                except x86.Stop:                                    # a call through a pointer: left out
                    address = i.address + i.size
                    continue
                back.append(i.address + i.size)
                address = target
            elif i.mnemonic == "ret":
                if not back:
                    return None
                address = back.pop()
            else:
                address = self.step(i)
            if self.found:
                return self.found
        return None


def tables(body, names):
    """[(address, [(number, name)])] of everything that looks like the table of the fans."""
    out = []
    for _, address, size, at in x86.sections(body):
        end, place = min(at + size, len(body)) - 8, at
        while place <= end:
            rows = []
            while place <= end:
                number, text, zero = struct.unpack_from("<IHH", body, place)
                if number > 15 or zero or text not in names:
                    break
                rows.append((number, names[text]))
                place += 8
            if len(rows) > 1:
                out.append((address + place - at - 8 * len(rows), rows))
            place += 0 if rows else 4
    return out


def uses(body, table, reader):
    """Addresses of the instructions that have the table's address."""
    for _, address, size, at in x86.sections(body):
        for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d](?=(....))", body[at:at + size], re.S):        # lea register, [rip + n]
            if address + m.end() + 4 + struct.unpack("<i", m[1])[0] == table:
                yield address + m.start()
        for m in re.finditer(re.escape(struct.pack("<I", table)), body[at:at + size]):                                        # [base + 8 * row + table]
            for start in range(address + m.start() - 5, address + m.start() - 2):
                try:
                    i = reader.instruction(start)
                except x86.Stop:
                    continue
                if i.address + i.size == address + m.end() and i.mnemonic in ("movzx", "mov"):
                    yield start
                    break


def fans(mods):
    """[(name, number of the chip, register)]. Chip 1 is a second NCT55xx or NCT679x, which has another port than the first."""
    best = []
    for body in graphical_modules(mods):
        names = {n: t.rstrip(": ") for n, t in texts(body).items() if re.search("fan|pump|cpu_opt", t, re.I) and len(t) < 24}
        reader = Reader(body, lambda register: 1)
        for table, rows in tables(body, names):
            tried = set()
            for first in uses(body, table, reader):
                at = reader.place(first)
                ways = [lambda place, number: reader.drawn(first, table, len(rows), number)]
                start = body.rfind(b"\xcc", max(0, at - 120), at) + 1       # the function around this code: 0xCC fills the space between functions
                if start:
                    ways.append(lambda place, number: reader.speed(first - at + start, place))
                begin = body.rfind(b"\xcc", max(0, at - 1500), at) + 1
                if begin:
                    ways.append(lambda place, number: reader.drawn(first, table, len(rows), number, first - at + begin))
                for m in re.finditer(rb"\xe8(?=(....))", body[max(0, at - 300):at + 1800], re.S):
                    target = first + m.end() + 4 - min(at, 300) + struct.unpack("<i", m[1])[0]
                    if target not in tried:
                        tried.add(target)
                        ways.append(lambda place, number, target=target: reader.speed(target, number))
                for way in ways:
                    try:
                        found = [(name, way(place, number)) for place, (number, name) in enumerate(rows)]
                    except x86.Stop:
                        continue
                    found = [x for x in found if x[1] is not None]
                    if len(found) > len(best) and len({register for _, register in found}) >= max(2, len(found) - 1, min(len(found), len(rows) - 1)):
                        best = found
    ports = {port for _, (port, register) in best if 0x200 < port and register < x86.SECOND_CHIP}         # a small number: the code got its port elsewhere
    first = 0x295 if 0x295 in ports else min(ports, default=0)
    return [(name, int(register < x86.SECOND_CHIP and port in ports - {first}), register) for name, (port, register) in best]
