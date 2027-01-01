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

## ASRock's own program
ASRock Motherboard Utility has a file for each board, with the names and inputs it shows, in its folder `_Conf`. The script reads these files too. The board's name isn't in them, so please give it:

```
python check.py Z690PGVEL.xml --board "Z690 PG Velocita" --branch asrock-board-names
```

- All 204 boards: [inputs/asrock-program.csv](inputs/asrock-program.csv).
- 206 boards are in both, the program and a BIOS. 1,677 voltages have the same input and factor in both, 28 don't. 426 temperatures are the same, 6 aren't.
- On 19 boards the program shows more than the BIOS page (for example Vcore and the CPU temperature of the Z790 Riptide WiFi). LHM has these too, and in the tables they are "not in the BIOS".
- Boards with a second chip of the same kind (Z490 Taichi, the Velocita boards) are complete only in the program: it says which chip a fan is on.

## Look it up without running anything
- [inputs/](inputs) has the result for every input of every board, one table per commit of the pull requests. ASRock's program has a table of its own.
- [boards.csv](boards.csv) lists the 2,748 BIOS files with their download links and SHA-256. The makers remove old versions after a while, so some links will stop working. Maxsun's server refuses scripts, and the one with the BIOS of Sapphire's NITRO+ B650I WIFI asks them to stay away. Please open those links in a browser.

## Result for all boards
| Result | Gigabyte | MSI | ASUS | ASRock | NZXT | Sapphire | Maxsun | Meaning |
|---|---|---|---|---|---|---|---|---|
| same | 16,850 | 12,510 | 12,777 | 5,591 | 168 | 415 | 277 | LHM's name and factor are those of the BIOS |
| supply inside the chip | 2,290 | 3,091 | 2,480 | 1,107 | 24 | 74 | 24 | 3.3 V standby, battery and others. They are the same on every board, and the BIOS doesn't show them. On ASUS boards also Vcore, if the table doesn't have it |
| two names for one input | 0 | 47 | 0 | 0 | 0 | 1 | 0 | the BIOS shows the same input twice, LHM has one of the names or both |
| not on this chip | 0 | 982 | 2,368 | 0 | 0 | 0 | 0 | the BIOS reads it from the embedded controller, a DIMM, the CPU, the chipset or a further chip |
| LHM can't read it | 60 | 0 | 97 | 166 | 15 | 21 | 11 | the register isn't in LHM's list for the chip, or the BIOS passes on another sensor without saying which |
| not in the BIOS | 3 | 24 | 571 | 1,852 | 71 | 2 | 7 | mostly fan outputs: ASRock's page and ASUS's ITE boards don't say which output belongs to a fan (Gigabyte's table doesn't either, there the outputs are left out). The output with the fan's number is listed. On Maxsun boards it is the CPU's own temperature, which LHM shows on every board with this chip |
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

**Sapphire:** the BIOS has a text page and a graphical page, and on the AM5 boards they disagree about the fans. The script uses the graphical page, because the fan settings agree with it and because it fits the headers on the boards. [sapphire.py](sapphire.py) has the details. Two boards report other names than on the box: 7D771 is the NITRO+ B650I WIFI, 7D752 the NITRO+ B550I.

**What this can't show:** that a header or a voltage is really wired as the BIOS says. Only a reading on the board does.

## How it works
| File | Content |
|---|---|
| [bios.py](bios.py) | takes the BIOS image apart ([lzhuf.py](lzhuf.py) unpacks the older compression) |
| [gigabyte.py](gigabyte.py), [msi.py](msi.py), [asus.py](asus.py), [asrock.py](asrock.py), [sapphire.py](sapphire.py), [maxsun.py](maxsun.py) | one reader per maker. The top of each file says where that maker's BIOS keeps names, inputs and factors. NZXT's boards have ASRock's BIOS |
| [asrock_tool.py](asrock_tool.py) | the board files of ASRock's program |
| [ami.py](ami.py) | the monitor page that Sapphire and Maxsun share |
| [maxsun_ui.py](maxsun_ui.py) | the BIOS interface of Maxsun's newer boards, which reads the chip itself |
| [x86.py](x86.py) | follows the code of ASRock's, Sapphire's and Maxsun's pages step by step, against a pretended chip |
| [lhm.py](lhm.py) | reads LHM's source code: walks through the switches in SuperIOHardware.cs the way the program does |
| [check.py](check.py) | compares both |
