# SPDX-License-Identifier: MPL-2.0
"""fan-pins: a module's sections and functions, the emulator, the names of pins and headers. The made-up module does nothing useful."""
import struct
import unittest

import support

try:
    import capstone  # noqa: F401
    import unicorn  # noqa: F401
except ImportError:
    capstone = None
else:
    import emulator
    import fan_pins
    import module

# entry: call the second function; ret - the second: mov dword ptr [rip + data], 5; mov eax, 7; ret
CODE = bytes.fromhex("e801000000 c3 c705f00f000005000000 b807000000 c3".replace(" ", ""))


@unittest.skipUnless(capstone, "needs capstone and unicorn")
class Module(unittest.TestCase):
    def image(self):
        return module.Image(support.pe([(support.CODE, 0x1000, CODE), (support.DATA, 0x2000, bytes(64))], entry=0x1000))

    def test_sections(self):
        img = self.image()
        self.assertEqual((img.entry, img.is_code(0x1003), img.is_code(0x2000), img.read(0x2000, 4)), (0x1000, True, False, bytes(4)))
        self.assertIsNone(img.section(0x3000))
        with self.assertRaises(ValueError):
            module.Image(b"MZ" + bytes(100))

    def test_functions(self):
        self.assertEqual([(f.start, len(f.ins)) for f in module.functions(self.image())], [(0x1000, 2), (0x1006, 3)])

    def test_run(self):
        m = emulator.Machine(self.image()).run(0x1000)
        self.assertEqual(m.get("RAX"), 7)
        self.assertEqual(m.words(m.LOAD + 0x2000, "<I"), (5,))

    def test_a_bios_without_fan_stop(self):
        self.assertEqual(fan_pins.read(support.bios()), {"board": "EXAMPLE BOARD"})

    def test_pins_as_text(self):
        self.assertEqual(fan_pins.line_of("GPP_B3", ["INTC1056"]), "163 of INTC1056")
        self.assertEqual(fan_pins.line_of("0xFEC40000 bit 3", ["AMDIF031"]), "3 of AMDIF031")
        self.assertEqual(fan_pins.line_of("0xFEC40000 bit 3", []), "no device in the BIOS")
        by_family = {"800F": 96, "810F": 96, "860F": 68}
        self.assertEqual(fan_pins.pin_text(by_family), "GPIO 96 (800F, 810F), 68 (860F)")
        self.assertEqual(fan_pins.line_of(by_family, []), "the same number, of AMDI0030")


if __name__ == "__main__":
    unittest.main()
