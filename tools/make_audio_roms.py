#!/usr/bin/env python3
"""Generate the audio test ROMs (our own code, assembled with nes1's mini assembler).

    python tools/make_audio_roms.py OUTDIR

Each ROM starts one steady sound and idles, so tests/check_audio.py can measure what the synthesiser produces:

    tone_pulse.nes     pulse 1, 50% duty, period 253  -> 440.4 Hz
    tone_pulse25.nes   pulse 2, 25% duty, period 126  -> 880.3 Hz
    tone_triangle.nes  triangle, period 253           -> 220.2 Hz
    tone_noise.nes     noise, loudest, period index 4 -> broadband
    tone_dmc.nes       DMC looping the byte $F0       -> 4143 Hz triangle
    silence.nes        nothing written                -> silence
    mute.nes           pulse started, then $4015 = 0  -> silence
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (os.environ.get("NES1_DIR"), os.path.join(HERE, "..", "deps", "nes1")):
    if _d and os.path.exists(os.path.join(_d, "tool", "make_probe_rom.py")):
        sys.path.insert(0, os.path.join(_d, "tool"))
        break
from make_probe_rom import PREAMBLE, STUBS, build_ines, vectors  # noqa: E402

SAMPLE = "\n.org $C000\nsample:\n" + "    .byte $F0\n" * 64


def program(body, extra=""):
    return PREAMBLE + body + "\ndone:\n    JMP done\n" + STUBS + extra + vectors()


ROMS = {
    "tone_pulse": program("""
    LDA #$01
    STA $4015
    LDA #$BF
    STA $4000
    LDA #$FD
    STA $4002
    LDA #$00
    STA $4003
"""),
    "tone_pulse25": program("""
    LDA #$02
    STA $4015
    LDA #$7F
    STA $4004
    LDA #$7E
    STA $4006
    LDA #$00
    STA $4007
"""),
    "tone_triangle": program("""
    LDA #$04
    STA $4015
    LDA #$FF
    STA $4008
    LDA #$FD
    STA $400A
    LDA #$00
    STA $400B
"""),
    "tone_noise": program("""
    LDA #$08
    STA $4015
    LDA #$3F
    STA $400C
    LDA #$04
    STA $400E
    LDA #$00
    STA $400F
"""),
    "tone_dmc": program("""
    LDA #$10
    STA $4015
    LDA #$4F
    STA $4010
    LDA #$40
    STA $4011
    LDA #$00
    STA $4012
    LDA #$03
    STA $4013
    LDA #$10
    STA $4015
""", SAMPLE),
    "silence": program(""),
    "mute": program("""
    LDA #$01
    STA $4015
    LDA #$BF
    STA $4000
    LDA #$FD
    STA $4002
    LDA #$00
    STA $4003
    LDA #$00
    STA $4015
"""),
}


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "build", "audio_roms")
    os.makedirs(out, exist_ok=True)
    for name, prog in sorted(ROMS.items()):
        data = build_ines(prog)
        with open(os.path.join(out, name + ".nes"), "wb") as f:
            f.write(data)
        print("%-18s %d bytes" % (name + ".nes", len(data)))


if __name__ == "__main__":
    main()
