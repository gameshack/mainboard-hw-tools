# SPDX-License-Identifier: MPL-2.0
"""Runs a function of a BIOS module in a CPU emulator (unicorn), with made-up settings, a made-up monitor chip and a made-up
embedded controller (EC). Nothing reaches the PC's hardware: ports and memory only exist in here."""
import struct

STORES = ("GcSensorVarName", "Setup")                   # the variables with the fan settings
EC_BYTES = (*range(0x9E0, 0xA00), *range(0xC0E, 0xC30), *range(0xCF0, 0xCF8))
PAD_GUID = 0xAF4A16D5                                   # the first four bytes of the GUID of Intel's pad protocol
WAITING = 1000                                          # calls out of the module in one run: more is a loop that waits for an answer


class Machine:
    """A module in an emulator. Calls out of the module do nothing and return 0. The memory above 0xFC000000 is the
    chipset's and the EC window, filled with the byte "chipset"; everything else that isn't there reads as 0xFF."""
    LOAD, OBJECT, RETURN, STACK, END = 0x10000000, 0x50000000, 0x50010000, 0x60000000, 0x70000000

    def __init__(self, img, settings=b"", ec=None, chip=None, bram=None, family=0x870F00, chipset=0):
        import unicorn
        import unicorn.x86_const as x86
        self.x86, self.settings, self.family, self.chipset = x86, bytes(settings), family, bytes([chipset]) * 0x1000
        self.ec, self.chip, self.bram = dict(ec or {}), chip or {}, bram or {}
        self.u = u = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_64)
        self.size = max(s.va + len(s.data) for s in img.sections) + 0x4000          # room for the variables behind the file's data
        u.mem_map(self.LOAD, (self.size + 0xFFF) & ~0xFFF)
        for s in img.sections:
            u.mem_write(self.LOAD + s.va, bytes(s.data))
        for field in img.relocs:
            if (target := img.pointer(field)) is not None:
                u.mem_write(self.LOAD + field, struct.pack("<Q", self.LOAD + target))
        u.mem_map(self.OBJECT, 0x20000)
        u.mem_write(self.OBJECT, struct.pack("<Q", self.RETURN) * 0x2000)           # a protocol whose functions all return at once
        u.mem_write(self.RETURN, b"\xc3" * 0x1000)
        u.mem_map(self.STACK, 0x40000)
        self.calls = []                     # (function pointer's arguments) of the calls to the pad protocol
        self.writes, self.windows = [], set()
        self.selected, self.command, self.ticks = {}, [], 0
        self.variables, self.watch, self.skip, self.switched, self.outside = [], None, set(), [], 0
        u.hook_add(unicorn.UC_HOOK_MEM_UNMAPPED, self._unmapped)
        u.hook_add(unicorn.UC_HOOK_CODE, self._code)
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, self._write)
        u.hook_add(unicorn.UC_HOOK_INSN, self._cpuid, None, 1, 0, x86.UC_X86_INS_CPUID)
        u.hook_add(unicorn.UC_HOOK_INSN, self._in, None, 1, 0, x86.UC_X86_INS_IN)
        u.hook_add(unicorn.UC_HOOK_INSN, self._out, None, 1, 0, x86.UC_X86_INS_OUT)

    def get(self, name):
        return self.u.reg_read(getattr(self.x86, "UC_X86_REG_" + name))

    def set(self, name, value):
        self.u.reg_write(getattr(self.x86, "UC_X86_REG_" + name), value)

    def words(self, address, form):
        return struct.unpack(form, self.u.mem_read(address, struct.calcsize(form)))

    def on_stack(self, address):
        return self.STACK <= address < self.STACK + 0x40000

    def _unmapped(self, u, access, address, size, value, _):
        page = address & ~0xFFF
        if address >= 1 << 47:
            return False
        window = 0xFC000000 <= page < 1 << 32
        u.mem_map(page, 0x1000)
        u.mem_write(page, struct.pack("<Q", self.RETURN) * 0x200 if page < 0x100000 else self.chipset if window else b"\xff" * 0x1000)
        if window:
            self.windows.add(page)
            if not page & 0xFFFF:
                for offset, byte in self.ec.items():
                    u.mem_write(page + offset, bytes([byte]))
        return True

    def _write(self, u, access, address, size, value, _):
        if 0xC0000000 <= address < 1 << 40:
            self.writes.append((address, value & (1 << 8 * size) - 1))

    def _cpuid(self, u, _):
        if self.get("EAX") & 0x7FFFFFFF <= 1:
            self.set("EAX", self.family)
        return 1

    def _out(self, u, port, size, value, _):
        byte = value & 0xFF
        if port in (0x66, 0x3F4):                       # the EC's command port, as an ACPI EC
            self.command = [byte]
        elif port in (0x62, 0x3F0):
            self.command.append(byte)
            if self.command[:1] == [0xB1] and len(self.command) == 4:
                self.ec[self.command[1] << 8 | self.command[2]] = byte
        else:
            self.selected[port] = byte

    def _in(self, u, port, size, _):
        if port in (0x66, 0x3F4):
            return int(self.command[:1] == [0xB0] and len(self.command) == 3)
        if port in (0x62, 0x3F0):
            address, self.command = self.command[1:3], []
            return self.ec.get(address[0] << 8 | address[1], 0) if len(address) == 2 else 0
        if port in (0xA69, 0xB19):                      # the second chip's battery-backed bytes
            return self.bram.get(self.selected.get(port - 1), 0)
        if port == 0xA46:
            return self.chip.get(self.selected.get(0xA45), 0)
        if port & 0xFF == 8 and size > 1:               # the chipset's timer
            self.ticks = self.ticks + 0x1000 & 0xFFFFFF
            return self.ticks
        return self.selected.get(port, 0)

    def _back(self, value):
        """Return from a function that was just entered."""
        stack = self.get("RSP")
        self.set("RAX", value)
        self.set("RIP", self.words(stack, "<Q")[0])
        self.set("RSP", stack + 8)

    def _code(self, u, address, size, _):
        at = address - self.LOAD
        if at == self.watch:
            self.switched.append((self.get("RCX") & 0xFF, self.get("RDX") & 0xFF))
            self._back(0)
        elif at in self.skip:                           # a helper called with the pad protocol's GUID or a pad: note it, don't run it
            what, out = self.get("RCX"), self.get("RDX")
            pad = 0x10000 <= what < self.LOAD
            if pad or self.on_stack(what) and self.words(what, "<I")[0] == PAD_GUID:
                if pad:
                    self.calls.append(("pad", what))
                if self.on_stack(out) and not self.words(out, "<Q")[0]:
                    u.mem_write(out, struct.pack("<Q", self.OBJECT))
                self.set("RAX", 0 if pad else self.OBJECT)
                self.set("RIP", address + size)
        elif address < 0x100000 or self.RETURN <= address < self.RETURN + 0x1000:
            self.outside += 1
            if self.outside > WAITING:
                u.emu_stop()
            elif not self._variable():
                for name in ("RDX", "R8", "R9"):        # "give me the protocol": the next empty pointer gets one
                    p = self.get(name)
                    if self.on_stack(p) and self.words(p, "<I")[0] not in range(0x10, 0x80):
                        u.mem_write(p, struct.pack("<Q", self.OBJECT))
                self.set("RAX", 0)
            if address < 0x100000:
                self._back(0)

    def _variable(self):
        """GetVariable(name, guid, attributes, &size, data) of the fan settings."""
        p = self.get("RCX")
        if not self.LOAD <= p < self.LOAD + self.size - 40:
            return False
        name = bytes(self.u.mem_read(p, 40)).decode("utf-16-le", "replace").split("\0")[0]
        if name not in STORES:
            return False
        p, data = self.get("R9"), self.words(self.get("RSP") + 0x28, "<Q")[0]
        size = self.words(p, "<Q")[0] if p else 0
        self.variables.append(name)
        if data and 0 < size < 0x3000:
            self.u.mem_write(data, self.settings[:size].ljust(size, b"\0"))
        self.set("RAX", 0)
        return True

    def run(self, function, *args, limit=300000):
        """Run the function at this RVA. An error in the middle doesn't matter: what it did until then counts."""
        import unicorn
        stack = self.STACK + 0x30000
        self.u.mem_write(stack, struct.pack("<Q", self.END))
        for name in ("RAX", "RBX", "RCX", "RDX", "RSI", "RDI", "RBP", *(f"R{n}" for n in range(8, 16))):
            self.set(name, 0)
        self.set("RSP", stack)
        for name, value in zip(("RCX", "RDX"), args):
            self.set(name, value)
        try:
            self.u.emu_start(self.LOAD + function, self.END, count=limit)
        except unicorn.UcError:
            pass
        return self

    def memory(self):
        """{offset: byte} of the EC's Fan Stop bytes, through the window or the ports."""
        out = {k: v for k, v in self.ec.items() if v}
        for page in self.windows:
            if not page & 0xFFFF:
                area = self.u.mem_read(page, 0x1000)
                out.update({k: area[k] for k in EC_BYTES if area[k]})
        return out
