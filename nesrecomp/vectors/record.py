"""Record real call states of selected routines while the Python machine plays the movie.

For every call of a watched routine (entered by JSR, not interrupted by an NMI) it stores the machine state at entry
and at exit, plus dynamic liveness:
  - which registers/flags the routine read before writing (inputs),
  - which registers/flags and which scratch RAM bytes ($00-$15) the CALLER read after the return (outputs).
It then keeps a small, path-diverse subset of calls as binary test vectors for the C harness. Every vector is a VEC2
record: states, liveness masks, the order and values of the PPU/APU/pad accesses of the call (zero events for a routine
that never touches hardware) and the address the unit ended by jumping to (0 = RTS/RTI).

usage: python3 -m nesrecomp.vectors.record [--frames N] [--allow-nmi] [label ...]   (--frames 0 or none: the whole movie)
         (default: every routine in config.LABELS)
writes <WORK>/vectors/vectors.bin and vectors.json
"""
import argparse
import hashlib
import json
import os
import struct
import time

from nesrecomp import config
from nesrecomp.config import SCRATCH_TOP
from nesrecomp.machine.asm_model import Asm
from nesrecomp.machine.cpu6502 import OPCODES
from nesrecomp.machine.nes_lite import Machine, load_fm2

REGS = ("A", "X", "Y", "C", "Z", "N", "V")
POST_WINDOW = 3000  # instructions watched after a return to decide what the caller reads
MAX_PER_FUNC = 60


def effects(name, mode):
    """Registers/flags read and written by one instruction (documented opcodes)."""
    use, df = set(), set()
    if mode in ("zpx", "abx", "izx"):
        use.add("X")
    if mode in ("zpy", "aby", "izy"):
        use.add("Y")
    zn = {"Z", "N"}
    if name == "LDA": df |= {"A"} | zn
    elif name == "LDX": df |= {"X"} | zn
    elif name == "LDY": df |= {"Y"} | zn
    elif name == "STA": use.add("A")
    elif name == "STX": use.add("X")
    elif name == "STY": use.add("Y")
    elif name in ("AND", "ORA", "EOR"): use.add("A"); df |= {"A"} | zn
    elif name in ("ADC", "SBC"): use |= {"A", "C"}; df |= {"A", "C", "V"} | zn
    elif name == "CMP": use.add("A"); df |= {"C"} | zn
    elif name == "CPX": use.add("X"); df |= {"C"} | zn
    elif name == "CPY": use.add("Y"); df |= {"C"} | zn
    elif name == "BIT": use.add("A"); df |= {"V"} | zn
    elif name in ("ASL", "LSR", "ROL", "ROR"):
        if name in ("ROL", "ROR"): use.add("C")
        if mode == "acc": use.add("A"); df |= {"A"}
        df |= {"C"} | zn
    elif name in ("INC", "DEC"): df |= zn
    elif name in ("INX", "DEX"): use.add("X"); df |= {"X"} | zn
    elif name in ("INY", "DEY"): use.add("Y"); df |= {"Y"} | zn
    elif name == "TAX": use.add("A"); df |= {"X"} | zn
    elif name == "TAY": use.add("A"); df |= {"Y"} | zn
    elif name == "TXA": use.add("X"); df |= {"A"} | zn
    elif name == "TYA": use.add("Y"); df |= {"A"} | zn
    elif name == "TXS": use.add("X")
    elif name == "TSX": df |= {"X"} | zn
    elif name == "PHA": use.add("A")
    elif name == "PLA": df |= {"A"} | zn
    elif name == "PHP": use |= {"C", "Z", "N", "V"}
    elif name == "PLP": df |= {"C", "Z", "N", "V"}
    elif name in ("CLC", "SEC"): df.add("C")
    elif name == "CLV": df.add("V")
    elif name in ("BCC", "BCS"): use.add("C")
    elif name in ("BEQ", "BNE"): use.add("Z")
    elif name in ("BMI", "BPL"): use.add("N")
    elif name in ("BVS", "BVC"): use.add("V")
    return use, df


EFF = {op: effects(n, md) for op, (n, md) in OPCODES.items()}


def get_regs(cpu):
    return {"A": cpu.a, "X": cpu.x, "Y": cpu.y, "C": cpu.c, "Z": cpu.z, "N": cpu.n, "V": cpu.v}


class Call:
    def __init__(self, fid, m, ret, sp_after, kind="call", body=frozenset()):
        c = m.cpu
        self.fid = fid
        self.entry_ram = bytes(m.ram)
        self.entry_regs = get_regs(c)
        self.ret, self.sp_after = ret, sp_after
        self.kind = kind                # "call" (ends with RTS), "tail" (ends by jumping to another unit), "nmi" (RTI)
        self.entry_sp = c.sp
        self.body = body                # instruction addresses of the unit (for tail exits and spin NMIs)
        self.exit_pc = 0
        self.depth = 0                  # JSRs not yet returned (the stack pointer is no use: RESET sets it)
        self.polluted = False           # an NMI hit somewhere that is not an NMI-wait spin
        self.nmi = m.nmi_count
        self.in_nmi = m.in_nmi
        self.io0 = len(m.io_log)
        self.visited = set()
        self.written = set()
        self.scratch_in = set()         # scratch bytes read before written inside the routine
        self.use_first = set()          # regs read before written inside the routine
        self.def_seen = set()
        self.frame = m.frame
        # filled at exit
        self.exit_ram = self.exit_regs = None
        self.post_use = set()           # caller reads after return (regs and flags)
        self.post_def = set()
        self.scratch_live = 0
        self.scratch_seen = 0
        self.post_left = POST_WINDOW
        self.io = []


def pack_events(events, exit_pc=0):
    """Trailer of a VEC2 record: u32 exit pc (0 = returned with RTS/RTI), u32 event count, then per event u8 kind
    (0 read, 1 write), u8 value, u16 address, u32 aux."""
    out = [struct.pack("<II", exit_pc, len(events))]
    for kind, addr, val, aux in events:
        out.append(struct.pack("<BBHI", 1 if kind == "w" else 0, val, addr, aux))
    return b"".join(out)


def record_nes1(args, asm):
    """The same recording made by nes1's full machine (`nes1-run record`, L3a): the movie plays in the FCEUX-identical
    core instead of the Python model. Writes the same vectors.bin and vectors.json."""
    import subprocess
    from nesrecomp.prepare.make_input import convert
    os.makedirs(args.out, exist_ok=True)
    movie_in = os.path.join(args.out, "movie.in")
    frames = convert(config.MOVIE, config.ROM, movie_in, args.frames or None)
    print("movie %s: playing %d frames in nes1" % (os.path.basename(config.MOVIE), frames), flush=True)
    fids = {asm.addr(f): i for i, f in enumerate(args.funcs)}
    bit = {r: 1 << j for j, r in enumerate(REGS)}
    lines = ["REC1", "max_events %d" % args.max_events, "allow_nmi %d" % (1 if args.allow_nmi else 0),
             "scratch_top %d" % SCRATCH_TOP, "nmi_entry %X" % asm.nmi_entry, "eff"]
    for op in range(256):
        use, df = EFF.get(op, (set(), set()))
        lines.append("%X %X" % (sum(bit[r] for r in use), sum(bit[r] for r in df)))
    # an NMI that arrives while a routine waits in its spin loop lands on the LDA or on the BNE after it
    spins = set(asm.spins) | {a + asm.ins[a]["size"] for a in asm.spins}
    for name, addrs in (("entries", asm.all_entries), ("tails", asm.tail_units), ("spins", spins)):
        lines.append("%s %d %s" % (name, len(addrs), " ".join("%X" % a for a in sorted(addrs))))
    lines.append("units %d" % len(args.funcs))
    for i, f in enumerate(args.funcs):
        body = sorted(asm.closure(asm.addr(f))[0])
        lines.append("%d %X %d %s" % (i, asm.addr(f), len(body), " ".join("%X" % a for a in body)))
    units = os.path.join(args.out, "units.txt")
    with open(units, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    t0 = time.time()
    subprocess.run([config.NES1_RUN, "record", config.ROM, "--input", movie_in, "--frames", str(frames),
                    "--units", units, "--out", args.out], check=True)
    rec = json.load(open(os.path.join(args.out, "record.json")))
    summary = {}
    for i, f in enumerate(args.funcs):
        u = rec["units"][i]
        body = asm.closure(asm.addr(f))[0]
        covered = set(u["covered"])
        summary[f] = dict(addr="%04X" % asm.addr(f), observed_calls=u["observed_calls"], total_calls=u["total_calls"],
                          distinct_paths=u["distinct_paths"], vectors=u["vectors"],
                          body_instructions=len(body), covered_instructions=len(covered & body),
                          uncovered=sorted("%04X" % a for a in body - covered),
                          calls_with_io=u["calls_with_io"],
                          input_regs=[r for j, r in enumerate(REGS) if u["in_mask"] >> j & 1],
                          output_regs=[r for j, r in enumerate(REGS) if u["out_mask"] >> j & 1],
                          scratch_inputs=["$%02X" % a for a in range(SCRATCH_TOP) if u["scratch_in"] >> a & 1],
                          scratch_outputs=["$%02X" % a for a in range(SCRATCH_TOP) if u["scratch_out"] >> a & 1])
    json.dump(dict(functions=[dict(id=i, label=f, addr="%04X" % asm.addr(f)) for i, f in enumerate(args.funcs)],
                   regs=list(REGS), scratch_top=SCRATCH_TOP, summary=summary, frames=frames, machine="nes1"),
              open(os.path.join(args.out, "vectors.json"), "w"), indent=1)
    print("ran %d frames in nes1 in %.0fs; %d vectors" % (frames, time.time() - t0, sum(s["vectors"] for s in summary.values())))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=config.RECORD_FRAMES)
    ap.add_argument("--out", default=config.VECTORS)
    ap.add_argument("--allow-nmi", action="store_true", help="also record calls made from inside the NMI handler")
    ap.add_argument("--max-events", type=int, default=16384)
    ap.add_argument("funcs", nargs="*", help="routine labels (default: all of config.LABELS)")
    args = ap.parse_args()
    args.funcs = args.funcs or list(config.LABELS)

    asm = Asm()
    if config.NES1_RUN:
        print_summary(record_nes1(args, asm))
        return
    fids = {asm.addr(f): i for i, f in enumerate(args.funcs)}
    pads = load_fm2(config.MOVIE)
    args.frames = args.frames or len(pads)          # 0: the whole movie
    print("movie %s: %d frames; playing %d" % (os.path.basename(config.MOVIE), len(pads), args.frames), flush=True)
    m = Machine(config.ROM, pads)
    m.log_io = True
    cpu = m.cpu

    active = []      # calls inside the routine
    post = []        # calls that returned and are still being watched
    total_calls = [0] * len(args.funcs)
    # Finished calls are reduced as they finish, so memory does not grow with the length of the movie: per routine and
    # path signature (the set of instructions visited) the first 3 calls and the count; per routine the totals of the
    # summary. The selection below is the same as choosing from all calls (it only ever uses the first 3 of a path,
    # the path counts and the totals), so the output is unchanged.
    stats = [dict(n=0, sig={}, io_calls=0, in_mask=0, out_mask=0, scratch=0, scratch_in=set()) for _ in args.funcs]

    def finish(c):
        if len(c.io) > args.max_events:
            return
        st = stats[c.fid]
        st["n"] += 1
        st["io_calls"] += 1 if c.io else 0
        st["scratch_in"] |= c.scratch_in
        for j, r in enumerate(REGS):
            if r in c.use_first:
                st["in_mask"] |= 1 << j
            if r in c.post_use and r in c.def_seen:
                st["out_mask"] |= 1 << j
        st["scratch"] |= c.scratch_live & sum(1 << a for a in c.written)
        g = st["sig"].setdefault(hashlib.md5(repr(sorted(c.visited)).encode()).hexdigest(), [0, []])
        g[0] += 1
        if len(g[1]) < 3:
            g[1].append(c)
    last_op = None

    def watch(kind, addr):
        if addr >= SCRATCH_TOP:
            return
        for c in active:
            if c.in_nmi != m.in_nmi:
                continue
            if kind == "w":
                c.written.add(addr)
            elif addr not in c.written:
                c.scratch_in.add(addr)
        for c in post:
            if c.in_nmi != m.in_nmi:
                continue
            bit = 1 << addr
            if not (c.scratch_seen & bit):
                c.scratch_seen |= bit
                if kind == "r":
                    c.scratch_live |= bit
    m.watch = watch

    t0 = time.time()
    bodies = {pc: frozenset(asm.closure(pc)[0]) for pc in fids}
    while m.frame < args.frames:
        pc = cpu.pc
        entering = None
        # a tail unit ends when control reaches an entry outside its own code (not through a JSR)
        for c in list(active):
            if (c.kind == "tail" and c.depth == 0 and c.in_nmi == m.in_nmi
                    and pc in asm.all_entries and pc not in c.body):
                active.remove(c)
                total_calls[c.fid] += 1
                c.exit_ram = bytes(m.ram)
                c.exit_regs = get_regs(cpu)
                c.exit_pc = pc
                c.io = list(m.io_log[c.io0:])
                if not c.polluted:
                    post.append(c)
        if pc in fids and (args.allow_nmi or not m.in_nmi):
            sp = cpu.sp
            is_tail = pc in asm.tail_units
            if last_op is None or is_tail or last_op in ("JSR", "JMP"):
                ret = (m.ram[0x100 + ((sp + 1) & 0xFF)] | (m.ram[0x100 + ((sp + 2) & 0xFF)] << 8)) + 1
                kind = "nmi" if pc == asm.nmi_entry else "tail" if is_tail else "call"
                entering = Call(fids[pc], m, ret & 0xFFFF, (sp + (3 if kind == "nmi" else 2)) & 0xFF, kind, bodies[pc])
        op = m.prg[pc & 0x3FFF]
        use, df = EFF[op]
        for c in active:
            if c.in_nmi != m.in_nmi:
                continue
            c.visited.add(pc)
            c.use_first |= (use - c.def_seen)
            c.def_seen |= df
        for c in post:
            if c.in_nmi == m.in_nmi:
                c.post_use |= (use - c.post_def)
                c.post_def |= df
                c.post_left -= 1
        if entering:
            active.append(entering)
            entering.visited.add(pc)
            entering.use_first |= (use - entering.def_seen)
            entering.def_seen |= df
        n_before = m.nmi_count
        name, mode = m.step()
        m.poll_nmi_exit(name)
        last_op = name
        if name in ("JSR", "RTS"):
            for c in active:
                if c.in_nmi == m.in_nmi:
                    c.depth += 1 if name == "JSR" else -1
        # exits
        if name in ("RTS", "RTI") and active:
            for c in list(active):
                if (name == "RTS" and c.kind == "call" or name == "RTI" and c.kind == "nmi") and \
                        cpu.sp == c.sp_after and (name == "RTI" or cpu.pc == c.ret):
                    active.remove(c)
                    total_calls[c.fid] += 1
                    c.exit_ram = bytes(m.ram)
                    c.exit_regs = get_regs(cpu)
                    c.io = list(m.io_log[c.io0:])
                    if not c.polluted:
                        post.append(c)
        if m.nmi_count != n_before:
            # an NMI began: a call it interrupted is polluted unless it was waiting in an NMI spin loop of its own code
            for c in active:
                if not (m.nmi_from in asm.spins and m.nmi_from in c.body):
                    c.polluted = True
        for c in list(post):
            if (c.post_left <= 0 or m.in_nmi < c.in_nmi
                    or (len(c.post_def) == len(REGS) and c.scratch_seen == (1 << SCRATCH_TOP) - 1)):
                post.remove(c)
                finish(c)
        if len(m.io_log) > 100000:
            m.io_log.clear()
            for c in active:
                c.io0 = 0
    for c in post:
        finish(c)

    # select vectors ---------------------------------------------------
    os.makedirs(args.out, exist_ok=True)
    records = []
    summary = {}
    for i, f in enumerate(args.funcs):
        st = stats[i]
        sig = st["sig"]                    # signature -> [number of calls, first 3 calls]
        chosen, covered = [], set()
        # one per path signature first (rarest paths first), then up to 3 per signature, then fill
        for s, (n, cs) in sorted(sig.items(), key=lambda kv: kv[1][0]):
            chosen.append(cs[0])
            covered |= cs[0].visited
        extra = []
        for s, (n, cs) in sig.items():
            extra += cs[1:3]
        chosen += extra[:max(0, MAX_PER_FUNC - len(chosen))]
        chosen = chosen[:MAX_PER_FUNC]
        body = asm.closure(asm.addr(f))[0]
        io_calls, in_mask, out_mask = st["io_calls"], st["in_mask"], st["out_mask"]
        scratch, scratch_in = st["scratch"], st["scratch_in"]
        summary[f] = dict(addr="%04X" % asm.addr(f), observed_calls=st["n"], total_calls=total_calls[i],
                          distinct_paths=len(sig), vectors=len(chosen),
                          body_instructions=len(body), covered_instructions=len(covered & body),
                          uncovered=sorted("%04X" % a for a in body - covered),
                          calls_with_io=io_calls,
                          input_regs=[r for j, r in enumerate(REGS) if in_mask >> j & 1],
                          output_regs=[r for j, r in enumerate(REGS) if out_mask >> j & 1],
                          scratch_inputs=["$%02X" % a for a in sorted(scratch_in)],
                          scratch_outputs=["$%02X" % a for a in range(SCRATCH_TOP) if scratch >> a & 1])
        for c in chosen:
            records.append((i, c))
    path = os.path.join(args.out, "vectors.bin")
    with open(path, "wb") as fh:
        fh.write(b"VEC2" + struct.pack("<I", len(records)))
        for fid, c in records:
            def pk(regs):
                p = regs["C"] | regs["Z"] << 1 | regs["V"] << 6 | regs["N"] << 7
                return bytes([regs["A"], regs["X"], regs["Y"], p])
            in_m = sum(1 << j for j, r in enumerate(REGS) if r in c.use_first)
            out_m = sum(1 << j for j, r in enumerate(REGS) if r in c.post_use and r in c.def_seen)
            fh.write(struct.pack("<BBBB", fid, in_m, out_m, 0))
            fh.write(struct.pack("<I", c.scratch_live & sum(1 << a for a in c.written)))
            fh.write(pk(c.entry_regs) + pk(c.exit_regs))
            fh.write(c.entry_ram + c.exit_ram)
            fh.write(pack_events(c.io, c.exit_pc))
    json.dump(dict(functions=[dict(id=i, label=f, addr="%04X" % asm.addr(f)) for i, f in enumerate(args.funcs)],
                   regs=list(REGS), scratch_top=SCRATCH_TOP, summary=summary,
                   frames=args.frames),
              open(os.path.join(args.out, "vectors.json"), "w"), indent=1)
    print("ran %d frames in %.0fs; %d vectors -> %s" % (m.frame, time.time() - t0, len(records), path))
    print_summary(summary)


def print_summary(summary):
    for f, s in summary.items():
        print("%-45s calls=%-6d paths=%-3d vec=%-3d cover=%d/%d in=%s out=%s scratch_out=%s io_calls=%d" % (
            f, s["observed_calls"], s["distinct_paths"], s["vectors"], s["covered_instructions"],
            s["body_instructions"], "".join(s["input_regs"]), "".join(s["output_regs"]),
            ",".join(s["scratch_outputs"]) or "-", s["calls_with_io"]))


if __name__ == "__main__":
    main()
