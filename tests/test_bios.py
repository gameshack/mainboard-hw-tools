# SPDX-License-Identifier: MPL-2.0
"""Taking an image apart: volumes, files, packed sections, texts, the pages of Setup."""
import io
import lzma
import struct
import unittest
import uuid
import zipfile
import zlib

import support
from support import file, file_of, section, volume

import bios


def names(blob, **options):
    return [(m.name, m.body) for m in bios.modules(blob, **options)]


class Modules(unittest.TestCase):
    def test_files_in_a_volume(self):
        blob = b"\xff" * 64 + volume(file("One", b"first body"), file("Two", b"second")) + bytes(200)
        self.assertEqual(names(blob), [("One", b"first body"), ("Two", b"second")])

    def test_packed_sections(self):
        inner = section(0x17, volume(file("Inside", b"hidden body")))
        packed = lzma.compress(inner, format=lzma.FORMAT_ALONE)
        by_guid = section(0x02, uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le + struct.pack("<HH", 24, 1) + packed)
        by_method = section(0x01, struct.pack("<IB", len(inner), 2) + packed)
        for packed_section in (by_guid, by_method):
            self.assertEqual(names(volume(file_of(packed_section))), [("Inside", b"hidden body")])

    def test_a_volume_packed_with_zlib(self):
        packed = zlib.compress(volume(file("Pei", b"early body")))
        self.assertEqual(names(b"\xff" * 32 + packed + bytes(64)), [("Pei", b"early body")])
        self.assertEqual(names(b"\xff" * 33 + packed + bytes(64)), [])         # only where one can start

    def test_acpi_tables_only_if_wanted(self):
        blob = volume(file(None, b"SSDT" + bytes(40), kind=0x19), file("One", b"body"))
        self.assertEqual(names(blob), [("One", b"body")])
        self.assertEqual([n for n, _ in names(blob, tables=True)], ["SSDT", "One"])

    def test_the_largest_file_of_a_zip(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("readme.txt", "short")
            z.writestr("BOARD.F1", support.bios())
        self.assertEqual(bios.modules(out.getvalue()), bios.modules(support.bios()))

    def test_damaged_images(self):
        whole = volume(file("One", b"first body"), file("Two", b"second"))
        for cut in range(0, len(whole), 7):                                 # whatever is missing: no endless loop, no crash
            bios.modules(whole[:cut])
        self.assertEqual(names(b""), [])


class Texts(unittest.TestCase):
    def test_all_kinds_of_blocks(self):
        wide = "wide\0".encode("utf-16-le")
        blocks = (b"\x14" + wide + b"\x10narrow\0" + b"\x20\x01\0" + b"\x22\x05" + b"\x16\x02\0" + wide + "more\0".encode("utf-16-le")
                  + b"\x21\x64\0" + b"\x14" + wide + b"\0")
        package = support.strings()[:-1]
        package = (len(package) + len(blocks)).to_bytes(3, "little") + package[3:] + blocks
        self.assertEqual(bios.texts(b"\1\2\3" + package), {1: "wide", 2: "narrow", 3: "wide", 9: "wide", 10: "more", 111: "wide"})

    def test_other_languages_are_left_out(self):
        self.assertEqual(bios.texts(support.strings("Fan").replace(b"en-US", b"de-DE")), {})


def line(left, right):
    return b"\x03\x08" + struct.pack("<3H", left, 0, right)


def form(*statements):
    body = b"".join(statements)
    head = b"\x02" + b"\x0e\xa7" + bytes(37) + body + b"\x29\x02"
    return (len(head) + 3).to_bytes(3, "little") + head


class Pages(unittest.TestCase):
    WORDS = {1: "CPU Fan", 2: "N/A", 3: "System Fan", 4: "N/A ", 5: "Vcore", 6: "N/A  "}

    def test_lines_and_hidden_lines(self):
        always, asks = b"\x46\x02", b"\x12\x06" + bytes(4)
        page = form(line(1, 2), b"\x0a\x82", always, line(3, 4), b"\x29\x02", b"\x0a\x82", asks, line(5, 6), b"\x29\x02")
        self.assertEqual(bios.lines(b"\0" * 5 + page, self.WORDS), {2: ("CPU Fan", True), 4: ("System Fan", False), 6: ("Vcore", True)})

    def test_conditions(self):
        def value(*codes):
            return bios._always([(c, b, 0) for c, b in codes])
        yes, no, end = (0x46, b""), (0x47, b""), (0x03, b"")
        self.assertIs(value(yes, end), True)
        self.assertIs(value(yes, (0x17, b""), end), False)
        self.assertIs(value(yes, no, (0x15, b""), end), False)
        self.assertIs(value(yes, no, (0x16, b""), end), True)
        self.assertIs(value((0x42, b"\0"), end), False)
        self.assertIs(value((0x43, b"\1\0"), end), True)
        self.assertIsNone(value((0x12, bytes(4)), end))


if __name__ == "__main__":
    unittest.main()
