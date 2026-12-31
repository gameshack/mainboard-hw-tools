#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""The tables in check-names/inputs/ against the commits of LibreHardwareMonitor that have these names. Needs the internet, but no BIOS file.

  python tests/against_lhm.py

When a branch gets merged or changes, its commit here moves along, and the tables too if a name is another one."""
import concurrent.futures
import sys

import support

import check
import lhm

COMMITS = {
    "Gigabyte": ("LibreHardwareMonitor", "422a150391eed28e88dd81d47653fe6a2cc5f568"),
    "MSI": ("gameshack", "6a1f25b18ef545accd5eefde368ea083c949cf6b"),
    "ASUS": ("gameshack", "a92441684ac5a7bc31cca03d13eeaa90b298064d"),
    "ASRock": ("gameshack", "7b2b0bff59f5f325442c412f7f1445ed406f557a"),
    "NZXT": ("gameshack", "53159ddfd33ebf6fa7dec146070d242041bc4627"),
    "Sapphire": ("gameshack", "2e63bfc55737a76d139048be8fbcc9aa5208b7d7"),
    "Maxsun": ("gameshack", "dbf870389afbbc4e2cf3f576d693078e095fe9c1"),
}


def source(maker, name):
    return check.get(check.SOURCE.format(*COMMITS[maker]) + check.FOLDER + name).decode("utf-8-sig")


def main():
    tables, good = check.published(support.CHECK + "/inputs"), True
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        files = {m: (pool.submit(source, m, "Identification.cs"), pool.submit(source, m, "SuperIOHardware.cs")) for m in COMMITS}
    for maker, (names, sensors) in files.items():
        found = check.by_tables({k: v for k, v in tables.items() if k[0] == maker}, lhm.models(names.result()), lhm.Settings(sensors.result()))
        good &= check.show_tables(found) and not any(lines is None or lines for lines in found.values())
    print("\nall as in the tables" if good else "\nthe tables and the source code don't fit together")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
