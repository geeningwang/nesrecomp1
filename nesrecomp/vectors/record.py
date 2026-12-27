"""Record real call states of the routines while nes1 plays the movie (`nes1-run record`, decision D8).

For every call of a watched routine (entered by JSR or JMP, or a tail unit reached; calls an NMI interrupts outside an NMI
wait loop are dropped) nes1 keeps the machine state at entry and at exit, plus dynamic liveness:
  - which registers/flags the routine read before writing (inputs),
  - which registers/flags and which scratch RAM bytes ($00-$15) the CALLER read after the return (outputs).
It keeps a small, path-diverse subset of calls as binary test vectors for the C harness. Every vector is a VEC2 record:
states, liveness masks, the order and values of the PPU/APU/pad accesses of the call (zero events for a routine that never
touches hardware) and the address the unit ended by jumping to (0 = RTS/RTI). The rules and the selection are in nes1's
core/tools/nes1_run.cpp ("record mode"); this module writes its inputs (the converted movie, the units file with the
routines, their code and the register effects of every opcode) and turns its record.json into vectors.json.

usage: python3 -m nesrecomp.vectors.record [--frames N] [--allow-nmi] [label ...]   (--frames 0 or none: the whole movie)
         (default: every routine in config.LABELS)
writes <WORK>/vectors/vectors.bin and vectors.json (and movie.in, units.txt, record.json, nes1's inputs and output)
"""
import argparse
import json
import os
import subprocess
import time

from nesrecomp import config
from nesrecomp.config import SCRATCH_TOP
from nesrecomp.machine import nes1
from nesrecomp.machine.asm_model import Asm
from nesrecomp.machine.opcodes import OPCODES
from nesrecomp.prepare.make_input import convert

REGS = ("A", "X", "Y", "C", "Z", "N", "V")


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


def record(args, asm):
    """Play the movie in nes1 (`nes1-run record`) and turn its record.json into vectors.json; returns the summary."""
    os.makedirs(args.out, exist_ok=True)
    movie_in = os.path.join(args.out, "movie.in")
    frames = convert(config.MOVIE, config.ROM, movie_in, args.frames or None)
    print("movie %s: playing %d frames in nes1" % (os.path.basename(config.MOVIE), frames), flush=True)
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
    subprocess.run([nes1.require(), "record", config.ROM, "--input", movie_in, "--frames", str(frames),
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
    print("ran %d frames in %.0fs; %d vectors" % (frames, time.time() - t0, sum(s["vectors"] for s in summary.values())))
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
    print_summary(record(args, Asm()))


def print_summary(summary):
    for f, s in summary.items():
        print("%-45s calls=%-6d paths=%-3d vec=%-3d cover=%d/%d in=%s out=%s scratch_out=%s io_calls=%d" % (
            f, s["observed_calls"], s["distinct_paths"], s["vectors"], s["covered_instructions"],
            s["body_instructions"], "".join(s["input_regs"]), "".join(s["output_regs"]),
            ",".join(s["scratch_outputs"]) or "-", s["calls_with_io"]))


if __name__ == "__main__":
    main()
