# Tier 2: readable C written by an LLM and checked by tests

Tier 1 (the rest of this repository) turns every 6502 instruction into one C function. It is exact but not readable.
**Tier 2** produces, for one game (Pac-Man, J), C with one function per assembly routine, structured control flow and a
named RAM layout, plus a playable front end. An LLM writes all of that C; tests written once, by hand, decide whether it is
accepted. Everything lives in `tools/tier2/`; the output goes to a folder outside this repository (see "Outputs").

## 1. Who writes what

| Output | Written by | Accepted when |
|---|---|---|
| `src/*.c`, `notes/*.md` (77 units) | GitHub Copilot CLI (`lift` stage), one agent per routine | the C harness replays every recorded and fuzzed call of the routine against it (`verify`), and the whole program reproduces the recorded trace (`trace`) |
| `platform/pacman_play.c`, `web/index.html`, `web/build_web.sh`, `Makefile` | GitHub Copilot CLI (`platform` stage), from `platform/SPEC.md` | `platform/check_platform.py` passes: builds, pictures equal to the oracle runtime, sound, command line |
| Vectors, fact sheets, harness, tests, spec, prompts | the tools in `tools/tier2/` (Python and C, no LLM) | nestest, oracle replay and the mutation test (`check`, `fuzz`, `mutate`) |

The oracle for behaviour is the original 6502 code (run by `cpu6502.py`, which `check` compares with the nestest log) and,
for pictures, nesrecomp1's own runtime (`nrt_test`).

## 2. Stages (`python3 tools/tier2/tier2.py STAGE...`)

| Stage | What it does | Needs |
|---|---|---|
| `check` | tools, inputs, nestest (5,003 instructions) | Python 3, a C compiler |
| `record` | plays the ROM in a small Python NES model and records real calls of the 77 routines (VEC2 records) | Python only |
| `fuzz` | replays every real call on the Python CPU (the oracle), then mutates RAM and registers inside legal value domains, coverage-guided, and keeps the generated calls | Python only |
| `units`, `facts` | `pacman_units.h`, `registry.h`, one fact sheet per routine (annotated source, named operands, observed inputs and outputs, tables, untested paths) | Python only |
| `lift` | per routine: work folder, Copilot CLI writes `.c/.h/.notes.md`, the harness runs, on failure the failing vector and the original's trace go back to the same session (3 rounds); callees first, 3 routines in parallel | Copilot CLI, host that may run built programs |
| `verify` | every lifted routine against all vectors, no LLM | host that may run built programs |
| `mutate` | plants about 4,000 small bugs in the lifted C and checks that the vectors catch them | same |
| `trace` | records the original's whole-program trace (hardware accesses plus a RAM hash at every NMI), builds the whole lifted program with ASan/UBSan and replays the trace | same |
| `package` | assembles `include/`, `ROUTINE_MAP.md`, `program/`, `verification/` of the output package | Python |
| `ref` | oracle frame digests (`platform/golden_frames.json`, hashes only) from `nrt_test` | nesrecomp1's `nrt_test` binary |
| `platform` | Copilot CLI writes the front end from `platform/SPEC.md`; `check_platform.py` is the gate; repair rounds; `--install` copies the result into the package | Copilot CLI, gcc, SDL2 (optional), Emscripten (optional) |

Default stages: `check record fuzz units lift`. A stage stops the run when it fails.

## 3. The LLM step

- **Program:** GitHub Copilot CLI in non-interactive mode (`copilot -p PROMPT --no-ask-user ...`). The runs recorded in the
  package used model `gemini-4-hydrogen`, reasoning effort `medium`, `--context long_context` (1M window); change them with
  `--model`, `--effort`, `--context` or `config.py`.
- **Permissions:** `--allow-tool=write,shell(gcc:*),...` and `--deny-tool=shell(rm),shell(git),shell(curl),shell(ssh),...`;
  built-in MCP servers off; the agent works in a private folder and can read only what the orchestrator copied there.
- **Per routine (`lift`):** `STYLE.md`, the fact sheet, the three headers, the original assembly, the reader's guide, and the
  headers/notes of already lifted callees. The agent does **not** get the test vectors. Prompts: `prompts/lift_routine.md`,
  `prompts/repair_routine.md`.
- **Front end (`platform`):** `SPEC.md` (interfaces the lifted code needs, the frame loop, PPU and APU rules, the frame-buffer
  byte contract, replay formats, command line, SDL2 and browser requirements), the headers and sources of the lifted program, the
  CHR data and the replays. The gate report is the only feedback in repair rounds (`platform_repair_prompt.md`).
- **Login on a headless host:** `copilot login --device-code`; set `{"storeTokenPlaintext": true}` in `~/.copilot/settings.json`
  first when there is no keychain, and delete `~/.copilot/config.json` and `settings.json` afterwards.

## 4. The tests

1. **Vectors (VEC2).** A record is the entry and exit RAM (2 KB each), registers and flags, the exit address (units that jump
   away instead of returning) and the ordered list of PPU/APU/pad accesses with values (an OAM DMA is hashed).
2. **Oracle replay.** `fuzz_vectors.py` first replays every real vector on the Python 6502 and must reproduce it exactly. The NMI
   is injected at the five spin loops. Mutated vectors keep register and RAM values in the value domains of `config.py`
   (`DOMAIN`, `LOCAL_DOMAIN`, dispatch-table sizes, sound pointers) so that no vector depends on garbage jumps.
   Routines the recording never reaches (`--borrow N`) start from RAM images of other real calls.
3. **C harness (`harness/harness.c`).** Runs the lifted function on every vector and compares RAM (except the stack page and
   scratch bytes nobody reads afterwards), the outputs the caller used, every hardware access and the exit address.
   `verify.py` reports `pass`, `fuzz-only` (0 mismatches on real calls) or `fail`.
4. **Whole-program trace (`harness/trace_test.c`).** All units plus a generated trampoline (`gen_trampoline.py`) run from the reset
   unit. Reads return the recorded values, writes must match, RAM must hash equal at every NMI.
5. **Mutation test, table check.** `harness/mutate.py`; `check_tables.py` (every constant table in the C is a slice of the ROM).
6. **Front end.** `platform/check_platform.py`: (a) headless, SDL2 and WebAssembly builds without warnings; (b) 120 frames of a
   3,000-frame replay hashed with `hash64` (`golden_frames.json`) must be reproduced exactly, at a constant frame offset of
   0-24 per phase; at least 95% must match; (c) sound: silent while the game is silent, at least 40 audible seconds later, no
   clipping; (d) `--hash`, `--ppm`, `--wav`, `--chr` work.

## 5. Outputs

Tier-2 results are derived from the game, so they are **not** committed here (`.gitignore`: `out/`, `generated/`). Defaults
in `config.py`: scratch data in `out/tier2` (`TIER2_WORK`), the package in `$PACMAN_REVIEW/03_generated_code/pac_man_tier2`
(`PACMAN_REVIEW`, default `../pacman_review`). Committed here: tools, specs, prompts, `golden_frames.json` (hashes only).

The package has `src/`, `notes/`, `include/`, `program/`, `platform/`, `web/`, `assets/pacman_chr.bin` (cut from the ROM by
`platform_gen.py`), `Makefile`, `ROUTINE_MAP.md`, `verification/` and READMEs.

## 6. Reproduce

```
export PACMAN_REVIEW=/path/to/pacman_review        # holds 01_original_disassembly, 02_rebuilt_rom, 04_replay
cd tools/tier2
python3 tier2.py check record fuzz units             # about 1 hour (Python)
python3 tier2.py lift                                # Copilot CLI; rewrites <PKG>/src and notes
python3 tier2.py verify trace package                # host that may run built programs; trace takes the longest
python3 tier2.py ref --nrt-test /path/to/nrt_test    # once; writes platform/golden_frames.json
python3 tier2.py platform --install                  # Copilot CLI writes the front end, the gate checks it
```

## 7. Limits

- The evidence is one 36,000-frame walkthrough plus fuzzing; six routines are never reached in it (stage clear,
  intermissions) and are tested on borrowed states only.
- Frame timing is not cycle exact. The front end's frame count runs ahead of the oracle's by 4 frames at the start and by about
  20 from the middle of the first stage (the count of `$2002` polls differs); pictures are identical at those offsets.
- Sound is checked for presence and pitch only.
- Names are the agents' choices and nobody has reviewed them.
