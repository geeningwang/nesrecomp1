"""Gate for the generated front end (platform/pacman_play.c): builds, pictures, sound, command line.

usage: python3 check_platform.py DIR [--golden golden_frames.json] [--ref DIR_WITH_FB_FILES] [--jobs N]
DIR is a package-shaped folder (include/, src/, program/, assets/, input/, platform/, web/, Makefile). Prints a report and exits 0 if
everything passed. It needs a host that can run freshly built programs.

Pictures: the oracle (the instruction-level runtime of nesrecomp1, verified against FCEUX) digests of 120 frames of a
3,000-frame replay are in golden_frames.json (hashes only). The front end is run with --hash on the frame numbers
frame f + offset (the front end runs a few frames ahead) for offsets 0-24; a golden frame passes if one offset gives the same digest. At least 95% must pass and the
attract-mode animation frames (35-235) must agree on one offset. When reference frame buffers exist (--ref, made by
ref_frames.py, never committed) the report also shows pixel differences of the first failing frames.
Sound: from the long replay's first 12,000 frames (WAV): silent for the first 3,500 frames (58 s), at least 40 audible seconds
(RMS > 200) afterwards, and less than 1% of the samples at full scale.
"""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import config  # noqa: E402

W, H = 256, 240
OFFSETS = range(0, 25)


def run(cmd, cwd, timeout=900):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return 124, "timed out after %d s" % timeout
    except OSError as e:
        return 126, str(e)


def build(d, report):
    ok = True
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    os.makedirs(os.path.join(d, "build"), exist_ok=True)
    cmd = [cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Wno-unused-function", "-DNO_SDL", "-Iinclude", "-Isrc", "-Iprogram",
           "platform/pacman_play.c"] + sorted(
        os.path.join("src", f) for f in os.listdir(os.path.join(d, "src")) if f.endswith(".c")) + [
        "program/pacman_main.c", "-lm", "-o", "build/pp_headless"]
    rc, out = run(cmd, d)
    warn = [l for l in out.split("\n") if "pacman_play.c" in l and ("warning" in l or "error" in l)]
    if rc or warn:
        ok = False
        report.append("build: headless build failed or has warnings in platform/pacman_play.c:\n" + "\n".join((warn or out.split("\n"))[:25]))
    else:
        report.append("build: headless ok")
    if shutil.which("sdl2-config"):
        flags = subprocess.run(["sdl2-config", "--cflags", "--libs"], capture_output=True, text=True).stdout.split()
        cmd = [cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Wno-unused-function", "-Iinclude", "-Isrc", "-Iprogram",
               "platform/pacman_play.c"] + sorted(os.path.join("src", f) for f in os.listdir(os.path.join(d, "src"))
                                                  if f.endswith(".c")) + ["program/pacman_main.c"] + flags + [
            "-lm", "-o", "build/pp_sdl"]
        rc, out = run(cmd, d)
        warn = [l for l in out.split("\n") if "pacman_play.c" in l and ("warning" in l or "error" in l)]
        if rc or warn:
            ok = False
            report.append("build: SDL2 build failed or has warnings:\n" + "\n".join((warn or out.split("\n"))[:25]))
        else:
            report.append("build: SDL2 ok")
    else:
        report.append("build: SDL2 skipped (no sdl2-config)")
    if shutil.which("emcc") and os.path.exists(os.path.join(d, "web", "build_web.sh")):
        rc, out = run(["bash", "web/build_web.sh"], d, 900)
        if rc or not os.path.exists(os.path.join(d, "web", "pacman_play.wasm")):
            ok = False
            report.append("build: browser build (web/build_web.sh) failed:\n" + "\n".join(out.split("\n")[-20:]))
        else:
            report.append("build: browser ok")
    else:
        report.append("build: browser skipped (no emcc or no web/build_web.sh)")
    for need in ("web/index.html", "Makefile"):
        if not os.path.exists(os.path.join(d, need)):
            ok = False
            report.append("build: missing deliverable %s" % need)
    return ok


def load_palette():
    txt = open(os.path.join(config.REPO, "runtime", "src", "nrt_video.cpp")).read()
    body = txt[txt.index("kPalette[64]"):]
    body = body[:body.index("};")]
    return [int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{6})", body)]


def fb_to_rgb(fbbytes, pal):
    out = bytearray()
    for b in fbbytes:
        c = pal[b & 0x3F]
        f = (b >> 6) & 3
        r, g, bl = (c >> 16) & 255, (c >> 8) & 255, c & 255
        if f in (1, 3):
            num, den = (3, 4) if f == 3 else (7, 8)
            r, g, bl = r * num // den, g * num // den, bl * num // den
        out += bytes((r, g, bl))
    return bytes(out)


def read_ppm(path):
    d = open(path, "rb").read()
    parts = d.split(b"\n", 3)
    w, h = map(int, parts[1].split())
    return w, h, parts[3]


def pictures(d, golden_path, ref_dir, report):
    g = json.load(open(golden_path))
    frames = {int(k): v for k, v in g["frames"].items()}
    want = sorted({f + o for f in frames for o in OFFSETS})
    inp = os.path.join(d, "input", g.get("input", "pacman_walkthrough_3000f.in"))
    cmd = [os.path.join(d, "build", "pp_headless"), "--frames", str(max(frames) + max(OFFSETS)), "--input", inp, "--hash",
           ",".join(str(x) for x in want)]
    rc, out = run(cmd, d, 1800)
    ours = {}
    for line in out.split("\n"):
        m = re.match(r"frame (\d+) FB=([0-9A-F]{16})", line.strip())
        if m:
            ours[int(m.group(1))] = m.group(2)
    if rc != 0 or not ours:
        report.append("pictures: the replay run failed (exit %d): %s" % (rc, out[-400:]))
        return False
    by = {f: [o for o in OFFSETS if ours.get(f + o) == h] for f, h in frames.items()}
    passed = [f for f, o in by.items() if o]
    frac = len(passed) / len(frames)
    attract = [f for f in frames if 35 <= f <= 235]
    votes = {}
    for f in attract:
        for o in by[f]:
            votes[o] = votes.get(o, 0) + 1
    best_off = max(votes, key=votes.get) if votes else 3
    agree = votes.get(best_off, 0)
    ok = frac >= 0.95 and attract and agree >= 0.9 * len(attract)
    report.append("pictures: %d of %d golden frames reproduced (%.0f%%), attract frames agreeing on offset %d: %d of %d -> %s" % (
        len(passed), len(frames), 100 * frac, best_off, agree, len(attract), "ok" if ok else "FAIL"))
    firsts = sorted({min(o) for o in by.values() if o and len(o) <= 3})
    report.append("pictures: frame offsets seen on frames with a unique match: %s" % (firsts or "none"))
    failing = sorted(f for f in frames if not by[f])
    if failing:
        report.append("pictures: golden frames reproduced at no offset: %s" % failing[:30])
    if not ok and ref_dir and failing:
        pal = load_palette()
        for f in failing[:3]:
            refp = os.path.join(ref_dir, "fb_%06d.bin" % f)
            if not os.path.exists(refp):
                continue
            ref = open(refp, "rb").read()
            ppm = os.path.join(d, "build", "diff_%d.ppm" % f)
            run([os.path.join(d, "build", "pp_headless"), "--frames", str(f + best_off), "--input", inp, "--ppm", ppm], d)
            if not os.path.exists(ppm):
                continue
            w, h, px = read_ppm(ppm)
            refrgb = fb_to_rgb(ref, pal)
            diffs = [(i % W, i // W) for i in range(W * H) if px[i * 3:i * 3 + 3] != refrgb[i * 3:i * 3 + 3]]
            if not diffs:
                report.append("pictures: frame %d: the picture at offset %d equals the reference (colour conversion identical)" % (f, best_off))
                continue
            xs, ys = [p[0] for p in diffs], [p[1] for p in diffs]
            first = ["%d,%d: yours %s / reference %s" % (x, y, px[(y * W + x) * 3:(y * W + x) * 3 + 3].hex(),
                                                         refrgb[(y * W + x) * 3:(y * W + x) * 3 + 3].hex()) for x, y in diffs[:8]]
            report.append("pictures: frame %d at offset %d: %d pixels differ, box x %d-%d y %d-%d; first: %s" % (
                f, best_off, len(diffs), min(xs), max(xs), min(ys), max(ys), "; ".join(first)))
    return bool(ok)


def sound(d, report):
    inp = os.path.join(d, "input", "pacman_walkthrough.fm2")
    wav = os.path.join(d, "build", "a.wav")
    rc, out = run([os.path.join(d, "build", "pp_headless"), "--frames", "12000", "--input", inp, "--wav", wav], d, 900)
    if rc != 0 or not os.path.exists(wav):
        report.append("sound: the 12,000-frame run failed (exit %d): %s" % (rc, out[-300:]))
        return False
    try:
        w = wave.open(wav)
    except Exception as e:  # noqa: BLE001
        report.append("sound: the WAV is not valid: %s" % e)
        return False
    sr, n = w.getframerate(), w.getnframes()
    if w.getnchannels() != 1 or w.getsampwidth() != 2 or sr != 48000:
        report.append("sound: WAV format is %d ch %d bytes %d Hz, expected mono 16 bit 48000 Hz" % (w.getnchannels(), w.getsampwidth(), sr))
        return False
    data = struct.unpack("<%dh" % n, w.readframes(n))
    rms = [(sum(v * v for v in data[i:i + sr]) / sr) ** 0.5 for i in range(0, n - sr, sr)]
    quiet_s = int(3500 / 60.0988)
    loud_early = [i for i in range(min(quiet_s - 2, len(rms))) if rms[i] > 50]
    audible = sum(1 for i in range(quiet_s, len(rms)) if rms[i] > 200)
    clipped = sum(1 for v in data if abs(v) >= 32767) / max(1, n)
    ok = not loud_early and audible >= 40 and clipped < 0.01
    report.append("sound: %d seconds, loud seconds before the game starts %d (want 0), audible seconds later %d (want >= 40), "
                  "full-scale samples %.2f%% -> %s" % (len(rms), len(loud_early), audible, 100 * clipped, "ok" if ok else "FAIL"))
    return ok


def cli(d, report):
    ok = True
    exe = os.path.join(d, "build", "pp_headless")
    inp = os.path.join(d, "input", "pacman_walkthrough_3000f.in")
    ppm, wav = os.path.join(d, "build", "c.ppm"), os.path.join(d, "build", "c.wav")
    for p in (ppm, wav):
        if os.path.exists(p):
            os.remove(p)
    rc, out = run([exe, "--frames", "300", "--input", inp, "--hash", "50,100", "--ppm", ppm, "--wav", wav], d)
    digests = re.findall(r"^frame (\d+) FB=[0-9A-F]{16}$", out, re.M)
    if rc != 0 or digests != ["50", "100"]:
        ok = False
        report.append("cli: --hash/--frames output wrong (exit %d, lines %s)" % (rc, digests))
    if not os.path.exists(ppm) or os.path.getsize(ppm) != 15 + W * H * 3:
        ok = False
        report.append("cli: --ppm did not write a 256x240 P6 picture")
    try:
        wv = wave.open(wav)
        if wv.getnframes() < 4000:
            raise ValueError("too few samples")
    except Exception as e:  # noqa: BLE001
        ok = False
        report.append("cli: --wav did not write a valid WAV: %s" % e)
    rc2, out2 = run([exe, "--chr", os.path.join(d, "assets", "pacman_chr.bin"), "--frames", "20"], d)
    if rc2 != 0:
        ok = False
        report.append("cli: --chr FILE with --frames 20 failed (exit %d)" % rc2)
    report.append("cli: %s" % ("ok" if ok else "FAIL"))
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--golden", default=os.path.join(HERE, "golden_frames.json"))
    ap.add_argument("--ref", default=os.path.join(config.WORK, "ref"))
    ap.add_argument("--report", default=None)
    args = ap.parse_args()
    d = os.path.abspath(args.dir)
    report = []
    ok = build(d, report)
    if ok:
        ok = pictures(d, args.golden, args.ref if os.path.isdir(args.ref) else None, report) and ok
        ok = sound(d, report) and ok
        ok = cli(d, report) and ok
    text = "\n".join(report) + "\nGATE: %s\n" % ("PASS" if ok else "FAIL")
    print(text)
    if args.report:
        open(args.report, "w").write(text)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
