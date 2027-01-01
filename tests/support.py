# SPDX-License-Identifier: MPL-2.0
"""What the tests share: a made-up BIOS, and a piece of source code like LibreHardwareMonitor's. Nothing in it comes from a maker's BIOS."""
import os
import struct
import sys
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(ROOT, "check-names")
FANS = os.path.join(ROOT, "fan-pins")
for folder in (FANS, CHECK):
    if folder not in sys.path:
        sys.path.insert(0, folder)

CODE, DATA = 0x60000020, 0xC0000040
SMBIOS = "daf4bf89-ce71-4917-b522-c89d32fbc59f"


def pe(parts, entry=0):
    """A 64-bit PE file. parts: [(kind, address, data)]"""
    first = 0x40 + 24 + 0xF0 + 40 * len(parts)
    table, body = b"", b""
    for kind, address, data in parts:
        table += struct.pack("<8s4I12xI", b".x", len(data), address, len(data), first + len(body), kind)
        body += data
    head = b"MZ".ljust(0x3C, b"\0") + struct.pack("<I", 0x40) + b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, len(parts), 0, 0, 0, 0xF0, 0x22)
    return head + (struct.pack("<H14xI", 0x20B, entry).ljust(0xF0, b"\0")) + table + body


def section(kind, body):
    return ((len(body) + 4).to_bytes(3, "little") + bytes([kind]) + body).ljust(len(body) + 4 + 3 & ~3, b"\0")


def file(name, body, guid=None, kind=0x10):
    """A file of a firmware volume: its sections with the module and its name."""
    inner = section(kind, body) + (section(0x15, (name + "\0").encode("utf-16-le")) if name else b"")
    return file_of(inner, guid)


def file_of(inner, guid=None):
    return uuid.UUID(guid or str(uuid.uuid5(uuid.NAMESPACE_OID, str(len(inner))))).bytes_le + b"\0\0\x07\0" + (len(inner) + 24).to_bytes(3, "little") + b"\xf8" + inner


def volume(*files):
    body = b""
    for f in files:
        body += f + b"\xff" * (-len(f) % 8)
    size = 0x48 + len(body) + 0x40
    return bytes(32) + struct.pack("<Q4sIHHHBB", size, b"_FVH", 0, 0x48, 0, 0, 0, 2) + bytes(16) + body + b"\xff" * 0x40


def strings(*texts):
    """A UEFI string package in English; the first text has the number 1."""
    blocks = b"".join(b"\x14" + (t + "\0").encode("utf-16-le") for t in texts) + b"\0"
    head = b"\x04" + struct.pack("<II", 0x34, 0x34)
    return (0x34 + len(blocks)).to_bytes(3, "little") + head.ljust(0x2B, b"\0") + b"en-US\0" + blocks


def forms(*pages):
    """A UEFI form package. pages: [(number, number of the title, [(number of the text on the left, number of the text on the right, hidden)])]"""
    def line(left, right, hidden):
        text = struct.pack("<BB3H", 3, 8, left, left, right)
        return b"\x0a\x82\x46\x02" + text + b"\x29\x02" if hidden else text            # hide if true ... end
    body = b"\x0e\x97" + bytes(21) + b"".join(struct.pack("<BBHH", 1, 0x86, number, title) + b"".join(line(*x) for x in lines) + b"\x29\x02"
                                            for number, title, lines in pages) + b"\x29\x02"
    return (len(body) + 4).to_bytes(3, "little") + b"\x02" + body


def smbios(name):
    """A table with one mainboard of this name."""
    text = b"Example Inc.\0" + name.encode() + b"\0\0"
    return bytes(16) + bytes([2, 8, 0, 0, 1, 2, 0, 0]) + text


def gigabyte_table(sensors):
    """The module with the sensor table that check-names/gigabyte.py reads. sensors: [(number, chip, kind, input, text, factor in units of 11 mV)]"""
    base, data, code = 0x2000, bytearray(), bytearray()

    def add(b):
        while len(data) % 8:
            data.append(0)
        data.extend(b)
        return base + len(data) - len(b)
    pairs = []
    for number, chip, kind, place, text, units in sensors:
        function = 0x1000 + len(code)
        code += bytes([0x8B, 0x02, 0x6B, 0xC0, units, 0x89, 0x02, 0xC3])       # mov eax,[rdx]; imul eax,eax,units; mov [rdx],eax; ret
        functions = add(struct.pack("<Q", add(struct.pack("<QQ", function, function))))
        lines = add(struct.pack("<QQ", add(struct.pack("<QQ", place, kind << 4 | chip)), 0))
        pairs.append((number, add(struct.pack("<QQQ", functions, lines, add(struct.pack("<Q", text))))))
    add(b"".join(struct.pack("<QQ", *p) for p in pairs) + struct.pack("<QQ", 0xFF, 0))
    return pe([(CODE, 0x1000, bytes(code)), (DATA, base, bytes(data))])


SENSORS = ((0, 1, 1, 0, 1, 100), (1, 1, 1, 2, 2, 100), (2, 1, 2, 2, 3, 0), (3, 1, 2, 4, 4, 0), (4, 1, 3, 0, 5, 0), (5, 2, 3, 1, 6, 0))
TEXTS = ("CPU Vcore", "+12V", "CPU", "VRM MOS", "CPU_FAN", "SYS_FAN5_PUMP")


def bios(board="EXAMPLE BOARD", sensors=SENSORS, texts=TEXTS, pages=b"", drawn=()):
    """An image with one volume: the sensor table, the texts and the board's name. pages: from forms(), drawn: the numbers of those on the graphical page."""
    graphical = (file("CoolSetupDataDxe", struct.pack(f"<{len(drawn)}H", *drawn)),) if drawn else ()
    return b"\xff" * 0x100 + volume(file("GenericComponentSmmEntry", gigabyte_table(sensors)), file("Setup", pe([(DATA, 0x1000, strings(*texts) + pages)])),
                                    file(None, smbios(board), SMBIOS, 0x18), *graphical)


IDENTIFICATION = '''
            case var _ when name.Equals("EXAMPLE BOARD", StringComparison.OrdinalIgnoreCase):
            case var _ when name.Equals("EXAMPLE BOARD-CF", StringComparison.OrdinalIgnoreCase):
                return Model.EXAMPLE_BOARD;
            case var _ when name.StartsWith("ROG EXAMPLE", StringComparison.OrdinalIgnoreCase):
                return Model.ROG_EXAMPLE;
'''
SUPER_IO = '''
internal sealed class SuperIOHardware
{
    private static void GetBoardSpecificConfiguration(ISuperIO superIO, Manufacturer manufacturer, Model model, IList<Voltage> v, IList<Temperature> t, IList<Fan> f, IList<Control> c)
    {
        switch (superIO.Chip)
        {
            case Chip.IT8689E:
                GetIteConfigurationsA(superIO, manufacturer, model, v, t, f, c);
                break;
            case Chip.IT8792E:
                f.Add(new Fan("System Fan #5 / Pump", 1));
                break;
            default:
                GetDefaultConfiguration(superIO, v, t, f, c);
                break;
        }
    }

    private static void GetDefaultConfiguration(ISuperIO superIO, IList<Voltage> v, IList<Temperature> t, IList<Fan> f, IList<Control> c)
    {
        for (int i = 0; i < superIO.Voltages.Length; i++)
            v.Add(new Voltage("Voltage #" + (i + 1), i, true));
    }

    private static void GetIteConfigurationsA(ISuperIO superIO, Manufacturer manufacturer, Model model, IList<Voltage> v, IList<Temperature> t, IList<Fan> f, IList<Control> c)
    {
        switch (manufacturer)
        {
            case Manufacturer.Gigabyte when model is Model.EXAMPLE_BOARD or Model.OTHER_BOARD:
                v.Add(new Voltage("Vcore", 0));
                v.Add(new Voltage("+12V", 2, 5, 1)); // a comment; with a semicolon
                v.Add(new Voltage("CMOS Battery", 8));
                t.Add(new Temperature("CPU", 2));
                t.Add(new Temperature("VRM MOS", 4));
                string[] fans = ["CPU Fan", "System Fan #1"];
                for (int i = 0; i < fans.Length; i++)
                {
                    f.Add(new Fan(fans[i], i));
                    c.Add(new Control(fans[i], i));
                }

                break;
            default:
                GetDefaultConfiguration(superIO, v, t, f, c);
                break;
        }
    }
}
'''
