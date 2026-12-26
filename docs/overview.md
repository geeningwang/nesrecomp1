# How nesrecomp works

nesrecomp takes the disassembly of one NES game and produces, for that game:

1. **readable C**, one function per assembly routine, with structured control flow and a named RAM layout (`lifted_c/src`);
2. **evidence** that this C behaves like the original 6502 code (test vectors, a whole-program replay, a mutation test);
3. a **playable front end** (picture, sound, controllers; SDL2 window or WebAssembly page).

An LLM writes all of the C. Tools that are written once, by hand, and contain no LLM decide whether the C is accepted.

## 1. Who writes what

| Output | Written by | Accepted when |
|---|---|---|
| `lifted_c/src/*.c`, `notes/*.md` | GitHub Copilot CLI (`lift` stage), one agent per routine | the C harness replays every recorded and fuzzed call of the routine against it (`verify`), and the whole program reproduces the recorded trace (`trace`) |
| `lifted_c/platform/pacman_play.c`, `web/index.html`, `web/build_web.sh`, `Makefile` | GitHub Copilot CLI (`platform` stage), from `nesrecomp/frontend/SPEC.md` | `nesrecomp/frontend/check.py` passes: builds, pictures equal to the reference frames, sound, command line |
| vectors, fact sheets, headers, harness, trace, spec, prompts | the tools of this repository (Python and C, no LLM) | nestest, oracle replay of every recorded call (`check`, `fuzz`) |

Behaviour oracle: the original 6502 code, run by `nesrecomp/machine/cpu6502.py` (compared with the nestest log by `check`).
Picture oracle: digests of 120 frames of a 3,000-frame replay from an instruction-level NES runtime (git tag
`pre-restructure`, `nrt_test`; verified against FCEUX), committed as `games/pacman/frontend_golden.json` (hashes only).

## 2. Stages (`python3 -m nesrecomp STAGE...`)

| Stage | What it does | Needs |
|---|---|---|
| `prepare` | copies the game's folder from the NES-Games-Disassembly clone (`NESRECOMP_DISASSEMBLY`, default `../NES-Games-Disassembly`) to `<OUT>/source/disassembly`, rebuilds the ROM (`source/rom`, SHA-1 checked), converts the movie (`source/replay`) | `ca65`, `ld65` |
| `check` | tools, inputs, nestest (5,003 instructions) | Python 3, a C compiler |
| `record` | plays the ROM in a small Python NES model and records real calls of the routines (VEC2 records) | Python |
| `fuzz` | replays every real call on the Python CPU (the oracle), then mutates RAM and registers inside legal value domains, coverage-guided, and keeps the generated calls | Python |
| `units`, `facts` | `pacman_units.h`, `registry.h`, one fact sheet per routine (annotated source, named operands, observed inputs and outputs, tables, untested paths) | Python |
| `lift` | per routine: work folder, Copilot CLI writes `.c/.h/.notes.md`, the harness runs, on failure the failing vector and the original's trace go back to the same session (3 rounds); callees first, 3 routines in parallel | Copilot CLI, a host that may run built programs |
| `verify` | every lifted routine against all vectors, no LLM | same |
| `mutate` | plants small bugs in the lifted C and checks that the vectors catch them (hours) | same |
| `trace` | records the original's whole-program trace (hardware accesses plus a RAM hash at every NMI), builds the whole lifted program with ASan/UBSan and replays the trace | same |
| `package` | assembles `include/`, `ROUTINE_MAP.md`, `program/`, `verification/` of the output | Python |
| `platform` | Copilot CLI writes the front end from the specification; the gate checks it; repair rounds; `--install` copies the result into `lifted_c/` | Copilot CLI, gcc, SDL2 (optional), Emscripten (optional) |

Default stages: `check record fuzz units lift`. A stage stops the run when it fails. Options: `--labels`, `--model`, `--effort`,
`--context`, `--jobs`, `--rounds`, `--frames`, `--attempts`, `--dry-run`, `--fake-from DIR` (see `--help`).

## 3. The LLM step

- **Program:** GitHub Copilot CLI in non-interactive mode (`copilot -p PROMPT --no-ask-user ...`). Defaults in `config.py`:
  model `gemini-4-hydrogen`, reasoning effort `medium`, `--context long_context` (1M window); override with `--model`, `--effort`,
  `--context`.
- **Permissions:** `--allow-tool=write,shell(gcc:*),...` and `--deny-tool=shell(rm),shell(git),shell(curl),shell(ssh),...`;
  built-in MCP servers off; the agent works in a private folder and can read only what the orchestrator copied there.
- **Per routine (`lift`):** `nesrecomp/lift/STYLE.md`, the fact sheet, the three headers, the original assembly, the reader's
  guide, and the headers and notes of already lifted callees. The agent does **not** get the test vectors. Prompts:
  `nesrecomp/lift/prompts/`.
- **Front end (`platform`):** `nesrecomp/frontend/SPEC.md` (interfaces the lifted code needs, the frame loop, PPU and APU rules,
  the frame-buffer byte contract, replay formats, command line, SDL2 and browser requirements), the headers and sources of the
  lifted program, the CHR data and the replays. The gate report is the only feedback in repair rounds.
- **Login on a headless host:** `copilot login --device-code`; set `{"storeTokenPlaintext": true}` in `~/.copilot/settings.json`
  first when there is no keychain, and delete `~/.copilot/config.json` and `settings.json` afterwards.

## 4. The tests

1. **Vectors (VEC2).** A record is the entry and exit RAM (2 KB each), registers and flags, the exit address (routines that jump
   away instead of returning) and the ordered list of PPU/APU/pad accesses with values (an OAM DMA page is hashed).
2. **Oracle replay.** `vectors/fuzz.py` first replays every real vector on the Python 6502 and must reproduce it exactly. The NMI
   is injected at the spin loops. Mutated vectors keep register and RAM values inside the value domains of the game profile
   (`DOMAIN`, `LOCAL_DOMAIN`, jump-table sizes, sound pointers). Routines the recording never reaches (`--borrow N`) start from
   RAM images of other real calls.
3. **C harness (`harness/harness.c`).** Runs the lifted function on every vector and compares RAM (except the stack page and
   scratch bytes nobody reads afterwards), the outputs the caller used, every hardware access and the exit address. `verify`
   reports `pass`, `fuzz-only` (0 mismatches on real calls) or `fail`.
4. **Whole-program trace (`harness/trace_test.c`).** All units plus a generated main loop (`lift/trampoline.py`) run from the reset
   unit. Reads return the recorded values, writes must match, RAM must hash equal at every NMI.
5. **Mutation test, table check.** `check/mutate.py`; `check/tables.py` (every constant table in the C is a slice of the ROM).
6. **Front end.** `frontend/check.py`: (a) headless, SDL2 and WebAssembly builds without warnings; (b) 120 frames of the
   3,000-frame replay hashed with `hash64` must be reproduced exactly at a frame offset of 0-24 (at least 95% must match);
   (c) sound: silent while the game is silent, enough audible seconds later, no clipping; (d) `--hash`, `--ppm`, `--wav`, `--chr` work.

## 5. Where things go

Everything derived from a game stays out of this repository. `NESRECOMP_OUT` (default `../pacman_review`) is the output folder:

```
docs/               reader's guide to the disassembly (en, zh) and this process description
source/disassembly/ the game's disassembly, byte for byte
source/rom/         game.nes (rebuilt, SHA-1 checked), game.dbg, game.map, rom_info.json, build.log
source/replay/      the movie and its converted input file
lifted_c/           src/ notes/ include/ program/ platform/ web/ assets/ Makefile ROUTINE_MAP.md verification/
```

`NESRECOMP_WORK` (default `out/pacman` in the repository, ignored by git) holds vectors, fact sheets, harness builds, traces.
`NESRECOMP_GAME` selects the profile in `games/<game>/profile.py`.

## 6. Limits and what is still Pac-Man specific

- The evidence is one 36,000-frame walkthrough plus fuzzing; routines the recording never reaches (stage clear,
  intermissions) are tested on borrowed states only.
- Frame timing is not cycle exact. The front end's frame count runs ahead of the reference by a few frames early and about 20 later
  in the stage (the count of `$2002` polls differs); pictures are identical at those offsets.
- Sound is checked for presence and pitch only. Names in the C are the agents' choices; nobody has reviewed them.
- Built into the code instead of the profile today:
  - ROM layout: mapper 0 with 16 KB PRG at `$C000` and 8 KB CHR (`machine/nes_lite.py`, `vectors/`, `check/`);
  - assembly conventions of this disassembly (`tbl_`, `_off`, `bra_` labels, `JMP (ram_indirect_jmp)` dispatch,
    `machine/asm_model.py`) and the scratch zero-page range `$00-$15`;
  - generated names (`pacman_units.h`, `pacman_run`, `pacman_main.c`, `pacman_ram.h`) in `lift/`, `harness/`, `package.py`,
    the prompts and `SPEC.md`; the front-end gate's thresholds (silent frames, attract frames) and file names;
  - `prepare/build_rom.py` knows the layout of every game of the disassembly collection; the rest of the chain has only run for Pac-Man.
- A second game needs: a profile (`games/<game>/profile.py`: routine list, value domains, RAM layout header), a mapper-aware NES
  model for the recorder, and generalising the items above.
