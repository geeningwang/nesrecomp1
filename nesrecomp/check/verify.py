"""Run every lifted routine against its final test vectors (no AI call) and write a table.

For each routine that has a lifted .c in config.SRC it checks that the C compiles cleanly (-Wall -Wextra -Werror),
builds the C harness with the routine and its lifted callees and replays all of its vectors from
<WORK>/vectors/vectors_all.bin. Needs a host that may execute freshly built programs; stops with a clear message if
the harness cannot start.

usage: python3 -m nesrecomp.check.verify [--labels "a b c"] [--out DIR] [--jobs N]
Writes <out>/final_verification.md and final_verification.json (default <out>: <WORK>/results). The JSON lists every
failing call of every routine (`bad`: vector index, real|fuzz, mismatch|crash): the input of the triage (check/triage.py).
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import sys

from nesrecomp import config
from nesrecomp.lift.lift import CannotRun, compile_check_pkg, find_cc, run_harness
from nesrecomp.machine.asm_model import Asm


def verify_one(cc, label, vectors, asm):
    ok, text = compile_check_pkg(cc, label)
    if not ok:
        return dict(label=label, status="fail", passed=0, total=0, bad=[], note="compile failed: " + text[-300:])
    ok, text = run_harness(cc, label, vectors, asm, list_bad=True)
    bad = [[int(m.group(1)), m.group(2), m.group(3)]
           for m in re.finditer(r"^BAD \S+ (\d+) (real|fuzz) (mismatch|crash)$", text, re.M)]
    line = next((l for l in text.split("\n") if l.startswith(label)), "")
    m = re.search(r"pass (\d+) / (\d+)", line)
    passed, total = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    note = "" if ok else (line or text.split("\n")[-1])[:200]
    m2 = re.search(r"mismatches: (\d+) real, (\d+) fuzz", text)
    if not ok and m2 and m2.group(1) == "0":
        # 0 failures on real calls, some on generated calls: the triage decides what they mean
        return dict(label=label, status="fuzz-only", passed=passed, total=total, bad=bad,
                    note="0 real, %s fuzz mismatches" % m2.group(2))
    if ok and total != passed:
        note = "%d generated calls crash (UB); see the triage" % (total - passed)
    return dict(label=label, status="pass" if ok else "fail", passed=passed, total=total, bad=bad, note=note)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default=None, help="space separated routines (default: every routine in config.LABELS)")
    ap.add_argument("--out", default=config.RESULTS)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--vectors", default=os.path.join(config.VECTORS, "vectors_all.bin"))
    args = ap.parse_args()
    labels = [l for l in (args.labels.split() if args.labels else config.LABELS)
              if os.path.exists(os.path.join(config.SRC, l + ".c"))]
    if not os.path.exists(args.vectors):
        print("%s not found: run the tests stage first" % args.vectors)
        sys.exit(2)
    cc = find_cc()
    asm = Asm()
    rows = []
    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [ex.submit(verify_one, cc, l, args.vectors, asm) for l in labels]
        for f in futs:
            try:
                r = f.result()
            except CannotRun as e:
                for g in futs:
                    g.cancel()
                print("error: %s" % e)
                sys.exit(2)          # 2: could not verify at all (1: some routine fails)
            rows.append(r)
            print("%-45s %-5s %d / %d %s" % (r["label"], r["status"], r["passed"], r["total"], r["note"]), flush=True)
    os.makedirs(args.out, exist_ok=True)
    json.dump(rows, open(os.path.join(args.out, "final_verification.json"), "w"), indent=1)
    with open(os.path.join(args.out, "final_verification.md"), "w") as fh:
        fh.write("| routine | status | passed / total |\n|---|---|---|\n")
        for r in rows:
            fh.write("| %s | %s | %d / %d |\n" % (r["label"], r["status"], r["passed"], r["total"]))
    ok = sum(1 for r in rows if r["status"] == "pass" and r["passed"] == r["total"] and r["total"])
    fz = sum(1 for r in rows if r["status"] == "fuzz-only")
    print("%d routines, %d with every vector passing, %d with fuzz-only mismatches (0 real)" % (len(rows), ok, fz))
    sys.exit(0 if all(r["status"] in ("pass", "fuzz-only") and r["total"] for r in rows) else 1)


if __name__ == "__main__":
    main()
