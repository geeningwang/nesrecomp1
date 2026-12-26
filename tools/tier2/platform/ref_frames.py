"""Make the oracle pictures for the front-end gate: golden_frames.json (hashes only, committed) and reference frame buffers.

usage: python3 ref_frames.py --nrt-test PATH_TO_nrt_test [--rom game.nes] [--input replay.in] [--frames 3000]

Runs nesrecomp1's own runtime (`nrt_test`, the instruction-level interpreter/recompiled core that is verified against FCEUX) on
the game ROM and a controller file, dumps every 25th frame from 10 on, and
  - writes tools/tier2/platform/golden_frames.json: {"input": ..., "frames": {"<frame>": "<hash64 of the frame buffer>"}}
    (hashes only; the oracle's frame numbers),
  - writes WORK/ref/fb_<frame>.bin: the 61440 frame-buffer bytes (game-derived: never committed; used only to show pixel
    differences in the repair loop).
Build nrt_test with `cmake -S . -B build && cmake --build build --target nrt_test` (see doc/build_environment.md).
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import config  # noqa: E402

M = (1 << 64) - 1


def mix(h, w):
    h ^= w
    h = (h * 0x9E3779B97F4A7C15) & M
    h ^= h >> 32
    return h


def hash64(b):
    n = len(b)
    h = mix(0xCBF29CE484222325, n)
    i = 0
    while n - i >= 8:
        h = mix(h, struct.unpack_from("<Q", b, i)[0])
        i += 8
    w = 0
    for k, x in enumerate(b[i:]):
        w |= x << (8 * k)
    return mix(h, w)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nrt-test", required=True)
    ap.add_argument("--rom", default=config.ROM)
    ap.add_argument("--input", default=os.path.join(config.REVIEW, "04_replay", "pacman_walkthrough_3000f.in"))
    ap.add_argument("--frames", type=int, default=3000)
    args = ap.parse_args()
    refdir = os.path.join(config.WORK, "ref")
    os.makedirs(refdir, exist_ok=True)
    frames = {}
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [args.nrt_test, args.rom, "--dump", tmp, "--frames", str(args.frames), "--dump-frames",
               "10-%d/25" % args.frames, "--input", args.input]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            sys.exit("nrt_test failed: " + r.stderr[-400:])
        for name in sorted(os.listdir(tmp)):
            m = re.match(r"frame_f(\d+)\.txt$", name)
            if not m:
                continue
            lines = open(os.path.join(tmp, name)).read().split("\n")
            start = next(k for k, l in enumerate(lines) if l.startswith("[FB"))
            data = bytearray()
            for l in lines[start + 1:]:
                mm = re.match(r"^[0-9A-F]{4}: ((?:[0-9A-F]{2} ?)+)$", l)
                if not mm:
                    break
                data += bytes.fromhex(mm.group(1).replace(" ", ""))
            if len(data) != 256 * 240:
                sys.exit("%s: frame buffer has %d bytes" % (name, len(data)))
            f = int(m.group(1))
            frames[f] = "%016X" % hash64(bytes(data))
            open(os.path.join(refdir, "fb_%06d.bin" % f), "wb").write(bytes(data))
    out = os.path.join(HERE, "golden_frames.json")
    json.dump({"note": "FB digests (nes1 hash64 of the 256x240 frame buffer) of nesrecomp1's runtime, hashes only",
               "input": os.path.basename(args.input), "frames": {str(k): v for k, v in sorted(frames.items())}},
              open(out, "w"), indent=1)
    print("wrote %s (%d frames) and the reference frame buffers in %s" % (out, len(frames), refdir))


if __name__ == "__main__":
    main()
