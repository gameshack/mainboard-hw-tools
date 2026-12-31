# SPDX-License-Identifier: MPL-2.0
"""Following code step by step: small functions written here."""
import struct
import unittest

import support

import x86


@unittest.skipUnless(x86.capstone, "needs capstone")
class Follow(unittest.TestCase):
    def machine(self, code, chip=lambda register: register & 0xFF, data=b""):
        return x86.Machine(support.pe([(support.CODE, 0x1000, bytes.fromhex(code)), (support.DATA, 0x2000, data or bytes(16))]), chip)

    def result(self, code, argument=0, **more):
        m = self.machine(code, **more)
        m.call(0x1000, argument)
        return m.register("rax")

    def test_numbers(self):
        self.assertEqual(self.result("8d4101 6bc003 c3", 4), 15)                                  # lea eax,[rcx+1]; imul eax,eax,3
        self.assertEqual(self.result("b8ffffffff 83c002 c3"), 1)                                  # a 32-bit register wraps around
        self.assertEqual(self.result("0fb6c1 c0e004 c3", 0x1FF), 0xF0)                            # movzx eax,cl; shl al,4

    def test_a_loop(self):
        self.assertEqual(self.result("33c0 03c1 ffc9 75fa c3", 5), 15)                             # adds 5 + 4 + 3 + 2 + 1

    def test_a_call_and_the_memory(self):
        # call +7; add eax,[2000h]; ret; mov eax,41; ret
        self.assertEqual(self.result("e807000000 0305f50f0000 c3 b829000000 c3", data=struct.pack("<I", 1) + bytes(12)), 42)

    def test_a_register_of_the_chip(self):
        # mov dx,295h; mov al,4eh; out dx,al; inc dx; mov al,4; out dx,al; dec dx; mov al,80h; out dx,al; inc dx; in al,dx
        code = "66ba9502 b04e ee 66ffc2 b004 ee 66ffca b080 ee 66ffc2 ec c3"
        m = self.machine(code, chip=lambda register: 0x5A if register == 0x480 else 0)
        m.call(0x1000, 0)
        self.assertEqual((m.register("al"), m.reads), (0x5A, [0x480]))

    def test_code_that_does_not_end(self):
        with self.assertRaises(x86.Stop):
            self.result("ebfe")
        with self.assertRaises(x86.Stop):
            self.result("e9ffffff00")                                                              # out of the program

    def test_signed(self):
        self.assertEqual([x86.signed(x, 8) for x in (0, 127, 128, 255)], [0, 127, -128, -1])


if __name__ == "__main__":
    unittest.main()
