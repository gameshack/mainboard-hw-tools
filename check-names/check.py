#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Compares LibreHardwareMonitor's sensor names for a board with the names in the board's own BIOS.

  python check.py FILE                        a BIOS from the maker's website, any version: the zip as downloaded, or the file in it.
                                              The board's name is in the BIOS, nothing else is needed
  python check.py "MAG B860 TOMAHAWK WIFI"    downloads that board's BIOS from the maker's server
  python check.py --random 3                  the same for three boards by chance (--maker MSI: only of this maker)
  python check.py Z690PGVEL.xml --board "Z690 PG Velocita"
                                              the same with a file from the folder _Conf of ASRock's program (Motherboard Utility)
  python check.py --tables                    compares the tables in inputs/ with LibreHardwareMonitor's source code: all boards, no BIOS needed
  --board NAME                                the board's name, if the BIOS doesn't have it (many ASRock boards)
  --show names                                what the BIOS says, next to the same names in LibreHardwareMonitor's words
  --show pages                                the names on the BIOS's text page next to those on its graphical page
  --show all                                  both, and the comparison with LibreHardwareMonitor, which is what you get without --show
  --only-differences                          leaves out the lines where both sides are the same
  --branch NAME                               a branch of github.com/gameshack/LibreHardwareMonitor instead of LibreHardwareMonitor's master
  --lhm DIR                                   a local checkout of LibreHardwareMonitor instead

Needs Python 3.9 or newer, and for ASRock, NZXT, Sapphire, Maxsun and the voltage factors of Gigabyte the package capstone. Nothing from the BIOS is executed or
installed. The file is read in memory.

bios.py unpacks the image, one file per maker (msi.py) finds the names and inputs in it, lhm.py reads LibreHardwareMonitor's source code.
"""
import argparse
import collections
import concurrent.futures
import csv
import glob
import hashlib
import lzma
import os
import random
import re
import struct
import sys
import urllib.request
import zipfile

import asrock
import asrock_tool
import asus
import bios
import gigabyte
import lhm
import maxsun
import msi
import sapphire

MAKERS = {"Gigabyte": gigabyte, "ASUS": asus, "MSI": msi, "ASRock": asrock, "NZXT": asrock, "Sapphire": sapphire, "Maxsun": maxsun}
BOTH_PAGES = ("Gigabyte", "ASRock", "NZXT", "Sapphire", "Maxsun")   # makers whose graphical page has names of its own
HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = "https://raw.githubusercontent.com/{}/LibreHardwareMonitor/{}/"
FOLDER = "LibreHardwareMonitorLib/Hardware/Motherboard/"
VIEWS = ("names", "pages", "compare")
Line = collections.namedtuple("Line", "kind input bios factor lhm lhm_factor result")
Pair = collections.namedtuple("Pair", "kind input left right result")


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sensor-name-check/1.0"}), timeout=120) as r:
        return r.read()


def source(folder, branch, name):
    if folder:
        with open(os.path.join(folder, FOLDER, name), encoding="utf-8-sig") as f:
            return f.read()
    return get((SOURCE.format("gameshack", branch) if branch else SOURCE.format("LibreHardwareMonitor", "master")) + FOLDER + name).decode("utf-8-sig")


def read(blob):
    """(maker's module, board names, {chip: sensors}) of a BIOS file, or of a board file of ASRock's program."""
    if b"<SioHwmSetting" in blob:
        return asrock, [], asrock_tool.read(blob.decode("utf-8-sig", "replace"))
    mods = bios.modules(blob)
    for maker in MAKERS.values():
        chips = {chip: sensors for chip, sensors in maker.read(mods).items() if sensors}
        if chips:
            return maker, maker.board_names(mods), chips
    return None, sorted({n for maker in MAKERS.values() for n in maker.board_names(mods)}), {}


def names_by_file(path, rows):
    """Boards in boards.csv whose BIOS files are named like this one, whatever the version: Z690 Extreme(9.04)ROM.zip."""
    def start(name):
        return re.split(r"\(", os.path.basename(name).lower())[0] if "(" in name else os.path.basename(name).lower()
    return sorted({r["Board"] for r in rows if start(r["File"]) == start(path)})


def names_of(sensors):
    """{kind: names}. Some names depend on the others: Pump Fan is Pump Fan #1 if there is a second one."""
    names = {kind: [s.name for s in sensors if s.kind == kind] for kind in bios.KINDS}
    return {**names, "control": names["fan"]}                                   # and it stays #1 if #2 can't be controlled


def in_order(pairs):
    return sorted(pairs, key=lambda x: (bios.KINDS.index(x.kind), x.input is None, str(x.input).rjust(3)))


def in_both_words(maker, chip, sensors):
    """[Pair] of the names in the BIOS and the same names as LibreHardwareMonitor writes them."""
    names, out = names_of(sensors), []
    for s in sensors:
        want = maker.in_lhm(s.kind, s.name, names[s.kind], chip)
        factor = f"  x {number(s.factor)}" if s.factor and s.input is not None else ""
        out.append(Pair(s.kind, s.input, s.name + factor, want, s.note if s.input is None else "same" if want == s.name else "reworded"))
    return in_order(out)


def bare(name):
    """What is left to compare of a name: CPU Fan 1, CPU_FAN and CPU_FAN1 are the same header, and so are CPU Optional Fan, CPU Fan 2(M.2 Fan) and CPU_FAN2."""
    name = re.sub(r"\(.*\)|[^A-Z0-9+.]", "", name.upper())
    for long, short in (("CHASSIS", "CHA"), ("SYSTEM", "SYS"), ("PUMPFAN", "PUMP"), ("OPTIONAL", "OPT"), ("CPUOPTFAN", "CPUFAN2")):
        name = name.replace(long, short)
    return re.sub(r"(?<=FAN)1$", "", re.sub("^CPUOPT$", "CPUFAN2", name))


def first_side(maker):
    """Where the first list of names is from: Gigabyte's BIOS has them in a table for all pages."""
    return getattr(maker, "FIRST_SIDE", "text page")


def both_pages(maker, chip, text, drawn):
    """[Pair] of the names on the text page and on the graphical page."""
    here, kinds = collections.defaultdict(lambda: ([], [])), {s.kind for s in drawn}
    alike = getattr(maker, "one_thing", lambda kind, a, b: False)
    for side, sensors in enumerate((text, drawn)):
        for s in sensors:
            if s.kind in kinds and s.input is not None and s.name not in here[s.kind, s.input][side]:
                here[s.kind, s.input][side].append(s.name)
    out = []
    for (kind, place), (left, right) in here.items():
        said = [{bare(n) for n in names} | {maker.in_lhm(kind, n, names, chip).lower() for n in names} for names in (left, right)]
        if not right:
            result = f"only {'in' if 'table' in first_side(maker) else 'on'} the {first_side(maker)}"
        elif not left:
            result = "only on the graphical page"
        else:
            result = "same" if said[0] & said[1] or any(alike(kind, a, b) for a in left for b in right) else "DIFFERENT"
        out.append(Pair(kind, place, " / ".join(left), " / ".join(right), result))
    return in_order(out)


def compare(maker, chip, sensors, shown, board):
    """[Line]. shown is what lhm.Settings gives for this board."""
    built_in, supplies = maker.BUILT_IN.get(chip, {}), maker.SUPPLIES.get(chip, {})
    names = names_of(sensors)
    plain = getattr(maker, "plain", str)
    also = {}                                                                   # places by number: the one with the right name, otherwise the first
    for s in sensors:
        if s.kind == "temperature" and s.input in getattr(maker, "ALSO", {}) and (s.kind, s.input) not in shown:
            at = {x: plain(shown[s.kind, x].name.lower()) for x in maker.ALSO[s.input] if (s.kind, x) in shown}
            right = plain(maker.in_lhm(s.kind, s.name, names[s.kind], chip).lower())
            also.update({x: s.input for x in at if at[x] == (right if right in at.values() else next(iter(at.values())))})
    compared = getattr(maker, "COMPARED", bios.KINDS)
    shown = {(kind, also.get(place, place) if kind == "temperature" else place): found for (kind, place), found in shown.items() if kind in compared}
    here = collections.defaultdict(list)
    for s in sensors:
        here[s.kind, s.input].append(s)
    lines = []
    for s in sensors:
        want = maker.in_lhm(s.kind, s.name, names[s.kind], chip)
        found = shown.get((s.kind, s.input))
        factor = None
        if s.input is None:
            result = s.note
        elif not found or found.hidden:
            result = "MISSING"
        else:
            if s.kind == "voltage":
                factor = found.factor * built_in.get(s.input, 1)
            words = found.name.lower()
            others = {maker.in_lhm(o.kind, o.name, names[o.kind], chip).lower() for o in here[s.kind, s.input]}
            if re.fullmatch(r"(voltage|temperature|fan|sensor) #\d+", words):
                result = "only numbered"
            elif words == want.lower():
                result = "same"
            elif len(others) > 1 and (words in others or set(words.split(" / ")) <= others):
                result = "two names for one input"
            elif plain(words) == plain(want.lower()) or getattr(maker, "alike", lambda *a: False)(s.kind, want, words):
                result = "same, other words"
            else:
                result = "DIFFERENT"
            if factor and s.factor and result.startswith(("same", "two")) and abs(factor / s.factor - 1) > getattr(maker, "TOLERANCE", 0.02):
                result = "DIFFERENT FACTOR"
        if s.note and result.startswith("same"):
            result += f", but {s.note}"
        if (result.isupper() or result == "only numbered") and (why := getattr(maker, "on_purpose", lambda *a: "")(s, found, chip, board)):
            result = f"on purpose: {why}"
        lines.append(Line(s.kind, s.input, s.name, s.factor, found.name if found and not found.hidden else "", factor, result))
    for (kind, place), found in shown.items():
        if (kind, place) in here or found.hidden or re.fullmatch(r"(Voltage|Temperature|Fan) #\d+", found.name):
            continue
        why = getattr(maker, "explained", lambda *a: "")(kind, place, found, chip)
        lines.append(Line(kind, place, "", None, found.name, found.factor * built_in.get(place, 1) if kind == "voltage" else None,
                          "supply inside the chip" if kind == "voltage" and place in supplies else f"not in the BIOS: {why}" if why else "not in the BIOS"))
    return in_order(lines)


def number(x):
    return "" if x is None else f"{x:.3f}".rstrip("0").rstrip(".")


def differs(result):
    return not result.startswith(("same", "supply inside the chip"))


def show_pairs(pairs, left, right, only=False):
    """Prints two names per input. Returns the number of each result."""
    print(f"\n    {'':18}{left:30}{right}")
    for x in pairs:
        if differs(x.result) or not only:
            print(f"    {x.kind:12}{'' if x.input is None else x.input:>4}  {x.left:28.28}  {x.right:28.28}  {x.result}")
    return collections.Counter(x.result for x in pairs)


def show(lines, only=False):
    print(f"\n    {'':18}{'BIOS':30}{'LibreHardwareMonitor':30}")
    for x in lines:
        if only and not differs(x.result):
            continue
        left = f"{x.bios:18.18} {'x ' + number(x.factor) if x.factor and x.input is not None else '':9}"
        right = f"{x.lhm:21} {'x ' + number(x.lhm_factor) if x.lhm_factor else '':8}"
        print(f"    {x.kind:12}{'' if x.input is None else x.input:>4}  {left}  {right}{x.result}")
    counts = collections.Counter(x.result.split(":")[0] for x in lines)
    print("\n  " + "; ".join(f"{v} {k}" for k, v in counts.most_common()))
    return counts


def show_names(maker, chips, only):
    for chip, sensors in chips.items():
        print(f"\n  {chip}: what the BIOS says, and the same in LibreHardwareMonitor's words")
        pairs = in_both_words(maker, chip, sensors)
        print(f"\n  {show_pairs(pairs, 'BIOS', 'LibreHardwareMonitor', only)['reworded']} of {len(pairs)} names are reworded")


def pages_of(maker, blob):
    """{chip: [Pair]}, or why there is nothing to compare."""
    if b"<SioHwmSetting" in blob:
        return "This is a file of ASRock's program, not a BIOS."
    found = maker.pages(bios.modules(blob))
    return found if isinstance(found, str) else {chip: both_pages(maker, chip, *sides) for chip, sides in found.items()}


def show_pages(maker, blob, only):
    """Prints the names on both pages. False if they are different."""
    found = pages_of(maker, blob)
    if isinstance(found, str):
        print(f"\n  {found}")
        return True
    different = 0
    for chip, pairs in found.items():
        print(f"\n  {chip}: {first_side(maker)} and graphical page of the BIOS")
        counts = show_pairs(pairs, first_side(maker), "graphical page", only)
        print("\n  " + "; ".join(f"{v} {k}" for k, v in counts.most_common()))
        different += counts["DIFFERENT"]
    if different:
        print("  The BIOS alone doesn't say which page is right. The names printed on the board do, they are in its manual.")
    return not different


def check(blob, path, board, rows, models, settings, views=("compare",), only=False):
    """Prints the views for one BIOS. False if something is different or can't be read."""
    try:
        maker, names, chips = read(blob)
    except (struct.error, lzma.LZMAError, zipfile.BadZipFile, ValueError) as e:
        print(f"  the file can't be read: {e}")
        return False
    print(f"  board names in the BIOS: {', '.join(names) or 'none found'}")
    if board or not names and (board := names_by_file(path, rows)):
        names = board
        print(f"  taken as: {', '.join(names)}")
    if not chips:
        print("  no sensor table found. README.md says which boards have one.")
        return False
    good = True
    if "names" in views:
        show_names(maker, chips, only)
    if "pages" in views:
        good = show_pages(maker, blob, only)
    if "compare" not in views:
        return good
    if not names:
        print("  this BIOS doesn't have the board's name. Please give it: --board NAME")
        return False
    groups = []                                         # names that get the same settings are shown once
    for name in names:
        model = lhm.model_of([name], models)
        shown = {chip: settings_for(settings, maker, chip, name, model) for chip in chips}
        same = next((g for g in groups if g[1] == shown and bool(g[2]) == bool(model)), None)
        if same:
            same[0].append(name)
        else:
            groups.append(([name], shown, model))
    for group, shown, model in groups:
        if not model:
            print(f"\n  {', '.join(group)}: not in LibreHardwareMonitor. This is what it shows for boards it doesn't know:")
            for chip, sensors in chips.items():
                print(f"  {chip}")
                show(compare(maker, chip, sensors, shown[chip], group[0]), only)
            continue
        ours = any(r["Board"].lower() in {n.lower() for n in group} for r in rows)
        print(f"\n  {', '.join(group)}" + ("" if ours else " (LibreHardwareMonitor's settings for this board were not made from the BIOS)"))
        wrong = 0
        for chip, sensors in chips.items():
            print(f"  {chip}")
            wrong += sum(v for k, v in show(compare(maker, chip, sensors, shown[chip], group[0]), only).items() if k.isupper())
        print("  Result: " + (f"{wrong} differences" if wrong else "no differences"))
        good &= not wrong
    return good


def settings_for(settings, maker, chip, board, model):
    of = getattr(maker, "maker_of", lambda name: maker.MAKER)(board)
    chip = getattr(maker, "chip_of", lambda chip, board: chip)(chip, board)
    return settings(maker.LABELS.get(chip, chip), of.replace(" ", ""), model or "-", index=int(chip.startswith("second")))


def one_file(job):
    group, path = job
    with open(path, "rb") as f:
        blob = f.read()
    maker, names, chips = read(blob)
    return group, os.path.basename(path), hashlib.sha256(blob).hexdigest(), chips


def everything(rows, folder, models, settings, out, workers):
    """--folder: all boards from downloaded files; writes the tables that are in inputs/."""
    files = {}
    for r in rows:
        files.setdefault((r["Maker"], r["File"]), []).append(r)
    jobs = [((m, f), os.path.join(folder, m.lower(), f)) for m, f in files]
    counts, bad, tables = collections.Counter(), [], collections.defaultdict(list)
    with concurrent.futures.ProcessPoolExecutor(workers) as pool:
        for key, name, sha, chips in pool.map(one_file, jobs, chunksize=2):
            maker = MAKERS[key[0]]
            for row in files[key]:
                board, model = row["Board"], lhm.model_of([row["Board"]], models)
                if row["SHA-256"] and row["SHA-256"] != sha:
                    bad.append((board, name, "other file"))
                if not chips or not model:
                    bad.append((board, name, "no table" if not chips else "not in LibreHardwareMonitor"))
                    continue
                for chip, sensors in chips.items():
                    for x in compare(maker, chip, sensors, settings_for(settings, maker, chip, board, model), board):
                        counts[key[0], x.result.split(":")[0]] += 1
                        if x.result.isupper() or x.result == "only numbered":
                            bad.append((board, chip, name, *x))
                        tables[key[0], row["Group"]].append((board, row["BIOS"], chip, *x))
    for (maker, group), lines in tables.items():
        os.makedirs(os.path.join(out, maker.lower()), exist_ok=True)
        with open(os.path.join(out, maker.lower(), group + ".csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(("Board", "BIOS", "Chip", "Kind", "Input", "Name in the BIOS", "Factor", "Name in LHM", "Factor in LHM", "Result"))
            w.writerows((*x[:4], "" if x[4] is None else x[4], x[5], number(x[6]), x[7], number(x[8]), x[9]) for x in lines)
    return counts, bad


def pages_of_file(job):
    group, path = job
    with open(path, "rb") as f:
        return group, pages_of(MAKERS[group[0]], f.read())


def every_page(rows, folder, out, workers):
    """--folder with --show pages: writes inputs/pages.csv, both pages of all boards where the script can read both."""
    files, lines, counts = {}, [], collections.Counter()
    for r in rows:
        if r["Maker"] in BOTH_PAGES:
            files.setdefault((r["Maker"], r["File"]), []).append(r)
    with concurrent.futures.ProcessPoolExecutor(workers) as pool:
        for (maker, name), found in pool.map(pages_of_file, [((m, f), os.path.join(folder, m.lower(), f)) for m, f in files], chunksize=2):
            for row in files[maker, name]:
                counts[maker, found if isinstance(found, str) else "boards"] += 1
                for chip, pairs in () if isinstance(found, str) else found.items():
                    counts.update((maker, x.result) for x in pairs)
                    lines += [(maker, row["Board"], row["BIOS"], chip, x.kind, x.input, x.left, x.right, x.result) for x in pairs]
    with open(os.path.join(out, "pages.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(("Maker", "Board", "BIOS", "Chip", "Kind", "Input", "Text page or sensor table", "Graphical page", "Result"))
        w.writerows(lines)
    return counts


def published(folder):
    """{(maker, board, BIOS, chip): rows} of the tables in inputs/."""
    out = collections.defaultdict(list)
    for path in sorted(glob.glob(os.path.join(folder, "*", "*.csv"))) + sorted(glob.glob(os.path.join(folder, "*-program.csv"))):
        word = os.path.basename(path)[:-len("-program.csv")] if path.endswith("-program.csv") else os.path.basename(os.path.dirname(path))
        maker = next(m for m in MAKERS if m.lower() == word)
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                r.setdefault("Name in the BIOS", r.get("Name in the program"))
                out[maker, r["Board"], r.get("BIOS") or "program", r["Chip"]].append(r)
    return out


def sensor_of(row):
    """The BIOS's side of a row in inputs/, as the maker's module reads it from the BIOS."""
    place = row["Input"]
    note = row["Result"] if not place else (re.findall(", but (.*)", row["Result"]) or [""])[0]
    return bios.Sensor(row["Kind"], row["Name in the BIOS"], int(place) if place.isdigit() else place or None, float(row["Factor"]) if row["Factor"] else None, note)


def changes(rows, lines):
    """[(Line, name in the table)] where LibreHardwareMonitor shows something else than the table says."""
    def key(kind, place, name):
        return kind, "" if place is None else str(place), name
    before = {key(r["Kind"], r["Input"], r["Name in the BIOS"]): (r["Name in LHM"], r["Factor in LHM"]) for r in rows}
    out, seen = [], set()
    for x in lines:
        seen.add(key(x.kind, x.input, x.bios))
        was = before.get(key(x.kind, x.input, x.bios), ("", ""))
        if was != (x.lhm, number(x.lhm_factor)):
            out.append((x, was[0]))
    return out + [(Line(kind, place, name, None, "", None, "no longer there"), before[kind, place, name][0]) for kind, place, name in before if (kind, place, name) not in seen]


def wrong(line):
    return line.result.isupper() or line.result == "only numbered"


def by_tables(tables, models, settings):
    """{(maker, board): [(chip, Line, name in the table)]} with what is different; None if LibreHardwareMonitor doesn't know the board."""
    out = {}
    for (key, board, _, chip), rows in tables.items():
        maker, model = MAKERS[key], lhm.model_of([board], models)
        if not model:
            out[key, board] = None
            continue
        sensors = [sensor_of(r) for r in rows if r["Name in the BIOS"] or not r["Input"]]
        found = out.setdefault((key, board), [])
        found += [(chip, *x) for x in changes(rows, compare(maker, chip, sensors, settings_for(settings, maker, chip, board, model), board)) if (chip, *x) not in found]
    return out


def show_tables(found, most=20):
    """Prints the result of by_tables. True if no board has a wrong or missing name."""
    count = collections.Counter()
    for (maker, board), lines in found.items():
        count[maker, "not in LibreHardwareMonitor" if lines is None else "wrong or missing names" if any(wrong(x) for _, x, _ in lines) else
              "other names than in the tables, but right" if lines else "as in the tables"] += 1
    for maker in dict.fromkeys(m for m, _ in count):
        print(f"{maker + ':':10} " + ", ".join(f"{n} {what}" for (m, what), n in count.items() if m == maker))
    bad = {k: [x for x in v if wrong(x[1])] for k, v in found.items() if v and any(wrong(x) for _, x, _ in v)}
    for (maker, board), lines in list(bad.items())[:most]:
        print(f"\n{maker} {board}")
        for chip, x, was in lines:
            print(f"  {chip:12} {x.kind:12}{'' if x.input is None else x.input:>12}  {x.bios:28.28} {was or '-':24.24} now {x.lhm or 'nothing'}{' x ' + number(x.lhm_factor) if x.lhm_factor else ''}: {x.result}")
    if len(bad) > most:
        print(f"\nand {len(bad) - most} more boards")
    return not bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", nargs="*", metavar="FILE or BOARD")
    p.add_argument("--random", type=int, metavar="N")
    p.add_argument("--maker", choices=sorted(MAKERS))
    p.add_argument("--board", metavar="NAME", action="append")
    p.add_argument("--branch", metavar="NAME")
    p.add_argument("--lhm", metavar="DIR")
    p.add_argument("--tables", action="store_true")
    p.add_argument("--show", choices=(*VIEWS, "all"), default="compare")
    p.add_argument("--only-differences", action="store_true")
    p.add_argument("--folder", help=argparse.SUPPRESS)
    p.add_argument("--out", default=os.path.join(HERE, "inputs"), help=argparse.SUPPRESS)
    p.add_argument("--jobs", type=int, default=os.cpu_count(), help=argparse.SUPPRESS)
    a = p.parse_args()
    with open(os.path.join(HERE, "boards.csv"), encoding="utf-8", newline="") as f:
        boards = [r for r in csv.DictReader(f) if not a.maker or r["Maker"] == a.maker]
    if not (a.what or a.random or a.folder or a.tables):
        p.print_help()
        return 2
    views = VIEWS if a.show == "all" else (a.show,)
    if a.folder and a.show == "pages":
        print(*(f"{v:6} {k[0]}: {k[1]}" for k, v in sorted(every_page(boards, a.folder, a.out, a.jobs).items(), key=lambda x: (x[0][0], -x[1]))), sep="\n")
        return 0
    files = [w for w in a.what if os.path.isfile(w)]
    rows = random.sample(boards, a.random) if a.random else []
    for wanted in (w for w in a.what if w not in files):
        found = [r for r in boards if wanted.lower() in (r["Board"].lower(), re.sub(r" ?\(MS-\w+\)$", "", r["Board"]).lower())]
        if not found:
            close = sorted({r["Board"] for r in boards if wanted.lower() in r["Board"].lower()})
            sys.exit(f"{wanted} is neither a file nor a name in boards.csv." + (f" Similar names: {', '.join(close[:20])}" if close else ""))
        rows += found
    models = settings = None
    if "compare" in views or a.tables or a.folder:
        models, settings = lhm.models(source(a.lhm, a.branch, "Identification.cs")), lhm.Settings(source(a.lhm, a.branch, "SuperIOHardware.cs"))
    if a.tables:
        tables = {k: v for k, v in published(a.out).items() if not a.maker or k[0] == a.maker}
        return 0 if show_tables(by_tables(tables, models, settings)) else 1
    if a.folder:
        counts, bad = everything(boards, a.folder, models, settings, a.out, a.jobs)
        print(*(f"{v:6} {k[0]}: {k[1]}" for k, v in sorted(counts.items(), key=lambda x: (x[0][0], -x[1]))), f"{len(bad)} to look at", *bad[:60], sep="\n")
        return 0
    good = True
    for path in files:
        print(f"\n{path}")
        with open(path, "rb") as f:
            good &= check(f.read(), path, a.board, boards, models, settings, views, a.only_differences)
    for row in rows:
        print(f"\n{row['Board']}, BIOS {row['BIOS']}: {row['Link']}")
        if row["Link"].startswith(getattr(MAKERS[row["Maker"]], "BY_HAND", ())):
            print("  this server doesn't allow scripts. Please open the link in a browser, then: python check.py FILE")
            good = False
            continue
        try:
            blob = get(row["Link"])
        except OSError as e:
            print(f"  not downloaded: {e}. Any other version from the board's support page works too: python check.py FILE")
            good = False
            continue
        print("  SHA-256 as in boards.csv" if hashlib.sha256(blob).hexdigest() == row["SHA-256"] else "  not the file that boards.csv was made from (other SHA-256)")
        good &= check(blob, row["File"], [row["Board"]], boards, models, settings, views, a.only_differences)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
