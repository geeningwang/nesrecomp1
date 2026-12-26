"""Validate machine/cpu6502.py against the nestest log (official opcodes only).

The nestest ROM and its log are not part of the repository: place them in tests/data/nestest/ (config.NESTEST_ROM /
config.NESTEST_LOG). When they are missing the check is skipped with a message (exit status 0).

usage: python3 -m nesrecomp.check.nestest [path/to/nestest.nes] [path/to/nestest.log.txt]
"""
import os
import re
import sys

from nesrecomp import config
from nesrecomp.machine.cpu6502 import CPU, OPCODES

LINE_RE = re.compile(r"^([0-9A-F]{4})\s+((?:[0-9A-F]{2} )+)\s*(\*?)(\w+).*A:([0-9A-F]{2}) X:([0-9A-F]{2}) "
                     r"Y:([0-9A-F]{2}) P:([0-9A-F]{2}) SP:([0-9A-F]{2})")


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


def main():
    rom_path = sys.argv[1] if len(sys.argv) > 1 else config.NESTEST_ROM
    log_path = sys.argv[2] if len(sys.argv) > 2 else config.NESTEST_LOG
    if not (os.path.exists(rom_path) and os.path.exists(log_path)):
        print("nestest files not found (%s, %s): skipping the CPU check" % (rom_path, log_path))
        return 0
    rom = open(rom_path, "rb").read()
    prg = rom[16:16 + 0x4000]
    bus = Bus(prg)
    cpu = CPU(bus)
    cpu.pc, cpu.sp = 0xC000, 0xFD
    cpu.set_p(0x24)

    checked = 0
    for n, line in enumerate(open(log_path), 1):
        m = LINE_RE.match(line)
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
            return 1
        cpu.step()
        checked += 1
    print("OK: %d official-opcode instructions match the nestest log" % checked)
    return 0


if __name__ == "__main__":
    sys.exit(main())
