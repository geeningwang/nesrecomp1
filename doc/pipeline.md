# From a disassembly to a native game: the whole process

This is the end-to-end description of how nesrecomp1 turns an NES game into a program for Windows, Linux (SteamOS), the web and,
as a first Renode-verified bring-up, an STM32H743, and how every step is checked against the reference emulator. It names the tool for each step, what goes in, what comes
out, where it runs, and which document has the details. For the reasoning behind the design see [plan.md](plan.md).

## 1. What is being built, and what "correct" means

* **Input:** the 26 ca65 disassemblies in [geeningwang/NES-Games-Disassembly](https://github.com/geeningwang/NES-Games-Disassembly)
  (`deps/disassembly`, pinned), each with a build script, a code/data log (CDL) and usually recorded movies (FM2).
* **Output:** a native program per game: the game's 6502 code translated to C, linked with a portable C++ runtime that models the
  rest of the console (PPU, APU, mappers, timing).
* **Correct means bit-exact with FCEUX 2.6.6.** The same ROM and the same controller input must give the same machine state:
  every CPU register, PPU register, RAM, nametable, palette, OAM, frame buffer pixel, APU register and the instruction-by-
  instruction trace, at chosen frames, scanlines and instructions. Nothing is called correct because it "looks right".
* **The oracle** is the [nes1](https://github.com/geeningwang/nes1) repo (`deps/nes1`): our own emulator, driven to parity with an
  instrumented copy of FCEUX 2.6.6, and the comparison tools. FCEUX is the reference whenever the two disagree.

Two repos, one job:

| repo | role |
|---|---|
| `nes1` | the oracle: emulator, patched FCEUX, state dump format (NESDUMP 3), comparison tools, probe ROM generators |
| `nesrecomp1` | the recompiler, the runtime, the front ends and the gates that compare them with the oracle |

## 2. The pipeline at a glance

```
 deps/disassembly/<Game>/           *.asm  ld65.cfg  CHR  header.bin  _misc/*.cdl  _misc/*.fm2
        |
 [A] tools/build_rom.py             ca65 + ld65  ->  out/<slug>/game.nes  game.dbg  game.map  rom_info.json
        |
 [B] tools/analyze.py, dbg.py,      code map: instruction starts (descent from the vectors + ld65 labels + CDL runs
        cdl.py                      + executed PCs fed back from runs)
        |
 [C] tools/gen_insn.py              generated/<slug>/nrt_game_code.c   one C function per instruction + dispatch tables
        |                           generated/<slug>/nrt_game_data.c   ROM and CHR image (or the split data, section 8)
        |   tools/gen_registry.py   generated/registry*.c              which games are linked in
        v
 [D] runtime/ (C++17, C API)        interpreter, bus, PPU, APU, mappers, audio, battery RAM  -> libnrt
        |
 [E] CMake                          nrt_test (interpreter), nrt_native (generated code), game_<slug> / nrt_play (SDL2),
        |                           nrt_web (Emscripten), nrt_stm32 (arm-none-eabi, -DNRT_STM32=ON)
        |   tools/package_linux.sh  <slug>-linux-x86_64.tar.gz (SteamOS / Linux)
        v
 [F] verification                   every executable vs FCEUX: tools/run_movie_gate.py, run_probe_gate.py, check_*.py,
                                    tests/web/run.mjs, tests/check_stm32.py, split_gate.py
```

The runtime owns everything except the game's CPU code. The CPU code is either generated C (fast path) or the interpreter
(fallback), and both share the same bus, PPU, APU and mappers. That is why a gap in the code map costs speed, never
correctness.

## 3. Stage A: rebuild the ROM (`tools/build_rom.py`)

```
python tools/build_rom.py "Mappy"            # or --all; --ca65 / --ld65 point at the cc65 tools
```
It repeats what the disassembly's own `assemble.bat`/`assemble.sh` do (strip the disassembler prefix with the
`preparations.lua` regex, run ca65 per bank, link with ld65, concatenate header + PRG + CHR), but with debug info always on
(`ca65 -g`, `ld65 --dbgfile`). Output in `out/<slug>/`: `game.nes`, `game.dbg` (symbols, segments, spans, source lines),
`game.map`, `rom_info.json` (header, sizes, hashes, check results). The build passes only if size and identity checks pass.
`out/` is never committed. Runs on the Windows VM, where the cc65 tools are; the results are copied to the Mac and to the
Linux VM.

The debug file is the key input of everything that follows: it says which bytes are instructions, which are `.byte`/`.word`
data, where every label is and which source lines reference it.

## 4. Stage B: find the code (`tools/analyze.py`, `dbg.py`, `cdl.py`)

* `dbg.py` reads the ld65 debug file: segments (CPU address to PRG offset), labels with the bank they live in, spans, typed
  data spans, source lines and label references.
* `cdl.py` reads the FCEUX code/data log of a play-through: which bytes executed, which were read as data, which are DMC samples.
* `analyze.py` does recursive descent from the reset/NMI/IRQ vectors and the code labels, follows branches, `JSR`, `JMP` and
  fall-through, and compares the result with the CDL runs. It reports code the CDL saw but descent cannot reach (indirect
  jumps) and the computed-control-flow sites (`JMP (ind)`, the `RTS` trick, writes into code, code in RAM).

## 5. Stage C: generate C (`tools/gen_insn.py`)

```
python tools/gen_insn.py --game "Mappy"                 # uses out/<slug>/ and the CDL; also --rom x.nes --name x
python tools/gen_registry.py --file registry_mappy.c mappy
```
Every instruction found becomes **one C function** with its opcode, operands, addressing mode and cycle counts as constants.
The body is not written by hand: the operand fetch, the operation and the store are cut out of `runtime/src/nrt_cpu.cpp` (the
interpreter) and pasted in, so the interpreter and the generated code cannot drift apart. At run time the runtime looks up the
function for the real PC (`slot[physical PRG offset]`); no function means the interpreter runs that instruction. Banked boards
are keyed by the *physical* PRG offset, so one function serves a bank wherever it is mapped. Details:
[recompiler.md](recompiler.md).

**Seed feedback loop.** Run a movie, read `coverage.txt` (`tools/coverage_report.py` sums it), and put the interpreted ("missed")
addresses into `games/<slug>/executed_pcs.txt`. `gen_insn.py` loads that file automatically. Target: at least 99.9% of executed
instructions generated. Code that runs from RAM (Zelda) stays interpreted by design. Check the seeds on a **different** movie from the
one they came from: the MMC3 games and Castlevania III reached 99.25-100% that way (the first run without seeds gave 98.1-99.9%).
Seeds only add code-map entries, so they cannot change behaviour; the gates decide that.

`tools/codegen.py` and `tools/size_survey.py` are the earlier page-based spike used for the code-size measurements
([m0_report.md](m0_report.md)); the recompiler that is built and verified is `gen_insn.py`.

## 6. Stage D: the runtime (`runtime/`)

A C++17 core behind a C API (`runtime/include/nrt.h`), the same for every front end. `nrt_cpu.cpp` (bus and interpreter),
`nrt_ppu.cpp` (line-based renderer), `nrt_apu.cpp` (the CPU-visible APU behaviour) and `nrt_audio.cpp` (an independent sound
synthesizer that never changes what the game observes), `nrt_mapper.cpp`, `nrt_machine.cpp` (frame scheduler, API),
`nrt_video.cpp` (palette). Each piece is ported from nes1's parity-verified behaviour. Mappers: 0, 1, 2, 3, 4 (MMC3), 5 (MMC5), 7 and 91 are verified
(MMC5 is limited to boards without work RAM and without expansion audio, split mode and extended attributes). FCEUX is the target where the hardware
and FCEUX differ (no bus conflicts, MMC1's read-modify-write rule, MMC5's line hook and "in frame" flag, mapper 91 keeping its
registers across a power cycle, and others), each recorded in [runtime.md](runtime.md) and the nes1 parity spec (O-44 to O-55).

**Adding a mapper** follows one loop: (1) read what FCEUX does for the registers the game uses (disclose it in the spec when a
probe cannot settle a point); (2) write probe ROMs with `nes1/tool/make_<mapper>_probes.py` (bank state read back through the bus,
drawn frames, IRQ timing, reset) and run them with `tools/run_probe_gate.py --pattern`, which compares every scanline of 300 frames;
(3) for timing-sensitive boards, prove the probes can fail: mutate the model one point at a time and expect a differing probe
(done for MMC3); (4) run the game movies with `tools/run_movie_gate.py` (interpreter first, then generated code); (5) record the
rows in the spec and the table in `runtime.md`. A game without a movie gets a scripted replay (`tools/make_synthetic_input.py`).
When a movie fails, the first difference at frame/scanline/instruction level says what to model (the Castlevania III gate pointed at
a RAM-selected PRG window this way).

## 7. Stages E and F: build, run, front ends

CMake targets:

| target | what it is | where it is used |
|---|---|---|
| `nrt` | the runtime library | everything |
| `nrt_test` | interpreter-only harness with nes1's dump command line | oracle comparison of the runtime |
| `nrt_native` (`-DNRT_GAMES="mappy;..."`) | the same harness with generated code and the game linked in | oracle comparison of generated code |
| `game_<slug>`, `nrt_play` (`-DNRT_DESKTOP=ON`) | SDL2 player: one linked game, or any `.nes` interpreted | Windows, Linux, SteamOS ([desktop.md](desktop.md)) |
| `nrt_web` (`-DNRT_WEB=ON`, `emcmake`) | WebAssembly player (canvas, AudioWorklet, Gamepad, IndexedDB) | browsers ([web.md](web.md)) |
| `nrt_stm32` (`-DNRT_STM32=ON`, `cmake/arm-none-eabi.cmake`) | firmware for an STM32H743: runtime + the demo game + USART3 console | Renode (`platform/stm32/run_renode.sh`), checked by `tests/check_stm32.py` |
| `nrt_isolation_test`, `nesrt_abi_smoke` | API contract and C/C++ linkage tests | regression |

STM32: the cross build and a Renode run exist ([stm32.md](stm32.md)); a board is not chosen and nothing ran on hardware. SteamOS:
`tools/package_linux.sh <build> <slug>` makes a tarball with launcher and `.desktop` file ([steamos.md](steamos.md)); no Deck was used.

## 8. Stage G: the code/data split (a build with no ROM image)

Optional second generation mode: the executable neither loads nor embeds a `.nes`. The code is translated, code addresses and tiny
constants go into the code file, and only the data blocks the game reads stay, as named arrays. The process is:

1. generate with every assembled instruction translated (`gen_insn.py --all-code`);
2. replay the movies and record which PRG bytes the program reads, plus the index values of indexed reads;
3. apply the keep rules (movie evidence, index-range analysis, references from the source, bit narrowing), classify each block
   (code pointer, constant, data), name it from what it contains;
4. generate the split image and run the gate (`tools/split_gate.py`).

Design: [code_data_split.md](code_data_split.md). The method to repeat on another ROM, with a checklist:
[data_block_discovery.md](data_block_discovery.md). Done and gated on Mappy only.

## 9. How correctness is proven

Everything runs the oracle's command line (`<exe> <rom> --dump DIR --frames N --input FILE ...`, see nes1
`doc/state_dump.md`): the executable writes NESDUMP 3 files (CPU, PPU, RAM, work RAM, nametables, palette, OAM, frame buffer,
IO and IRQ state, APU state, instruction-chain hash) and `tool/compare_dumps.py` reports the first difference against FCEUX.

Controller input is deterministic: `tools/make_input.py` converts an FM2 movie into NESINPUT (pads, Four Score, Famicom
adapter, soft reset and power commands); both emulators replay it identically ([replay.md](replay.md)).

| gate | what it proves | tool |
|---|---|---|
| Independent CPU log | the interpreter and generated code execute nestest's 8,991 instructions exactly | `nes1 tool/check_nestest.py` |
| Opcode sweeps | every official and unofficial opcode in many register/flag/memory modes, 120 variants | `nes1 tool/make_opcode_sweep.py`, `run_parity.ps1` |
| Probe ROMs | PPU, APU, mapper, reset and controller behaviour, state at every scanline | `make_probe_rom.py`, `make_mapper_probes.py`, `make_mmc3_probes.py`, `make_mapper91_probes.py`, `make_mmc5_probes.py`, `tools/run_probe_gate.py` |
| Reset and controllers | power/reset command timing, five pad attachments | `check_reset_replay.py`, `check_input_replay.py` |
| Movies | real play: 3,000 frames at every scanline, line-by-line traces of chosen frames, native FM2 playback | `tools/run_movie_gate.py` (steps: convert, divergence, traces, native vs normalized) |
| Coverage | the generated share of executed instructions | `tools/coverage_report.py` |
| Firmware | the STM32 console prints the frame digests of 600 frames of the demo game; all equal FCEUX's, nothing interpreted | `tests/check_stm32.py` (on Renode output) |
| Front ends | frame digests of the desktop (Windows, Linux, under Xvfb) and web (headless Chromium) players equal FCEUX's; measured audio pitches | `tests/check_frame_hash.py`, `tests/web/run.mjs`, `tests/check_audio.py` |
| Split build | 0 interpreted instructions, 0 reads of absent bytes, dumps equal to the full build | `tools/split_gate.py` |
| Python unit tests | converters, readers, decoders, analysis | `python -m unittest discover -s tests -p "test_*.py"` |

A gate passes only when the comparison is identical; a differing byte is a defect in our emulator, runtime or generator,
or a documented FCEUX behaviour that is then reproduced and recorded.

## 10. One game, start to finish

| # | step | command (abridged) | runs on |
|---|---|---|---|
| 1 | rebuild the ROM | `build_rom.py "Game"` | Windows VM |
| 2 | generate the code | `gen_insn.py --game "Game"`, `gen_registry.py` | any (Python) |
| 3 | build the harness | `cmake -DNRT_GAMES=<slug>`, build `nrt_native` | Windows (MSVC) and Linux (GCC) |
| 4 | convert and replay the movies | `run_movie_gate.py --emulator nrt_native ...` | Windows VM (FCEUX is there) |
| 5 | check coverage, feed missed PCs back | `coverage_report.py`, edit `executed_pcs.txt`, go to 2 | any |
| 6 | build a player | `-DNRT_DESKTOP=ON` or `emcmake -DNRT_WEB=ON` | Windows / Linux VM |
| 7 | check the player | `check_frame_hash.py`, `tests/web/run.mjs` | Windows / Linux VM |
| 8 | optional: the split build | `split_gate.py --game "Game"` | Linux VM |
| 9 | optional: package for Linux / SteamOS | `package_linux.sh build <slug>` | Linux VM |
| 10 | optional: size on a Cortex-M7 | `gen_insn.py`, then `arm-none-eabi-gcc -mcpu=cortex-m7 -mthumb -Os -fsigned-char` on the two generated files ([stm32.md](stm32.md)) | Linux VM |

Practical points from the MMC3, MMC5 and mapper 91 work: a movie with commands far beyond the replayed frames is fine (`make_input.py`
stops at `--frames`); MSVC needs `/bigobj` for the generated files of the large games (already in `CMakeLists.txt`); probe ROMs for a board
whose work RAM FCEUX would guess from a checksum carry an NES 2.0 header that declares none; running four gates at once on the 4-core
Windows VM makes each take about 9 minutes, so batch them and do not rebuild an executable a running gate uses.

Generated sources, ROMs and executables of a game contain the game: they are build artefacts under `generated/` and `out/`,
never committed, never published. Only the demo ROM of our own (`platform/web/demo/nrt_demo.nes`) is public-safe.

## 11. Where things run

Nothing compiled is run on the development Mac (it kills freshly built executables). The Mac runs the Python tools and edits.

| machine | used for |
|---|---|
| Mac | Python tools, documents, git; cross-compiles for size measurement only |
| `nes1-win-vm` (Windows Server 2022, MSVC, FCEUX, cc65) | ROM rebuilds, MSVC builds, all oracle comparisons |
| `nesrecomp1-linux-vm` (Ubuntu 22.04, GCC, Clang, Emscripten, Playwright, Xvfb, `arm-none-eabi-gcc` 10.3, Renode 1.17.1) | Linux builds and tests, web build and test, sanitizers, the split gate, the STM32 build and Renode runs, packaging |

VM addresses change after every stop/start. Both VMs can be reached through Google IAP, which the project's firewall rules allow
(`gcloud compute ssh <vm> --tunnel-through-iap`, or a local tunnel with `gcloud compute start-iap-tunnel <vm> 22 --local-host-port=localhost:<port>`
and plain `ssh`/`scp` to it, which is how long runs were driven); direct SSH needs the caller's public IP in the firewall rules, and that
address changes. Stop both VMs when a run ends. See [build_environment.md](build_environment.md) for setup, paths and the disk-space caveat
on the Windows VM.

## 12. Status

| milestone | state |
|---|---|
| M0 foundations (26 ROMs rebuilt, CDL and debug readers) | done |
| M1 replay, NESDUMP 3, the portable runtime (interpreter) | done |
| M2 exact-mode recompiler, the nine NROM games | done |
| M3 desktop player, M4 web player | done |
| M5 mapper wave 1 (mappers 1, 2, 3, 7; 17 games in all) | done, 17 of 18 movies identical to FCEUX; battery save works in both players |
| code/data split | method and tools done; gated on Mappy only |
| M6 MMC3 (mapper 4; 7 games) | done: 7 probes, mutation proof, 15 movies identical, first movie of each game also on generated code |
| M7 STM32 | firmware runs on Renode with FCEUX's digests; all 26 games fit 2 MiB of flash (measured); no hardware, no clock/display/audio drivers ([stm32.md](stm32.md)) |
| M8 mapper 91 (Street Fighter III) | done: 4 probes identical; a scripted 1800-frame replay identical (the game has no movie) |
| M8 MMC5 (Castlevania III) | done for boards without work RAM: 6 probes identical; 4 movies identical (3000 frames each), first one also on generated code |
| M9 quality | measurements and a SteamOS tarball only; no optimisation ([steamos.md](steamos.md)) |

Known gaps are listed in each detail document. The main ones: Zelda's RAM code stays interpreted (about 9.5% of its executed
instructions); the Solstice movie that needs the NewPPU model is not run; full-length movies are not run (every gate uses the first 3000
frames); MMC5 expansion audio, split mode, extended attributes and work RAM are not modelled; nothing ran on an STM32 board or a Steam
Deck; the split build has not been run on a banked game or wired into the desktop and web players.

## 13. Where to read next

| question | document |
|---|---|
| why is it designed this way, milestones and gates | [plan.md](plan.md) |
| how the generator works, the evidence table | [recompiler.md](recompiler.md) |
| the runtime, mappers, verification results | [runtime.md](runtime.md) |
| replay and the FM2 converter | [replay.md](replay.md) |
| desktop and web players | [desktop.md](desktop.md), [web.md](web.md) |
| STM32 firmware, flash fit table, bring-up checklist | [stm32.md](stm32.md) |
| SteamOS / Linux packaging | [steamos.md](steamos.md) |
| the split build and the data-block method | [code_data_split.md](code_data_split.md), [data_block_discovery.md](data_block_discovery.md) |
| VMs, build commands, caveats | [build_environment.md](build_environment.md) |
| the oracle's dump format and parity spec | nes1 `doc/state_dump.md`, `doc/parity_spec.md` |
