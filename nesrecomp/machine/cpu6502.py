"""Small documented-opcode 6502 core used as the oracle of the lifting toolchain (NES-lite machine, replay, fuzzing).

The bus object must provide read(addr) and write(addr, value). No cycle counting: the toolchain checks
functional equivalence only (see lift/STYLE.md, "Timing"). Validated against the nestest log by check/nestest.py.
"""

MODES = ("imp", "acc", "imm", "zp", "zpx", "zpy", "abs", "abx", "aby", "ind", "izx", "izy", "rel")
SIZE = {"imp": 1, "acc": 1, "imm": 2, "zp": 2, "zpx": 2, "zpy": 2, "abs": 3, "abx": 3, "aby": 3,
        "ind": 3, "izx": 2, "izy": 2, "rel": 2}

_T = {
    "ADC": dict(imm=0x69, zp=0x65, zpx=0x75, abs=0x6D, abx=0x7D, aby=0x79, izx=0x61, izy=0x71),
    "AND": dict(imm=0x29, zp=0x25, zpx=0x35, abs=0x2D, abx=0x3D, aby=0x39, izx=0x21, izy=0x31),
    "ASL": dict(acc=0x0A, zp=0x06, zpx=0x16, abs=0x0E, abx=0x1E),
    "BCC": dict(rel=0x90), "BCS": dict(rel=0xB0), "BEQ": dict(rel=0xF0), "BMI": dict(rel=0x30),
    "BNE": dict(rel=0xD0), "BPL": dict(rel=0x10), "BVC": dict(rel=0x50), "BVS": dict(rel=0x70),
    "BIT": dict(zp=0x24, abs=0x2C), "BRK": dict(imp=0x00),
    "CLC": dict(imp=0x18), "CLD": dict(imp=0xD8), "CLI": dict(imp=0x58), "CLV": dict(imp=0xB8),
    "CMP": dict(imm=0xC9, zp=0xC5, zpx=0xD5, abs=0xCD, abx=0xDD, aby=0xD9, izx=0xC1, izy=0xD1),
    "CPX": dict(imm=0xE0, zp=0xE4, abs=0xEC), "CPY": dict(imm=0xC0, zp=0xC4, abs=0xCC),
    "DEC": dict(zp=0xC6, zpx=0xD6, abs=0xCE, abx=0xDE), "DEX": dict(imp=0xCA), "DEY": dict(imp=0x88),
    "EOR": dict(imm=0x49, zp=0x45, zpx=0x55, abs=0x4D, abx=0x5D, aby=0x59, izx=0x41, izy=0x51),
    "INC": dict(zp=0xE6, zpx=0xF6, abs=0xEE, abx=0xFE), "INX": dict(imp=0xE8), "INY": dict(imp=0xC8),
    "JMP": dict(abs=0x4C, ind=0x6C), "JSR": dict(abs=0x20),
    "LDA": dict(imm=0xA9, zp=0xA5, zpx=0xB5, abs=0xAD, abx=0xBD, aby=0xB9, izx=0xA1, izy=0xB1),
    "LDX": dict(imm=0xA2, zp=0xA6, zpy=0xB6, abs=0xAE, aby=0xBE),
    "LDY": dict(imm=0xA0, zp=0xA4, zpx=0xB4, abs=0xAC, abx=0xBC),
    "LSR": dict(acc=0x4A, zp=0x46, zpx=0x56, abs=0x4E, abx=0x5E), "NOP": dict(imp=0xEA),
    "ORA": dict(imm=0x09, zp=0x05, zpx=0x15, abs=0x0D, abx=0x1D, aby=0x19, izx=0x01, izy=0x11),
    "PHA": dict(imp=0x48), "PHP": dict(imp=0x08), "PLA": dict(imp=0x68), "PLP": dict(imp=0x28),
    "ROL": dict(acc=0x2A, zp=0x26, zpx=0x36, abs=0x2E, abx=0x3E),
    "ROR": dict(acc=0x6A, zp=0x66, zpx=0x76, abs=0x6E, abx=0x7E),
    "RTI": dict(imp=0x40), "RTS": dict(imp=0x60),
    "SBC": dict(imm=0xE9, zp=0xE5, zpx=0xF5, abs=0xED, abx=0xFD, aby=0xF9, izx=0xE1, izy=0xF1),
    "SEC": dict(imp=0x38), "SED": dict(imp=0xF8), "SEI": dict(imp=0x78),
    "STA": dict(zp=0x85, zpx=0x95, abs=0x8D, abx=0x9D, aby=0x99, izx=0x81, izy=0x91),
    "STX": dict(zp=0x86, zpy=0x96, abs=0x8E), "STY": dict(zp=0x84, zpx=0x94, abs=0x8C),
    "TAX": dict(imp=0xAA), "TAY": dict(imp=0xA8), "TSX": dict(imp=0xBA), "TXA": dict(imp=0x8A),
    "TXS": dict(imp=0x9A), "TYA": dict(imp=0x98),
}
OPCODES = {}
for _op, _m in _T.items():
    for _mode, _code in _m.items():
        OPCODES[_code] = (_op, _mode)

BRANCH = {"BPL": ("N", 0), "BMI": ("N", 1), "BVC": ("V", 0), "BVS": ("V", 1),
          "BCC": ("C", 0), "BCS": ("C", 1), "BNE": ("Z", 0), "BEQ": ("Z", 1)}


class CPU:
    def __init__(self, bus):
        self.bus = bus
        self.a = self.x = self.y = 0
        self.sp = 0xFD
        self.pc = 0
        self.c = self.z = self.i = self.d = self.v = self.n = 0
        self.b = 0

    # flags -----------------------------------------------------------
    def get_p(self, brk=0):
        return (self.c | (self.z << 1) | (self.i << 2) | (self.d << 3) | (brk << 4) | 0x20 |
                (self.v << 6) | (self.n << 7))

    def set_p(self, p):
        self.c = p & 1
        self.z = (p >> 1) & 1
        self.i = (p >> 2) & 1
        self.d = (p >> 3) & 1
        self.v = (p >> 6) & 1
        self.n = (p >> 7) & 1

    def _nz(self, v):
        self.z = 1 if v == 0 else 0
        self.n = v >> 7
        return v

    # stack -----------------------------------------------------------
    def push(self, v):
        self.bus.write(0x100 + self.sp, v & 0xFF)
        self.sp = (self.sp - 1) & 0xFF

    def pull(self):
        self.sp = (self.sp + 1) & 0xFF
        return self.bus.read(0x100 + self.sp)

    # operand fetch ---------------------------------------------------
    def _ea(self, mode):
        r = self.bus.read
        pc = self.pc
        if mode == "imm":
            return pc + 1
        if mode == "zp":
            return r(pc + 1)
        if mode == "zpx":
            return (r(pc + 1) + self.x) & 0xFF
        if mode == "zpy":
            return (r(pc + 1) + self.y) & 0xFF
        if mode == "abs":
            return r(pc + 1) | (r(pc + 2) << 8)
        if mode == "abx":
            return ((r(pc + 1) | (r(pc + 2) << 8)) + self.x) & 0xFFFF
        if mode == "aby":
            return ((r(pc + 1) | (r(pc + 2) << 8)) + self.y) & 0xFFFF
        if mode == "izx":
            z = (r(pc + 1) + self.x) & 0xFF
            return r(z) | (r((z + 1) & 0xFF) << 8)
        if mode == "izy":
            z = r(pc + 1)
            return ((r(z) | (r((z + 1) & 0xFF) << 8)) + self.y) & 0xFFFF
        raise ValueError(mode)

    def _adc(self, m):
        s = self.a + m + self.c
        self.v = 1 if (~(self.a ^ m) & (self.a ^ s) & 0x80) else 0
        self.c = 1 if s > 0xFF else 0
        self.a = self._nz(s & 0xFF)

    def _cmp(self, reg, m):
        s = reg - m
        self.c = 1 if reg >= m else 0
        self._nz(s & 0xFF)

    def step(self):
        """Execute one instruction. Returns (mnemonic, mode)."""
        op = self.bus.read(self.pc)
        if op not in OPCODES:
            raise ValueError("unsupported opcode %02X at %04X" % (op, self.pc))
        name, mode = OPCODES[op]
        size = SIZE[mode]
        rd = self.bus.read
        wr = self.bus.write
        npc = (self.pc + size) & 0xFFFF

        if name in BRANCH:
            flag, want = BRANCH[name]
            off = rd(self.pc + 1)
            if off & 0x80:
                off -= 256
            if getattr(self, {"N": "n", "V": "v", "C": "c", "Z": "z"}[flag]) == want:
                npc = (npc + off) & 0xFFFF
            self.pc = npc
            return name, mode

        if name == "JMP":
            if mode == "abs":
                npc = rd(self.pc + 1) | (rd(self.pc + 2) << 8)
            else:
                p = rd(self.pc + 1) | (rd(self.pc + 2) << 8)
                npc = rd(p) | (rd((p & 0xFF00) | ((p + 1) & 0xFF)) << 8)
            self.pc = npc
            return name, mode
        if name == "JSR":
            ret = (self.pc + 2) & 0xFFFF
            self.push(ret >> 8)
            self.push(ret & 0xFF)
            self.pc = rd(self.pc + 1) | (rd(self.pc + 2) << 8)
            return name, mode
        if name == "RTS":
            lo = self.pull()
            hi = self.pull()
            self.pc = (((hi << 8) | lo) + 1) & 0xFFFF
            return name, mode
        if name == "RTI":
            self.set_p(self.pull())
            lo = self.pull()
            hi = self.pull()
            self.pc = (hi << 8) | lo
            return name, mode
        if name == "BRK":
            ret = (self.pc + 2) & 0xFFFF
            self.push(ret >> 8)
            self.push(ret & 0xFF)
            self.push(self.get_p(1))
            self.i = 1
            self.pc = rd(0xFFFE) | (rd(0xFFFF) << 8)
            return name, mode

        self.pc = npc
        if mode in ("imp", "acc"):
            if name == "ASL" and mode == "acc":
                self.c = self.a >> 7
                self.a = self._nz((self.a << 1) & 0xFF)
            elif name == "LSR" and mode == "acc":
                self.c = self.a & 1
                self.a = self._nz(self.a >> 1)
            elif name == "ROL" and mode == "acc":
                c = self.c
                self.c = self.a >> 7
                self.a = self._nz(((self.a << 1) | c) & 0xFF)
            elif name == "ROR" and mode == "acc":
                c = self.c
                self.c = self.a & 1
                self.a = self._nz((self.a >> 1) | (c << 7))
            elif name == "CLC": self.c = 0
            elif name == "SEC": self.c = 1
            elif name == "CLD": self.d = 0
            elif name == "SED": self.d = 1
            elif name == "CLI": self.i = 0
            elif name == "SEI": self.i = 1
            elif name == "CLV": self.v = 0
            elif name == "NOP": pass
            elif name == "TAX": self.x = self._nz(self.a)
            elif name == "TAY": self.y = self._nz(self.a)
            elif name == "TXA": self.a = self._nz(self.x)
            elif name == "TYA": self.a = self._nz(self.y)
            elif name == "TSX": self.x = self._nz(self.sp)
            elif name == "TXS": self.sp = self.x
            elif name == "INX": self.x = self._nz((self.x + 1) & 0xFF)
            elif name == "INY": self.y = self._nz((self.y + 1) & 0xFF)
            elif name == "DEX": self.x = self._nz((self.x - 1) & 0xFF)
            elif name == "DEY": self.y = self._nz((self.y - 1) & 0xFF)
            elif name == "PHA": self.push(self.a)
            elif name == "PHP": self.push(self.get_p(1))
            elif name == "PLA": self.a = self._nz(self.pull())
            elif name == "PLP": self.set_p(self.pull())
            else:
                raise ValueError("unimplemented " + name)
            return name, mode

        ea = self._ea_at(mode, self.pc - size)
        if name == "LDA": self.a = self._nz(rd(ea))
        elif name == "LDX": self.x = self._nz(rd(ea))
        elif name == "LDY": self.y = self._nz(rd(ea))
        elif name == "STA": wr(ea, self.a)
        elif name == "STX": wr(ea, self.x)
        elif name == "STY": wr(ea, self.y)
        elif name == "AND": self.a = self._nz(self.a & rd(ea))
        elif name == "ORA": self.a = self._nz(self.a | rd(ea))
        elif name == "EOR": self.a = self._nz(self.a ^ rd(ea))
        elif name == "ADC": self._adc(rd(ea))
        elif name == "SBC": self._adc(rd(ea) ^ 0xFF)
        elif name == "CMP": self._cmp(self.a, rd(ea))
        elif name == "CPX": self._cmp(self.x, rd(ea))
        elif name == "CPY": self._cmp(self.y, rd(ea))
        elif name == "BIT":
            m = rd(ea)
            self.z = 1 if (self.a & m) == 0 else 0
            self.n = m >> 7
            self.v = (m >> 6) & 1
        elif name in ("ASL", "LSR", "ROL", "ROR", "INC", "DEC"):
            m = rd(ea)
            wr(ea, m)  # real hardware writes the old value first; harmless for RAM, visible on I/O
            if name == "ASL":
                self.c = m >> 7
                m = (m << 1) & 0xFF
            elif name == "LSR":
                self.c = m & 1
                m >>= 1
            elif name == "ROL":
                c = self.c
                self.c = m >> 7
                m = ((m << 1) | c) & 0xFF
            elif name == "ROR":
                c = self.c
                self.c = m & 1
                m = (m >> 1) | (c << 7)
            elif name == "INC":
                m = (m + 1) & 0xFF
            else:
                m = (m - 1) & 0xFF
            self._nz(m)
            wr(ea, m)
        else:
            raise ValueError("unimplemented " + name)
        return name, mode

    def _ea_at(self, mode, pc):
        save = self.pc
        self.pc = pc
        try:
            return self._ea(mode)
        finally:
            self.pc = save
