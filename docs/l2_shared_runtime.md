# L2 design (draft for review): the shared runtime

Status: **done 2026-12-29** (D10-D12); results in section 7. Roadmap step L2 ([roadmap.md](roadmap.md)): a hand-written runtime that every lifted game
links against, replacing the LLM-written front end (`nesrecomp/frontend/`, the old `lifted_c/platform/` and `web/`).
Decisions D2 (shared runtime, no LLM front end) and D3 (no interpreter fallback) apply.

## 1. What the lifted C needs

The lifted program talks to the machine through five things only (`nesrecomp/include/nes_io.h`, `nes_platform.h`):

| Interface | Meaning |
|---|---|
| `GameState g` | the 2 KB of CPU RAM, owned by the lifted code |
| `uint8_t nes_io_read(uint16_t addr)` | a read of `$2000-$401F` (PPU, APU status, pads) |
| `void nes_io_write(uint16_t addr, uint8_t v)` | a write of `$2000-$401F` (PPU, APU, OAM DMA, pad strobe) |
| `void wait_for_nmi(void)` | the game waits for the next frame's NMI (the `LDA ram_nmi_wait / BNE` spin loops) |
| `void nmi_handler(void)` | provided by the lifted code (`vec_C0FA_NMI`); the runtime calls it once per frame |

and `pacman_run()` (generated trampoline, never returns) as the entry point.

## 2. Proposal: the runtime is nes1's machine with the CPU replaced by the lifted C ("lifted mode")

`nes1`'s portable core already has everything except the CPU's role: the PPU (FCEUX-identical), the APU and its sound
synthesis (`nrt_audio_*`), the controllers, OAM DMA, the mappers, the frame scheduler, the palette (`nrt_video.h`). A small
**lifted mode** is added to the core:

| Function (new, in `nrt.h`) | Does |
|---|---|
| `nrt_lifted_begin(m)` | the CPU stops executing instructions; it only lets time pass (cycles go on, so the APU and the frame IRQ keep running) |
| `nrt_lifted_read(m, addr)` / `nrt_lifted_write(m, addr, v)` | the same bus access the CPU would make (`Cpu::mem_read/mem_write`: PPU registers, `$4014` DMA, APU, pads), at the current machine time |
| `nrt_lifted_run_to_nmi(m)` | runs the machine (PPU, APU) until the next NMI would be taken; returns with the frame picture complete |

The host side (shared by all games, hand-written, no LLM) implements the five interfaces on top of it:

- `nes_io_read/write` call `nrt_lifted_read/write`.
- `wait_for_nmi()` calls `nrt_lifted_run_to_nmi()` (this renders the rest of the frame), hands the finished picture and the
  audio samples to the platform, reads the controllers (or the replay file), then calls `nmi_handler()` and returns.
- A `$2002` read that finds the vblank flag clear lets the machine run until the flag is set (the reset code's two vblank
  waits are such loops; without time passing they would never end).

### Timing model (roadmap section 5): option 2, synchronisation points

The C has no cycle counts. Machine time advances only in `wait_for_nmi()` and in `$2002` polls; every other hardware access
happens at the machine time where the last of those left off, which is at the start of vblank, right after the NMI. That
is exact for a game that touches the PPU only in vblank. **To be measured before building**: whether Pac-Man makes any
PPU access while a visible line is drawn (a script over `nes1` instruction traces of the whole movie, every 97th frame).
If it does not, the runtime's pictures can be **identical to nes1's (= FCEUX's) frame for frame**, which is a much stronger
gate than the old one (120 frames at an offset of 0-24 frames). Games with mid-frame effects (sprite-0 split, MMC3 IRQ)
need more (L3b, L7): for example a sprite-0 poll lets time run until the hit flag is set, like the `$2002` poll above.

### Where the code lives

| Part | Repository | Why |
|---|---|---|
| lifted mode (`nrt_lifted_*`) | `nes1` `core/` | it is machine behaviour, next to the CPU it replaces (D8/D9: one NES implementation) |
| host layer: `nes_io_*`, `wait_for_nmi`, frame loop, replay input, frame digests, WAV | `nes1` `core/lifted/` (C, one file) | shared by every game; no game knowledge |
| platforms: SDL2 desktop (Linux, Windows), Emscripten web, headless test runner | `nes1` `platform/`, from the old `platform/desktop`, `platform/web` (tag `pre-restructure`), reduced | shared; nes1's Win32 program can later use the same |
| per game: the lifted C, `pacman_units.h`, `pacman_main.c` | the output folder (`lifted_c/`), written by `nesrecomp1` | unchanged |
| build | `package` copies the runtime sources it needs into `lifted_c/runtime/` and writes `lifted_c/CMakeLists.txt` | the output folder stays self-contained (principle 2: everything outside `docs/` is written by nesrecomp1) |

Web: the lifted program blocks in `wait_for_nmi()`, the browser needs to get control back every frame; Emscripten's
Asyncify (`emscripten_sleep(0)` inside `wait_for_nmi`) does that without changing the lifted C.

## 3. What is retired

`nesrecomp/frontend/` (SPEC.md, prompts, LLM gate, palette), `package --frontend`, and in the output folder the old
`platform/`, `web/`, `assets/`, `Makefile` (replaced by `runtime/`, `CMakeLists.txt`, built players). The reference frame
hashes (`games/pacman/frontend_golden.json`) stay as a test in `check`.

## 4. Gate

1. Builds on Linux (SDL2 player, headless runner) and with Emscripten (web page), warning-free.
2. Headless runner, Pac-Man, the whole movie (113,002 frames): the frame digest of **every** frame equals `nes1`'s run of
   the original ROM (no offset); the 120 committed reference frames are a subset. If the measurement of section 2 shows
   mid-frame PPU accesses, the gate is stated per frame with the exceptions listed.
3. Sound: the WAV of the first 3,000 frames equals `nes1`'s audio output of the original for the same frames (same APU
   model, same register writes at the same frames; to be confirmed that the sample streams line up).
4. Plays by hand: SDL2 window with sound and keyboard / game controller; the web page.

## 5. Steps

1. Measure Pac-Man's PPU access timing (VM).
2. Lifted mode in `nes1` core; headless runner; gate 2 on the VM.
3. SDL2 and web players; gate 1, 3, 4.
4. `package` builds `lifted_c/` with the runtime; retire `nesrecomp/frontend/`; `check` keeps the reference-frame test;
   docs; regenerate the output folder.

## 6. Decisions (taken 2026-12-29)

- **D10 where the runtime lives**: accepted as proposed (lifted mode and players in `nes1`, copied into the output folder by
  `package`). Alternative: everything in `nesrecomp1/runtime/`.
- **D11 timing model**: accepted: option 2 (synchronisation points: vblank, `$2002` polls; later sprite-0 polls and IRQs), measured per
  game. Option 1 (cycle costs from the original code) only if a game needs it.

## 7. Results so far (2026-12-29, VM)

| Step | Result |
|---|---|
| Measurement | Over 1,165 frames of the whole movie (every 97th), almost every PPU access is in vblank; a few hundred are made while a visible line is drawn, at stage set-up (`$2001` written at line 5, `$2000` at line 90, VRAM writes at lines 38-59). |
| Lifted mode (nes1 `core/`) | `nrt_lifted_begin/frame_a/frame_b/read/write`; the frame scheduler split at the NMI point (`run_frame` = part A, NMI, part B, unchanged behaviour). Regression: nestest 8,991/8,991, reference frames 120/120, isolation test ok, whole-movie trace byte-identical to before. |
| Host and headless player (nes1 `core/lifted/`, `platform/lifted/`) | The lifted Pac-Man plays the whole movie in 80 s. Fixes found on the way: OAM DMA copies the page from the lifted game's RAM; a pad read sees the operand's high byte on the bus (open-bus bits); a vblank poll is 16 clear `$2002` reads in a row (a single read only resets the latch). Hardware accesses identical to the original's over the first 40 frames (runs of `$2002` polls collapsed). |
| Compared NMI by NMI (pads given by NMI number, `--nmi-frames`) | Of 112,957 NMIs: picture equal in 112,917, nametables and palette in 112,924, OAM in all. Every difference is the frame right after a screen that the game draws with the NMI turned off. |
| Compared frame by frame | Not equal: the game turns the NMI off 51 times to draw a screen (title, maze, intermission); the original spends real time there (9,000-54,000 cycles, 42 frames over the movie), the lifted C none, so it runs ahead by up to a frame per screen and the movie's pads land at other moments. A cost table from the recording (mean cycles between two accesses, by kind) predicts the length of these stretches only to -23 % ... +92 %: not good enough to place the frame boundary. |
| Gate (VM, `python3 -m nesrecomp package`) | `package` copies the runtime (20 files) into `lifted_c/runtime/` and writes `CMakeLists.txt`; `check/runtime.py`: builds `pacman-headless`, plays the whole movie, NMI by NMI: picture 112,917, nametables/palette 112,924, sprite memory 112,957 of 112,957 equal; every difference is next to one of the 51 screens drawn with the NMI off: **PASS**; `nes1` against the 120 committed reference frames: 120/120. SDL2 build (`build/pacman`, 600 frames at about 600 fps with the dummy video driver) and Emscripten build (`pacman.html/.js/.wasm/.data`, 1.3 MB wasm) without warnings. Not done: sample-by-sample sound comparison (gate 3), play by hand (gate 4, needs a person). |

**Decided 2026-12-29 (D12): (a) for L2.** Screens drawn with the NMI off take no time in the runtime; the L2 gate is
"identical NMI by NMI, except the frame after an NMI-off screen"; replays of FCEUX movies use pads per NMI (made by the
tools from the nes1 recording); frame identity is L3b's (option b or c then). The options were: (a) accept for L2 (screens drawn with the NMI off take no time; interactive play is unaffected; replays of FCEUX movies are converted to "pads per NMI" by the tools from the nes1 recording), and leave frame identity to L3b; (b) cycle costs from the original code (roadmap section 5, option 1) for the code that runs with the NMI off; (c) a per-game table, made by the tools from the nes1 recording, of how many frames each kind of NMI-off stretch takes.

## 8. Follow-up: L3b (2026-12-29)

Measured in `nes1` over the whole movie: Pac-Man touches the PPU during visible lines in 94 frames only, all inside the 51
screens drawn with the NMI off (each starts about 1,000 cycles after the NMI, when the main code turns the NMI off; 21
distinct access sequences; 9 repeat with identical cycle offsets, the others within about 210 cycles). So D12's NMI-level
identity is the whole remaining gap to frame and scanline identity. Decided (D13): L3b is closed for now with that result;
the fix, a per-game timing table made by the tools from the `nes1` recording and followed by the host, is kept for later.
