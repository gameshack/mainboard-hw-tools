# SPDX-License-Identifier: MPL-2.0
"""A 64-bit UEFI module: its sections, relocations and functions (disassembled with capstone)."""
import bisect
import collections
import re
import struct

import capstone

Ins = collections.namedtuple("Ins", "address size mnemonic op_str")
Section = collections.namedtuple("Section", "va data code")
Function = collections.namedtuple("Function", "start ins")
ENDS = {"ret", "hlt", "int3", "ud2"}


class Image:
    def __init__(self, body):
        pe = struct.unpack_from("<I", body, 0x3C)[0] if body[:2] == b"MZ" else -1
        if pe < 0 or struct.unpack_from("<H", body, pe + 4)[0] != 0x8664:
            raise ValueError("not a 64-bit module")
        count, head = struct.unpack_from("<H", body, pe + 6)[0], struct.unpack_from("<H", body, pe + 20)[0]
        self.entry, self.base = struct.unpack_from("<I", body, pe + 40)[0], struct.unpack_from("<Q", body, pe + 48)[0]
        self.sections = []
        for at in range(pe + 24 + head, pe + 24 + head + 40 * count, 40):
            va, size, raw = struct.unpack_from("<III", body, at + 12)
            self.sections.append(Section(va, body[raw:raw + size], bool(struct.unpack_from("<I", body, at + 36)[0] & 0x20000000)))
        self.sections.sort()
        self._starts = [s.va for s in self.sections]
        folder = pe + 24 + 112
        self.relocs = set(self._relocations(*struct.unpack_from("<II", body, folder + 8 * 5)))
        va, size = struct.unpack_from("<II", body, folder + 8 * 3)
        self.pdata = [struct.unpack_from("<I", self.read(at, 4))[0] for at in range(va, va + size - 11, 12)] if va else []
        self._md, self._known = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64), {}

    def section(self, address):
        k = bisect.bisect_right(self._starts, address) - 1
        return self.sections[k] if k >= 0 and address < self.sections[k].va + len(self.sections[k].data) else None

    def read(self, address, size):
        s = self.section(address)
        return s.data[address - s.va:address - s.va + size] if s else b""

    def is_code(self, address):
        s = self.section(address)
        return bool(s and s.code)

    def _relocations(self, va, size):
        data, at = self.read(va, size) if va else b"", 0
        while at + 8 <= len(data):
            page, block = struct.unpack_from("<II", data, at)
            if block < 8:
                break
            for k in range(at + 8, min(at + block, len(data)) - 1, 2):
                entry = struct.unpack_from("<H", data, k)[0]
                if entry >> 12 == 10:
                    yield page + (entry & 0xFFF)
            at += block

    def pointer(self, field):
        """The address a relocated pointer leads to, or None."""
        raw = self.read(field, 8)
        value = int.from_bytes(raw, "little") - self.base if len(raw) == 8 else -1
        return value if value >= 0 else None

    def rip_target(self, i):
        m = re.search(r"\[rip ([+-]) (0x[0-9a-f]+|\d+)\]", i.op_str)
        return i.address + i.size + int(m[1] + m[2], 0) if m else None

    def instruction(self, address):
        if address not in self._known:
            s = self.section(address)
            found = next(self._md.disasm_lite(s.data[address - s.va:address - s.va + 16], address, 1), None) if s and s.code else None
            self._known[address] = Ins(*found) if found else None
        return self._known[address]


def _target(i):
    return int(i.op_str, 16) if i.op_str.startswith("0x") else None


def _body(img, start, starts):
    """({address: instruction} that can be reached from start, addresses it calls, jumps to or takes as pointers)."""
    seen, others, work = {}, [], [start]
    while work:
        at = work.pop()
        while at not in seen and (at == start or at not in starts) and (i := img.instruction(at)):
            seen[at] = i
            at += i.size
            if i.mnemonic == "call":
                if (t := _target(i)) is not None:
                    others.append(t)
            elif i.mnemonic.startswith("j"):
                if (t := _target(i)) is not None:
                    if img.is_code(t):
                        work.append(t)
                if i.mnemonic == "jmp":
                    break
            elif i.mnemonic == "lea" and (t := img.rip_target(i)) is not None and img.is_code(t):
                others.append(t)
            elif i.mnemonic in ENDS:
                break
    return seen, others


def functions(img):
    """The functions, sorted by address: from the entry point, the exception table and pointers, then everything they call."""
    starts, bodies = set(), {}
    work = [img.entry, *img.pdata, *(p for p in map(img.pointer, sorted(img.relocs)) if p is not None)]
    while work:
        at = work.pop()
        if at not in starts and img.is_code(at):
            starts.add(at)
            work += _body(img, at, ())[1]
    for at in starts:
        seen = _body(img, at, starts)[0]
        if seen:
            bodies[at] = Function(at, [seen[k] for k in sorted(seen)])
    return [bodies[k] for k in sorted(bodies)]
