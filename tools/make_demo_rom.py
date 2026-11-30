#!/usr/bin/env python3
"""Generate the public-safe demo ROM "NRT Demo": our own program, graphics and sounds, assembled with nes1's mini assembler.

    python tools/make_demo_rom.py [OUT.nes] [--replay]   # default: platform/web/demo/nrt_demo.nes (+ nrt_demo.in)

What it does: a scrolling two-colour grid with the title, a ball you move with the D-pad (it wraps at the edges), and
three sounds - A: a pulse beep whose pitch follows the ball's X position, B: a noise hit, Select: a triangle note.
Start puts the ball back in the middle. It exists so the web build has something we may publish (commercial games stay
private, plan section 12) and so every front end has a ROM that exercises video, scrolling, input and all channels.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (os.environ.get("NES1_DIR"), os.path.join(HERE, "..", "deps", "nes1")):
    if _d and os.path.exists(os.path.join(_d, "tool", "make_probe_rom.py")):
        sys.path.insert(0, os.path.join(_d, "tool"))
        break
from make_probe_rom import PREAMBLE, build_ines, vectors, wait_vbl  # noqa: E402

TILES = {
    0: ["........"] * 8,
    1: ["11111111", "1.......", "1.......", "1.......", "1.......", "1.......", "1.......", "1......."],
    2: ["22222222", "2.......", "2.......", "2.......", "2.......", "2.......", "2.......", "2......."],
    3: ["3......3", "33.....3", "3.3....3", "3..3...3", "3...3..3", "3....3.3", "3.....33", "3......3"],   # N
    4: ["333333..", "3.....3.", "3.....3.", "333333..", "3..3....", "3...3...", "3....3..", "3.....3."],   # R
    5: ["3333333.", "...3....", "...3....", "...3....", "...3....", "...3....", "...3....", "...3...."],   # T
    6: ["333333..", "3.....3.", "3.....3.", "3.....3.", "3.....3.", "3.....3.", "3.....3.", "333333.."],   # D
    7: ["3333333.", "3.......", "3.......", "333333..", "3.......", "3.......", "3.......", "3333333."],   # E
    8: ["3.....3.", "33...33.", "3.3.3.3.", "3..3..3.", "3.....3.", "3.....3.", "3.....3.", "3.....3."],   # M
    9: [".33333..", "3.....3.", "3.....3.", "3.....3.", "3.....3.", "3.....3.", "3.....3.", ".33333.."],   # O
    10: ["..3333..", ".322223.", "32111123", "32111123", "32111123", "32111123", ".322223.", "..3333.."],   # ball
}


def chr_rom():
    data = bytearray(0x2000)
    for idx, rows in TILES.items():
        for y, row in enumerate(rows):
            lo = hi = 0
            for x, c in enumerate(row):
                v = 0 if c == "." else int(c)
                lo |= (v & 1) << (7 - x)
                hi |= ((v >> 1) & 1) << (7 - x)
            data[idx * 16 + y] = lo
            data[idx * 16 + 8 + y] = hi
    return bytes(data)


PALETTE = [0x0F, 0x01, 0x11, 0x30] * 4 + [0x0F, 0x16, 0x27, 0x30] * 4

PROGRAM = PREAMBLE + wait_vbl(1) + wait_vbl(2) + """
    LDA #$3F
    STA $2006
    LDA #$00
    STA $2006
    LDX #0
pl:
    LDA paltab,X
    STA $2007
    INX
    CPX #32
    BNE pl
    LDA #$20
    STA $05
    JSR grid
    LDA #$24
    STA $05
    JSR grid
    LDA #$20
    STA $2006
    LDA #$6A
    STA $2006
    LDX #0
tt:
    LDA title,X
    STA $2007
    INX
    CPX #8
    BNE tt
    LDA #$78
    STA $01
    LDA #$70
    STA $02
    LDA #$00
    STA $03
    STA $04
    LDA #$0F
    STA $4015
    LDA #$40
    STA $4017
    LDA $2002
    LDA #$80
    STA $2000
    LDA #$1E
    STA $2001
spin:
    JMP spin

grid:
    LDA $05
    STA $2006
    LDA #$00
    STA $2006
    LDY #0
gr:
    LDX #0
gc:
    TXA
    STY $06
    EOR $06
    AND #1
    CLC
    ADC #1
    STA $2007
    INX
    CPX #32
    BNE gc
    INY
    CPY #30
    BNE gr
    LDX #64
    LDA #0
ga:
    STA $2007
    DEX
    BNE ga
    RTS

readpad:
    LDA #1
    STA $4016
    LDA #0
    STA $4016
    LDX #8
rp:
    LDA $4016
    LSR A
    ROR $00
    DEX
    BNE rp
    RTS

nmi:
    PHA
    TXA
    PHA
    TYA
    PHA
    LDA #$02
    STA $4014
    LDA $00
    STA $07
    JSR readpad
    LDA $00
    AND #$40
    BEQ nl
    LDA $01
    SEC
    SBC #2
    STA $01
nl:
    LDA $00
    AND #$80
    BEQ nr
    LDA $01
    CLC
    ADC #2
    STA $01
nr:
    LDA $00
    AND #$10
    BEQ nu
    LDA $02
    SEC
    SBC #2
    STA $02
nu:
    LDA $00
    AND #$20
    BEQ nd
    LDA $02
    CLC
    ADC #2
    STA $02
nd:
    LDA $00
    AND #$08
    BEQ ns
    LDA #$78
    STA $01
    LDA #$70
    STA $02
ns:
    LDA $02
    STA $0200
    LDA #$0A
    STA $0201
    LDA #$00
    STA $0202
    LDA $01
    STA $0203
    LDA $00
    AND #$01
    BEQ nb
    LDA $07
    AND #$01
    BNE nb
    LDA #$BF
    STA $4000
    LDA $01
    LSR A
    CLC
    ADC #$40
    STA $4002
    LDA #$F8
    STA $4003
nb:
    LDA $00
    AND #$02
    BEQ nq
    LDA $07
    AND #$02
    BNE nq
    LDA #$1F
    STA $400C
    LDA #$06
    STA $400E
    LDA #$18
    STA $400F
nq:
    LDA $00
    AND #$04
    BEQ nz
    LDA $07
    AND #$04
    BNE nz
    LDA #$FF
    STA $4008
    LDA $02
    CLC
    ADC #$60
    STA $400A
    LDA #$F8
    STA $400B
nz:
    INC $03
    LDA $03
    LSR A
    STA $2005
    LDA #$00
    STA $2005
    LDA #$80
    STA $2000
    PLA
    TAY
    PLA
    TAX
    PLA
    RTI
irq:
    RTI

title:
    .byte 3,4,5,0,6,7,8,9
paltab:
    .byte """ + ",".join("$%02X" % v for v in PALETTE) + """
""" + vectors()


def build():
    return build_ines(PROGRAM, chr_rom(), mirroring=1)


def fnv1a64(data):
    value = 14695981039346656037
    for byte in data:
        value = ((value ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return value


def replay(data, frames=600):
    """A scripted NESINPUT 1 session: walk right, up, left, press A/B/Select, reset the ball with Start."""
    script = [(1, 59, 0x00), (60, 139, 0x80), (140, 199, 0x10), (200, 279, 0x40), (280, 339, 0x20)]
    taps = {70: 0x01, 150: 0x02, 210: 0x04, 290: 0x01, 360: 0x08, 400: 0x81, 450: 0x82}
    lines = ["NESINPUT 1", "rom_size=%d" % len(data), "rom_hash=%016X" % fnv1a64(data), "fourscore=0", "port0=1", "port1=1",
             "port2=0", "ram_init=0", "data"]
    for f in range(1, frames + 1):
        pad = 0
        for a, b, v in script:
            if a <= f <= b:
                pad |= v
        pad |= taps.get(f, 0)
        lines.append("00 %02X 00 00 00" % pad)
    return "\n".join(lines) + "\n"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = args[0] if args else os.path.join(HERE, "..", "platform", "web", "demo", "nrt_demo.nes")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    data = build()
    with open(out, "wb") as f:
        f.write(data)
    print("%s: %d bytes" % (out, len(data)))
    if "--replay" in sys.argv:
        path = os.path.splitext(out)[0] + ".in"
        with open(path, "w") as f:
            f.write(replay(data))
        print("%s: scripted replay, 600 frames" % path)


if __name__ == "__main__":
    main()
