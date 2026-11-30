#!/usr/bin/env python3
"""Compare an emulator against FCEUX on probe ROMs (state dump at every scanline).

    python tools/run_probe_gate.py --nes1-repo DIR --emulator nrt_test.exe --probes DIR --work OUT [--frames 90]

*_reset probes also get a NESINPUT replay with soft reset, power cycle, and both together.
Exit code is nonzero unless every probe matches.
"""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_input import fnv1a64

COMMANDS = {12: 1, 30: 2, 50: 1, 70: 3}


def write_replay(rom, path, frames):
    data = rom.read_bytes()
    head = ("NESINPUT 1\nrom_size=%d\nrom_hash=%016X\nfourscore=0\nport0=1\nport1=1\nport2=0\nram_init=0\ndata\n" %
            (len(data), fnv1a64(data)))
    path.write_text(head + "".join("%02X 00 00 00 00\n" % COMMANDS.get(f, 0) for f in range(1, frames + 1)),
                    encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--nes1-repo", required=True)
    parser.add_argument("--emulator", required=True)
    parser.add_argument("--probes", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--frames", type=int, default=90)
    parser.add_argument("--pattern", default="m*.nes")
    args = parser.parse_args()
    repo = Path(args.nes1_repo)
    fceux = repo / "tool" / "fceux-2.6.6" / "vc" / "x64" / "Release" / "fceux64.exe"
    work = Path(args.work)
    failed = []
    for rom in sorted(Path(args.probes).glob(args.pattern)):
        out = work / rom.stem
        out.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, str(repo / "tool" / "find_divergence.py"), "--nes1", args.emulator,
                   "--fceux", str(fceux), "--rom", str(rom), "--frames", str(args.frames),
                   "--work", str(out / "div"), "--level", "scanline"]
        if rom.stem.endswith("_reset"):
            replay = out / "replay.in"
            write_replay(rom, replay, args.frames)
            command += ["--input", str(replay)]
        result = subprocess.run(command, capture_output=True, text=True)
        (out / "gate.log").write_text(result.stdout + result.stderr)
        last = (result.stdout.strip().splitlines() or [""])[-1]
        print("%-14s %s  %s" % (rom.stem, "ok" if result.returncode == 0 else "DIFFERS", last))
        if result.returncode:
            failed.append(rom.stem)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
