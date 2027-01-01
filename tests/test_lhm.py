# SPDX-License-Identifier: MPL-2.0
"""Reading LibreHardwareMonitor's source code."""
import unittest

import support

import lhm


def settings(body, chip="NCT6799D", maker="ASUS", model="A", index=0, more=""):
    text = ("    private static void GetBoardSpecificConfiguration(ISuperIO superIO, Manufacturer manufacturer, Model model)\n    {\n" + body + "\n    }\n" + more)
    return {place: (x.name, round(x.factor, 3), x.hidden) for place, x in lhm.Settings(text)(chip, maker, model, index=index).items()}


class Models(unittest.TestCase):
    KNOWN = lhm.models(support.IDENTIFICATION)

    def test_names(self):
        self.assertEqual(self.KNOWN, {"example board": "EXAMPLE_BOARD", "example board-cf": "EXAMPLE_BOARD", "rog example*": "ROG_EXAMPLE"})

    def test_model_of(self):
        self.assertEqual(lhm.model_of(["Nothing", "Example Board-CF"], self.KNOWN), "EXAMPLE_BOARD")
        self.assertEqual(lhm.model_of(["ROG EXAMPLE Z890"], self.KNOWN), "ROG_EXAMPLE")
        self.assertIsNone(lhm.model_of(["EXAMPLE BOARD 2", ""], self.KNOWN))


class Settings(unittest.TestCase):
    def test_the_board_in_the_middle_of_the_switches(self):
        read = lhm.Settings(support.SUPER_IO)
        shown = read("IT8689E", "Gigabyte", "EXAMPLE_BOARD")
        self.assertEqual(shown["voltage", 2], lhm.Shown("+12V", 6.0, False))
        self.assertEqual({k: v.name for k, v in shown.items() if k[0] == "fan"}, {("fan", 0): "CPU Fan", ("fan", 1): "System Fan #1"})
        self.assertEqual(shown, read("IT8689E", "Gigabyte", "OTHER_BOARD"))

    def test_boards_it_does_not_know(self):
        read = lhm.Settings(support.SUPER_IO)
        for maker, model in (("Gigabyte", "-"), ("ASUS", "EXAMPLE_BOARD")):
            shown = read("IT8689E", maker, model)
            self.assertEqual(shown["voltage", 3], lhm.Shown("Voltage #4", 1.0, True))
            self.assertNotIn(("fan", 0), shown)

    def test_factors(self):
        text = '''v.Add(new Voltage("A", 0, 10, 2)); v.Add(new Voltage("B", 1, ri: 4, rf: 1)); v.Add(new Voltage("C", 2, 1.5f, 1, 0, true)); v.Add(new Voltage("D", 3, true));'''
        self.assertEqual(settings(text), {("voltage", 0): ("A", 6.0, False), ("voltage", 1): ("B", 5.0, False), ("voltage", 2): ("C", 2.5, True), ("voltage", 3): ("D", 1.0, True)})

    def test_conditions(self):
        text = '''if (model is Model.A or Model.B) f.Add(new Fan("Yes", 0)); else f.Add(new Fan("No", 0));
                  if (model != Model.A) { f.Add(new Fan("Other", 1)); }
                  if (superIO.Chip == Chip.NCT6799D && model is not (Model.B or Model.C)) f.Add(new Fan("Both", 2));
                  if (index != 0) f.Add(new Fan("Second chip", 3));'''
        names = {b: sorted(x[0] for x in settings(text, model=b).values()) for b in "ABC"}
        self.assertEqual(names, {"A": ["Both", "Yes"], "B": ["Other", "Yes"], "C": ["No", "Other"]})
        self.assertIn(("Second chip", 1.0, False), settings(text, index=1).values())

    def test_goto_default(self):
        text = '''switch (model)
                  {
                      case Model.A:
                          if (index != 0) // second chip
                              goto default;

                          f.Add(new Fan("First chip", 0));
                          break;
                      default:
                          f.Add(new Fan("Fan #1", 0));
                          break;
                  }'''
        self.assertEqual([settings(text, index=n)["fan", 0][0] for n in (0, 1)], ["First chip", "Fan #1"])

    def test_a_name_that_depends_on_the_board(self):
        text = '''string[] fans = model switch { Model.A or Model.B => ["CPU Fan", null, "Pump Fan"], _ => ["Fan"] };
                  string word = model switch { Model.B => "Chipset", _ => "PCH" };
                  for (int i = 0; i < fans.Length; i++) f.Add(new Fan(fans[i], i));
                  t.Add(new Temperature(word, 1));'''
        self.assertEqual({k: v[0] for k, v in settings(text).items()}, {("fan", 0): "CPU Fan", ("fan", 2): "Pump Fan", ("temperature", 1): "PCH"})
        self.assertEqual(settings(text, model="B")["temperature", 1][0], "Chipset")
        self.assertEqual(settings(text, model="C")["fan", 0][0], "Fan")

    def test_places_that_the_program_looks_up(self):
        text = '''AddNuvotonTemperature(superIO, t, "CPU", NuvotonTemperature.CPUTIN); AddNuvotonTemperature(superIO, t, "T Sensor", NuvotonTemperature.TSENSOR);
                  t.Add(new Temperature("PCH", GetNuvotonPchIndex(superIO)));'''
        self.assertEqual({k[1]: v[0] for k, v in settings(text).items()}, {1: "CPU", "TSENSOR": "T Sensor", "pch": "PCH"})

    def test_a_method_that_tries_to_find_the_board(self):
        more = '''
    private static bool TryGetNames(Model model, IList<Fan> f)
    {
        switch (model)
        {
            case Model.A:
                f.Add(new Fan("Found", 0));
                return true;
            default:
                return false;
        }
    }
'''
        text = 'if (TryGetNames(model, f)) return; f.Add(new Fan("Not found", 0));'
        self.assertEqual(settings(text, more=more)["fan", 0][0], "Found")
        self.assertEqual(settings(text, model="B", more=more)["fan", 0][0], "Not found")

    def test_names_with_signs_that_mean_something_in_the_language(self):
        self.assertEqual(settings('/* v.Add(new Voltage("no", 1)); */ v.Add(new Voltage("+12V {a; b}, (c)", 0)); // v.Add(new Voltage("no", 2));\n'),
                         {("voltage", 0): ("+12V {a; b}, (c)", 1.0, False)})


if __name__ == "__main__":
    unittest.main()
