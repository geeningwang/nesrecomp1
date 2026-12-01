#!/usr/bin/env python3
"""Code/data split gate for one game (doc/code_data_split.md).

    python tools/split_gate.py --game "Mappy" [--frames 6000] [--work DIR] [--jobs 4]

1. gen_insn.py --all-code: a full-image build that translates every assembled instruction.
2. Each movie of the game runs on it with NRT_PRG_READSET: the PRG bytes the program read (code bytes are
   constants in the generated functions, so these are data reads, DMC fetches and any interpreted fetch).
3. gen_insn.py --read-set <union>: the split build, which carries only those bytes.
4. Every movie runs on the split build with NRT_PRG_CHECK=1 and its dumps are compared with the full build's:
   they must be identical and no byte the cart lacks may be read.
5. Held-out estimate: for each movie, the bytes it reads that no other movie reads (what a build trained on
   the other movies would have dropped).

Needs cmake, a C/C++ compiler, deps/nes1 (common/nesdump.h, tool/compare_dumps.py) and the game's out/ folder.
Writes WORK/split.json; the exit code is nonzero unless steps 3-4 pass.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
T0 = time.time()


def say(msg):
    print("[%5ds] %s" % (time.time() - T0, msg), flush=True)


def run(cmd, env=None, log=None, check=True):
    e = dict(os.environ)
    e.update(env or {})
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=e)
    if log:
        open(log, "a").write("$ %s\n%s%s\n" % (" ".join(str(c) for c in cmd), r.stdout, r.stderr))
    if check and r.returncode:
        sys.exit("failed (%d): %s\n%s%s" % (r.returncode, " ".join(str(c) for c in cmd), r.stdout[-2000:], r.stderr[-2000:]))
    return r


def movie_frames(path):
    return sum(1 for l in open(path, encoding="utf-8", errors="replace") if l.startswith("|"))


def build(slug, bdir, jobs, log):
    os.makedirs(bdir, exist_ok=True)
    run(["cmake", "-S", ROOT, "-B", bdir, "-DCMAKE_BUILD_TYPE=Release", "-DNRT_GAMES=" + slug], log=log)
    run(["cmake", "--build", bdir, "--target", "nrt_native", "-j", jobs], log=log)
    exe = os.path.join(bdir, "nrt_native")
    return exe if os.path.exists(exe) else os.path.join(bdir, "Release", "nrt_native.exe")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", required=True)
    ap.add_argument("--frames", type=int, default=6000, help="cap on the frames replayed per movie")
    ap.add_argument("--work", default=None)
    ap.add_argument("--jobs", default="4")
    ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--disasm", default=os.path.join(ROOT, "deps", "disassembly"))
    ap.add_argument("--nes1", default=os.path.join(ROOT, "deps", "nes1"))
    ap.add_argument("--clean", action="store_true", help="delete the build folders and dumps when done (they are kept by default)")
    ap.add_argument("--reuse", action="store_true",
                    help="reuse the full build, the recorded read sets and the full-build dumps of an earlier run in --work: only the split "
                         "image is regenerated and rebuilt (a change that touches only names, data or comments recompiles one small file)")
    ap.add_argument("--rules", default="1;1,2;1,2,3;1,2,3,4", help="rule sets to build and check, separated by ';' (tools/split_rules.py)")
    args = ap.parse_args()

    slug = re.sub(r"[^a-z0-9]+", "_", args.game.lower()).strip("_")
    work = os.path.abspath(args.work or os.path.join(ROOT, "split_work", slug))
    reuse = args.reuse and os.path.exists(os.path.join(work, "readset_union.bin"))
    if not reuse:
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
    log = os.path.join(work, "log.txt")
    rom = os.path.join(args.out, slug, "game.nes")
    movies = sorted(glob.glob(os.path.join(args.disasm, args.game, "_misc", "*.fm2")))
    if not movies:
        sys.exit("no movies for " + args.game)
    gen = os.path.join(ROOT, "generated")
    compare = os.path.join(args.nes1, "tool", "compare_dumps.py")
    prg_size = open(rom, "rb").read(5)[4] * 16384

    def generate(extra, tag):
        say("generate %s" % tag)
        run([sys.executable, os.path.join(HERE, "gen_insn.py"), "--game", args.game, "--out", args.out, "--disasm", args.disasm,
             "--gen", gen] + extra, log=log)
        run([sys.executable, os.path.join(HERE, "gen_registry.py"), "--gen", gen, slug], log=log)
        report = json.load(open(os.path.join(gen, slug, "codegen_report.json")))
        return report

    if not reuse:
        rep_full = generate(["--all-code"], "full image, all assembled instructions")
        say("build full (%d functions)" % rep_full["functions"])
        full_exe = build(slug, os.path.join(work, "b_full"), args.jobs, log)
    else:
        say("reusing the full build, read sets and dumps in %s" % work)

    # replays
    runs = []
    for i, m in enumerate(movies):
        frames = min(args.frames, movie_frames(m))
        replay = os.path.join(work, "m%d.in" % i)
        run([sys.executable, os.path.join(HERE, "make_input.py"), m, "--rom", rom, "--output", replay, "--frames", frames], log=log)
        spec = ("1-5,100-%d/100,%d" % (frames, frames)) if frames >= 100 else "1-5,%d" % frames
        runs.append({"movie": os.path.basename(m), "frames": frames, "replay": replay, "spec": spec})

    def play(exe, r, outdir, env):
        return run([exe, rom, "--dump", outdir, "--frames", r["frames"], "--input", r["replay"], "--dump-frames", r["spec"]],
                   env=env, log=log, check=False)

    touched = []
    for i, r in enumerate(runs):
        if reuse:
            touched.append(open(os.path.join(work, "rs%d.bin" % i), "rb").read())
            continue
        say("record movie %d/%d %s (%d frames)" % (i + 1, len(runs), r["movie"], r["frames"]))
        rs = os.path.join(work, "rs%d.bin" % i)
        res = play(full_exe, r, os.path.join(work, "full%d" % i), {"NRT_PRG_READSET": rs, "NRT_INDEX_PROFILE": os.path.join(work, "index_profile.txt")})
        if res.returncode:
            sys.exit("full build failed on %s:\n%s" % (r["movie"], res.stderr[-1500:]))
        touched.append(open(rs, "rb").read())
    if not reuse:
        shutil.copy(os.path.join(work, "index_profile.txt"), os.path.join(work, "..", "%s_index_profile.txt" % slug))
    union = bytearray(prg_size)
    for t in touched:
        for k, b in enumerate(t):
            if b:
                union[k] = 1
    union_path = os.path.join(work, "readset_union.bin")
    open(union_path, "wb").write(bytes(union))

    ladder = []
    ok = True
    for rules in args.rules.split(";"):
        rep = generate(["--read-set", union_path, "--rules", rules], "split image, rules %s" % rules)
        say("build split, rules %s: keeps %d bytes (%s%%), %s" % (rules, rep["split"]["kept_bytes"], rep["split"]["kept_percent"],
                                                                  rep["split"]["rule_bytes"]))
        split_exe = build(slug, os.path.join(work, "b_split"), args.jobs, log)
        row = {"rules": rules, "kept_bytes": rep["split"]["kept_bytes"], "kept_percent": rep["split"]["kept_percent"],
               "rule_bytes": rep["split"]["rule_bytes"], "regions": rep["split"]["regions"], "runs": []}
        row_ok = True
        for i, r in enumerate(runs):
            outd = os.path.join(work, "split%d" % i)
            shutil.rmtree(outd, ignore_errors=True)
            res = play(split_exe, r, outd, {"NRT_PRG_CHECK": "1"})
            absent = 0
            cov = os.path.join(outd, "coverage.txt")
            if os.path.exists(cov):
                m = re.search(r"absent_prg_reads (\d+)", open(cov).read())
                absent = int(m.group(1)) if m else -1
            # The PRG hash of a split cart differs by construction; everything else must match.
            for d in ("full%d" % i, "split%d" % i):
                if os.path.exists(os.path.join(work, d, "rom.txt")):
                    os.remove(os.path.join(work, d, "rom.txt"))
            same = run([sys.executable, compare, os.path.join(work, "full%d" % i), outd, "--sections",
                        "CPU,PPU,BUS,APU,APUX,RAM,WRAM,NT,NTV,PAL,OAM,CHR,FB,IO,IRQ"], log=log, check=False).returncode == 0
            interp = re.search(r"interpreted (\d+)", open(cov).read()).group(1) if os.path.exists(cov) else "?"
            row["runs"].append({"movie": r["movie"], "absent_reads": absent, "dumps_identical": same,
                                "interpreted_instructions": interp, "exit": res.returncode})
            row_ok = row_ok and same and absent == 0 and res.returncode == 0
        row["pass"] = row_ok
        ok = ok and row_ok
        ladder.append(row)
        say("rules %s: %s" % (rules, "PASS" if row_ok else "FAIL"))

    loo = []
    for i, t in enumerate(touched):
        others = bytearray(prg_size)
        for j, u in enumerate(touched):
            if j != i:
                for k, b in enumerate(u):
                    if b:
                        others[k] = 1
        loo.append(sum(1 for k, b in enumerate(t) if b and not others[k]))
    summary = {"game": args.game, "prg_size": prg_size, "functions_split": rep["functions"], "code_map": rep["code_map_sources"],
               "ladder": ladder, "bytes_only_this_movie_reads": loo, "pass": ok}
    json.dump(summary, open(os.path.join(work, "split.json"), "w"), indent=2)
    for row in ladder:
        say("%s: rules %-8s keeps %6d of %d PRG bytes (%5.1f%%) %s" % (args.game, row["rules"], row["kept_bytes"], prg_size,
                                                                  row["kept_percent"], "PASS" if row["pass"] else "FAIL"))
    if args.clean:
        for d in glob.glob(os.path.join(work, "full*")) + glob.glob(os.path.join(work, "split[0-9]*")):
            shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(os.path.join(work, "b_full"), ignore_errors=True)
        shutil.rmtree(os.path.join(work, "b_split"), ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
