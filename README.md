# Mainboard hardware tools

Small tools around the hardware monitoring of mainboards: which chip is on the board, which of its inputs carries which voltage, temperature or fan, and what the board calls it. Monitoring programs need this for every single board, and makers rarely document it.

| Folder | What it does | Access to your hardware |
|---|---|---|
| [check-names](check-names) | compares LibreHardwareMonitor's sensor names for a board with the names in the board's own BIOS. Knows Gigabyte, MSI, ASUS, ASRock, NZXT, Sapphire and Maxsun boards | none, it only reads files |
| [fan-pins](fan-pins) | says which chipset pin switches each fan header of a Gigabyte board between voltage and PWM, and how the BIOS stops the fans | none, it only reads files |

- Every tool has its own folder, and its README says whether it only reads files or also accesses a chip.
- There are no BIOS files or other software of the makers in here, only download links and checksums.
- Not affiliated with LibreHardwareMonitor or any of the makers.
- `python -m unittest discover -s tests` runs the tests. They use a small made-up BIOS and need no download.

If a board is wrong or missing, please open an issue with the board's name. A reading from the board itself (a screenshot of the BIOS's monitor page or a LibreHardwareMonitor report) beats everything these tools can find out.

License: [MPL-2.0](LICENSE)
