# SPDX-License-Identifier: MPL-2.0
"""ASRock's own program (ASRock Motherboard Utility, before that A-Tuning) has one XML file per board in its folder _Conf, for example Z690PGVEL.xml.
It says which input of which chip has which name, so it also covers boards whose BIOS isn't at hand. The board's name isn't in the file: --board gives it.

- HardwareMonitor: the names on the program's page, each with an item such as SIO5_V or MB_TEMP
- SioHwmSetting: where these items are. Bank and Reg on an NCT679x (bank 4, register 80 is what the BIOS calls 480), Index on an NCT6683D or NCT6686D
- GUIFanControl: the fans, with their chip
SioPort="0x4E" is a second chip. Items inside XML comments are switched off."""
import re

import asrock
from asrock import Sensor

FANS_679X = {1: 0, 2: 1, 7: 2, 5: 3, 3: 4, 8: 5, 4: 6}              # FANn of the program: number in LibreHardwareMonitor
FANS_668X = {1: 0, 2: 1, 3: 2, 8: 3, 5: 4, 7: 5, 4: 6, 6: 7}
LABELS = {"AIO PUMP FAN": "AIO_PUMP", "W PUMP FAN": "W_PUMP", "WATER PUMP FAN": "Water Pump", "SB FAN 1": "SB_FAN1", "SB FAN": "SB_FAN1", "VRM FAN": "VRM Fan 1",
          "VR FAN 1": "VRM Fan 1", "OPT CPUFAN": "CPU Optional Fan", "CPU OPT FAN": "CPU Optional Fan", "CPU OPTIONAL FAN": "CPU Optional Fan", "PWM FAN": "PWM Fan",
          "CHASSIS FAN 2 FAN3": "Chassis Fan 2", "MOS FAN": "MOS Fan 1", "VRM FAN 1": "VRM Fan 1"}
VOLTAGES = {"+5.0V": "+ 5.00V", "+3.3V": "+ 3.30V", "Vcore": "CPU Vcore", "+0.82 PCH": "+0.82V PCH", "+1.05 PCH": "+1.05V PCH", "+1.05 PROC": "+1.05V PROC",
            "+1.05 ALW": "+1.05V_ALW", "System Agent": "VCCSA", "VDD CPU": "VDD_CPU", "VDD MISC": "VDD_MISC", "VDDCR SOC": "VDDCR_SOC", "CPU VDDCR SOC": "CPU VDDCR_SOC",
            "PREM VDDCR SOC": "PREM_VDDCR_SOC", "PCH +1.0V": "PCH +1.0"}


def number(text):
    text = (text or "").strip()
    try:
        return float(int(text, 16)) if text.lower().startswith("0x") else float(text)
    except ValueError:
        return None


def items(text, part=""):
    """[(attributes, label)] of the items in one part of the file"""
    if part:
        text = text[max(0, text.find("<" + part)):max(0, text.find("</" + part + ">"))]
    return [(dict(re.findall(r'(\w+)="([^"]*)"', a)), " ".join((label or "").split())) for a, label in re.findall(r"<Item\b([^>]*?)(?:/>|>([^<]*)</Item>)", text)]


def fan_name(label):
    label = re.sub(r"^STR_FANTUNING_", "", label.upper()).replace("_", " ")
    label = re.sub(r"(CHASSIS|CPU|MOS|SB|VRM|VR)\s?FAN\s?(\d)", r"\1 FAN \2", re.sub(r"\s*SPEED$", "", label)).strip()
    found = re.fullmatch(r"(CHASSIS|CPU|MOS) FAN (\d)", label)
    return f"{'Chassis' if found[1] == 'CHASSIS' else found[1]} Fan {found[2]}" if found else LABELS.get(label, label)


def read(text):
    """{chip: [Sensor]}, the second NCT55xx of a board as "second NCT55xx\""""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    page = [(a, label) for a, label in items(text, "HardwareMonitor") if a.get("Enable") == "1"]
    control = [a for a, _ in items(text, "GUIFanControl") if a.get("Enable") == "1" and a.get("Name", "")[3:].isdigit()]
    where = {a["Name"]: a for a, _ in items(text, "SioHwmSetting") if a.get("Name", "").endswith("_V")}
    temperatures = {}
    for a, label in items(text):
        if label.endswith("_TEMP") and "Control" not in a and ("Reg" in a or "Index" in a):
            temperatures.setdefault(label, a)
    out = {}
    # a second NCT55xx next to an NCT668x is the only one of its kind, next to an NCT679x LibreHardwareMonitor tells them apart by their order
    alone = any(a.get("Interface") == "NCT6683D" and not a.get("SioPort") for a in control)

    def chip(a, is_668x):
        return "NCT6686D" if is_668x else "NCT5585D" if alone else "second NCT55xx" if a.get("SioPort", "").lower() == "0x4e" else "NCT679x"

    def add(a, is_668x, *sensor):
        sensors = out.setdefault(chip(a, is_668x), [])
        if sensor not in [tuple(s) for s in sensors]:
            sensors.append(Sensor(*sensor))

    for a in control:
        is_668x = a.get("Interface") == "NCT6683D"
        place = (FANS_668X if is_668x else FANS_679X).get(int(a["Name"][3:]))
        if place is not None and a.get("LANID"):
            add(a, is_668x, "fan", fan_name(a["LANID"]), place)
    for a, label in page:
        if a.get("Name") in where:
            i = where[a["Name"]]
            r1, r2, offset = number(i.get("R1")), number(i.get("R2")), number(i.get("Offset")) or 0
            name = re.sub(r"\s*(Volt\.|Voltage)$", "", label).replace("_", " ")
            name, factor = VOLTAGES.get(name, name), 1 + r1 / r2 if r1 is not None and r2 else None
            if "Index" in i:
                place, note = asrock.place_668x("voltage", [0x100 + int(number(i["Index"]))])
                add(i, True, "voltage", name, place, factor and factor * number(i["Multiplier1"]) / 16 * 1000 / number(i["Divisor"]), note)
            elif "Reg" in i:
                register = int(number(i["Reg"])) + (0x400 if number(i.get("Bank")) == 4 else 0x460)          # bank 0, register 20 is the older place of 480
                if offset == 0.05 and factor == 1:                  # the BIOS has the factor 1.05 there
                    factor = 1.05
                place, note = asrock.place_679x("voltage", name, [register], {}, False)
                if abs(offset) > 0.03 and factor != 1.05:
                    place, note = None, f"the program adds {offset * 1000:g} mV"
                add(i, False, "voltage", name, place, factor, note)
        elif a.get("Control") == "Temperature" and a.get("Name") in temperatures and a["Name"] != "GPU_TEMP":
            i, name = temperatures[a["Name"]], re.sub(r" (Temperature|Temp\.)$", "", label)
            if "Reg" not in i:
                place, note = asrock.place_668x("temperature", [0x100 + int(number(i["Index"]))])
            else:
                register, source = int(number(i.get("Bank")) or 0) << 8 | int(number(i["Reg"])), int(number(i.get("TempSource")) or 0xFF)
                selected = {asrock.SELECTED[register]: source} if register in asrock.SELECTED and source in asrock.NUMBERS else {}
                place, note = asrock.place_679x("temperature", name, [register], selected, register == 0x150)
                if name == "MOS" and source == 0x11:                # Mini-ITX: the BIOS of the Z790I Lightning WiFi has this input, but adds 20 degrees
                    place, note = None, "the program takes it from another source"
            add(i, "Reg" not in i, "temperature", name, place, None, note)
    return out
