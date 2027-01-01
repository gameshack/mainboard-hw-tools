# Check sensor names against the board's BIOS

LibreHardwareMonitor (LHM) needs to know for every board what its sensor chip measures on which input. This script reads that from the board's own BIOS and compares it with the names in LHM. It covers these boards:

| Maker | Boards | Names in LibreHardwareMonitor |
|---|---|---|
| Gigabyte | 1,012 | in master since [#2718](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/pull/2718) |
| MSI | 640 | branch [msi-board-names](https://github.com/gameshack/LibreHardwareMonitor/tree/msi-board-names) |
| ASUS | 830 | branch [asus-board-names](https://github.com/gameshack/LibreHardwareMonitor/tree/asus-board-names) |
| ASRock | 403 | branch [asrock-board-names](https://github.com/gameshack/LibreHardwareMonitor/tree/asrock-board-names) |
| NZXT | 10 | branch [nzxt-board-names](https://github.com/gameshack/LibreHardwareMonitor/tree/nzxt-board-names) |
| Sapphire | 26 | 21 of them in master since [#2753](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/pull/2753). Corrected fan names and five more boards: branch [sapphire-fans](https://github.com/gameshack/LibreHardwareMonitor/tree/sapphire-fans) |
| Maxsun | 17 | branch [maxsun-board-names](https://github.com/gameshack/LibreHardwareMonitor/tree/maxsun-board-names) |

For 204 more ASRock boards there is no BIOS file at hand. Their names come from ASRock's own program, see [below](#asrocks-own-program).

Some boards go by two names and are counted twice, so the numbers are a little higher than in the pull requests. For Gigabyte, each revision with its own BIOS file counts.

## Check a BIOS file
Download a BIOS from the board's support page, then:

```
python check.py 7E40v1AB.zip --branch msi-board-names
```

The zip as downloaded is enough. The script finds the board's name in the BIOS, and any BIOS version works. It prints the BIOS's names next to LHM's:

```
                  BIOS                          LibreHardwareMonitor
voltage        0  System 12V         x 12       +12V                  x 12    same
voltage        1  System 5V          x 5        +5V                   x 5     same
temperature    0  CPU Core                      CPU Core                      same
temperature    1  System                        System                        same
fan            0  CPU Fan 1                     CPU Fan                       same
fan            1  PUMP_SYS Fan 1                Pump Fan                      same
control        0  CPU Fan 1                     CPU Fan                       same
control        1  PUMP_SYS Fan 1                Pump Fan                      same
...
Result: no differences
```

`--branch` is only needed for names that aren't in LHM's master yet, see the table above.

You need Python 3.9 or newer. For ASRock, NZXT, Sapphire and Maxsun also run `pip install capstone` (a disassembler), because their BIOS has no table, only code. Gigabyte's voltage factors need it too. Without it, only the names of Gigabyte boards are compared. The script reads the file in memory. It doesn't run or install anything from it.

## Other ways
| Command | What it does |
|---|---|
| `python check.py "Z790 AORUS XTREME"` | downloads that board's BIOS from the maker's server first |
| `python check.py --random 3 --maker ASUS --branch asus-board-names` | the same for three ASUS boards by chance |
| `python check.py FILE` | compares with LHM as it is today. For a board that LHM doesn't know, it shows what LHM displays now |
| `python check.py FILE --board "B660M Pro RS"` | gives the board's name. Many ASRock BIOS files don't have it |
| `python check.py FILE --lhm DIR` | compares with a local checkout of LHM |
| `python check.py --tables --lhm DIR` | compares the tables in [inputs/](inputs) with that checkout: all boards in a second, without any BIOS file. Useful after a change in SuperIOHardware.cs. Without `--lhm` it takes LHM's master |

## More views
| Option | What you see |
|---|---|
| none, or `--show compare` | the BIOS's names next to LHM's, as above |
| `--show names` | everything the script read, as the BIOS writes it, next to the same name as LHM writes it: `PREM_VDDCR_SOC` is "Auxiliary SoC" there. LHM's source code isn't needed for this |
| `--show pages` | the names on the BIOS's text page next to those on its graphical page |
| `--show all` | all three |
| `--only-differences` | with any of these: leaves out the lines where both sides are the same |

```
python check.py "B360M Pro4(4.20)ROM.zip" --show pages

                  text page                     graphical page
fan            0  CPU Fan 2                     CHA_FAN3                      DIFFERENT
fan            1  CPU Fan 1                     CPU_FAN1                      same
fan            3  Chassis Fan 1                 CHA_FAN1                      same
fan            4  Chassis Fan 2                 CHA_FAN2                      same
```

## Two pages with sensors
Many BIOSes show the sensors in two places: on a **text page**, the classic list in the advanced menus, and on a **graphical page**, the overview with dials and pictures that many makers call "EZ Mode". The names can come from two different lists then, and sometimes the lists don't agree:

| On both pages | Gigabyte | ASRock | NZXT | Sapphire | Maxsun |
|---|---|---|---|---|---|
| boards compared | 973 | 295 | 7 | 22 | 12 |
| same name | 11,730 | 1,362 | 45 | 170 | 42 |
| different names | 21 | 12 | 0 | 44 | 11 |
| input only on the text page, or in the table | 4,554 | 0 | 5 | 16 | 9 |
| input only on the graphical page | 0 | 17 | 0 | 50 | 87 |

- All boards: [inputs/pages.csv](inputs/pages.csv). For ASRock and NZXT only the fans are compared, the script doesn't read the other sensors of their graphical page. On the remaining boards it finds no fan speeds there. On many of them the page only has the fan curves ("FAN-Tastic Tuning").
- **ASRock, NZXT, Sapphire, Maxsun:** each page is a program of its own, with its own list of names.
- **Gigabyte:** the names for LHM are from the sensor table, which serves all pages. The graphical page has a page per fan and an overview, with texts of their own, and the script compares those with the table. The differences: the chipset's fan is SYS_FAN3 in the table and PCH_FAN on the page (X570, TRX40; LHM has "PCH Fan"), SYS_FAN2A is called SYS_FAN2 on the page of the Z690 UD and B660 DS3H boards, and one voltage on the X299 AORUS Gaming.
- **Neither page is always right, but the [fan settings](#fan-outputs) tell.** On Sapphire's AM5 boards they fit the graphical page, and so does the number of headers. On ten ASRock boards with an Intel 300 series chipset (such as the B360M Pro4) they fit the text page. The manuals of the [B360M Pro4](https://www.manualslib.es/manual/648318/Asrock-B360M-Pro4.html) and the [H310CM boards](https://www.mediaexpert.pl/products/files/19/1905607/ASROCK_H310CM-HDV.pdf) agree: there is no header CHA_FAN3.
- On the Z690 Taichi and Z790 Taichi Lite the script mixes up the fans of the second chip on the text page. Their graphical page and their fan settings have the same names as LHM.
- On Maxsun's MS-eSport B860M WIFI and MS-H810M ECO X2 nobody adapted the text page to the board, so the script takes the names from the graphical one.
- **ASUS:** both pages ask the same table, so there can't be a difference. **MSI:** both pages ask the same module, and the graphical one only has general names like "SYS Fan Speed". The script checks this in the file.

## Fan outputs
A header has an input for its speed and an output that controls the fan. They don't always have the same number: on most X99 boards from ASRock CHA_FAN3 has input 2 and output 4. If LHM gives the output another name, a fan program changes the wrong fan. Where the script gets the output from:

| Maker | Source |
|---|---|
| ASRock, NZXT | the BIOS's fan settings. "CPU Fan 1 Setting" has a fixed place in the BIOS's variables, and a small program in the BIOS writes the curve to the chip when the computer starts. The script follows that program with a pretended chip, changes one fan's setting, and sees which output changes. This works on 399 of 403 ASRock boards and on all 10 from NZXT |
| Sapphire, Maxsun | the same kind of program in the BIOS: it says which outputs are used |
| MSI | the table with the names also has the outputs |
| ASUS | a list of outputs in the BIOS. It leaves out most pump headers, and boards with an ITE chip don't have it |
| Gigabyte | not compared, the table doesn't say it. In Gigabyte Control Center's own list, every output has the same header as in LHM |

Your PC doesn't run any of the BIOS's code for this, and your chip isn't touched: the script goes through the instructions one by one and pretends to be the chip.

## ASRock's own program
ASRock Motherboard Utility has a file for each board, with the names and inputs it shows, in its folder `_Conf`. The script reads these files too. The board's name isn't in them, so please give it:

```
python check.py Z690PGVEL.xml --board "Z690 PG Velocita" --branch asrock-board-names
```

- All 204 boards: [inputs/asrock-program.csv](inputs/asrock-program.csv).
- 206 boards are in both, the program and a BIOS. 1,677 voltages have the same input and factor in both, 28 don't. 426 temperatures are the same, 6 aren't.
- On 19 boards the program shows more than the BIOS page (for example Vcore and the CPU temperature of the Z790 Riptide WiFi). LHM has these too, and in the tables they are "not in the BIOS".
- Some boards have a second chip next to an NCT679x (Z390 Taichi, Z490 Taichi, the Velocita boards). The BIOS shows its fans only on the graphical page and its voltages not at all. The program has both, but not for the Z390 boards.

## Look it up without running anything
- [inputs/](inputs) has the result for every input of every board, one table per commit of the pull requests. ASRock's program has a table of its own.
- [boards.csv](boards.csv) lists the 2,748 BIOS files with their download links and SHA-256. The makers remove old versions after a while, so some links will stop working. Maxsun's server refuses scripts, and the one with the BIOS of Sapphire's NITRO+ B650I WIFI asks them to stay away. Please open those links in a browser.

## Result for all boards
| Result | Gigabyte | MSI | ASUS | ASRock | NZXT | Sapphire | Maxsun | Meaning |
|---|---|---|---|---|---|---|---|---|
| same | 16,850 | 12,510 | 13,056 | 7,503 | 238 | 415 | 277 | LHM's name and factor are those of the BIOS |
| supply inside the chip | 2,290 | 3,091 | 2,480 | 1,107 | 24 | 74 | 24 | 3.3 V standby, battery and others. They are the same on every board, and the BIOS doesn't show them. On ASUS boards also Vcore, if the table doesn't have it |
| two names for one input | 0 | 47 | 0 | 22 | 0 | 1 | 0 | the BIOS shows the same input twice, or has one setting for two headers. LHM has one of the names or both |
| not on this chip | 0 | 982 | 2,368 | 0 | 0 | 0 | 0 | the BIOS reads it from the embedded controller, a DIMM, the CPU, the chipset or a further chip |
| LHM can't read it | 60 | 0 | 97 | 166 | 15 | 21 | 11 | the register isn't in LHM's list for the chip, or the BIOS passes on another sensor without saying which |
| not in the BIOS | 3 | 24 | 292 | 102 | 1 | 2 | 7 | mostly fan outputs: the BIOS has no setting for the header or doesn't list its output, as on ASUS's ITE boards. LHM has the name of the fan input with the same number there. On Maxsun boards it is the CPU's own temperature, which LHM shows on every board with this chip |
| header without a speed | 0 | 0 | 0 | 14 | 0 | 0 | 0 | the BIOS has a fan setting for it, but its monitor page doesn't show the header. Some pages have the settings of two boards |
| on purpose | 160 | 7 | 0 | 2 | 0 | 0 | 0 | the reason is in the table of the board, see also below |
| **different, missing** | **0** | **0** | **0** | **0** | **0** | **0** | **0** | |

"On purpose" are mostly these Gigabyte boards, where the table and other parts of the BIOS disagree:

| BIOS table | LHM | Why |
|---|---|---|
| DRAM Voltage | CPU System Agent | LGA1851: Setup shows CPU VCCSA on all 77 boards, and no DRAM voltage. Gigabyte Control Center does too |
| DRAM Voltage | VCCFAFIVRA | W790 AI TOP: Setup and Gigabyte Control Center |
| SYS_FAN3, SYS_FAN2 | PCH Fan | X570 and TRX40: Setup calls this header PCH_FAN. It is the chipset fan |
| CPU VRIN | CPU System Agent | 100 series: these CPUs have no VRIN, and four owners' boards read 1.07 to 1.31 V |
| CPU Vcore | CPU VRIN | X299: Gigabyte Control Center has VRIN for all CPUs but two, and an owner's i9-7980XE reads 1.79 V |

**Not covered here:**
- 101 older ASUS boards (100 to 300 series, X299, X399). Their BIOS has no table, and the code behind the monitor page needs a larger emulator than this script has.
- Maxsun's other boards. There is no file at hand, because the server refuses scripts. `check.py FILE` may still work for them.
- Sapphire's B450M-E. The text page of its BIOS still has the names of another board. The graphical page has the same inputs as the A520M-E, but it is too different from the newer ones for this script.

**Sapphire:** the names are from the [graphical page](#two-pages-with-sensors), if the script can read it. [sapphire.py](sapphire.py) has the details. Two boards report other names than on the box: 7D771 is the NITRO+ B650I WIFI, 7D752 the NITRO+ B550I.

**What this can't show:** that a header or a voltage is really wired as the BIOS says. Only a reading on the board does.

## How it works
| File | Content |
|---|---|
| [bios.py](bios.py) | takes the BIOS image apart ([lzhuf.py](lzhuf.py) unpacks the older compression) |
| [gigabyte.py](gigabyte.py), [msi.py](msi.py), [asus.py](asus.py), [asrock.py](asrock.py), [sapphire.py](sapphire.py), [maxsun.py](maxsun.py) | one reader per maker. The top of each file says where that maker's BIOS keeps names, inputs and factors. NZXT's boards have ASRock's BIOS |
| [asrock_ui.py](asrock_ui.py) | the fans on ASRock's and NZXT's graphical page |
| [asrock_outputs.py](asrock_outputs.py) | which output each of their fan settings controls |
| [asrock_tool.py](asrock_tool.py) | the board files of ASRock's program |
| [ami.py](ami.py) | the monitor page that Sapphire and Maxsun share |
| [maxsun_ui.py](maxsun_ui.py) | the BIOS interface of Maxsun's newer boards, which reads the chip itself |
| [x86.py](x86.py) | follows the code of ASRock's, Sapphire's and Maxsun's BIOS step by step, against a pretended chip |
| [lhm.py](lhm.py) | reads LHM's source code: walks through the switches in SuperIOHardware.cs the way the program does |
| [check.py](check.py) | compares both |
