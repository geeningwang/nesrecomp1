#!/usr/bin/env python3
"""Check the synthesiser on the audio test ROMs (tools/make_audio_roms.py) through a front end's --wav output.

    python tests/check_audio.py --play nrt_play.exe --roms DIR [--work DIR] [--rate 48000]

Per ROM: run 90 frames headless with --wav, then measure the pitch from rising zero crossings (after the first 0.25 s) and
the RMS level. Expected pitches are the register values' arithmetic (CPU clock / (16 or 32 x (period + 1))).
"""
import argparse
import math
import os
import struct
import subprocess
import sys
import wave

CASES = {
    # name: (kind, expected Hz, tolerance Hz)
    "tone_pulse": ("tone", 1789773 / (16 * 254), 2.0),
    "tone_pulse25": ("tone", 1789773 / (16 * 127), 4.0),
    "tone_triangle": ("tone", 1789773 / (32 * 254), 2.0),
    "tone_dmc": ("tone", 1789773 / (54 * 8 * 1.0), 60.0),   # a byte of 4 ups and 4 downs lasts 8 x 54 CPU cycles
    "tone_noise": ("noise", 0, 0),
    "silence": ("silent", 0, 0),
    "mute": ("silent", 0, 0),
}


def read_wav(path):
    with wave.open(path, "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        n = w.getnframes()
        return w.getframerate(), struct.unpack("<%dh" % n, w.readframes(n))


def analyse(rate, samples):
    skip = int(rate * 0.25)
    s = samples[skip:]
    rms = math.sqrt(sum(x * x for x in s) / max(1, len(s)))
    crossings = [i for i in range(1, len(s)) if s[i - 1] < 0 <= s[i]]
    if len(crossings) >= 3:
        freq = (len(crossings) - 1) * rate / (crossings[-1] - crossings[0])
    else:
        freq = 0.0
    zc_rate = len(crossings) * rate / max(1, len(s))
    return rms, freq, zc_rate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--play", required=True)
    ap.add_argument("--roms", required=True)
    ap.add_argument("--work", default="audio_check")
    ap.add_argument("--rate", type=int, default=48000)
    args = ap.parse_args()
    os.makedirs(args.work, exist_ok=True)
    failed = 0
    for name, (kind, want, tol) in sorted(CASES.items()):
        wav = os.path.join(args.work, name + ".wav")
        rom = os.path.join(args.roms, name + ".nes")
        r = subprocess.run([args.play, rom, "--headless", "--frames", "90", "--wav", wav, "--rate", str(args.rate)],
                           capture_output=True, text=True)
        if r.returncode:
            print("%-14s FAIL  run: %s" % (name, r.stderr.strip()))
            failed += 1
            continue
        rate, samples = read_wav(wav)
        rms, freq, zc = analyse(rate, samples)
        expected_samples = 90 * rate / 60.0988
        ok = abs(len(samples) - expected_samples) < rate * 0.05
        if kind == "tone":
            ok = ok and rms > 300 and abs(freq - want) <= tol
        elif kind == "noise":
            ok = ok and rms > 300 and 1000 < zc < 12000
        else:
            ok = ok and rms < 1.0
        print("%-14s %s  samples=%d rms=%.0f freq=%.1f (want %.1f +-%.0f) zc/s=%.0f" %
              (name, "ok  " if ok else "FAIL", len(samples), rms, freq, want, tol, zc))
        failed += 0 if ok else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
