"""Record the whole-program trace of the original game in nes1 (`nes1-run trace`, decision D8): every PPU/APU/pad access
in order, plus a RAM hash at the start of each NMI. The C program built from the lifted code is replayed against it
(harness/trace_test.c).

usage: python3 -m nesrecomp.vectors.trace [--frames N] [--out <WORK>/trace.bin]   (--frames 0 or none: the whole movie)

Format: "TRC1", u32 event count, then events of 8 bytes: u8 kind (0 read, 1 write, 2 NMI marker), u8 value,
u16 address, u32 aux (OAM DMA page hash, or the RAM hash for a marker). The RAM hash is FNV-1a over $0000-$07FF
without the stack page ($0100-$01FF) and the scratch bytes $00-$15, which the lifted code is allowed to use differently.
Also writes <out>.in (the converted movie) and <out>.nmi (the frame of every NMI, used by check/runtime.py).
"""
import argparse
import os
import subprocess

from nesrecomp import config
from nesrecomp.machine import nes1
from nesrecomp.prepare.make_input import convert


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=config.RECORD_FRAMES)
    ap.add_argument("--out", default=config.TRACE)
    args = ap.parse_args()
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    movie_in = args.out + ".in"
    frames = convert(config.MOVIE, config.ROM, movie_in, args.frames or None)   # 0: the whole movie
    subprocess.run([nes1.require(), "trace", config.ROM, "--input", movie_in, "--frames", str(frames),
                    "--out", args.out, "--scratch-top", str(config.SCRATCH_TOP), "--nmi-frames", args.out + ".nmi"], check=True)


if __name__ == "__main__":
    main()
