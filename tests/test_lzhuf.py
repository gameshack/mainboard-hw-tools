# SPDX-License-Identifier: MPL-2.0
"""The older compression, with data packed by the small packer below."""
import struct
import unittest

import support
from support import file, file_of, section, volume

import bios
import lzhuf

CHARS = [8] * 2 + [9] * 508             # one length per symbol, so that the codes fill up
PLACES = {4: [3] * 2 + [4] * 12, 5: [4] * 1 + [5] * 30}


def codes(lengths):
    out, code = {}, 0
    for n in range(1, max(lengths) + 1):
        for s, length in enumerate(lengths):
            if length == n:
                out[s] = f"{code:0{n}b}"
                code += 1
        code <<= 1
    return out


def pack(items, pbit=4):
    """One block; items: bytes as numbers, matches as (length, distance)."""
    b = f"{len(items):016b}"
    # the lengths of the code lengths: symbols 10 and 11 (lengths 8 and 9), one bit each
    b += f"{12:05b}" + "000" * 3 + "11" + "000" * 4 + "001" * 2
    b += f"{510:09b}" + "".join("0" if n == 8 else "1" for n in CHARS)
    place = PLACES[pbit]
    b += f"{len(place):0{pbit}b}" + "".join(f"{n:03b}" for n in place)
    chars, places = codes(CHARS), codes(place)
    for i in items:
        if isinstance(i, int):
            b += chars[i]
        else:
            length, distance = i[0] + lzhuf.SHORTEST, i[1] - 1
            n = distance.bit_length()
            b += chars[length] + places[n] + (f"{distance - (1 << n - 1):0{n - 1}b}" if n > 1 else "")
    b += "0" * (-len(b) % 8)
    return int(b, 2).to_bytes(len(b) // 8, "big")


def header(packed, size):
    return struct.pack("<II", len(packed), size) + packed


class Decode(unittest.TestCase):
    def test_bytes_and_matches(self):
        items = [*b"abcd", (4, 4), (3, 1), ord("x"), (10, 2)]
        want = b"abcdabcddddx" + b"dx" * 5
        for pbit in (4, 5):
            self.assertEqual(lzhuf.decode(pack(items, pbit), len(want), pbit), want)

    def test_long_distance(self):
        items = [i & 255 for i in range(3000)] + [(256, 2900)]
        want = bytes(i & 255 for i in range(3000))
        self.assertEqual(lzhuf.decode(pack(items), 3256), want + want[100:356])

    def test_one_symbol_only(self):
        b = f"{5:016b}" + "00000" + "00000" + f"{0:09b}" + f"{65:09b}" + "0000" + "0000"          # every table holds one symbol and no code
        b += "0" * (-len(b) % 8)
        self.assertEqual(lzhuf.decode(int(b, 2).to_bytes(len(b) // 8, "big"), 5), b"AAAAA")

    def test_broken_data(self):
        for data in (b"", b"\xff" * 40, pack([(5, 9)]), pack([*range(200)])[:-20]):
            with self.assertRaises(lzhuf.Broken):
                lzhuf.decode(data, 200)

    def test_efi_finds_the_format(self):
        items = [*b"hello ", (6, 6), (200, 3)]
        want = b"hello hello " + (b"lo " * 70)[:200]
        for pbit in (4, 5):
            self.assertEqual(lzhuf.efi(header(pack(items, pbit), len(want)), lambda b: b == want), want)
        with self.assertRaises(lzhuf.Broken):
            lzhuf.efi(header(b"abc", 5)[:9])

    def test_in_an_image(self):
        inner = section(0x17, volume(file("Inside", b"hidden body")))
        packed = section(0x01, struct.pack("<IB", len(inner), 1) + header(pack(list(inner)), len(inner)))
        self.assertEqual([(m.name, m.body) for m in bios.modules(volume(file_of(packed)))], [("Inside", b"hidden body")])


if __name__ == "__main__":
    unittest.main()
