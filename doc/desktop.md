# Desktop player (M3): Windows, Linux, SteamOS

`platform/desktop/main.cpp` is the SDL2 front end. It only decides *when* to call `nrt_run_frame`; the core stays
deterministic. One source builds two programs:

| Target | What it is |
|---|---|
| `game_<slug>` | one game with its generated code and ROM image linked in (self-contained; no ROM file needed) |
| `nrt_play game.nes` | any supported `.nes` (mappers 0, 1, 2, 3, 4, 5, 7, 91; MMC5 without work RAM), interpreter only |

## Build

```
python tools/gen_insn.py --game "Mappy"
python tools/gen_registry.py --file registry_mappy.c mappy
cmake -S . -B build -DNRT_DESKTOP=ON -DNRT_GAMES="mappy" -DCMAKE_BUILD_TYPE=Release [-DSDL2_DIR=<dir with sdl2-config.cmake>]
cmake --build build --config Release
```
Windows (MSVC): unzip the SDL2 "devel VC" package and pass `-DSDL2_DIR=<SDL2>/cmake`; copy `lib/x64/SDL2.dll` next to the
executables. Linux: `apt install libsdl2-dev`. `generated/` is a build artefact and is never committed; a `game_<slug>`
executable contains the game's code and is therefore not distributable.

## Use

Keys, player 1: arrows = D-pad, X = A, Z = B, Right Shift or Backspace = Select, Enter = Start. Player 2: I/K/J/L, O = A,
U = B, Right Ctrl = Select, H = Start. SDL game controllers work for both players (D-pad or left stick, south/west = B,
east/north = A, Back = Select, Start = Start). F1 soft reset, F2 power cycle (battery RAM is kept), F11 or Alt+Enter
fullscreen, P pause, Esc quit.

Options: `--scale N`, `--fullscreen`, `--par` (8:7 pixel aspect), `--rate HZ`, `--no-audio`, `--sav FILE`, `--input
REPLAY`, `--frames N`, `--hash LIST`, `--wav FILE`, `--ppm FILE`, `--seconds S`, `--stats`, `--headless`.

- **Video**: 256x240 texture, integer scaling with letterboxing; the palette is nes1's (measured from FCEUX). The frame
  buffer keeps only two emphasis-flag bits, so colour emphasis is shown as dimming, not as the exact tint.
- **Audio**: mono, 48 kHz by default, queued to SDL; the audio clock paces the game (about 100 ms queued). Without an
  audio device a 60.0988 Hz clock paces it. Audio synthesis is described in `runtime.md`.
- **Saves**: a battery cart reads and writes `<rom>.sav` (or `<slug>.sav`, or `--sav FILE`) as the raw 8 KB of work RAM;
  it is flushed every 5 s and at exit.
- **Replays** (`--input`): NESINPUT 1 files, including reset and power commands, as used by the oracle tools.

## Verification

All of it runs without a screen or a sound card.

| Check | How | Result |
|---|---|---|
| Frames equal the oracle | `tests/check_frame_hash.py`: the front end prints the oracle's frame digest (`FB`) after chosen frames of a replay; FCEUX's digest of the same frames is the reference (`--write-golden` records it, `--golden` compares later, hashes only) | identical on Windows (MSVC) and Linux (GCC): Mappy TAS (generated code) at 8 frames of 600, and our demo ROM at 10 frames of 600 (interpreted on both, recompiled on Linux) |
| The SDL path | the same check without `--headless`, with `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy`, and on Linux under `xvfb-run` (a real X11 window, dummy audio) | identical |
| Pacing | `--seconds 6 --stats`, no audio: 60.11 fps; with the audio clock the SDL *dummy* driver runs about 6% fast (it sleeps whole milliseconds per buffer), real devices are exact | 60.1 fps |
| Sound | `tests/check_audio.py` on seven ROMs from `tools/make_audio_roms.py` (the pitch is measured from the WAV): pulse 440.4 Hz, pulse 880.8 Hz, triangle 220.2 Hz, DMC 4143 Hz, noise broadband, silence and a muted channel silent | identical on both platforms |
| Real playing | not done by me: nobody has played a game on a display with speakers yet; that is yours to try |

The Windows VM has no interactive desktop, so a window and real audio device have only been exercised through the dummy
drivers and Xvfb.
