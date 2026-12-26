"""Record the whole-program trace of the original game: every PPU/APU/pad access in order, plus a RAM hash at the start
of each NMI. The C program built from the lifted code is replayed against it (harness/trace_test.c).

usage: python3 -m nesrecomp.vectors.trace [--frames N] [--out <WORK>/trace.bin]   (--frames 0 or none: the whole movie)

Format: "TRC1", u32 event count, then events of 8 bytes: u8 kind (0 read, 1 write, 2 NMI marker), u8 value,
u16 address, u32 aux (OAM DMA page hash, or the RAM hash for a marker). The RAM hash is FNV-1a over $0000-$07FF
without the stack page ($0100-$01FF) and the scratch bytes $00-$15, which the lifted code is allowed to use differently.
"""
import argparse
import os
import struct

from nesrecomp import config
from nesrecomp.machine.nes_lite import Machine, load_fm2


def ram_hash(ram):
    h = 0x811C9DC5
    for a in range(config.SCRATCH_TOP, 0x800):
        if 0x100 <= a < 0x200:
            continue
        h = ((h ^ ram[a]) * 0x01000193) & 0xFFFFFFFF
    return h


def trace_nes1(args):
    """The same trace made by nes1's full machine (`nes1-run trace`, L3a)."""
    import subprocess
    from nesrecomp.prepare.make_input import convert
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    movie_in = args.out + ".in"
    frames = convert(config.MOVIE, config.ROM, movie_in, args.frames or None)
    subprocess.run([config.NES1_RUN, "trace", config.ROM, "--input", movie_in, "--frames", str(frames),
                    "--out", args.out, "--scratch-top", str(config.SCRATCH_TOP)], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=config.RECORD_FRAMES)
    ap.add_argument("--out", default=config.TRACE)
    args = ap.parse_args()
    if config.NES1_RUN:
        return trace_nes1(args)
    pads = load_fm2(config.MOVIE)
    args.frames = args.frames or len(pads)          # 0: the whole movie
    m = Machine(config.ROM, pads)
    m.log_io = True
    orig_nmi = m._nmi

    def nmi():
        m.io_log.append(("n", 0, 0, ram_hash(m.ram)))
        orig_nmi()
    m._nmi = nmi
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    total = 0
    with open(args.out, "wb") as fh:
        fh.write(b"TRC1" + struct.pack("<I", 0))

        def flush():
            nonlocal total
            buf = bytearray()
            for kind, addr, val, aux in m.io_log:
                buf += struct.pack("<BBHI", 2 if kind == "n" else 1 if kind == "w" else 0, val, addr, aux)
            total += len(m.io_log)
            fh.write(buf)
            m.io_log.clear()

        while m.frame < args.frames:
            name, _ = m.step()
            m.poll_nmi_exit(name)
            if len(m.io_log) > 50000:
                flush()
        flush()
        fh.seek(4)
        fh.write(struct.pack("<I", total))
    print("%d frames, %d events -> %s" % (m.frame, total, args.out))


if __name__ == "__main__":
    main()
