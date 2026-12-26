"""Check that nes1's call mode reproduces stored test vectors (L3a step 2; the vectors were made by the Python CPU).

usage: NESRECOMP_NES1_RUN=<nes1-run> python3 -m nesrecomp.check.nes1_parity [--vectors FILE] [--limit N]

Every record of vectors_all.bin is replayed on nes1 with its recorded hardware reads. Generated records (made by
replaying on the Python CPU) must come out identical: the whole exit RAM, the registers, the hardware accesses and the
exit address. Real records (recorded from the running game) are compared the way vectors/fuzz.py checks its oracle: RAM
outside the stack and dead scratch bytes, the registers the caller reads, the hardware accesses and the exit address.
Exit status 0 when every record matches.
"""
import argparse
import json
import os
import struct
import sys

from nesrecomp import config
from nesrecomp.machine import nes1
from nesrecomp.machine.asm_model import Asm
from nesrecomp.vectors.fuzz import REC, REC_SIZE, Bail, IoModel, Unit, replay, same_exit


def records(path):
    data = open(path, "rb").read()
    n = struct.unpack_from("<I", data, 4)[0]
    off = 8
    for i in range(n):
        fid, in_m, out_m, kind, sl, rin, rout = REC.unpack_from(data, off)
        ram_in = data[off + REC.size: off + REC.size + 2048]
        ram_out = data[off + REC.size + 2048: off + REC_SIZE]
        off += REC_SIZE
        exit_pc, cnt = struct.unpack_from("<II", data, off)
        off += 8
        events = []
        for k in range(cnt):
            ek, ev, ea, ex = struct.unpack_from("<BBHI", data, off)
            off += 8
            events.append(("w" if ek else "r", ea, ev, ex))
        yield i, dict(fid=fid, out_m=out_m, generated=bool(kind), sl=sl, rin=rin, rout=rout, ram_in=ram_in,
                      ram_out=ram_out, events=events, exit_pc=exit_pc)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vectors", default=os.path.join(config.VECTORS, "vectors_all.bin"))
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    if nes1.client() is None:
        sys.exit("set NESRECOMP_NES1_RUN to the nes1-run binary")
    asm = Asm()
    funcs = json.load(open(os.path.join(config.VECTORS, "vectors.json")))["functions"]
    units = {f["id"]: Unit(asm, int(f["addr"], 16)) for f in funcs}
    counts = dict(real=0, generated=0, real_bad=0, generated_bad=0)
    shown = 0
    for i, r in records(args.vectors):
        if args.limit and i >= args.limit:
            break
        kind = "generated" if r["generated"] else "real"
        counts[kind] += 1
        io = IoModel(feed=[e[2] for e in r["events"] if e[0] == "r"])
        problem = None
        try:
            bus, regs, _ = replay(None, units[r["fid"]].entry, r["ram_in"], r["rin"], io, units[r["fid"]])
        except Bail as e:
            problem = "stopped: %s" % e
        else:
            if io.events != r["events"]:
                problem = "hardware accesses differ (%d vs %d)" % (len(io.events), len(r["events"]))
            elif bus.exit_pc != r["exit_pc"]:
                problem = "exit %04X vs %04X" % (bus.exit_pc, r["exit_pc"])
            elif r["generated"]:
                if bytes(bus.ram) != r["ram_out"]:
                    a = next(k for k in range(0x800) if bus.ram[k] != r["ram_out"][k])
                    problem = "RAM differs first at $%04X (%02X vs %02X)" % (a, bus.ram[a], r["ram_out"][a])
                elif regs != r["rout"]:
                    problem = "registers %s vs %s" % (regs.hex(), r["rout"].hex())
            else:
                d = same_exit(r["ram_out"], bus.ram, r["sl"])
                okregs = all(((r["out_m"] >> j) & 1) == 0 or r["rout"][j] == regs[j] for j in range(3))
                if d is not None:
                    problem = "RAM differs at $%04X" % d
                elif not okregs:
                    problem = "registers %s vs %s" % (regs.hex(), r["rout"].hex())
        if problem:
            counts[kind + "_bad"] += 1
            if shown < 20:
                shown += 1
                print("vector %d (%s, %s): %s" % (i, funcs[r["fid"]]["label"], kind, problem))
    print("nes1 call mode: real %d/%d, generated %d/%d reproduced" % (
        counts["real"] - counts["real_bad"], counts["real"], counts["generated"] - counts["generated_bad"],
        counts["generated"]))
    nes1.client().close()
    sys.exit(0 if not (counts["real_bad"] or counts["generated_bad"]) else 1)


if __name__ == "__main__":
    main()
