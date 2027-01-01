# SPDX-License-Identifier: MPL-2.0
"""The fan outputs of an ASRock BIOS, with a made-up program that sets the curves of two fans."""
import struct
import types
import unittest
from unittest import mock

import support

import asrock
import asrock_outputs
import bios
import x86


def program(fans, port=0x295, last="c9 c3", variable="Setup"):
    """A 32-bit program that reads the variable and writes one of its bytes to six registers per fan. fans: [(bank of the output, place in the variable)]"""
    base, text = 0x400000, 0x402000
    address = lambda n: struct.pack("<I", n).hex()
    code = ("55 8bec 81ec00010000"                                                              # push ebp; mov ebp,esp; sub esp,100h
            "8b450c 8b08 8d55fc 52 6a00 6a00 68" + address(text) + "50 ff5120 83c414"            # LocatePpi(services, guid, 0, 0, &reader)
            "c745f820000000 8b55fc 8d8500ffffff 50 8d45f8 50 6a00 68" + address(text) +           # reader->GetVariable(reader, name, guid, 0, &size, data)
            "68" + address(text + 16) + "52 ff12 83c418")
    for bank, place in fans:
        code += (f"66ba{struct.pack('<H', port).hex()} b04e ee 42 b0{bank:02x} ee 8aa5{struct.pack('<i', place - 0x100).hex()}"                # the bank; mov ah,[data+place]
                 "b921000000 4a 8ac1 ee 42 8ac4 ee 41 83f927 75f2")                              # registers 21 to 26
    code = bytes.fromhex(code + last)
    data = asrock_outputs.VARIABLE + (variable + "\0").encode("utf-16-le") + bytes(16)
    first = 0x40 + 24 + 0xE0 + 80
    head = b"MZ".ljust(0x3C, b"\0") + struct.pack("<I", 0x40) + b"PE\0\0" + struct.pack("<HHIIIHH", 0x14C, 2, 0, 0, 0, 0xE0, 0x102)
    optional = struct.pack("<H14xI8xI", 0x10B, 0x1000, base).ljust(0xE0, b"\0")
    table = b"".join(struct.pack("<8s4I16x", b".x", len(d), a, len(d), at) for d, a, at in ((code, 0x1000, first), (data, 0x2000, first + len(code))))
    return types.SimpleNamespace(name="FanTuningPei", guid=None, body=head + optional + table + code + data)


@unittest.skipUnless(x86.capstone, "needs capstone")
class Outputs(unittest.TestCase):
    PLACES = {4: ["CPU Fan 1"], 15: ["Chassis Fan 1"]}

    def outputs(self, *args, places=None, **more):
        with mock.patch.object(asrock_outputs, "settings", return_value=places or self.PLACES):
            return asrock_outputs.outputs([program(*args, **more)], b"")

    def test_each_setting_has_its_output(self):
        self.assertEqual(self.outputs([(2, 4), (9, 15)]), [(4, ["CPU Fan 1"], 0x295, 1), (15, ["Chassis Fan 1"], 0x295, 4)])

    def test_one_setting_for_two_outputs(self):
        self.assertEqual([(names, n) for _, names, _, n in self.outputs([(2, 4), (3, 4)], port=0xA15)], [(["CPU Fan 1"], 1), (["CPU Fan 1"], 2)])

    def test_a_program_that_stops_in_a_loop(self):
        self.assertEqual(len(self.outputs([(2, 4)], last="ebfe")), 1)                            # jmp to itself

    def test_nothing_to_learn(self):
        self.assertEqual(self.outputs([(2, 4)], variable="Other"), [])
        self.assertEqual(self.outputs([(2, 4)], last="0f0b"), [])                                # an instruction that it doesn't know
        self.assertEqual(asrock_outputs.outputs([types.SimpleNamespace(name="FanTuningPei", guid=None, body=b"MZ".ljust(0x200, b"\0"))], b""), [])

    def test_nct668x(self):
        self.assertEqual([asrock_outputs.output(0xA20, r) for r in (0xB00, 0xB17, 0xB18, 0xBBF, 0xBC0, 0xA28)], [0, 0, 1, 7, None, None])

    def controls(self, found, lines):
        with mock.patch.object(asrock_outputs, "outputs", return_value=lines):
            return {chip: [(s.name, s.input, s.note) for s in sensors] for chip, sensors in asrock.controls([], b"", found, "NCT679x", "NCT6683D").items()}

    def test_names_of_the_page(self):
        page = {"NCT679x": [bios.Sensor("fan", "CPU Fan 1", 1), bios.Sensor("fan", "CPU Fan 2(M.2 Fan)", 5), bios.Sensor("fan", "AIO_PUMP Fan", 2)]}
        self.assertEqual(self.controls(page, [(1, ["CPU Fan 1 & 2"], 0x295, 1), (2, ["AIO_PUMP"], 0x295, 2), (3, ["Chassis Fan 9"], 0x295, 3)])["NCT679x"],
                         [("CPU Fan 1", 1, ""), ("CPU Fan 2(M.2 Fan)", 1, ""), ("AIO_PUMP Fan", 2, ""),
                          ("Chassis Fan 9", None, "output 3, but the page shows no speed for this header")])

    def test_one_header_with_two_spellings(self):
        for page, setting in (("CHA_FAN1", "Chassis Fan 1"), ("Water Pump", "W_PUMP"), ("VR Fan 1", "VRM Fan"), ("CPU Optional Fan", "CPU_OPT"), ("SYS_FAN2", "System Fan 2")):
            self.assertEqual(asrock.header(page), asrock.header(setting))
        self.assertNotEqual(asrock.header("Chassis Fan 1"), asrock.header("Chassis Fan 2"))

    def test_settings_of_another_board(self):
        found = self.controls({"NCT679x": [bios.Sensor("fan", "Chassis Fan 1", 0)]}, [(1, ["Chassis Fan 1"], 0x295, 0), (2, ["Chassis Fan 1"], 0x295, 3)])
        self.assertEqual(found["NCT679x"], [("Chassis Fan 1", 0, ""), ("Chassis Fan 1", None, "output 3 has another setting with this name")])

    def test_which_chip(self):
        page = {"NCT679x": [bios.Sensor("fan", "CPU Fan 1", 1)]}
        self.assertEqual(list(self.controls(page, [(1, ["CPU Fan 1"], 0x2A5, 1)])), ["NCT679x"])                 # the only chip, at another port
        self.assertEqual(list(self.controls(page, [(1, ["CPU Fan 1"], 0x295, 1), (2, ["Chassis Fan 4"], 0xA15, 4)])), ["NCT679x", "second NCT55xx"])
        self.assertEqual(asrock.another([bios.Module(None, "NCT6791DPeiInit", b""), bios.Module(None, "NCT5567DBPeiInit", b"")]), "NCT5567D")
        self.assertEqual(asrock.another([bios.Module(None, "NCT6796DPeiInit", b""), bios.Module(None, "NCT5583DPeiInit", b"")]), "second NCT55xx")


class Questions(unittest.TestCase):
    TEXTS = ("CPU Fan 1 Setting", "CPU Fan 2 Setting", "Water Pump Setting", "CPU Fan 1 Temp Source", "Boot Mode")

    def setup(self, *questions, variable="Setup"):
        name = variable.encode() + b"\0"
        body = b"\x0e\x97" + bytes(21) + bytes([0x24, 22 + len(name)]) + bytes(16) + struct.pack("<HH", 1, 0x400) + name + struct.pack("<BBHH", 1, 0x86, 1, 1)
        body += b"".join(struct.pack("<BB5H5x", 5, 0x91, text, text, 9, 1, place) + b"\x29\x02" for text, place in questions) + b"\x29\x02\x29\x02"
        return support.pe([(support.DATA, 0x1000, support.strings(*self.TEXTS) + (len(body) + 4).to_bytes(3, "little") + b"\x02" + body)])

    def test_places(self):
        setup = self.setup((1, 48), (2, 59), (3, 59), (4, 49), (5, 7))
        self.assertEqual(asrock_outputs.settings(setup), {48: ["CPU Fan 1"], 59: ["CPU Fan 2"]})
        self.assertEqual(asrock_outputs.settings(self.setup((3, 59))), {59: ["Water Pump"]})
        self.assertEqual(asrock_outputs.settings(self.setup((1, 48), variable="Other")), {})


if __name__ == "__main__":
    unittest.main()
