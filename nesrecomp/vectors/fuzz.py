"""Function-level replay oracle and coverage-guided mutation of recorded vectors.

1. Replays every recorded call in isolation on the 6502 core and checks that it reproduces the recorded exit state
   (validates that replay == the call as it happened in the running game).
2. Mutates the inputs of recorded calls (registers the routine reads, RAM bytes it reads before writing) and keeps the
   mutants that execute instructions no real call executed. The expected result is whatever the 6502 code does.
   These "fuzz" vectors cover paths real play did not reach (for example sub_E148's letter case).
   Mutated values stay inside the value ranges of the game profile (DOMAIN, LOCAL_DOMAIN) and of the reviewed triage
   verdicts in games/<game>/verdicts.json (merged into LOCAL_DOMAIN and REG_DOMAIN by config.py).

All vectors are VEC2 records (with the hardware event list and the exit address). A replay reads the recorded events
back; generated vectors use a read policy ($2002 vblank bit, random $2007/pad bits) and store the values they used.

usage: python3 -m nesrecomp.vectors.fuzz [--attempts N] [--seed S] [--borrow N]
reads  <WORK>/vectors/vectors.bin, vectors.json
writes <WORK>/vectors/vectors_all.bin (real vectors, then fuzz vectors with the pad byte set to 1) and coverage.json
"""
import argparse
import json
import os
import random
import re
import struct

from nesrecomp import config
from nesrecomp.config import DOMAIN, LOCAL_DOMAIN, REG_DOMAIN, SCRATCH_TOP
from nesrecomp.machine.asm_model import Asm
from nesrecomp.machine.cpu6502 import CPU
from nesrecomp.machine.nes_lite import norm_addr, page_hash

REC = struct.Struct("<BBBBI4s4s")
REC_SIZE = REC.size + 2048 * 2
REGS = ("A", "X", "Y", "C", "Z", "N", "V")
RET_ADDR = 0x7FFF
MAX_STEPS = 120000

def in_domain(a, v):
    d = DOMAIN.get(a)
    return d is None or v in d


class Bail(Exception):
    pass


class IoModel:
    """PPU/APU/pad accesses during a replay. Reads return recorded values (`feed`) or, when there are none, values
    from a simple policy; every access is logged as (kind, canonical address, value, aux)."""

    def __init__(self, feed=None, rng=None):
        self.feed = list(feed) if feed is not None else None
        self.rng = rng or random.Random(0)
        self.events = []
        self.polls = self.rng.choice((0, 0, 1, 2))   # how many $2002 reads return "not in vblank" first
        self.n2002 = 0

    def read(self, a):
        a = norm_addr(a)
        if self.feed is not None:
            if not self.feed:
                raise Bail("io read beyond recorded events")
            v = self.feed.pop(0)
        elif a == 0x2002:
            self.n2002 += 1
            v = 0x80 if self.n2002 > self.polls else 0
        elif a == 0x2007:
            v = self.rng.randrange(256)
        else:
            v = self.rng.randrange(2)
        self.events.append(("r", a, v, 0))
        return v

    def write(self, a, v, ram):
        a = norm_addr(a)
        aux = page_hash(ram, v) if a == 0x4014 else 0
        self.events.append(("w", a, v, aux))

    def write_aux(self, a, v, aux):
        """A write reported by nes1's call mode, which computed the OAM DMA page hash itself."""
        self.events.append(("w", norm_addr(a), v, aux))


class Bus:
    def __init__(self, prg, ram, io):
        self.prg, self.ram = prg, bytearray(ram)
        self.written, self.first_read = set(), set()
        self.io = io

    def read(self, a):
        a &= 0xFFFF
        if a >= 0x8000:
            return self.prg[a & 0x3FFF]
        if a < 0x2000:
            i = a & 0x7FF
            if i not in self.written and not 0x100 <= i < 0x200:
                self.first_read.add(i)
            return self.ram[i]
        if a < 0x4020:
            return self.io.read(a)
        raise Bail("io read %04X" % a)

    def write(self, a, v):
        a &= 0xFFFF
        if a < 0x2000:
            i = a & 0x7FF
            self.ram[i] = v
            self.written.add(i)
            return
        if a < 0x4020:
            self.io.write(a, v, self.ram)
            return
        raise Bail("io write %04X" % a)


def unpack_p(b):
    return dict(C=b & 1, Z=(b >> 1) & 1, V=(b >> 6) & 1, N=(b >> 7) & 1)


def pack_p(c):
    return c.c | c.z << 1 | c.v << 6 | c.n << 7


class Unit:
    """How a routine ends and where the NMI can arrive, for the replay oracle."""

    def __init__(self, asm, entry):
        self.entry = entry
        self.kind = "nmi" if entry == asm.nmi_entry else "tail" if entry in asm.tail_units else "call"
        self.body = asm.closure(entry)[0]
        self.entries = asm.all_entries
        self.spins = asm.spins & self.body
        self.nmi_pc = asm.nmi_entry
        self.code = set(asm.ins)


def dispatch_domains(asm, body):
    """RAM bytes loaded into X/Y and then used to index a table of code addresses (`LDY ram_0088 / LDA tbl,Y`): the
    index is even and below twice the number of entries. Mutants outside that jump to garbage."""
    dom = {}
    order = sorted(body)
    for i, a in enumerate(order):
        d = asm.ins[a]
        m = re.match(r"^ram_([0-9A-F]{4})$", d["arg"])
        if d["op"] in ("LDY", "LDX") and m:
            for b in order[i + 1:i + 5]:
                m2 = re.match(r"^(tbl_\w+)(?: \+ \$0[01])?,[XY]$", asm.ins[b]["arg"])
                if asm.ins[b]["op"] == "LDA" and m2 and m2.group(1) in asm.words:
                    n_ent = len(asm.words[m2.group(1)])
                    key = int(m.group(1), 16)
                    if key in dom:
                        n_ent = min(n_ent, len(dom[key]))      # the same byte indexes several tables: use the shortest
                    dom[key] = range(0, 2 * n_ent, 2)
                    break
    return dom


def replay(prg, entry, ram, regs4, io, unit=None, trace=None):
    from nesrecomp.machine import nes1
    cl = nes1.client()
    if cl is not None:          # nes1's CPU (config.NES1_RUN); the Python CPU below otherwise
        return cl.replay(entry, ram, regs4, io, unit, trace)
    bus = Bus(prg, ram, io)
    bus.exit_pc = 0
    c = CPU(bus)
    c.a, c.x, c.y = regs4[0], regs4[1], regs4[2]
    fl = unpack_p(regs4[3])
    c.c, c.z, c.v, c.n = fl["C"], fl["Z"], fl["V"], fl["N"]
    c.sp = 0xF0
    kind = unit.kind if unit else "call"
    if kind == "nmi":
        c.push(RET_ADDR >> 8)             # the interrupt frame: return address, then the status byte
        c.push(RET_ADDR & 0xFF)
        c.push(c.get_p(0))
        end_sp = 0xF0
    else:
        ra = RET_ADDR - 1
        c.push(ra >> 8)
        c.push(ra & 0xFF)
        end_sp = 0xF0
    c.pc = entry
    visited = set()
    last = None
    in_nmi = False
    depth = 0                              # JSRs not yet returned (RESET moves the stack pointer, so it cannot be used)
    for _ in range(MAX_STEPS):
        if c.pc == RET_ADDR and c.sp == end_sp:
            break
        if unit is not None and not in_nmi:
            if kind == "tail" and depth == 0 and c.pc in unit.entries and c.pc not in unit.body:
                bus.exit_pc = c.pc
                break
            if c.pc in unit.spins and bus.ram[config.NMI_WAIT_ADDR] != 0:
                # the frame's NMI arrives while the unit waits for it
                c.push(c.pc >> 8)
                c.push(c.pc & 0xFF)
                c.push(c.get_p(0))
                c.i = 1
                c.pc = unit.nmi_pc
                in_nmi = True
        if unit is not None and c.pc not in unit.code and c.pc != RET_ADDR:
            raise Bail("control left the code")      # a mutated state made a computed jump go astray
        if not in_nmi:
            visited.add(c.pc)
        if trace:
            trace(c, in_nmi)
        try:
            last = c.step()[0]
        except ValueError as e:
            raise Bail(str(e))
        if last == "RTI" and in_nmi:
            in_nmi = False
        elif not in_nmi and last == "JSR":
            depth += 1
        elif not in_nmi and last == "RTS":
            depth -= 1
    else:
        raise Bail("timeout")
    return bus, bytes([c.a, c.x, c.y, pack_p(c)]), visited


def same_exit(rec_ram, got_ram, scratch_live):
    for a in range(0x800):
        if 0x100 <= a < 0x200:
            continue
        if a < SCRATCH_TOP and not (scratch_live >> a) & 1:
            continue
        if rec_ram[a] != got_ram[a]:
            return a
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--attempts", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--max-fuzz", type=int, default=40)
    ap.add_argument("--boundary", type=int, default=120)
    ap.add_argument("--borrow", type=int, default=0,
                    help="for routines never called in the recording: seeds taken from other calls' RAM images")
    args = ap.parse_args()
    random.seed(args.seed)

    def mk_io(events=None):
        """A model that feeds the recorded reads, or (no events) uses a read policy."""
        if events is not None:
            return IoModel(feed=[e[2] for e in events if e[0] == "r"])
        return IoModel(rng=random)

    asm = Asm()
    meta = json.load(open(os.path.join(config.VECTORS, "vectors.json")))
    funcs = meta["functions"]
    prg = open(config.ROM, "rb").read()[16:16 + 0x4000]
    data = open(os.path.join(config.VECTORS, "vectors.bin"), "rb").read()
    assert data[:4] == b"VEC2"
    n = struct.unpack("<I", data[4:8])[0]
    recs = []
    off = 8
    for i in range(n):
        fid, in_m, out_m, kind, sl, rin, rout = REC.unpack_from(data, off)
        ram_in = data[off + REC.size: off + REC.size + 2048]
        ram_out = data[off + REC.size + 2048: off + REC_SIZE]
        off += REC_SIZE
        events = []
        exit_pc, cnt = struct.unpack_from("<II", data, off)
        off += 8
        for k in range(cnt):
            ek, ev, ea, ex = struct.unpack_from("<BBHI", data, off)
            off += 8
            events.append(("w" if ek else "r", ea, ev, ex))
        recs.append(dict(fid=fid, in_m=in_m, out_m=out_m, sl=sl, rin=rin, rout=rout, ram_in=ram_in, ram_out=ram_out,
                         events=events, exit_pc=exit_pc))

    units = {f["id"]: Unit(asm, int(f["addr"], 16)) for f in funcs}

    # 1. validate the replay oracle against the recorded exits
    bad = 0
    for r in recs:
        entry = int(funcs[r["fid"]]["addr"], 16)
        io = mk_io(r["events"])
        try:
            bus, regs, _ = replay(prg, entry, r["ram_in"], r["rin"], io, units[r["fid"]])
        except Bail as e:
            print("replay bailed on a real vector for", funcs[r["fid"]]["label"], e)
            bad += 1
            continue
        d = same_exit(r["ram_out"], bus.ram, r["sl"])
        okregs = all(((r["out_m"] >> j) & 1) == 0 or r["rout"][min(j, 3)] == regs[min(j, 3)] for j in range(3))
        if io.events != r["events"]:
            bad += 1
            print("replay I/O mismatch", funcs[r["fid"]]["label"], len(io.events), "vs", len(r["events"]), "events")
            continue
        if bus.exit_pc != r["exit_pc"]:
            bad += 1
            print("replay exit mismatch", funcs[r["fid"]]["label"], "%04X vs %04X" % (bus.exit_pc, r["exit_pc"]))
            continue
        if d is not None or not okregs:
            bad += 1
            print("replay mismatch", funcs[r["fid"]]["label"], "ram diff at", d)
    print("replay oracle: %d of %d real vectors reproduced exactly" % (len(recs) - bad, len(recs)))
    viol = sum(1 for r in recs for a in DOMAIN if not in_domain(a, r["ram_in"][a]))
    print("value-domain check: %d violations among the real entry states" % viol)

    # 2. coverage-guided mutation
    fuzz = []
    coverage = {}
    for f in funcs:
        fid = f["id"]
        entry = int(f["addr"], 16)
        seeds = [r for r in recs if r["fid"] == fid]
        if not seeds and args.borrow:
            # never called in the recorded play: start from RAM images of other real calls (valid game states),
            # run the original on them, and use the results as the seeds. Register outputs stay unchecked.
            pool = [r for r in recs if r["fid"] != fid]
            random.shuffle(pool)
            for r in pool[:400]:
                if len(seeds) >= args.borrow:
                    break
                io = mk_io()
                try:
                    bus, regs_out, _ = replay(prg, entry, r["ram_in"], bytes(4), io, units[fid])
                except Bail:
                    continue
                seeds.append(dict(fid=fid, in_m=7, out_m=0, sl=0, rin=bytes(4), rout=regs_out, ram_in=r["ram_in"],
                                  ram_out=bytes(bus.ram), events=io.events, exit_pc=bus.exit_pc))
            fuzz.extend(seeds)
            print("%-42s never called in the recording: %d seeds borrowed from other states" % (f["label"], len(seeds)))
        if not seeds:
            continue
        # boundary dictionary: every immediate constant in the routine (and its handlers), +/- 1
        consts = set()
        for a in asm.closure(entry)[0]:
            arg = asm.ins[a]["arg"]
            if arg.startswith("#"):
                for h in re.findall(r"\$([0-9A-Fa-f]+)", arg):
                    v = int(h, 16)
                    if v < 256:
                        consts |= {(v - 1) & 0xFF, v, (v + 1) & 0xFF}
        consts = sorted(consts)
        auto_dom = dispatch_domains(asm, asm.closure(entry)[0])
        # zero-page pointers used as (zp),Y: mutants may only use pointer values seen in real calls, because the
        # lifted C has no ROM image and cannot follow an arbitrary pointer
        ptr_lo = set()
        for a in asm.closure(entry)[0]:
            m = re.match(r"^\((\w+)\),\s*Y$", asm.ins[a]["arg"])
            if m:
                mm = re.match(r"^ram_([0-9A-F]{4})$", m.group(1)) or re.match(r"^\$([0-9A-F]{2})$", m.group(1))
                if mm:
                    ptr_lo.add(int(mm.group(1), 16))
        ptr_bytes = {x for p in ptr_lo for x in (p, p + 1)}
        covered, sigs = set(), set()
        read_union = set()
        for r in seeds:
            try:
                b0, _, v = replay(prg, entry, r["ram_in"], r["rin"], mk_io(r["events"]), units[fid])
            except Bail:
                continue
            read_union |= b0.first_read
            covered |= v
            sigs.add(frozenset(v))
        covered_real = set(covered)
        got = 0
        bnd = 0
        # routines whose only input is one register and that read no RAM first: sweep all 256 values
        in_bits = [j for j in range(3) if (seeds[0]["in_m"] >> j) & 1]
        # a register used to index a table may only take values seen in real calls (other values read past the table)
        idx_regs = set()
        for a in asm.closure(entry)[0]:
            m = re.search(r",\s*([XY])$", asm.ins[a]["arg"])
            if m:
                idx_regs.add(1 if m.group(1) == "X" else 2)
        real_vals = {j: sorted({r["rin"][j] for r in seeds}) for j in idx_regs}
        sweep = not read_union and len(in_bits) == 1 and in_bits[0] not in idx_regs
        if sweep:
            j = in_bits[0]
            for val in range(256):
                regs = bytearray(seeds[0]["rin"])
                regs[j] = val
                io = mk_io()
                try:
                    bus, regs_out, v = replay(prg, entry, seeds[0]["ram_in"], bytes(regs), io, units[fid])
                except Bail:
                    continue
                covered |= v
                got += 1
                fuzz.append(dict(fid=fid, in_m=seeds[0]["in_m"], out_m=seeds[0]["out_m"], sl=seeds[0]["sl"],
                                 rin=bytes(regs), rout=regs_out, ram_in=seeds[0]["ram_in"], ram_out=bytes(bus.ram),
                                 events=io.events, exit_pc=bus.exit_pc))
        for _ in range(args.attempts):
            if got - bnd >= args.max_fuzz and bnd >= args.boundary and not sweep:
                break
            if sweep:
                break
            s = random.choice(seeds)
            ram = bytearray(s["ram_in"])
            regs = bytearray(s["rin"])
            try:
                bus0, _, _ = replay(prg, entry, ram, regs, mk_io(), units[fid])
            except Bail:
                continue
            cands = sorted(bus0.first_read)
            for _k in range(random.choice((1, 1, 2, 3))):
                pick = random.random()
                if cands and pick < 0.8:
                    a = random.choice(cands)
                    if a in ptr_bytes:
                        # swap in a whole pointer from another real call
                        lo = a if a in ptr_lo else a - 1
                        o = random.choice(seeds)["ram_in"]
                        ram[lo], ram[lo + 1] = o[lo], o[lo + 1]
                        continue
                    if 0x620 <= a < 0x6A0:
                        # sound engine slots hold stream pointers: swap in a whole 8-byte slot of another real call
                        o = random.choice(seeds)["ram_in"]
                        lo = a & ~7
                        ram[lo:lo + 8] = o[lo:lo + 8]
                        continue
                    old = ram[a]
                    if consts and random.random() < 0.5:
                        v = random.choice(consts)
                    else:
                        v = random.choice((0, 1, 2, 3, 0x0F, 0x10, 0x7F, 0x80, 0xFF, (old + 1) & 0xFF,
                                           (old - 1) & 0xFF, random.randrange(256)))
                    dom = LOCAL_DOMAIN.get(f["label"], {}).get(a) or auto_dom.get(a) or DOMAIN.get(a)
                    if dom is not None and v not in dom:
                        v = random.choice(list(dom))
                    ram[a] = v
                else:
                    for j in range(3):
                        if (s["in_m"] >> j) & 1:
                            regs[j] = (random.choice(real_vals[j]) if j in idx_regs else
                                       random.choice((0, 1, 9, 10, 15, 0x7F, 0x80, 0xFF, random.randrange(256))))
                            rdom = REG_DOMAIN.get(f["label"], {}).get(j)     # from reviewed triage verdicts
                            if rdom is not None and regs[j] not in rdom:
                                regs[j] = random.choice(rdom)
                if (s["in_m"] >> 3) & 1:
                    regs[3] = (regs[3] & ~1) | random.randrange(2)
            io = mk_io()
            try:
                bus, regs_out, v = replay(prg, entry, bytes(ram), bytes(regs), io, units[fid])
            except Bail:
                continue
            sig = frozenset(v)
            evs = io.events
            if (v - covered) or (sig not in sigs and len(sigs) < 400):
                covered |= v
                sigs.add(sig)
                got += 1
                fuzz.append(dict(fid=fid, in_m=s["in_m"], out_m=s["out_m"], sl=s["sl"], rin=bytes(regs),
                                 rout=regs_out, ram_in=bytes(ram), ram_out=bytes(bus.ram), events=evs,
                                 exit_pc=bus.exit_pc))
            elif bnd < args.boundary and random.random() < 0.25:
                # same path as an existing vector but different values near the routine's constants
                bnd += 1
                got += 1
                fuzz.append(dict(fid=fid, in_m=s["in_m"], out_m=s["out_m"], sl=s["sl"], rin=bytes(regs),
                                 rout=regs_out, ram_in=bytes(ram), ram_out=bytes(bus.ram), events=evs,
                                 exit_pc=bus.exit_pc))
        body, _ = asm.closure(entry)
        print("%-42s seeds=%d fuzz=%d  covered %d of %d (real only: %d)" % (
            f["label"], len(seeds), got, len(covered & body), len(body), len(covered_real & body)))
        coverage[f["label"]] = dict(
            size=len(body), fuzz=got, covered_real=len(covered_real & body), covered_all=len(covered & body),
            uncovered_all=sorted("%04X" % a for a in body - covered),
            only_fuzz=sorted("%04X" % a for a in (covered - covered_real) & body))

    out = os.path.join(config.VECTORS, "vectors_all.bin")
    json.dump(coverage, open(os.path.join(config.VECTORS, "coverage.json"), "w"), indent=1)
    with open(out, "wb") as fh:
        fh.write(b"VEC2" + struct.pack("<I", len(recs) + len(fuzz)))
        for kind, lst in ((0, recs), (1, fuzz)):
            for r in lst:
                fh.write(REC.pack(r["fid"], r["in_m"], r["out_m"], kind, r["sl"], r["rin"], r["rout"]))
                fh.write(r["ram_in"] + r["ram_out"])
                fh.write(struct.pack("<II", r["exit_pc"], len(r["events"])))
                for ek, ea, ev, ex in r["events"]:
                    fh.write(struct.pack("<BBHI", 1 if ek == "w" else 0, ev, ea, ex))
    print("wrote", out, len(recs), "real +", len(fuzz), "fuzz")


if __name__ == "__main__":
    main()
