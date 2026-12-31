# Which pin switches a fan header between voltage and PWM

On Gigabyte boards the monitor chip doesn't decide whether a fan header works with voltage (DC) or PWM. A pin of the chipset does, one per header. The BIOS sets it at start from "Control Mode" in Setup, and "Fan Stop" switches it while the PC runs. This script reads from a board's own BIOS which pin belongs to which header.

It only works for a BIOS with Fan Stop (the options "CPU_FAN Stop" and so on in Setup), because it reads the pins from that code. Of 1,313 board revisions 945 have it, all of them with X299, X399, an AM4 or 300-series chipset, or newer.

## Use
Download a BIOS from the board's support page, any version, then:

```
pip install capstone unicorn
python fan_pins.py mb_bios_z790-aorus-master_f20.zip
```

```
Board: Z790 AORUS MASTER
Fan Stop: by the second chip's embedded controller (EC)

Header         Pin      GPIO line in Linux
CPU_FAN        GPP_B3   163 of INTC1056
CPU_OPT        GPP_B17  177 of INTC1056
SYS_FAN1       GPP_B4   164 of INTC1056
...
SYS_FAN8_PUMP  GPP_B1   161 of INTC1056

Bug: the BIOS writes these modes to the wrong bits of the EC's memory. After a stop it finds:
  CPU_FAN on PWM: Auto
  CPU_FAN on Auto and SYS_FAN8_PUMP Stop: PWM
  SYS_FAN5_PUMP on Voltage: Auto
...
Bug: after a stop these headers stay on voltage, whatever Setup says: SYS_FAN7_PUMP, SYS_FAN8_PUMP
```

`--json` prints one line per file instead. It takes a few seconds per file. The script needs the folder [check-names](../check-names) beside it, for unpacking the BIOS.

**It doesn't touch your hardware.** Two modules of the BIOS run in a CPU emulator ([unicorn](https://www.unicorn-engine.org/)), with made-up settings and chips, and the script notes which pin they switch.

## What the pin does
| Control Mode | Pin |
|---|---|
| Voltage | output, low |
| PWM | output, high |
| Auto | output, high for a moment, then an input |

| Pin | Boards |
|---|---|
| `GPP_B3` | Intel: number 3 in the chipset's group GPP_B |
| `GPIO 96 (800F, 810F), 68 (860F, A50F), ...` | AM4, X399, TRX40: a GPIO of the FCH. On AM4 it's a pin of the processor, so it depends on the processor's family (the numbers are CPUID's) |
| `0xFEC40000 bit 3` | AM5, TRX50: bit 3 of the chipset's GPIO registers at this address. Direction at +0x00, level at the pin at +0x04, output at +0x08 |

## Read a pin in Linux without changing it
| Boards | Where | Meaning |
|---|---|---|
| Intel | `/sys/kernel/debug/pinctrl/*/pins`: find the line `163:INTC1056:00`. Then come the pad's registers, and `LOCKED` if the BIOS locked it | first register: bit 8 set = input (Auto). Otherwise bit 0: 0 = voltage, 1 = PWM |
| AM4, X399, TRX40 | `/sys/kernel/debug/gpio`, last column | bit 23 clear = input (Auto). Otherwise bit 22: 0 = voltage, 1 = PWM |
| AM5 with two or three chips, TRX50 | `gpioget --as-is` on the chip AMDIF031 | the level at the pin |

**Don't use `gpioget` without `--as-is`:** it makes the pin an input, and that switches the header to Auto. The other AM5 boards have no device for these GPIOs in their BIOS, so Linux doesn't load a driver for them.

This part comes from the kernel's source code ([pinctrl-intel](https://github.com/torvalds/linux/blob/f69035c81d74357401522b7e4275fa6d7f482a85/drivers/pinctrl/intel/pinctrl-intel.c#L344-L393), [pinctrl-amd](https://github.com/torvalds/linux/blob/f69035c81d74357401522b7e4275fa6d7f482a85/drivers/pinctrl/pinctrl-amd.c#L384), [gpio-amdpt](https://github.com/torvalds/linux/blob/f69035c81d74357401522b7e4275fa6d7f482a85/drivers/gpio/gpio-amdpt.c#L128-L130)).

## How sure is this?
- Everything comes from the BIOS's code. No pin was measured on a board. If you can check one, please open an issue with the board and the reading.
- On boards with an LGA1851 socket the code only has pad numbers. That they are in GPP_B is a conclusion from the same numbers on older boards.
- On the C621 AORUS XTREME the group of the pads isn't known, so the script prints their addresses.
