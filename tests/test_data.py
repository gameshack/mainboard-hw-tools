# SPDX-License-Identifier: MPL-2.0
"""boards.csv, the tables in inputs/ and the numbers in the README fit together."""
import collections
import csv
import glob
import os
import re
import unittest

import support

import check

SERVERS = {"Gigabyte": "https://mb.download.gigabyte.com/FileList/BIOS/", "ASRock": "https://download.asrock.com/", "ASUS": "https://dlcdnets.asus.com/", "MSI": "https://download.msi.com/bos_exe/mb/",
           "NZXT": "https://cdn-g.nzxt.com/", "Sapphire": ("https://cdn.sapphiretech.", "https://media.cdn.sapphiretech.com.cn/"), "Maxsun": "https://download.maxsun.com.cn:8443/"}
# the lines of the README's result table and the results that belong to them
NOT_HERE = ("on the embedded controller", "in the DIMM", "in the CPU", "in the chipset", "on another chip", "on another chip or not linked to an input")
SAME, UNREADABLE = "same", "LHM can't read it"


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def line_of(result):
    result = re.split(":|, but ", result)[0]
    return "not on this chip" if result in NOT_HERE else "header without a speed" if result.startswith("output ") else SAME if result == "same, other words" else result if result in (
        "same", "supply inside the chip", "two names for one input", "not in the BIOS", "on purpose") else UNREADABLE


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.boards = read(os.path.join(support.CHECK, "boards.csv"))
        cls.tables = {p: read(p) for p in glob.glob(os.path.join(support.CHECK, "inputs", "*", "*.csv"))}
        with open(os.path.join(support.CHECK, "README.md"), encoding="utf-8") as f:
            cls.readme = f.read()

    def maker_of(self, path):
        return next(m for m in check.MAKERS if m.lower() == os.path.basename(os.path.dirname(path)))

    def row(self, start):
        line = next(x for x in self.readme.split("\n") if x.startswith(f"| {start} |"))
        return [x.strip().replace("*", "").replace(",", "") for x in line.strip("|").split("|")][1:]

    def test_links_and_checksums(self):
        for r in self.boards:
            self.assertRegex(r["SHA-256"], "^[0-9a-f]{64}$", r)
            self.assertTrue(r["Link"].startswith(SERVERS[r["Maker"]]), r)
            self.assertNotRegex(r["Link"], r"[\s<>\"]")
            self.assertEqual(r["Board"], r["Board"].strip())
        by_link = collections.defaultdict(set)
        for r in self.boards:
            by_link[r["Link"]].add(r["SHA-256"])
        self.assertEqual([link for link, sums in by_link.items() if len(sums) > 1], [])

    def test_every_board_has_a_table(self):
        listed = {(r["Maker"], r["Group"], r["Board"]) for r in self.boards}
        found = {(self.maker_of(p), os.path.basename(p)[:-4], r["Board"]) for p, rows in self.tables.items() for r in rows}
        self.assertEqual(sorted(listed ^ found), [])

    def test_rows(self):
        for path, rows in self.tables.items():
            for r in rows:
                self.assertIn(r["Kind"], ("voltage", "temperature", "fan", "control"), path)
                self.assertFalse(r["Result"].isupper() or r["Result"] == "only numbered", (path, r))
                self.assertTrue(r["Result"], (path, r))
                for factor in ("Factor", "Factor in LHM"):
                    self.assertRegex(r[factor], r"^(\d+(\.\d+)?)?$", (path, r))
                if r["Result"].startswith("same"):
                    self.assertTrue(r["Name in LHM"] and r["Name in the BIOS"] and r["Input"], (path, r))

    def test_the_numbers_of_boards_in_the_readme(self):
        for maker in check.MAKERS:
            rows = [r for r in self.boards if r["Maker"] == maker]
            count = len(rows) if maker == "Gigabyte" else len({r["Board"] for r in rows})        # Gigabyte: every revision with its own file
            self.assertEqual(self.row(maker)[0], str(count), maker)
        self.assertIn(f"lists the {len({r['Link'] for r in self.boards}):,} BIOS files", self.readme)
        program = {r["Board"] for r in read(os.path.join(support.CHECK, "inputs", "asrock-program.csv"))}
        self.assertIn(f"All {len(program)} boards: [inputs/asrock-program.csv]", self.readme)
        self.assertIn(f"For {len(program)} more ASRock boards", self.readme)

    def test_the_results_in_the_readme(self):
        counts = collections.Counter((line_of(r["Result"]), self.maker_of(p)) for p, rows in self.tables.items() for r in rows)
        makers = self.row("Result")[:-1]
        self.assertEqual(sorted(makers), sorted(check.MAKERS))
        for what in sorted({k for k, _ in counts}):
            self.assertEqual(self.row(what)[:-1], [str(counts[what, m]) for m in makers], what)

    def test_both_pages(self):
        rows = read(os.path.join(support.CHECK, "inputs", "pages.csv"))
        compared = {(r["Maker"], r["Board"], r["BIOS"]) for r in rows}
        self.assertLessEqual(compared, {(r["Maker"], r["Board"], r["BIOS"]) for r in self.boards})
        for r in rows:
            self.assertEqual(r["Result"].startswith("only "), not (r["Text page or sensor table"] and r["Graphical page"]), r)
        makers = self.row("On both pages")
        self.assertEqual(makers, list(check.BOTH_PAGES))
        self.assertEqual(self.row("boards compared"), [str(sum(r["Maker"] == m and (m, r["Board"], r["BIOS"]) in compared for r in self.boards)) for m in makers])
        for what, result in (("same name", "same"), ("different names", "DIFFERENT"), ("input only on the text page, or in the table", "only on the text page only in the sensor table"), ("input only on the graphical page", "only on the graphical page")):
            self.assertEqual(self.row(what), [str(sum(r["Maker"] == m and r["Result"] in result for r in rows)) for m in makers], what)

    def test_files_named_in_the_readmes_exist(self):
        for name in ("README.md", "check-names/README.md", "fan-pins/README.md"):
            with open(os.path.join(support.ROOT, name), encoding="utf-8") as f:
                for link in re.findall(r"\]\(([^)#:]+)\)", f.read()):
                    self.assertTrue(os.path.exists(os.path.join(support.ROOT, os.path.dirname(name), link)), (name, link))


if __name__ == "__main__":
    unittest.main()
