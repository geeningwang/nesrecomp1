#!/usr/bin/env python3
"""Print CHR tiles as ASCII art, to read a game's font or sprite graphics (used to build "_font" in games/<slug>/blocks.json).

    python tools/render_tiles.py out/mappy/game.nes --first 0 --count 48 [--table 0|1] [--per-row 16]

--table 0 is the pattern table at PPU $0000 (usually background), 1 the one at $1000 (usually sprites).
Pixels: '.' = colour 0, '#' = 1, '@' = 2, '%' = 3.
"""
import argparse


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--first", type=lambda v: int(v, 0), default=0)
    ap.add_argument("--count", type=int, default=64)
    ap.add_argument("--table", type=int, choices=(0, 1), default=0)
    ap.add_argument("--per-row", type=int, default=16)
    args = ap.parse_args()
    rom = open(args.rom, "rb").read()
    if rom[:4] != b"NES\x1a" or rom[5] == 0:
        raise SystemExit("needs an iNES file with CHR-ROM")
    chr_ = rom[16 + rom[4] * 16384:]
    base = args.table * 0x1000
    for start in range(args.first, args.first + args.count, args.per_row):
        tiles = range(start, min(start + args.per_row, args.first + args.count))
        print("tiles %02X-%02X" % (tiles[0], tiles[-1]))
        glyphs = []
        for t in tiles:
            o = base + t * 16
            glyphs.append(["".join(".#@%"[((chr_[o + y] >> (7 - x)) & 1) | (((chr_[o + y + 8] >> (7 - x)) & 1) << 1)] for x in range(8))
                           for y in range(8)])
        for y in range(8):
            print(" ".join(g[y] for g in glyphs))


if __name__ == "__main__":
    main()
