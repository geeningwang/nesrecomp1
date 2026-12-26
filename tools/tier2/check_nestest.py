"""Validate cpu6502.py against the nestest log (official opcodes only).

The nestest ROM and its log come from the nes1 dependency of this repository (config.NESTEST_ROM / NESTEST_LOG).

usage: python3 check_nestest.py [path/to/nestest.nes] [path/to/nestest.log.txt]
"""
import re
import sys

import config
from cpu6502 import CPU, OPCODES

rom_path = sys.argv[1] if len(sys.argv) > 1 else config.NESTEST_ROM
log_path = sys.argv[2] if len(sys.argv) > 2 else config.NESTEST_LOG


class Bus:
    def __init__(self, prg):
        self.ram = bytearray(0x10000)
        self.ram[0xC000:0x10000] = prg
        self.ram[0x8000:0xC000] = prg

    def read(self, a):
        return self.ram[a & 0xFFFF]

    def write(self, a, v):
        if a < 0x2000:
            self.ram[a & 0x7FF] = v  # mirrored work RAM
        elif a < 0x8000:
            self.ram[a] = v


rom = open(rom_path, "rb").read()
prg = rom[16:16 + 0x4000]
bus = Bus(prg)
cpu = CPU(bus)
cpu.pc, cpu.sp = 0xC000, 0xFD
cpu.set_p(0x24)

line_re = re.compile(r"^([0-9A-F]{4})\s+((?:[0-9A-F]{2} )+)\s*(\*?)(\w+).*A:([0-9A-F]{2}) X:([0-9A-F]{2}) "
                     r"Y:([0-9A-F]{2}) P:([0-9A-F]{2}) SP:([0-9A-F]{2})")
checked = 0
for n, line in enumerate(open(log_path), 1):
    m = line_re.match(line)
    if not m:
        continue
    pc, _, star, mnem, a, x, y, p, sp = m.groups()
    op = bus.read(int(pc, 16))
    if star or op not in OPCODES:
        print("stopping at line %d (first unofficial opcode %02X): %s" % (n, op, line.strip()))
        break
    got = (cpu.pc, cpu.a, cpu.x, cpu.y, cpu.get_p(0) | 0x20, cpu.sp)
    want = (int(pc, 16), int(a, 16), int(x, 16), int(y, 16), int(p, 16), int(sp, 16))
    # the log shows P with bit 4 clear and bit 5 set
    got = (got[0], got[1], got[2], got[3], got[4] & ~0x10, got[5])
    if got != want:
        print("MISMATCH at log line %d" % n)
        print("  log :", line.strip())
        print("  got : PC=%04X A=%02X X=%02X Y=%02X P=%02X SP=%02X" % got)
        sys.exit(1)
    cpu.step()
    checked += 1
print("OK: %d official-opcode instructions match the nestest log" % checked)
