# Static recompilation, exact mode (M2)

`tools/gen_insn.py` turns the 6502 code of an NROM game into C that links with the runtime (`runtime/`) into a
native program. This first recompiler is deliberately simple and exact: **one C function per instruction**,
executing precisely the steps the interpreter executes, dispatched by the PC the CPU really has.

## How it works

1. **Code map.** Recursive descent from the reset/NMI/IRQ vectors, plus (when available) the ld65 code labels and
   the CDL runs of the disassembly, plus an optional list of executed PCs (`--seeds`, fed back from a run). Every
   instruction start found becomes a function.
2. **Function body.** The operand fetch, the operation and the store of the instruction are cut out of
   `runtime/src/nrt_cpu.cpp` (the interpreter, itself extracted from nes1) and pasted into a function whose opcode,
   operand bytes, addressing mode and cycle counts are constants; the C compiler folds the rest. Because the bodies
   are copied rather than rewritten, the interpreter and the generated code cannot drift apart. They are still not
   each other's proof: both are checked against FCEUX and the independent nestest log.
3. **Dispatch.** The runtime looks up `slot[PC offset]` (2 bytes per PRG byte; for a banked board the offset is the
   *physical* PRG offset of the bank currently mapped at that address, `Mapper::prg_offset`) and calls `fns[slot - 1]`; slot 0
   runs the interpreter instead. Interrupt entry, the per-instruction observation hook and all bus, PPU and APU
   behaviour stay in the runtime, so interpreted and generated instructions can be mixed freely.
4. **Banked boards (mappers 1, 2, 3, 4, 5, 7, 91).** Functions are keyed by physical PRG offset, so one function serves a
   bank wherever it is mapped and a bank switch needs no invalidation. Seeds for banked games are `p:HEX` physical
   offsets (what `nrt_native` writes into `coverage.txt`). An instruction whose bytes cross an 8 KB window boundary
   is skipped and runs in the interpreter, because the next bytes belong to whatever bank is mapped next.
5. **Identity.** A module carries `nrt_rom_hash()` of the PRG, the CHR and the mapper number it was generated from; attaching it to any other
   ROM is refused. The harness also refuses a ROM it has no module for.

Consequence for correctness: dispatch is by the actual PC, so a wrong guess of the code map (an operand byte
treated as an opcode, a missing entry) costs only coverage. An address with no function runs in the interpreter and
is reported as "missed". Instructions whose operand bytes would run off the end of PRG are not generated.

Not covered, and handled by the interpreter: code executed from RAM or work RAM (Zelda copies routines into its
battery RAM and runs them there; that is about 9% of its executed instructions, and the interpreter runs them
correctly). Block-level optimisation (flag liveness, bulk cycle charging) stays
experimental until it passes the same gates.

## Use

```
python tools/gen_insn.py --game "Mappy"                    # from out/<slug>/ (build_rom.py), uses CDL if present
python tools/gen_insn.py --rom x.nes --name x              # any mapper 0/1/2/3/4/5/7/91 image, descent from the vectors
python tools/gen_registry.py [slug ...]                    # generated/registry.c
cmake -DNRT_GAMES="mappy;tennis" ...                       # or ALL: builds nrt_native with those games linked in
nrt_native game.nes --dump OUT --frames 3000 --digest ...  # same command line as nes1/FCEUX; writes OUT/coverage.txt
python tools/coverage_report.py DIR                        # generated vs interpreted, missed PCs
```
Split build (no ROM image in the executable; design in [code_data_split.md](code_data_split.md), method in
[data_block_discovery.md](data_block_discovery.md)):
```
python tools/gen_insn.py --game "Mappy" --all-code          # full image, every assembled instruction translated
NRT_PRG_READSET=rs.bin NRT_INDEX_PROFILE=p.txt nrt_native game.nes --dump OUT ...   # per movie: PRG bytes read, index profile (merged)
python tools/gen_insn.py --game "Mappy" --read-set rs.bin --rules 1,2,3,4            # split image: code file + named data arrays
    --inline-max 4        # blocks of <= 4 bytes read at one fixed address become constants in the code (0 = off)
    --index-mode extent   # indexed reads keep the label extent narrowed by the index analysis ("full": 256 bytes from the base)
NRT_PRG_CHECK=1 nrt_native game.nes ...                     # exit 3 when the split cart is asked for a byte it lacks
python tools/split_gate.py --game "Mappy" [--rules "1;1,2;1,2,3;1,2,3,4"] [--reuse] [--clean]
python tools/block_report.py --game "Mappy" --profile p.txt --out report.md           # every data block: readers, index range, size
```
`split_gate.py` runs the chain for one game (all-code build, replay of every movie, split build and check for each rule prefix) and
keeps its folders so that `--reuse` recompiles only what changed. The split image also reads `games/<slug>/blocks.json` (hand
decisions, families, font) and uses `tools/split_rules.py`, `tools/index_range.py` and `tools/block_decode.py`.

`NRT_NO_CODE=1` runs the same executable interpreter-only. Generated sources are build artefacts under
`generated/` and are never committed.

## Evidence (Windows VM, MSVC; every row compares the generated-code executable with FCEUX 2.6.6)

| Check | Result |
|---|---|
| Independent nestest log | 8991 of 8991 instructions |
| Reset/power replay (`check_reset_replay.py`) and the 5 controller attachments (`check_input_replay.py`) | identical |
| 242-opcode sweeps, RAM and I/O modes, **120 variants each** (484 ROMs, all complete well within 80 frames), 80 frames, frame digests with the instruction-chain hash | identical, **366,209,325 generated / 0 interpreted** instructions |
| 23-entry suite (probes, color test, Mappy, nestest), 3000 frames, every scanline | identical |
| Nine NROM games (Mappy TAS + walkthrough, Pac-Man, Son Son, Tennis, Excitebike x3, Ice Climber, Yie Ar Kung-Fu, Battle City full 10,000 frames, Nuts & Milk without input), 3000 frames every scanline + line-by-line traces + native FM2 playback | identical, 770,835,469 generated / 120 interpreted = 99.99998% |
| Interpreter only (`NRT_NO_CODE`, `nrt_test`), suite, 3000 frames | identical (regression after the CPU state refactor) |
| **Mapper wave 1** (M5): 8 games, mappers 1, 2, 3, 7 (Adventure Island, Little Mermaid, Indy Heat, Solstice, Bugs Bunny, Dr. Mario, RoboCop 3, Zelda); generated-code `nrt_native`, 17 movies (Solstice's walkthrough needs NewPPU, which the oracle does not model), 3000 frames every scanline + traces + native FM2 playback | identical; 990.6M generated / 22.0M interpreted instructions |
| **MMC3 wave** (M6): 7 games, 15 movies on the interpreter, first movie of each game on `nrt_native`, 3000 frames every scanline + traces + native FM2 playback | identical; generated share before seed feedback 98.9-99.9% (Captain America lowest) |
| **MMC5** (M8): Castlevania III, first movie on `nrt_native` | identical; 98.1% generated before seed feedback |
| Seed feedback for the MMC3 games and Castlevania III (`games/<slug>/executed_pcs.txt`, seeds from the first movie), rebuilt and run on a **different** movie, identical on all four gate stages | Super C 99.92%, Captain America 99.25%, Castlevania III 100.0000% generated |
| Same, per game after one round of seed feedback | Adventure Island, Little Mermaid, Indy Heat, Bugs Bunny, RoboCop 3: 100.0000%; Dr. Mario 99.9997%; Zelda 90.5% (see below) |

What the numbers mean.

- The 120 interpreted instructions were four addresses of computed control flow that the code map had not found:
  Battle City `$EC88` and Mappy `$F746`, `$F761`, `$F77C`. They are now recorded in `games/<slug>/executed_pcs.txt`,
  which `gen_insn.py` loads automatically (3 and 1 extra functions). This is the intended loop: run, read
  `coverage_report.py`, feed the missed PCs back.
- Plain `.nes` modules generated without assembler metadata (the suite) run partly in the interpreter by design:
  nestest executes code from RAM, `cpu_flags_brk` returned from BRK to an address descent had not followed (fixed:
  BRK now falls through to BRK+2). Parity held throughout while generated and interpreted instructions alternated,
  which is the fallback being exercised and counted as the plan requires.
- Linked sizes: the nine-game executable is about 11 MB for 49,000 generated instructions (about 80 bytes of x86-64 per
  instruction at `/O2`, plus 2 bytes of slot table per PRG byte); a single game is 0.5 MB. Compile time is about 6 ms
  per instruction function on one core. Embedded size and speed are not measured yet.

- Zelda's 9.5% interpreted share is code it copies into its battery RAM and runs from `$6xxx`. Work-RAM code has no
  fixed address in PRG, so it stays interpreted by design; the interpreter executes it identically to FCEUX.
- Little Mermaid's bank switch on line 20 and Zelda's mid-line `$2007` reads were found by these movies, not by the
  probes (see `runtime.md` and nes1 spec O-44).

Not done: block-level optimisation, full-length movies, and generated-code speed measurements.
