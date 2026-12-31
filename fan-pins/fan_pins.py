#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Which pin of the chipset switches a fan header between voltage (DC) and PWM on a Gigabyte board, and how the BIOS's "Fan
Stop" works there, read from the board's own BIOS.

  python fan_pins.py FILE [FILE ...]     a BIOS from Gigabyte's website, any version: the zip as downloaded, or the file in it
  --json                                 one line of JSON per file

Needs Python 3.9 or newer and the packages capstone and unicorn. Two modules of the BIOS run in a CPU emulator, with made-up
settings and chips, and the tool notes what they do. Nothing of it runs on this PC, and no hardware is touched.

  1. The event handler (ThermalFanCtrSmm, on AM5 GeventSmmHandler) has a function "set header n to mode m". It runs for
     every n and m, on AMD also for every CPU family: that gives the pin of header n.
  2. Setup's options "<header> Control Mode" and "<header> Stop" are set one by one. On boards with one chip the handler
     reads them itself. On boards with two or three chips ThermalFanCtrlDxe writes them to the memory of the second chip's
     embedded controller (EC) at start, and the handler reads that.
  3. If the bits that are written aren't the bits that are read, the board has a bug, and the tool says so.
"""
import argparse
import collections
import json
import os
import re
import struct
import sys

sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "check-names"))
import bios  # noqa: E402
import gigabyte  # noqa: E402
import module  # noqa: E402
from emulator import STORES, Machine  # noqa: E402

SETUP, START = "Setup", "ThermalFanCtrlDxe"
HANDLERS = ("GeventSmmHandler", "ThermalFanCtrSmm")     # AM5 boards have both; the first one does the work there
MODES = ("Auto", "Voltage", "PWM")
MODE_READ = (*MODES, "none")
FAMILIES = {"800F": 0x800F00, "810F": 0x810F00, "860F": 0x860F00, "870F": 0x870F00, "A20F": 0xA20F00, "A50F": 0xA50F00}
HEADERS = range(13)

# the first chip's temperatures and limits; input 1 is hot, the others are between their limits
READINGS, HIGH, LOW = range(0x29, 0x2F), (0x40, 0x42, 0x44, 0xB4, 0xB6, 0xB8), (0x41, 0x43, 0x45, 0xB5, 0xB7, 0xB9)
HOT_CHIP = {1: 0x5F, 3: 0x5F, **{r: 60 if k == 1 else 30 for k, r in enumerate(READINGS)}, **dict.fromkeys(HIGH, 50), **dict.fromkeys(LOW, 10)}
# the EC's memory: (flags "stop this header", flags "it may run again", the bits that switch Fan Stop on). The last two are
# the third chip's headers, in the older and the newer layout
FLAGS = ((0x9E0, 0x9E2, 0x9E4), (0x9E1, 0x9E3, 0x9E5), (0xC0E, 0xC0F, 0xC10), (0xC18, 0xC19, 0xC1A))
MODE_BYTES = (0x9FA, 0x9FB, 0x9FC, 0xCF2, 0xCF3, 0xCF4)
MAILBOX = {0x28: 0x0A}                                  # BRAM: the EC asks for Fan Stop

FCH, CHIPSET = 0xFED81500, (0xFEC40000, 0xFEC30000)
# Intel's sideband ports with GPP_B: (address without the pad, offset of B0, bytes per pad)
SIDEBAND = {0x6E: (0x790, 16), 0xAF: (0x4C0, 8)}
# the GPIO line of GPP_B0 in Linux, by the ACPI device of the chipset's GPIOs (pinctrl-sunrisepoint, -cannonlake, -tigerlake,
# -alderlake, -meteorpoint)
GPP_B = {"INT3451": 24, "INT3450": 32, "INT34C6": 64, "INTC1056": 160, "INTC1085": 160, "INTC1084": 192}
FCH_DEVICE, CHIPSET_DEVICE = "AMDI0030", "AMDIF031"


# ---- the handler: header number -> pin
def _argument(ins, names):
    """What an instruction puts into a register, "0" for xor, None if it isn't one of the names."""
    parts = [p.strip() for p in ins.op_str.split(",", 1)]
    if parts[0] not in names:
        return None
    return "0" if ins.mnemonic == "xor" else parts[-1] if ins.mnemonic in ("mov", "lea", "movzx") else ins.mnemonic


def switches(functions):
    """[(caller, function)]: functions that one caller calls several times with different header numbers and a mode."""
    out = []
    for f in functions:
        calls = collections.defaultdict(list)
        for k, i in enumerate(f.ins):
            if i.mnemonic != "call" or not i.op_str.startswith("0x"):
                continue
            header = mode = None
            for j in reversed(f.ins[max(0, k - 9):k]):
                if j.mnemonic == "call":
                    break
                header = header or _argument(j, ("cl", "cx", "ecx", "rcx"))
                mode = mode or _argument(j, ("dl", "edx", "rdx"))
            calls[int(i.op_str, 16)].append((header or "", mode or ""))
        for target, args in calls.items():
            table = sum(bool(re.search(r"byte ptr \[r\w+ \+ r\w+\*4 \+ \d\]", h)) for h, _ in args) > 1
            numbers = any(h.isdigit() for h, _ in args) and len(args) > 2 and any(m and not m.startswith(("0x", "dword", "qword")) for _, m in args)
            if table or numbers:
                out.append((f.ins[0].address, target))
    return sorted(set(out))


def pad_name(address):
    """GPP_B number of a pad's sideband address, or the address (the C621)."""
    start, step = SIDEBAND.get(address >> 16 & 0xFF, (0, 0))
    return f"GPP_B{((address & 0xFFFF) - start) // step}" if step else f"pad at 0x{address:X}"


def read_pin(low, auto):
    """The pin from what the function did for Voltage and for Auto, or None. auto is {CPU family: writes}."""
    pads = {what for kind, what in low.calls if kind == "pad"}
    if len(pads) == 1:
        return f"GPP_B{pads.pop() & 0xFF}"              # LGA1851: the last byte is the number in the group
    released = {family: m.writes[-1] for family, m in auto.items() if m.writes}
    if released:
        address, value = next(iter(released.values()))
        if address >> 12 == FCH >> 12:
            by = {family: (a - FCH) // 4 for family, (a, _) in released.items()}
            return by if len(set(by.values())) > 1 else f"GPIO {(address - FCH) // 4}"
        if address & ~0xFFF in CHIPSET:                 # the direction register: the pin's bit is cleared
            cleared = ~value & 0xFFFFFFFF
            return f"0x{address & ~0xFFF:X} bit {cleared.bit_length() - 1}" if cleared and not cleared & cleared - 1 else None
    if low.writes and low.writes[-1][0] >> 24 in (0xE0, 0xFD, 0xFE):
        return pad_name(low.writes[-1][0])
    return None


def pins_of(img, functions, target):
    """{header number: pin} of a function "set header n to mode m"."""
    body = next((f for f in functions if f.ins and f.ins[0].address == target), None)
    skip = {i.address for i in body.ins if i.mnemonic == "call" and i.op_str.startswith("0x")} if body else set()

    def go(header, mode, family=0x870F00):
        m = Machine(img, family=family, chipset=0xFF)       # all pins are inputs, so a cleared bit shows
        m.skip = skip
        return m.run(target, header, mode)
    out = {}
    for n in HEADERS:
        auto = {"870F": go(n, 0)}
        if any(a >> 12 == FCH >> 12 for a, _ in auto["870F"].writes):
            auto = {name: go(n, 0, number) for name, number in FAMILIES.items()}
        if pin := read_pin(go(n, 1), auto):
            out[n] = pin
    return out


# ---- the options
def header_name(prompt):
    """"System FAN 5 PUMP Control Mode" -> "SYS_FAN5_PUMP": the names on the boards, whatever Setup calls them."""
    s = re.sub(r"\s*(Fan )?(Control Mode|Stop)$", "", prompt, flags=re.I).strip().upper()
    s = re.sub(r"^(\d)(ST|ND|RD|TH) SYSTEM( FAN)?$", r"SYS_FAN\1", s)
    s = re.sub(r"^(SYSTEM FAN |SYSTEM |SYS FAN|FAN(?=\d))", "SYS_FAN", s).replace(" ", "_")
    return {"CPU": "CPU_FAN", "CPU_": "CPU_FAN", "SYS_": "SYS_FAN1", "SYS_FAN": "SYS_FAN1", "PT_": "PT_FAN", "MOS_": "MOS_FAN", "PCH_": "PCH_FAN"}.get(s, s)


def questions(setup):
    """[(prompt, variable, offset)] of the options in the module Setup."""
    words, out = bios.texts(setup), []
    for hit in re.finditer(rb"(?=\x02\x0e[\x97\xa7\xb7\xc7])", setup):
        at = hit.start() - 3
        size = bios.u24(setup, at) if at >= 0 else 0
        stores = {}
        for kind, content, _ in (bios._statements(setup, at + 4, at + size) if 30 <= size <= len(setup) - at else None) or ():
            if kind == 0x24 and len(content) >= 20:                 # a variable: GUID, number, size, name
                stores[struct.unpack_from("<H", content, 16)[0]] = content[20:].split(b"\0")[0].decode("latin-1")
            elif kind == 0x26 and len(content) >= 26:               # the same with attributes
                stores[struct.unpack_from("<H", content)[0]] = content[24:].split(b"\0")[0].decode("latin-1")
            elif kind in (0x05, 0x06, 0x07) and len(content) >= 11:
                prompt, _, _, store, offset = struct.unpack_from("<5H", content)
                out.append((words.get(prompt, ""), stores.get(store), offset))
    return out


def options(found):
    """{variable: {"mode"|"stop": {offset: header}}} of Setup's options."""
    out = {s: {"mode": {}, "stop": {}} for s in STORES}
    for prompt, store, offset in found:
        kind = re.search(r"(Control Mode|Stop)$", prompt, re.I)
        if kind and store in out:
            out[store]["mode" if kind[1].lower() == "control mode" else "stop"].setdefault(offset, header_name(prompt))
    return out


# ---- the two ways of Fan Stop
def by_limits(img, caller, target, opts):
    """{header number: header} on boards where the handler reads Setup's options itself."""
    def go(store, change=()):
        settings = bytearray(b"\1" * 0x3000)            # every option 1: Voltage, Stop on, the hot input as source
        for offset, value in change:
            settings[offset] = value
        m = Machine(img, settings, chip=HOT_CHIP)
        m.watch = target
        m.run(caller)
        return m.switched if store is None or store in m.variables else [], m.variables
    before, asked = go(None)
    store = next((s for s in STORES if s in asked), None)
    if not store:
        return {}
    out = {}
    for offset, header in opts[store]["mode"].items():
        for n, _ in [x for x in go(store, [(offset, 2)])[0] if x not in before]:
            out[n] = header
    modes, stops = opts[store]["mode"], opts[store]["stop"]
    if modes:                                           # a second header on the same output has "Stop", but its mode isn't in Setup
        pwm = [(offset, 2) for offset in range(min(modes), max(modes) + 16) if offset not in stops]
        everything = go(store, pwm)[0]
        for offset, header in stops.items():
            for n, _ in [x for x in everything if x not in go(store, [*pwm, (offset, 0)])[0]]:
                out.setdefault(n, header if header not in out.values() else header + " (second)")
    return out


def handler_flags(img, caller, target):
    """({(enable byte, bit): header number}, {header number: (mode byte, lowest mode bit)}): which header a flag of the
    EC stops, and where the handler looks up its mode when it may run again. A header that is only in the first one
    never gets its mode back."""
    def go(ec):
        m = Machine(img, ec=ec, bram=MAILBOX)
        m.watch = target
        return m.run(caller).switched
    stops, restarts = {}, {}
    for stop, restart, enable in FLAGS:
        for bit in range(8):
            if switched := go({stop: 1 << bit}):
                stops[enable, bit] = switched[0][0]
            flag = {restart: 1 << bit}
            if before := go(flag):
                read = [(b, k) for b in MODE_BYTES for k in range(8) if go({**flag, b: 1 << k}) != before]
                restarts[before[0][0]] = read[0] if read else (None, None)
    return stops, restarts


def start_code(img, functions, opts):
    """(options, {(offset, value): EC bytes}) of ThermalFanCtrlDxe."""
    names = [s.encode("utf-16-le") + b"\0\0" for s in STORES]
    best = {}
    for f in functions:
        if not any(img.read(t, 34).startswith(tuple(names)) for i in f.ins if i.mnemonic == "lea" and (t := img.rip_target(i))):
            continue
        base = Machine(img).run(f.ins[0].address)
        store = next((s for s in STORES if s in base.variables), None)
        if not store:
            continue
        before, found = base.memory(), {}
        for kind, values in (("mode", (1, 2)), ("stop", (1,))):
            for offset in opts[store][kind]:
                for value in values:
                    m = Machine(img, bytes(offset) + bytes([value])).run(f.ins[0].address).memory()
                    found[offset, value] = {k: v & ~before.get(k, 0) for k, v in m.items() if v & ~before.get(k, 0)}
        if sum(map(bool, found.values())) > sum(map(bool, best.get("found", {}).values())):
            best = {"found": found, "opts": opts[store]}
    return best.get("opts"), best.get("found", {})


def same(header):
    """The Z590 AORUS MASTER has "SYS_FAN5 Control Mode" and "SYS_FAN5_PUMP Stop"."""
    return header.removesuffix("_PUMP")


def by_ec(flags, opts, written):
    """({header number: header}, {header: {mode set: mode read}}, [headers that never run in their mode again]) on boards
    where the EC decides."""
    stops, restarts = flags
    out, wrong = {}, collections.defaultdict(dict)
    for offset, header in opts["stop"].items():
        for byte, bits in written.get((offset, 1), {}).items():
            for bit in range(8):
                if bits >> bit & 1 and (byte, bit) in stops:
                    out[stops[byte, bit]] = header
    modes = {same(header): offset for offset, header in opts["mode"].items()}

    def in_field(n, offset, value):
        byte, shift = restarts[n]
        return written.get((offset, value), {}).get(byte, 0) >> shift & 3
    for n, header in out.items():
        if restarts.get(n, (None,))[0] is None or same(header) not in modes:
            continue
        read = {MODES[v]: in_field(n, modes[same(header)], v) for v in (1, 2)}
        if read != {"Voltage": 1, "PWM": 2}:
            wrong[header] = {k: MODE_READ[v] for k, v in read.items()}
        # another header's option that lands in this header's mode
        for kind, values in (("mode", (1, 2)), ("stop", (1,))):
            for offset, other in opts[kind].items():
                for v in values if kind == "stop" or same(other) != same(header) else ():
                    if extra := in_field(n, offset, v):
                        wrong[header][f"Auto and {other} " + ("Stop" if kind == "stop" else f"on {MODES[v]}")] = MODE_READ[extra]
    return out, dict(wrong), [header for n, header in out.items() if n not in restarts]


# ---- a BIOS file
def headers(handler, start, opts):
    """{"how", "pins", "read_as", "stays_on_voltage"} of the board, or {}."""
    img = module.Image(handler)
    functions, best = module.functions(img), {}
    for caller, target in switches(functions):
        wrong, lost = {}, []
        names, how = by_limits(img, caller, target, opts), "limits"
        if not names:
            flags = handler_flags(img, caller, target)
            if len(flags[0]) > 1:
                first = module.Image(start)
                used, written = start_code(first, module.functions(first), opts)
                if used:
                    (names, wrong, lost), how = by_ec(flags, used, written), "ec"
        if len(names) <= len(best.get("pins", ())):
            continue
        pins = pins_of(img, functions, target)
        found = {header: pins[n] for n, header in sorted(names.items(), key=lambda x: order(x[1])) if n in pins}
        if len(found) > len(best.get("pins", ())):
            best = {"how": how, "pins": found, **({"read_as": wrong} if wrong else {}), **({"stays_on_voltage": lost} if lost else {})}
    return best


def order(header):
    return not header.startswith("CPU"), header             # CPU_FAN and CPU_OPT first


def read(blob):
    """What the BIOS file says: board, how, pins, read_as, stays_on_voltage, linux. Without "how" the BIOS has no Fan Stop."""
    mods = bios.modules(blob, tables=True)
    by_name = {m.name: m.body for m in mods}
    out = {"board": " / ".join(sorted(gigabyte.board_names(mods))) or "unknown board"}
    if SETUP not in by_name or START not in by_name:
        return out
    opts = options(questions(by_name[SETUP]))
    if any(o["stop"] for o in opts.values()):
        out.update(next((found for h in HANDLERS if h in by_name and (found := headers(by_name[h], by_name[START], opts))), {}))
    tables = b"".join(m.body for m in mods if m.name in ("DSDT", "SSDT"))
    out["devices"] = [d for d in (*GPP_B, FCH_DEVICE, CHIPSET_DEVICE) if d.encode() in tables]
    return out


def line_of(pin, devices):
    """The GPIO line in Linux as text."""
    if isinstance(pin, str) and pin.startswith("GPP_B"):
        return next((str(GPP_B[d] + int(pin[5:])) + " of " + d for d in devices if d in GPP_B), "?")
    if isinstance(pin, dict) or pin.startswith("GPIO"):
        return "the same number, of " + FCH_DEVICE
    if " bit " in pin:
        return f"{pin.split()[-1]} of {CHIPSET_DEVICE}" if CHIPSET_DEVICE in devices else "no device in the BIOS"
    return "?"


def pin_text(pin):
    """"GPP_B3", or "GPIO 96 (800F, 810F), 68 (860F, A50F), 135 (870F, A20F)"."""
    if isinstance(pin, str):
        return pin
    by = collections.defaultdict(list)
    for family, n in pin.items():
        by[n].append(family)
    return "GPIO " + ", ".join(f"{n} ({', '.join(f)})" for n, f in by.items())


HOW = {"limits": "by the first chip's temperature limits", "ec": "by the second chip's embedded controller (EC)"}


def show(found):
    print(f"Board: {found['board']}")
    if "how" not in found:
        print("No Fan Stop found, so the pins can't be read this way.")
        return
    print(f"Fan Stop: {HOW[found['how']]}\n")
    rows = [("Header", "Pin", "GPIO line in Linux"), *((h, pin_text(p), line_of(p, found["devices"])) for h, p in found["pins"].items())]
    wide = [max(len(r[k]) for r in rows) for k in (0, 1)]
    for a, b, c in rows:
        print(f"{a:{wide[0]}}  {b:{wide[1]}}  {c}")
    if "read_as" in found:
        print("\nBug: the BIOS writes these modes to the wrong bits of the EC's memory. After a stop it finds:")
        for header, modes in found["read_as"].items():
            for setting, mode in modes.items():
                if setting != mode:
                    print(f"  {header} on {setting}: {mode if mode != 'none' else 'no valid mode'}")
    if "stays_on_voltage" in found:
        print(f"\nBug: after a stop these headers stay on voltage, whatever Setup says: {', '.join(found['stays_on_voltage'])}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", metavar="FILE")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    for n, path in enumerate(a.files):
        with open(path, "rb") as f:
            found = read(f.read())
        if a.json:
            print(json.dumps({"file": os.path.basename(path), **found}))
        else:
            print("\n" * bool(n), end="")
            show(found)


if __name__ == "__main__":
    main()
