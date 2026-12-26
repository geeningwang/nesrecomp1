"""Minimal NES machine (CPU + just enough PPU/IO) to run an NROM game and record real function-call states.

It is NOT cycle exact and is not a parity oracle for the emulator project. It only has to produce realistic
game states: the code under test is deterministic given RAM, registers and the ROM tables.
"""
from nesrecomp.machine.cpu6502 import CPU, SIZE, OPCODES

FRAME_CYCLES = 29781
VBLANK_START = 27394
VBLANK_END = 29666

_RMW = {"ASL", "LSR", "ROL", "ROR", "INC", "DEC"}


def page_hash(ram, page):
    """FNV-1a over one 256-byte RAM page: the 'aux' value of an OAM DMA event ($4014)."""
    h = 0x811C9DC5
    for b in ram[(page & 7) << 8:((page & 7) << 8) + 256]:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def norm_addr(a):
    """PPU registers mirror every 8 bytes up to $3FFF; the event log uses the canonical $2000-$2007."""
    return 0x2000 | (a & 7) if 0x2000 <= a < 0x4000 else a
_BASE = {"imm": 2, "zp": 3, "zpx": 4, "zpy": 4, "abs": 4, "abx": 4, "aby": 4, "izx": 6, "izy": 5,
         "imp": 2, "acc": 2}


def approx_cycles(name, mode):
    if name in ("JSR", "RTS", "RTI"):
        return 6
    if name == "JMP":
        return 3 if mode == "abs" else 5
    if name in ("PHA", "PHP"):
        return 3
    if name in ("PLA", "PLP"):
        return 4
    if mode == "rel":
        return 3
    if name in _RMW and mode != "acc":
        return {"zp": 5, "zpx": 6, "abs": 6, "abx": 7}[mode]
    c = _BASE[mode]
    if name.startswith("ST") and mode in ("abx", "aby", "izy"):
        c += 1
    return c


def load_fm2(path):
    """Return a list of controller bytes (bit0=A ... bit7=Right) per frame for port 0."""
    order = "RLDUTSBA"
    bits = {"A": 0, "B": 1, "S": 2, "T": 3, "U": 4, "D": 5, "L": 6, "R": 7}
    frames = []
    for line in open(path):
        if not line.startswith("|"):
            continue
        f = line.rstrip("\n").split("|")
        pad = f[2]
        v = 0
        for ch, name in zip(pad, order):
            if ch != ".":
                v |= 1 << bits[name]
        frames.append(v)
    return frames


class Machine:
    def __init__(self, rom_path, pad_frames):
        rom = open(rom_path, "rb").read()
        assert rom[:4] == b"NES\x1a" and rom[4] == 1 and rom[5] == 1
        self.prg = rom[16:16 + 0x4000]
        self.chr = rom[16 + 0x4000:16 + 0x4000 + 0x2000]
        self.mirror_vertical = bool(rom[6] & 1)
        self.ram = bytearray(0x800)
        self.vram = bytearray(0x800)
        self.pal = bytearray(32)
        self.pad_frames = pad_frames
        self.cpu = CPU(self)
        self.cycle = 0
        self.frame = 0
        self.ctrl = 0
        self.mask = 0
        self.vblank = 0
        self.nmi_count = 0
        self.in_nmi = 0
        self.w = 0
        self.v = 0
        self.buf = 0
        self.strobe = 0
        self.shift = 0
        self.shift_n = 0
        self.io_log = []
        self.log_io = False
        self.watch = None  # optional callback(kind, addr) for ram accesses, used by the recorder
        c = self.cpu
        c.pc = self.prg[0x3FFC] | (self.prg[0x3FFD] << 8)
        c.sp = 0xFD
        c.i = 1

    # bus -------------------------------------------------------------
    def _nt(self, a):
        a = (a - 0x2000) & 0xFFF
        if self.mirror_vertical:
            return a & 0x7FF
        return ((a >> 1) & 0x400) | (a & 0x3FF)

    def _vread(self, a):
        a &= 0x3FFF
        if a < 0x2000:
            return self.chr[a]
        if a < 0x3F00:
            return self.vram[self._nt(a)]
        i = a & 0x1F
        if i & 0x13 == 0x10:
            i &= ~0x10
        return self.pal[i]

    def _vwrite(self, a, v):
        a &= 0x3FFF
        if a < 0x2000:
            return
        if a < 0x3F00:
            self.vram[self._nt(a)] = v
            return
        i = a & 0x1F
        if i & 0x13 == 0x10:
            i &= ~0x10
        self.pal[i] = v

    def read(self, a):
        a &= 0xFFFF
        if a < 0x2000:
            if self.watch:
                self.watch("r", a & 0x7FF)
            return self.ram[a & 0x7FF]
        if a >= 0x8000:
            return self.prg[a & 0x3FFF]
        if a < 0x4000:
            r = a & 7
            if r == 2:
                v = self.vblank << 7
                self.vblank = 0
                self.w = 0
                self._io("r", a, v)
                return v
            if r == 7:
                v = self.buf
                if (self.v & 0x3FFF) >= 0x3F00:
                    v = self._vread(self.v)
                    self.buf = self._vread(self.v - 0x1000)
                else:
                    self.buf = self._vread(self.v)
                self.v = (self.v + (32 if self.ctrl & 4 else 1)) & 0x7FFF
                self._io("r", a, v)
                return v
            self._io("r", a, 0)           # write-only PPU registers read back as 0 here (open bus)
            return 0
        if a == 0x4016:
            if self.strobe:
                v = self.pad_frames[min(self.frame, len(self.pad_frames) - 1)] & 1
            elif self.shift_n < 8:
                v = (self.shift >> self.shift_n) & 1
                self.shift_n += 1
            else:
                v = 1
            self._io("r", a, v)
            return v
        if 0x4000 <= a < 0x4020:
            self._io("r", a, 0)           # $4017 (second pad, absent) and the APU registers read as 0
            return 0
        return 0

    def write(self, a, v):
        a &= 0xFFFF
        if a < 0x2000:
            if self.watch:
                self.watch("w", a & 0x7FF)
            self.ram[a & 0x7FF] = v
            return
        if a < 0x4000:
            r = a & 7
            self._io("w", a, v)
            if r == 0:
                self.ctrl = v
            elif r == 1:
                self.mask = v
            elif r == 5:
                self.w ^= 1
            elif r == 6:
                if self.w == 0:
                    self.v = ((v & 0x3F) << 8) | (self.v & 0xFF)
                else:
                    self.v = (self.v & 0xFF00) | v
                self.w ^= 1
            elif r == 7:
                self._vwrite(self.v, v)
                self.v = (self.v + (32 if self.ctrl & 4 else 1)) & 0x7FFF
            return
        if a == 0x4016:
            new = v & 1
            self._io("w", a, v)
            if self.strobe and not new:
                self.shift = self.pad_frames[min(self.frame, len(self.pad_frames) - 1)]
                self.shift_n = 0
            self.strobe = new
            return
        if 0x4000 <= a <= 0x4017:
            self._io("w", a, v, page_hash(self.ram, v) if a == 0x4014 else 0)

    def _io(self, kind, a, v, aux=0):
        if self.log_io:
            self.io_log.append((kind, norm_addr(a), v, aux))

    # execution -------------------------------------------------------
    def step(self):
        c = self.cpu
        name, mode = c.step()
        self.cycle += approx_cycles(name, mode)
        fc = self.cycle % FRAME_CYCLES if False else self.cycle
        # frame events
        pos = self.cycle - self.frame * FRAME_CYCLES
        if not self.vblank and pos >= VBLANK_START and self._vb_armed:
            self.vblank = 1
            self._vb_armed = False
            self._pad_latch_frame = self.frame
            if self.ctrl & 0x80:
                self._nmi()
        if pos >= VBLANK_END and not self._vb_end_done:
            self.vblank = 0
            self._vb_end_done = True
        if pos >= FRAME_CYCLES:
            self.frame += 1
            self._vb_armed = True
            self._vb_end_done = False
        return name, mode

    _vb_armed = True
    _vb_end_done = False

    def _nmi(self):
        c = self.cpu
        self.nmi_from = c.pc
        self.nmi_count += 1
        self.in_nmi += 1
        c.push(c.pc >> 8)
        c.push(c.pc & 0xFF)
        c.push(c.get_p(0))
        c.i = 1
        c.pc = self.prg[0x3FFA] | (self.prg[0x3FFB] << 8)
        self.cycle += 7
        self._nmi_sp = c.sp

    def poll_nmi_exit(self, name):
        if name == "RTI" and self.in_nmi:
            self.in_nmi -= 1
