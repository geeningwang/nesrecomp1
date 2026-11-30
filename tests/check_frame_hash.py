#!/usr/bin/env python3
"""A running front end must show the frames the oracle shows.

    python tests/check_frame_hash.py --play game_mappy.exe --fceux fceux64.exe --rom game.nes --input replay.in \
        [--frames 600] [--hashes 1,2,60,300,600] [--work DIR] [--headless]

FCEUX (the oracle) runs the replay with a per-frame digest; the front end runs the same replay with --hash and prints the
oracle's frame-buffer digest (nes1 common/nesdump.h hash64) after the listed frames. Every printed value must equal the
FB= field of the same frame in FCEUX's digest. Audio synthesis stays on during the check, which also shows it does not disturb the frames. Without --headless the front end runs through SDL, so with
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy this is the smoke test of the whole video/audio path as well.
"""
import argparse
import json
import os
import re
import subprocess
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--play", required=True)
    ap.add_argument("--fceux", help="oracle executable (not needed with --golden)")
    ap.add_argument("--rom", help="the .nes file FCEUX runs (the front end may have it built in)")
    ap.add_argument("--golden", help="JSON file of oracle digests {\"frames\": {\"60\": \"HEX\"}} to compare with instead of running FCEUX")
    ap.add_argument("--write-golden", help="write the oracle's digests of the listed frames to this JSON file (hashes only)")
    ap.add_argument("--input", required=True)
    ap.add_argument("--frames", type=int, default=600)
    ap.add_argument("--hashes", default="1,2,3,60,120,300,600")
    ap.add_argument("--work", default="frame_hash_check")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--play-rom", default="", help="pass the ROM path to the front end (needed for nrt_play)")
    args = ap.parse_args()
    wanted = [int(x) for x in args.hashes.split(",") if x and int(x) <= args.frames]
    os.makedirs(args.work, exist_ok=True)
    oracle = {}
    if args.golden:
        with open(args.golden) as f:
            oracle = {int(k): v for k, v in json.load(f)["frames"].items()}
        wanted = [w for w in wanted if w in oracle]
    else:
        if not args.fceux or not args.rom:
            ap.error("--fceux and --rom are needed unless --golden is given")
        out = os.path.join(args.work, "fceux")
        subprocess.run([args.fceux, args.rom, "--dump", out, "--frames", str(args.frames), "--input", args.input,
                        "--digest", "--dump-frames", "all"], check=True, capture_output=True, timeout=1800)
        with open(os.path.join(out, "digest.txt")) as f:
            for line in f:
                m = re.search(r" f=(\d+) .* FB=([0-9A-F]{16})", line)
                if m:
                    oracle[int(m.group(1))] = m.group(2)
        if args.write_golden:
            with open(args.write_golden, "w") as f:
                json.dump({"note": "FB digests of FCEUX 2.6.6 (nes1 hash64), hashes only", "frames": {str(w): oracle[w] for w in wanted}},
                          f, indent=1)
                f.write("\n")
    cmd = [args.play] + ([args.play_rom] if args.play_rom else []) + ["--frames", str(args.frames), "--input", args.input,
           "--hash", ",".join(str(w) for w in wanted)] + (["--headless"] if args.headless else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if r.returncode:
        print("FAIL: front end exited %d: %s" % (r.returncode, r.stderr.strip()))
        return 1
    got = {int(m.group(1)): m.group(2) for m in re.finditer(r"^FB (\d+) ([0-9A-F]{16})$", r.stdout, re.M)}
    bad = 0
    for w in wanted:
        ok = oracle.get(w) is not None and got.get(w) == oracle[w]
        print("frame %5d  front end %s  oracle %s  %s" % (w, got.get(w), oracle.get(w), "ok" if ok else "DIFFERS"))
        bad += 0 if ok else 1
    return 1 if bad or not wanted else 0


if __name__ == "__main__":
    sys.exit(main())
