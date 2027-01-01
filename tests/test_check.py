# SPDX-License-Identifier: MPL-2.0
"""The comparison: a made-up BIOS against made-up source code, a BIOS file from the command line to the result, and the tables without a BIOS."""
import contextlib
import csv
import io
import os
import struct
import subprocess
import sys
import tempfile
import types
import unittest
import uuid
from unittest import mock

import support

import asrock
import asrock_ui
import asus
import bios
import check
import gigabyte
import lhm
import sapphire
import x86

MODELS, SETTINGS = lhm.models(support.IDENTIFICATION), lhm.Settings(support.SUPER_IO)


def results(image, source=support.SUPER_IO):
    maker, names, chips = check.read(image)
    out = {}
    for chip, sensors in chips.items():
        shown = check.settings_for(lhm.Settings(source), maker, chip, names[0], lhm.model_of(names, MODELS))
        out.update({(chip, x.kind, x.input): (x.lhm, x.result) for x in check.compare(maker, chip, sensors, shown, names[0])})
    return out


class ReadABios(unittest.TestCase):
    def test_sensors(self):
        maker, names, chips = check.read(support.bios())
        self.assertEqual((maker, names, list(chips)), (gigabyte, ["EXAMPLE BOARD"], [gigabyte.FIRST, gigabyte.SECOND]))
        self.assertEqual([(s.kind, s.name, s.input) for s in chips[gigabyte.FIRST]],
                         [("voltage", "CPU Vcore", 0), ("voltage", "+12V", 2), ("temperature", "CPU", 2), ("temperature", "VRM MOS", 4), ("fan", "CPU_FAN", 0)])

    @unittest.skipUnless(gigabyte.capstone, "needs capstone")
    def test_factors(self):
        sensors = tuple((*s[:5], 120) if s[0] == 1 else s for s in support.SENSORS)
        self.assertEqual([s.factor for s in check.read(support.bios(sensors=sensors))[2][gigabyte.FIRST] if s.kind == "voltage"], [1.0, 1.2])

    def test_nothing_to_read(self):
        blob = support.volume(support.file("One", b"body"), support.file(None, support.smbios("SOME BOARD"), support.SMBIOS, 0x18))
        self.assertEqual(check.read(blob), (None, ["SOME BOARD"], {}))

    def test_without_capstone(self):
        code = "import sys; sys.modules['capstone'] = None; import support, check, gigabyte; print(len(check.read(support.bios())[2][gigabyte.FIRST]))"
        out = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.abspath(__file__)), capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "5", out.stderr)


class Compare(unittest.TestCase):
    def test_all_right(self):
        sensors = tuple((*s[:5], 60) if s[0] == 1 else s for s in support.SENSORS)
        found = results(support.bios(sensors=sensors), support.SUPER_IO.replace('"+12V", 2, 5, 1', '"+12V", 2'))
        self.assertEqual({v[1] for k, v in found.items() if k != (gigabyte.FIRST, "voltage", 2)}, {"same", "supply inside the chip", "not in the BIOS"})
        self.assertEqual(found[gigabyte.SECOND, "fan", 1], ("System Fan #5 / Pump", "same"))
        self.assertEqual(found[gigabyte.FIRST, "fan", 1], ("System Fan #1", "not in the BIOS"))

    @unittest.skipUnless(gigabyte.capstone, "needs capstone")
    def test_another_factor(self):
        self.assertEqual(results(support.bios())[gigabyte.FIRST, "voltage", 2], ("+12V", "DIFFERENT FACTOR"))

    def test_wrong_and_missing_names(self):
        source = support.SUPER_IO.replace('t.Add(new Temperature("CPU", 2));', "").replace('"VRM MOS", 4', '"PCH", 4').replace('"CPU Fan"', '"Fan #1"')
        found = results(support.bios(), source)
        self.assertEqual(found[gigabyte.FIRST, "temperature", 2], ("", "MISSING"))
        self.assertEqual(found[gigabyte.FIRST, "temperature", 4], ("PCH", "DIFFERENT"))
        self.assertEqual(found[gigabyte.FIRST, "fan", 0], ("Fan #1", "only numbered"))

    def test_a_board_it_does_not_know(self):
        maker, _, chips = check.read(support.bios())
        shown = check.settings_for(SETTINGS, maker, gigabyte.FIRST, "NEW BOARD", None)
        self.assertEqual({x.result for x in check.compare(maker, gigabyte.FIRST, chips[gigabyte.FIRST], shown, "NEW BOARD")}, {"MISSING"})


class CommandLine(unittest.TestCase):
    def run_check(self, *args, image=None, source=support.SUPER_IO):
        with tempfile.TemporaryDirectory() as d:
            folder = os.path.join(d, check.FOLDER)
            os.makedirs(folder)
            for name, text in (("Identification.cs", support.IDENTIFICATION), ("SuperIOHardware.cs", source)):
                with open(os.path.join(folder, name), "w", encoding="utf-8-sig") as f:
                    f.write(text)
            files = []
            if image is not None:
                files = [os.path.join(d, "BOARD.F1")]
                with open(files[0], "wb") as f:
                    f.write(image)
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["check.py", *files, "--lhm", d, *args]), contextlib.redirect_stdout(out):
                code = check.main()
            return code, out.getvalue()

    def test_a_file(self):
        good = support.SUPER_IO.replace('"+12V", 2, 5, 1', '"+12V", 2')
        code, text = self.run_check(image=support.bios(), source=good)
        self.assertEqual((code, text.count("no differences")), (0, 1), text)
        self.assertIn("board names in the BIOS: EXAMPLE BOARD", text)
        code, text = self.run_check(image=support.bios(), source=good.replace('"VRM MOS"', '"PCH"'))
        self.assertEqual(code, 1)
        self.assertIn("Result: 1 differences", text)

    def test_views(self):
        good = support.SUPER_IO.replace('"+12V", 2, 5, 1', '"+12V", 2')
        with mock.patch.object(check, "source", side_effect=AssertionError("LibreHardwareMonitor isn't needed here")):
            code, text = self.run_check("--show", "names", image=support.bios())
            self.assertEqual(code, 0)
            self.assertRegex(text, r"fan +0  CPU_FAN +CPU Fan +reworded")
            self.assertRegex(text, r"voltage +2  \+12V")
            code, less = self.run_check("--show", "names", "--only-differences", image=support.bios())
            self.assertRegex(less, r"fan +0  CPU_FAN +CPU Fan +reworded")
            self.assertNotRegex(less, r"voltage +2  \+12V")
            code, text = self.run_check("--show", "pages", image=support.bios())
            self.assertEqual(code, 0)
            self.assertIn("This BIOS has only one page with sensors", text)
        code, text = self.run_check("--show", "all", image=support.bios(), source=good)
        self.assertEqual(code, 0)
        for part in ("names are reworded", "only one page with sensors", "Result: no differences"):
            self.assertIn(part, text)
        code, text = self.run_check("--only-differences", image=support.bios(), source=good.replace('"VRM MOS"', '"PCH"'))
        self.assertEqual(code, 1)
        self.assertIn("DIFFERENT", text)
        self.assertNotRegex(text, r"fan +0  CPU_FAN")

    def test_a_board_by_name(self):
        code, text = self.run_check("--board", "NEW BOARD", image=support.bios())
        self.assertIn("NEW BOARD: not in LibreHardwareMonitor", text)

    def test_a_board_whose_bios_only_a_browser_can_get(self):
        with mock.patch.object(check, "get", side_effect=AssertionError("must not download")):
            code, text = self.run_check("7D771")
        self.assertEqual(code, 1)
        self.assertIn("Please open the link in a browser", text)

    def test_files_that_are_no_bios(self):
        for image in (b"", b"PK\3\4 not a zip", bytes(5000)):
            code, text = self.run_check(image=image)
            self.assertEqual(code, 1, text)

    def test_tables(self):
        with tempfile.TemporaryDirectory() as d:
            self.write_tables(d, "+12V", "6")
            code, text = self.run_check("--tables", "--out", d)
            self.assertEqual((code, text), (0, "Gigabyte:  1 as in the tables, 1 not in LibreHardwareMonitor\n"))
            code, text = self.run_check("--tables", "--out", d, source=support.SUPER_IO.replace('"+12V", 2', '"+5V", 2'))
            self.assertEqual(code, 1)
            self.assertIn("1 wrong or missing names", text)
            self.assertRegex(text, r"first chip +voltage +2  \+12V +\+12V +now \+5V x 6: DIFFERENT")

    @staticmethod
    def write_tables(folder, name, factor):
        os.makedirs(os.path.join(folder, "gigabyte"))
        with open(os.path.join(folder, "gigabyte", "group.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(("Board", "BIOS", "Chip", "Kind", "Input", "Name in the BIOS", "Factor", "Name in LHM", "Factor in LHM", "Result"))
            for board in ("EXAMPLE BOARD", "UNKNOWN BOARD"):
                w.writerows(((board, "F1", "first chip", *row) for row in (
                    ("voltage", 0, "CPU Vcore", 1, "Vcore", 1, "same"), ("voltage", 2, "+12V", 6, name, factor, "same"),
                    ("voltage", 8, "", "", "CMOS Battery", 1, "supply inside the chip"), ("temperature", 2, "CPU", "", "CPU", "", "same"),
                    ("temperature", 4, "VRM MOS", "", "VRM MOS", "", "same"), ("fan", 0, "CPU_FAN", "", "CPU Fan", "", "same"),
                    ("fan", 1, "", "", "System Fan #1", "", "not in the BIOS"), ("fan", "", "SYS_FAN9", "", "", "", "LibreHardwareMonitor doesn't read the third chip"))))


class Trixx(unittest.TestCase):
    """The fan outputs of Sapphire's NITRO+ B650I WIFI."""
    def outputs(self, code):
        return sapphire.trixx_outputs([types.SimpleNamespace(name="TrixxMSmm", body=code)])

    def test_outputs(self):
        part = lambda fan, bank: b"\x41\x83\x3a" + bytes([fan]) + b"\x75\x06" + b"\x90" * 4 + b"\xb1" + bytes([bank])
        far = b"\x41\x83\x3a\x03\x0f\x85\xc8\0\0\0" + b"\x90" * 198 + b"\xb1\x08"
        self.assertEqual(self.outputs(part(1, 1) + part(2, 2)), [0, 1])
        self.assertEqual(self.outputs(part(1, 1) + far), [0, 3])

    def test_something_else(self):
        self.assertEqual(self.outputs(b""), [])
        self.assertEqual(self.outputs(b"\x41\x83\x3a\x01\x75\x7f"), [])                       # jumps out of the module
        self.assertEqual(self.outputs(b"\x41\x83\x3a\x01\x75\x04\x90\x90\xb0\x01"), [])       # another register


@unittest.skipUnless(x86.capstone, "needs capstone")
class GraphicalPage(unittest.TestCase):
    """Sapphire's graphical page: two functions that get the number of a fan or a voltage, and one that reads the register in dl."""
    # mov cl,dl; index 4E, bank 4; index cl; in al; movzx eax,al; ret
    READ = "8aca 66ba250a b04e ee 66ffc2 b004 ee 66ffca 8ac1 ee 66ffc2 ec 0fb6c0 c3"
    # push rbp; mov rbp,rsp; sub rsp,20h; cmp rcx,5; jne +2; xor eax,eax; lea edx,[rcx*2+C0h]; call READ; add rsp,20h; pop rbp; ret
    FAN = "55 488bec 4883ec20 4883f905 7502 33c0 8d144dc0000000 e8{} 4883c420 5d c3"
    # cmp rbx,9; ja, je: to the next instruction; lea edx,[rbx+80h]; call READ; shl eax,4; split into volts and millivolts; call (writes the number)
    VOLTAGE = "4883fb09 0f8700000000 0f8400000000 8d9380000000 e8{} c1e004 33d2 b9e8030000 f7f1 448bc2 8bd0 e8{} c3"

    def page(self):
        code, calls = bytearray(0x300), ((0x100, self.FAN), (0x200, self.VOLTAGE))
        read = bytes.fromhex(self.READ)
        code[:len(read)] = read
        for start, text in calls:
            while "{}" in text:
                end = start + len(bytes.fromhex(text[:text.index("{}")])) + 4
                text = text.replace("{}", (-end).to_bytes(4, "little", signed=True).hex(), 1)
            part = bytes.fromhex(text)
            code[start:start + len(part)] = part
        return support.pe([(support.CODE, 0x1000, bytes(code))])

    def test_fans_and_voltages(self):
        found = sapphire.graphical([types.SimpleNamespace(name="", guid=bios.AMITSE, body=self.page()), types.SimpleNamespace(name="Setup", guid=None, body=b"MZ")])
        self.assertEqual([(s.name, s.input) for s in found if s.kind == "fan"], [("CPU_FAN", 0), ("AIO_PUMP", 1), ("CHA_FAN1", 2), ("CHA_FAN2", 3), ("CHA_FAN3", 4)])
        self.assertEqual([(s.name, s.input, s.factor) for s in found if s.kind == "voltage"],
                         [("+12V", 1, 2), ("+5V", 2, 2), ("Memory Voltage", 4, 2), ("+3.3V", 5, 2), ("CPU Vcore", 9, 2)])

    def test_no_such_page(self):
        self.assertEqual(sapphire.graphical([types.SimpleNamespace(name="AMITSE", guid=None, body=support.pe([(support.CODE, 0x1000, bytes(64))]))]), [])

    def test_outputs_in_setup(self):
        # mov r12b,1; mov r13d,2; then several times each: mov al,4Eh; out dx,al; in al,dx; and al,F0h; or al,r12b (r13b); out dx,al
        code = lambda times: bytes.fromhex("cccc 41b401 41bd02000000" + "b04e ee ec 24f0 410ac4 ee" * times + "b04e ee ec 24f0 410ac5 ee" * times)
        self.assertEqual(sapphire.setup_outputs(code(30)), [0, 1])
        self.assertEqual(sapphire.setup_outputs(code(2)), [])                                  # a few accesses are the monitor page, not the fan settings


@unittest.skipUnless(x86.capstone, "needs capstone")
class AsrockGraphicalPage(unittest.TestCase):
    """The table of the fans, and the two ways from a fan's number to its register. Number n is at register 4C0 + 2n here."""
    SPEED = "8d144dc0000000 e8{read} c3"                                                       # lea edx,[rcx*2+C0h]; call READ; ret
    BY_FUNCTION = "488d15{table} ff1500000000 8bc8 e8{speed} c3"                                # lea rdx,[table]; call [pointer]; mov ecx,eax; call SPEED; ret
    IN_THE_CODE = "488d15{table} 0fb60cc2 8d144dc0000000 e8{read} c3"                           # the same with movzx ecx,byte ptr [rdx+rax*8]; lea edx,...; call READ
    WITHOUT_LEA = "33d2 0fb68cc2{place} 8d144dc0000000 e8{read} c3"                             # xor edx,edx; movzx ecx,byte ptr [rdx+rax*8+table]; ...

    def module(self, code, rows=((1, 1), (0, 2), (6, 3))):
        image, at, table = bytearray(b"\xcc" * 0x300), {"read": 0x1000, "speed": 0x1100, "table": 0x2000}, 0x2000
        read = bytes.fromhex(GraphicalPage.READ)
        image[:len(read)] = read
        for start, text in ((0x100, self.SPEED), (0x200, code)):
            while "{" in text:
                name = text[text.index("{") + 1:text.index("}")]
                end = 0x1000 + start + len(bytes.fromhex(text[:text.index("{")])) + 4
                value = table if name == "place" else at[name] - end
                text = text.replace("{" + name + "}", value.to_bytes(4, "little", signed=True).hex(), 1)
            part = bytes.fromhex(text)
            image[start:start + len(part)] = part
        data = b"".join(struct.pack("<IHH", number, name, 0) for number, name in rows) + b"\xff" * 8
        return types.SimpleNamespace(name="AMITSE", guid=uuid.uuid4(), body=support.pe([(support.CODE, 0x1000, bytes(image)), (support.DATA, table, data),
                                                                     (support.DATA, 0x3000, support.strings("CPU_FAN1:", "CHA_FAN1:", "CHA_FAN2:", "Other"))]))

    def test_all_ways(self):
        for code in (self.BY_FUNCTION, self.IN_THE_CODE, self.WITHOUT_LEA):
            self.assertEqual(asrock_ui.fans([self.module(code)]), [("CPU_FAN1", 0, 0x4C2), ("CHA_FAN1", 0, 0x4C0), ("CHA_FAN2", 0, 0x4CC)], code)

    def test_nothing_to_find(self):
        self.assertEqual(asrock_ui.fans([self.module("c3")]), [])                              # no code uses the table
        self.assertEqual(asrock_ui.fans([self.module(self.IN_THE_CODE, ((1, 4), (0, 4)))]), [])  # no names of fans
        self.assertIsInstance(asrock.pages([self.module("c3")]), str)

    def test_input_and_chip(self):
        found = asrock.pages([self.module(self.IN_THE_CODE)])
        self.assertEqual([(s.name, s.input) for s in found["NCT679x"][1]], [("CPU_FAN1", 1), ("CHA_FAN1", 0), ("CHA_FAN2", 6)])


class AsrockFanTables(unittest.TestCase):
    WORDS = {140: "CPU Fan 1 Speed", 142: "CPU Optional Fan Speed", 144: "Chassis Fan 1 Speed", 146: "Chassis Fan 2 Speed", 9: "CPU Temperature"}

    @staticmethod
    def setup(inputs, texts):
        rows = b"".join((bytes(0x22) + bytes([0xC0 + 2 * n, 0xC1 + 2 * n])).ljust(asrock.FAN_ROW, b"\0") for n in inputs)
        return support.pe([(support.CODE, 0x1000, bytes(64)), (support.DATA, 0x2000, rows + bytes(8) + b"".join(struct.pack("<H", n) for n in texts) + bytes(8))])

    def test_rows_and_texts(self):
        found = asrock.fan_tables(self.setup((1, 2, 4, 3), (140, 142, 144, 146)), self.WORDS)
        self.assertEqual([(self.WORDS[text], asrock.place_679x("fan", "", registers, {}, True)[0]) for _, text, registers, *_ in found],
                         [("CPU Fan 1 Speed", 1), ("CPU Optional Fan Speed", 2), ("Chassis Fan 1 Speed", 4), ("Chassis Fan 2 Speed", 3)])

    def test_nothing_certain(self):
        self.assertEqual(asrock.fan_tables(self.setup((1, 2, 4, 3), (140, 142, 144, 9)), self.WORDS), [])          # one text isn't a fan's
        self.assertEqual(asrock.fan_tables(self.setup((1, 2), (140, 142)), self.WORDS), [])                         # two rows can be chance
        self.assertEqual(asrock.fan_tables(self.setup((1, 2, 4), (140, 142, 144, 0, 142, 140, 144)), self.WORDS), [])          # two lists
        self.assertEqual(asrock.fan_tables(b"", {}), [])


class GigabyteGraphicalPage(unittest.TestCase):
    TEXTS = ("CPU Vcore", "-", "CPU_FAN Speed", "-", "SYS_FAN3 Speed", "-", "System 2 Temperature", "-",                # 1 to 8: names and values
             "PC Health", "CPU Voltage", "CPU_FAN", "Fan Speed", "PCH_FAN", "Temperature", "Smart Fan 6", "+12V", "-")   # 9 to 17
    SENSORS = ((0, 1, 1, 0, 1, 100), (1, 1, 3, 0, 3, 0), (2, 1, 3, 3, 5, 0), (3, 1, 2, 1, 7, 0), (4, 1, 1, 2, 16, 100))
    PAGES = support.forms((500, 9, [(1, 2, False), (16, 17, False)]), (501, 9, [(10, 2, False)]), (502, 11, [(14, 8, False), (12, 4, False)]),
                          (503, 13, [(12, 6, False)]), (504, 15, [(11, 4, False), (13, 6, False), (3, 6, True)]))

    def pages(self, **more):
        return check.pages_of(gigabyte, support.bios(sensors=self.SENSORS, texts=self.TEXTS, pages=self.PAGES, **more))

    def test_the_names_of_one_value(self):
        found = self.pages(drawn=(501, 502, 503, 504))[gigabyte.FIRST]
        self.assertEqual([tuple(x) for x in found], [
            ("voltage", 0, "CPU Vcore", "CPU Voltage", "same"), ("voltage", 2, "+12V", "", "only in the sensor table"),         # +12V is on the other page
            ("fan", 0, "CPU_FAN", "CPU_FAN", "same"), ("fan", 3, "SYS_FAN3", "PCH_FAN", "DIFFERENT")])
        # no temperature: the CPU fan's page shows the one that controls this fan, which says nothing about its name

    def test_no_graphical_page(self):
        self.assertEqual(self.pages(), "This BIOS has only one page with sensors.")

    def test_short_words(self):
        for kind, a, b in (("fan", "OPT", "CPU OPT Fan Speed"), ("fan", "System FAN", "System 1 Fan Speed"), ("fan", "4rd System", "4th System Fan Speed"), ("fan", "SYS_FAN5_PUMP", "System FAN 5 Pump"),
                           ("temperature", "CPU Temp.", "CPU"), ("temperature", "System Temp.", "System 1 Temperature"), ("voltage", "CPU Voltage", "Internal CPU Vcore"), ("voltage", "Ch C/D Volt", "DRAM Channel C/D Voltage")):
            self.assertTrue(gigabyte.one_thing(kind, a, b), (a, b))
        for kind, a, b in (("fan", "PCH_FAN", "SYS_FAN3"), ("fan", "SYS_FAN2", "SYS_FAN2A"), ("temperature", "System 1", "System 2"), ("voltage", "CPU Voltage", "DDRVpp A/B")):
            self.assertFalse(gigabyte.one_thing(kind, a, b), (a, b))


class Views(unittest.TestCase):
    """--show names and --show pages"""
    def test_names_of_the_same_header(self):
        for a, b in (("CPU Fan 1", "CPU_FAN1"), ("CPU_FAN", "CPU Fan 1"), ("Chassis Fan 2", "CHA_FAN2"), ("CPU Optional Fan", "CPU_FAN2"), ("AIO_PUMP Fan", "AIO_PUMP"), ("System Fan 3", "SYS_FAN3"),
                     ("CPU Fan 2(M.2 Fan)", "CPU_FAN2")):
            self.assertEqual(check.bare(a), check.bare(b))
        for a, b in (("CPU Fan 1", "CPU Fan 2"), ("CHA_FAN1", "CPU_FAN1"), ("+5V", "5V")):
            self.assertNotEqual(check.bare(a), check.bare(b))

    def test_both_pages(self):
        fan = lambda name, place: bios.Sensor("fan", name, place)
        text = [fan("CPU Fan 1", 1), fan("CPU Fan 2", 0), fan("Chassis Fan 1", 3), fan("Other", None), bios.Sensor("temperature", "CPU", 0)]
        pairs = check.both_pages(asrock, "NCT679x", text, [fan("CPU_FAN1", 1), fan("CHA_FAN3", 0), fan("AIO_PUMP", 6)])
        self.assertEqual([tuple(x) for x in pairs], [
            ("fan", 0, "CPU Fan 2", "CHA_FAN3", "DIFFERENT"), ("fan", 1, "CPU Fan 1", "CPU_FAN1", "same"),
            ("fan", 3, "Chassis Fan 1", "", "only on the text page"), ("fan", 6, "", "AIO_PUMP", "only on the graphical page")])

    def test_names_in_both_words(self):
        pairs = check.in_both_words(asrock, "NCT679x", [bios.Sensor("voltage", "PREM_VDDCR_SOC", 5, 1.0), bios.Sensor("voltage", "+12V", 4, 6.6), bios.Sensor("voltage", "VPPM", None, None, "why")])
        self.assertEqual([tuple(x)[2:] for x in pairs], [("+12V  x 6.6", "+12V", "same"), ("PREM_VDDCR_SOC  x 1", "Auxiliary SoC", "reworded"), ("VPPM", "VPPM", "why")])

    def test_makers_with_one_list_of_names(self):
        asks = types.SimpleNamespace(name="AMITSE", guid=uuid.uuid4(), body=b"MZ" + uuid.UUID(asus.PROTOCOLS[0]).bytes_le)
        self.assertIn("the same table", asus.pages([asks]))
        self.assertIn("no graphical page", asus.pages([types.SimpleNamespace(name="AMITSE", guid=asks.guid, body=b"")]))


class Tables(unittest.TestCase):
    ROW = {"Kind": "voltage", "Input": "2", "Name in the BIOS": "+12V", "Factor": "6", "Name in LHM": "+12V", "Factor in LHM": "6", "Result": "same, but the BIOS adds 1"}

    def test_the_sensor_of_a_row(self):
        self.assertEqual(check.sensor_of(self.ROW), bios.Sensor("voltage", "+12V", 2, 6.0, "the BIOS adds 1"))
        self.assertEqual(check.sensor_of({**self.ROW, "Input": "peci", "Factor": "", "Result": "same"}), bios.Sensor("voltage", "+12V", "peci", None, ""))
        self.assertEqual(check.sensor_of({**self.ROW, "Input": "", "Result": "in the DIMM"}).note, "in the DIMM")

    def test_what_changed(self):
        line = check.Line("voltage", 2, "+12V", 6.0, "+12V", 6.0, "same")
        self.assertEqual(check.changes([self.ROW], [line]), [])
        other = line._replace(lhm="12 V", result="same, other words")
        self.assertEqual(check.changes([self.ROW], [other]), [(other, "+12V")])
        extra = check.Line("fan", 5, "", None, "Fan", None, "not in the BIOS")
        self.assertEqual(check.changes([self.ROW], [line, extra]), [(extra, "")])
        gone, = check.changes([self.ROW], [])
        self.assertEqual((gone[0].result, gone[1]), ("no longer there", "+12V"))

    def test_right_names_in_other_words_are_no_error(self):
        found = {("MSI", "A"): [("chip", check.Line("fan", 0, "CPU", None, "Cpu", None, "same, other words"), "CPU Fan")], ("MSI", "B"): None, ("ASUS", "C"): []}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(check.show_tables(found))
        self.assertEqual(out.getvalue(), "MSI:       1 other names than in the tables, but right, 1 not in LibreHardwareMonitor\nASUS:      1 as in the tables\n")


class Names(unittest.TestCase):
    def test_boards_by_the_name_of_the_file(self):
        rows = [{"File": "Z690 Extreme(9.04)ROM.zip", "Board": "Z690 Extreme"}, {"File": "Z690 Extreme WiFi(1.0)ROM.zip", "Board": "Other"}, {"File": "7E40v1AB.zip", "Board": "Third"}]
        self.assertEqual(check.names_by_file("some/folder/z690 extreme(12.01)ROM.zip", rows), ["Z690 Extreme"])
        self.assertEqual(check.names_by_file("7E40v1AB.zip", rows), ["Third"])

    def test_numbers(self):
        self.assertEqual([check.number(x) for x in (None, 1.0, 1.6490, 12.5, 0.0)], ["", "1", "1.649", "12.5", "0"])


if __name__ == "__main__":
    unittest.main()
