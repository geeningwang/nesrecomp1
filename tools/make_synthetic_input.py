#!/usr/bin/env python3
"""Write a NESINPUT 1 replay of scripted button presses for a ROM that has no recorded movie.

    python tools/make_synthetic_input.py game.nes out.in [--frames 1800] [--seed 1]

Frames 0-119 are idle (title screens need time). After that a seeded pseudo-random pattern presses Start, A, B and the D-pad
in short bursts, so menus are left and a game or demo starts; the same file drives nes1, FCEUX and nrt_test, which is all the
oracle gate needs (the comparison is exact whatever the game does). It is not a play-through and proves nothing about a
particular level.
"""
import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_input import rom_identity  # noqa: E402

A, B, SELECT, START, UP, DOWN, LEFT, RIGHT = 1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("out")
    ap.add_argument("--frames", type=int, default=1800)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    size, rom_hash, _ = rom_identity(args.rom)
    rng = random.Random(args.seed)
    pads = [0] * args.frames
    f = 120
    while f < args.frames:
        press = rng.choice([START, START, A, A | START, B, RIGHT, RIGHT | A, LEFT, UP, DOWN, RIGHT | B | A, SELECT])
        length = rng.choice([2, 3, 5, 8, 20, 40])
        for k in range(f, min(f + length, args.frames)):
            pads[k] = press
        f += length + rng.choice([5, 10, 20, 30, 60])
    with open(args.out, "w", newline="\n") as out:
        out.write("\n".join(["NESINPUT 1", "rom_size=%d" % size, "rom_hash=%016X" % rom_hash, "fourscore=0", "port0=1", "port1=1",
                             "port2=0", "ram_init=0", "data"]) + "\n")
        for p in pads:
            out.write("00 %02X 00 00 00\n" % p)


if __name__ == "__main__":
    main()
