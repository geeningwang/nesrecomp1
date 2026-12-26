# Specification: the playable front end for the lifted Pac-Man program

This is the input of the front-end generation step (`nesrecomp/frontend/generate.py`). The Copilot CLI writes the
front end from this document; an automatic gate (`nesrecomp/frontend/check.py`) compares its pictures with the committed
reference digests (`games/<game>/frontend_golden.json`, made once with a reference implementation) and checks sound,
command line and builds.

## 1. Deliverables

1. `platform/pacman_play.c`: one C99 file. Compiles with `-std=c11 -Wall` and no warnings under three configurations:
   - desktop: includes `<SDL.h>` (SDL2), links `-lm` and SDL2 (`sdl2-config --cflags --libs`);
   - headless: `-DNO_SDL`, no SDL, only libc and libm (used by the tests);
   - browser: `emcc` with `-sASYNCIFY` (the macro `__EMSCRIPTEN__` is defined; no SDL there).
2. `web/index.html`: the page for the browser build (canvas, keyboard, sound start on first click). It loads
   `pacman_play.js` (produced by `emcc`; the build command is in `web/build_web.sh`, which you also write).
3. `Makefile` in the package root with the targets `all` (SDL2 build, binary `pacman_play`) and `headless` (binary
   `pacman_play_headless`); both compile `src/*.c program/pacman_main.c platform/pacman_play.c`.

Everything else is given (read-only): `include/` (`pacman_ram.h`, `nes_io.h`, `nes_platform.h`, `pacman_units.h`), `src/`
(the lifted game), `program/pacman_main.c` and `program/main.h` (`pacman_run()`), `assets/pacman_chr.bin` (the game's 8192 bytes
of pattern data), `assets/palette.py` (the 64-entry colour palette, section 6).

## 2. What the lifted program needs from the front end

The lifted game never touches hardware directly. The front end must define:

- `GameState g;` (the type is in `pacman_ram.h`; `g.raw[0..2047]` is the console's 2 KB RAM; the game uses all of it).
- `uint8_t nes_io_read(uint16_t addr)` and `void nes_io_write(uint16_t addr, uint8_t value)`: every access the game makes to
  `$2000-$3FFF` (PPU registers, mirrored every 8 bytes) and `$4000-$4017` (APU, pads, OAM DMA).
- `void wait_for_nmi(void)`: called by the game when it has finished a frame (the original spins on a flag that the NMI
  handler clears). It must run one frame of the console and then call `void nmi_handler(void)` (lifted code, declared in
  `nes_platform.h`) exactly when the real NMI would run.
- `int main(...)`: starts `pacman_run()` (never returns), after loading the pattern data.

`pacman_run()` starts at the reset code; the game then runs forever. A soft reset (F1) must restart it with RAM, VRAM, OAM
and palette kept, the PPU control/mask/latch registers and the sound unit cleared (use `setjmp`/`longjmp` out of
`wait_for_nmi`); a power cycle (F2) additionally clears RAM, VRAM, OAM, palette. In the browser build a reset reloads the page.

## 3. The frame loop (the order matters)

One call of `wait_for_nmi()` is one video frame:

1. **Draw the picture of this frame** from the PPU state as it is now (the game only changes the picture during vblank, i.e.
   inside the NMI handler, or while rendering is switched off). Fill the 256x240 frame buffer (section 5).
2. Produce this frame's audio samples (section 7) and, in test modes, print/dump as asked on the command line.
3. Desktop/browser: show the picture, queue the audio, poll input, pace to 60.0988 Hz (the audio queue is the clock on the
   desktop; a performance counter if there is no audio device; `setTimeout`/`await` in the browser build).
4. **Vblank**: count the frame (`frame_no++`), set the vblank flag, and if the PPU control register bit 7 is set call
   `nmi_handler()` (it runs to completion; inside it the game reads/writes registers and `$4014`). Afterwards clear the
   vblank flag.

Reads of `$2002` happen in two ways: inside the NMI handler (vblank flag set, reading returns it and clears it) and in the
reset code, which polls `$2002` in a loop waiting for vblank while the NMI is still disabled. To let that loop end, when
`$2002` is read outside the NMI while control bit 7 is clear, count the reads and on every third read set the vblank flag
and increase `frame_no` (a frame passes). The pad replay (section 8) is indexed by `frame_no`.

## 4. PPU registers (canonical `$2000-$2007`, address & 7)

Use the usual loopy model: `v`, `t` (15 bits), fine X (3 bits), write toggle `w`.

- `$2000` control: `t` bits 10-11 = value bits 0-1; bit 2 = VRAM increment 32 (else 1); bit 3 sprite pattern table
  (`$1000`), bit 4 background pattern table (`$1000`), bit 5 8x16 sprites, bit 7 NMI enable.
- `$2001` mask: bit 0 greyscale, bit 1 show background in the left 8 pixels, bit 2 show sprites there, bit 3 background on,
  bit 4 sprites on, bits 5-7 colour emphasis.
- `$2002` status read: returns the vblank flag in bit 7 (other bits 0), then clears the flag and `w`.
- `$2003` OAM address, `$2004` OAM data write (increments the address), `$2004` read returns `oam[addr]`.
- `$2005` scroll: first write: `t` coarse X = value>>3, fine X = value&7; second write: `t` coarse Y = value>>3, fine Y =
  value&7; toggles `w`. `$2006` address: first write `t` high byte (value & 0x3F, bit 14 cleared), second write low byte, then
  `v = t`. `$2007` data: write to VRAM address `v & 0x3FFF` then `v += increment`; read is buffered (the value returned is the
  previous buffer, except palette addresses `$3F00+`, which return directly while the buffer receives the nametable
  byte underneath).
- `$4014` OAM DMA: copies the 256-byte page `g.raw[(value & 7) * 256 ...]` into OAM starting at the OAM address.
- VRAM map: `$0000-$1FFF` pattern table = the 8192 bytes of `assets/pacman_chr.bin`, **read-only** (writes ignored);
  `$2000-$3EFF` nametables with **horizontal mirroring** (`$2000` and `$2400` are one 1 KB page, `$2800` and `$2C00` the other);
  `$3F00-$3FFF` palette (32 bytes, 6-bit values; `$3F10/14/18/1C` mirror `$3F00/04/08/0C`).

## 5. The picture (frame buffer contract; compared byte for byte with the reference digests)

The frame buffer is 256x240 bytes, row-major. Each byte is `(nes_colour & 0x3F) | flag`, where `flag` is `0x80` when the
emphasis bits are 0, `0x40` when they are 1-6, `0xC0` when all three (7). With greyscale set the colour is `& 0x30`.

Draw it as the PPU does, line by line (y = 0..239), starting with `v = t`:

- If neither background nor sprites are enabled the whole picture is the backdrop colour (`palette[0] & 0x3F`) with the flag.
- **Background** (when enabled; in the left 8 pixels only if mask bit 1): for each line fetch 33 tiles starting at `v` (coarse
  X wraps from 31 to 0 and toggles bit 10 of `v`): name table byte at `0x2000 | v & 0x0FFF`, attribute byte at
  `0x23C0 | (v & 0x0C00) | ((v >> 4) & 0x38) | ((v >> 2) & 0x07)`, pattern bytes at `(ctrl bit 4 ? 0x1000 : 0) + tile * 16 +
  fine Y` and `+ 8`. Colour = palette `[attribute pair << 2 | 2-bit pixel]`, or the backdrop for pixel 0. Fine X selects the
  first pixel. At the end of a line: fine Y += 1; when it overflows, coarse Y += 1 with wrap 29 -> 0 toggling bit 11 (and 31 ->
  0 without toggling); then copy coarse X and bit 10 from `t` into `v`.
- **Sprites** (when enabled; in the left 8 pixels only if mask bit 2): OAM holds 64 sprites of 4 bytes (Y, tile, attribute, X).
  Sprites are evaluated one line late: sprite `n` covers screen line `L` if `0 <= (L - 1 - Y) < height` (height 8 or 16). At most
  8 sprites per line, taken in OAM order; further ones are ignored. The lowest sprite number wins when sprites overlap. Pattern
  address for 8x8: `(ctrl bit 3 ? 0x1000 : 0) + tile * 16 + row`; for 8x16: table from bit 0 of the tile, tile `& 0xFE`, rows 8-15
  from the next tile. Attribute bits: 0-1 palette (sprite palette `0x10 | palette << 2 | pixel`), 5 behind the background (the
  sprite pixel is hidden where the background pixel is non-zero), 6 flip horizontal, 7 flip vertical (for 8x16 it flips all
  16 rows). Pixel 0 is transparent. Line 0 shows no sprites.
- Sprite 0 hit and sprite overflow flags are not needed.

## 6. Colours on screen

The desktop and browser versions convert frame-buffer bytes to RGB with the reference palette
(`assets/palette.py`, list `PALETTE`, 64 entries of 0xRRGGBB; emphasis flag `0x40` dims by 7/8, `0xC0` by 3/4). Copy that table.
The test mode `--ppm` writes the picture with the same conversion.

## 7. Sound

A model of the NES 2A03 audio unit, mono, 48000 Hz, signed 16 bit. Each frame produces
`48000 / 60.0988` samples (keep the fraction between frames). The game writes `$4000-$4017` inside the NMI.

- Pulse 1 and 2: duty (4 patterns), length counter (standard length table), envelope (or constant volume), sweep unit with the
  pulse-1 one's-complement difference, period < 8 or target > `$7FF` mutes; timer in CPU cycles (1.789773 MHz).
- Triangle: 32-step sequence, linear counter and length counter. Noise: 15-bit LFSR with both modes, period table (NTSC),
  envelope, length counter. DMC: not needed (the game does not use it).
- `$4015` write enables channels (disabling clears the length counter); read returns the length-counter-active bits.
- `$4017` bit 7 selects the 5-step frame sequencer (the game uses it), else 4-step; the sequencer clocks envelopes/linear counter
  and length/sweep at the usual CPU cycle counts (3729, 7457, 11186, 14915, and 18641 in 5-step mode).
- Mix with the standard non-linear formulas (`95.88 / (8128 / (p1 + p2) + 100)` and `159.79 / (1 / (t/8227 + n/12241) + 100)`),
  average the output over the CPU cycles of each sample, remove the DC offset (one-pole high-pass), scale to about +-12000.

## 8. Controllers and replay

`$4016` write: bit 0 is the strobe; a 1 -> 0 transition latches both pads. Reads of `$4016` (pad 1) and `$4017` (pad 2) return
bit 0 = next button in the order A, B, Select, Start, Up, Down, Left, Right, then 1 after eight reads; while the strobe is 1 a read
returns the A button. Only bit 0 is used. Pad bytes: A = 1, B = 2, Select = 4, Start = 8, Up = 16, Down = 32, Left = 64, Right = 128.

Replay (`--input FILE`, pad 1): either an FCEUX movie (`.fm2`, lines `|0|RLDUTSBA|........||`, one per frame; `.` means not pressed,
Right is the first letter and bit 7) or a controller file with one line per frame `P1 P2` in hex bytes (lines not starting with
two hex numbers are ignored). The state used at a latch is line number `frame_no` (clamped to the last line).

Keys (desktop and browser): arrows, X = A, Z = B, Right Shift or Backspace = Select, Enter = Start; player 2: I/K/J/L, O = A, U = B,
Right Ctrl = Select, H = Start. Desktop also: F1 reset, F2 power cycle, P pause, F11 or Alt+Enter fullscreen, Esc quit, SDL game
controllers (D-pad or left stick; A/Y = A, X/B = B, Back = Select, Start = Start). Browser: P pause, M mute, F1/F2 reload.

## 9. Command line (desktop and headless; this is what the tests use)

```
--chr FILE       pattern data: 8192-byte raw file or a .nes file (default search: assets/pacman_chr.bin, ../assets/pacman_chr.bin)
--scale N  --fullscreen  --par  --no-audio
--headless       no window (always on in the -DNO_SDL build)
--frames N       stop (exit 0) at the start of the frame in which frame_no >= N, after writing --ppm/--wav
--input FILE     pad 1 replay
--hash LIST      comma-separated frame numbers; when frame_no first reaches each one, print `frame N FB=XXXXXXXXXXXXXXXX\n` (several numbers can be due at the same frame: print all of them, in ascending order)
                 where the digest is hash64 of the 61440 frame-buffer bytes (below), 16 upper-case hex digits
--ppm FILE       write the last picture as a binary PPM (P6) when stopping
--wav FILE       write all generated audio as a 16-bit mono 48000 Hz WAV when stopping (valid header, sizes filled in)
```
The picture hashed or written is the one drawn in step 1 of the frame loop of the frame being waited on. `hash64` (written out
in the front end): `mix(h, w): h ^= w; h *= 0x9E3779B97F4A7C15; h ^= h >> 32;` all 64-bit; start `h = mix(0xCBF29CE484222325,
n)` with `n` = 61440; for each 8-byte little-endian word `h = mix(h, word)`; tail bytes (none for 61440) packed little-endian;
return `mix(h, tail)`.

## 10. Desktop (SDL2)

256x240 streaming texture, integer scaling with letter-boxing (`--par`: logical width 256 * 8/7), 16-bit mono audio queue (about
5 frames queued; wait while more), game controllers, keys as in section 8, window title "Pac-Man (lifted C)". Without an audio
device run silent paced by the performance counter.

## 11. Browser (Emscripten, `-sASYNCIFY`)

The blocking game loop yields to the browser inside `wait_for_nmi`. Use `EM_JS`/`EM_ASYNC_JS`: draw the RGBA frame to the
canvas, schedule the frame's samples with the Web Audio API (`AudioContext` at 48000 Hz, created and resumed on the first key or
click, kept in the page's `Module.audio`), keep the pad bytes in `Module.pads[0..1]` (written by the page's key handlers), pace with
`setTimeout` to 60.0988 Hz, wait while `Module.paused`. The page also handles P, M, F1, F2 (reload). Do not use `setjmp`/`longjmp`
in this build.

## 12. What the gate checks (so aim at it)

- builds: headless with gcc/clang, SDL2 if `sdl2-config` exists, `emcc` if it exists;
- pictures: the frames named in `frontend_golden.json` (reference digests of 120 frames of a 3,000-frame replay) must be reproduced
  byte for byte, allowing a frame offset k of 0-24 per frame (the offset is constant in a phase; it can jump when the reset or wait-for-vblank polling count differs from the reference's) (your frame f+k equals the reference's frame f; the reference counts a few more vblanks than a model that has no CPU
  cycles); at least 95% of the golden frames must match and the attract-mode animation frames must agree on one offset;
- sound: during the first 3,500 frames of the long replay the WAV is silent, later at least 40 of the following seconds are
  audible (RMS above 200) and the loudest second is not clipped flat;
- command line: all options above work.
