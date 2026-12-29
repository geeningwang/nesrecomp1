"""Check the lifted game on the shared runtime (roadmap L2, decisions D10-D12).

Builds the output folder's CMake project (runtime/ + the lifted C) and plays the movie in its headless player, with the
pads given per NMI (the frame of each of the original's NMIs, written by vectors/trace.py next to trace.bin). The
original is played by nes1 (`nes1-run --digest`). For every NMI the digests of the frame in which it ran are compared:
picture (FB), nametables (NT), palette (PAL) and sprite memory (OAM).

Rule (D12): every NMI must be equal, except around a screen the game draws with the NMI turned off: the NMI just before it
(in the original the drawing already runs during that NMI's frame, in the lifted program it is done at once) and the two
after it (the frames where the screen is switched back on).

usage: python3 -m nesrecomp.check.runtime [--frames N]   (run by the package stage, after the package is written)
writes <WORK>/results/runtime_check.md, runtime_check.json and a copy of the .md in the package's verification/reports/;
exit 0 when the rule holds. The original's digests are kept in <WORK>/runtime/original (made again when the frame count
changes).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

from nesrecomp import config
from nesrecomp.machine import nes1

KEYS = ("FB", "NT", "PAL", "OAM")


def load_digests(path):
    out = {}
    for ln in open(path):
        m = re.search(r"\bf=(\d+)\b", ln)
        if not m:
            continue
        d = dict(re.findall(r"\b(FB|NT|PAL|OAM)=([0-9A-F]{16})", ln))
        if not d:
            continue
        n = re.search(r"\bnmi=(\d+)", ln)
        if n:
            d["nmi"] = int(n.group(1))
        o = re.search(r"\boff=(\d+)", ln)
        if o:
            d["off"] = int(o.group(1))
        out[int(m.group(1))] = d
    return out


def hash64(b):
    """nes1's hash64 with seed 0, the digest the reference frames were made with (of the 61,440-byte frame buffer)."""
    m = (1 << 64) - 1

    def mix(h, w):
        h ^= w
        h = (h * 0x9E3779B97F4A7C15) & m
        return h ^ (h >> 32)
    n = len(b)
    h = mix(0xCBF29CE484222325, n)
    i = 0
    while n - i >= 8:
        h = mix(h, int.from_bytes(b[i:i + 8], "little"))
        i += 8
    return mix(h, int.from_bytes(b[i:] + bytes(8 - (n - i)), "little") if n - i else 0)


def reference_frames(movie_in, work):
    """The committed reference frames (frame digests of the original, FCEUX-verified) against nes1's run of the original:
    a check of the oracle itself. Returns (equal, total)."""
    if not os.path.exists(config.REFERENCE_FRAMES):
        return 0, 0
    ref = json.load(open(config.REFERENCE_FRAMES))["frames"]
    frames = sorted(int(f) for f in ref)
    out = os.path.join(work, "reference")
    shutil.rmtree(out, ignore_errors=True)
    run([nes1.require(), config.ROM, "--dump", out, "--frames", str(frames[-1]), "--input", movie_in,
         "--dump-frames", ",".join(map(str, frames))], stdout=subprocess.DEVNULL)
    same = 0
    for f in frames:
        p = os.path.join(out, "frame_f%06d.txt" % f)
        if not os.path.exists(p):
            continue
        lines = open(p).read().split("\n")
        start = next((i for i, l in enumerate(lines) if l.startswith("[FB")), None)
        data = bytearray()
        for l in lines[start + 1:] if start is not None else []:
            mm = re.match(r"^[0-9A-F]{4}: ((?:[0-9A-F]{2} ?)+)$", l)
            if not mm:
                break
            data += bytes.fromhex(mm.group(1).replace(" ", ""))
        same += "%016X" % hash64(bytes(data)) == ref[str(f)].upper()
    shutil.rmtree(out, ignore_errors=True)
    return same, len(frames)


def run(cmd, **kw):
    print("$ " + " ".join(cmd), flush=True)
    return subprocess.run(cmd, **kw)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", type=int, default=0, help="frames of the movie (default: those of trace.bin's run)")
    args = ap.parse_args()
    work = os.path.join(config.WORK, "runtime")
    os.makedirs(work, exist_ok=True)
    nmi_file = config.TRACE + ".nmi"
    movie_in = config.TRACE + ".in"
    if not os.path.exists(nmi_file) or not os.path.exists(movie_in):
        sys.exit("error: %s or %s not found: run the trace of the check stage first" % (nmi_file, movie_in))
    nmi_frames = [int(x) for x in open(nmi_file).read().split()]
    frames = args.frames or sum(1 for ln in open(movie_in) if re.match(r"^[0-9A-F]{2}( [0-9A-F]{2})*$", ln.strip()))

    # 1. build the output folder on its runtime
    bd = os.path.join(config.BUILD, "runtime")
    if run(["cmake", "-S", config.PKG, "-B", bd, "-DCMAKE_BUILD_TYPE=Release"], stdout=subprocess.DEVNULL).returncode or \
            run(["cmake", "--build", bd, "-j4", "--target", "%s-headless" % config.SLUG]).returncode:
        sys.exit("error: the output folder does not build on the shared runtime")
    headless = os.path.join(bd, "%s-headless" % config.SLUG)

    # 2. the original in nes1, every frame
    orig = os.path.join(work, "original")
    dig = os.path.join(orig, "digest.txt")
    if not os.path.exists(dig) or sum(1 for _ in open(dig)) < frames:
        shutil.rmtree(orig, ignore_errors=True)
        if run([nes1.require(), config.ROM, "--dump", orig, "--frames", str(frames), "--input", movie_in,
                "--dump-frames", "1-%d" % frames, "--digest"], stdout=subprocess.DEVNULL).returncode:
            sys.exit("error: nes1-run failed")
    # 3. the lifted game, pads per NMI
    lifted = os.path.join(work, "lifted_digest.txt")
    if run([headless, config.ROM, "--input", movie_in, "--frames", str(frames), "--nmi-frames", nmi_file,
            "--digest", lifted]).returncode:
        sys.exit("error: the headless player failed")

    a, b = load_digests(os.path.join(orig, "digest.txt")), load_digests(lifted)
    ref_ok, ref_n = reference_frames(movie_in, work)
    first = {}
    for f in sorted(b):
        k = b[f].get("nmi", 0)
        if k and k not in first:
            first[k] = f
    after_off = set()                      # the NMIs around a screen drawn with the NMI off (k: the first NMI after it)
    for k in range(1, len(nmi_frames) + 1):
        if k == 1 or nmi_frames[k - 1] - nmi_frames[k - 2] > 1:
            after_off |= {k - 1, k, k + 1}
    # screens drawn with the NMI off without losing a frame in the original show no gap: take them from the lifted side
    prev_off = 0
    for f in sorted(b):
        off = b[f].get("off", 0)
        if off != prev_off:
            k = b[f].get("nmi", 0)
            after_off |= {k, k + 1, k + 2}
            prev_off = off
    n = min(len(nmi_frames), max(first) if first else 0)
    equal = {k: 0 for k in KEYS}
    diffs = {k: [] for k in KEYS}
    unexplained = []
    for k in range(1, n + 1):
        fo, fl = nmi_frames[k - 1], first.get(k)
        if fl is None or fo not in a:
            continue
        bad = [key for key in KEYS if a[fo][key] != b[fl][key]]
        for key in KEYS:
            if key in bad:
                diffs[key].append((k, fo, fl))
            else:
                equal[key] += 1
        if bad and k not in after_off:
            unexplained.append((k, fo, fl, bad))
    ok = not unexplained and n == len(nmi_frames) and ref_ok == ref_n
    off_screens = max((d.get("off", 0) for d in b.values()), default=0)
    res = dict(nmis=len(nmi_frames), compared=n, equal=equal, nmi_off_screens=off_screens,
               differing={k: len(v) for k, v in diffs.items()}, unexplained=unexplained[:50],
               frames_original=frames, frames_lifted_at_last_nmi=first.get(n), reference_frames=[ref_ok, ref_n],
               passed=ok)
    os.makedirs(config.RESULTS, exist_ok=True)
    json.dump(res, open(os.path.join(config.RESULTS, "runtime_check.json"), "w"), indent=1)
    lines = ["# Runtime check: the lifted game on the shared runtime against the original in nes1", "",
             "Movie: %d frames; the original takes %d NMIs; compared NMI by NMI (pads given per NMI)." % (frames, len(nmi_frames)),
             "", "| | equal | differing |", "|---|---|---|"]
    for key in KEYS:
        lines.append("| %s | %d | %d |" % (key, equal[key], len(diffs[key])))
    if ref_n:
        lines += ["", "The original in nes1 against the committed reference frames (%s, a check of the oracle): %d of %d "
                  "equal." % (os.path.basename(config.REFERENCE_FRAMES), ref_ok, ref_n)]
    lines += ["", "Screens drawn with the NMI off (the original spends frames there, the lifted program none, D12): %d." % off_screens,
              "Differences outside the NMI before and the two after such a screen: **%d**." % len(unexplained)]
    if unexplained:
        lines += ["", "| NMI | original frame | lifted frame | differs |", "|---|---|---|---|"]
        lines += ["| %d | %d | %d | %s |" % (k, fo, fl, ", ".join(bad)) for k, fo, fl, bad in unexplained[:50]]
    lines += ["", "Result: **%s**" % ("PASS" if ok else "FAIL")]
    open(os.path.join(config.RESULTS, "runtime_check.md"), "w").write("\n".join(lines) + "\n")
    rep = os.path.join(config.PKG, "verification", "reports")
    os.makedirs(rep, exist_ok=True)
    shutil.copy(os.path.join(config.RESULTS, "runtime_check.md"), os.path.join(rep, "runtime_check.md"))
    print("\n".join(lines))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
