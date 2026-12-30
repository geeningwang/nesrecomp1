"""Client of `nes1-run call`: single routine calls replayed on nes1's CPU (decision D8 of docs/roadmap.md).

`vectors/fuzz.py`'s replay() runs every call here (config.NES1_RUN, built by the prepare stage). The server keeps running
for the whole process; every hardware read is answered here by an IoModel (recorded values, or the read policy and its
random numbers). Protocol: see nes1 core/tools/nes1_run.cpp ("call mode").
"""
import struct
import subprocess
import types

from nesrecomp import config

_client = None


class Bail(Exception):
    """A call that cannot be replayed (it left the code, read beyond the recorded events, timed out, ...)."""


class Nes1Calls:
    def __init__(self, exe, rom):
        self.p = subprocess.Popen([exe, "call", rom], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.w, self.r = self.p.stdin, self.p.stdout
        self.global_sent = False
        self.unit_ids = {}

    def _read(self, n):
        b = self.r.read(n)
        if len(b) != n:
            raise RuntimeError("nes1-run call ended unexpectedly (exit %s)" % self.p.poll())
        return b

    @staticmethod
    def _bitmap(addrs):
        b = bytearray(8192)
        for a in addrs:
            b[a >> 3] |= 1 << (a & 7)
        return bytes(b)

    def _send_global(self, unit):
        from nesrecomp.machine.opcodes import OPCODES
        from nesrecomp.vectors.fuzz import MAX_STEPS, RET_ADDR
        allowed = bytearray(32)
        for op in OPCODES:
            allowed[op >> 3] |= 1 << (op & 7)
        code = unit.code if unit is not None else ()
        entries = unit.entries if unit is not None else ()
        nmi_pc = unit.nmi_pc if unit is not None else 0
        # bit 15 of the wait address: the wait loop spins while the variable is 0 (BEQ: the NMI sets it), else while nonzero
        wait = config.NMI_WAIT_ADDR | (0x8000 if config.NMI_WAIT_BRANCH == "BEQ" else 0)
        self.w.write(b"G" + struct.pack("<HHHI", nmi_pc, wait, RET_ADDR, MAX_STEPS) + bytes(allowed)
                     + self._bitmap(code) + self._bitmap(entries))
        self.global_sent = True

    def _unit_id(self, unit):
        if unit is None:
            return 0xFFFF
        key = (unit.entry, unit.kind)
        if key not in self.unit_ids:
            uid = len(self.unit_ids)
            kind = {"call": 0, "tail": 1, "nmi": 2}[unit.kind]
            self.w.write(b"U" + struct.pack("<HHB", uid, unit.entry, kind) + self._bitmap(unit.body)
                         + self._bitmap(unit.spins))
            self.unit_ids[key] = uid
        return self.unit_ids[key]

    def replay(self, entry, ram, regs4, io, unit=None, trace=None):
        """Same contract as vectors/fuzz.py replay(): returns (bus, regs bytes, visited) or raises Bail."""
        if not self.global_sent:
            self._send_global(unit)
        uid = self._unit_id(unit)
        if unit is None and entry:
            raise ValueError("call mode needs a unit")
        self.w.write(b"C" + struct.pack("<H", uid) + bytes(regs4[:4]) + bytes([1 if trace else 0]) + bytes(ram[:0x800]))
        self.w.flush()
        bail = None
        while True:
            t = self._read(1)
            if t == b"R":
                (addr,) = struct.unpack("<H", self._read(2))
                try:
                    v = io.read(addr)
                    self.w.write(bytes([0, v & 0xFF]))
                except Bail as e:
                    bail = bail or str(e)
                    self.w.write(bytes([1, 0]))
                self.w.flush()
            elif t == b"W":
                addr, v, aux = struct.unpack("<HBI", self._read(7))
                io.write_aux(addr, v, aux)
            elif t == b"T":
                pc, a, x, y, c, in_nmi = struct.unpack("<HBBBBB", self._read(7))
                if trace:
                    trace(types.SimpleNamespace(pc=pc, a=a, x=x, y=y, c=c), bool(in_nmi))
            elif t == b"E":
                status, exit_pc = struct.unpack("<BH", self._read(3))
                regs = self._read(4)
                ram_out = bytearray(self._read(0x800))
                (n,) = struct.unpack("<I", self._read(4))
                visited = set(struct.unpack("<%dH" % n, self._read(2 * n))) if n else set()
                (n,) = struct.unpack("<I", self._read(4))
                first = set(struct.unpack("<%dH" % n, self._read(2 * n))) if n else set()
                (n,) = struct.unpack("<H", self._read(2))
                why = self._read(n).decode(errors="replace") if n else ""
                if status:
                    raise Bail(bail or why or "stopped")
                bus = types.SimpleNamespace(ram=ram_out, first_read=first, exit_pc=exit_pc)
                return bus, bytes(regs), visited
            else:
                raise RuntimeError("nes1-run call: unexpected message %r" % t)

    def close(self):
        try:
            self.w.write(b"Q")
            self.w.flush()
        except OSError:
            pass
        self.p.wait(timeout=10)


def require():
    """config.NES1_RUN, or exit with what to do when it is missing."""
    import os
    import sys
    if not os.path.exists(config.NES1_RUN):
        sys.exit("error: %s not found: run the prepare stage (it builds nes1-run from %s) or set NESRECOMP_NES1_RUN"
                 % (config.NES1_RUN, config.NES1))
    return config.NES1_RUN


def client():
    """The shared call-mode server of this process."""
    global _client
    if _client is None:
        require()
        _client = Nes1Calls(config.NES1_RUN, config.ROM)
    return _client
