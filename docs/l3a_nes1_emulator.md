# L3a design (draft for review): `nes1` as the only 6502 emulator

Status: **done (2026-12-27)**: steps 1-5; results in section 6. Sections 1-5 are the design as accepted. Decision D8 of [roadmap.md](roadmap.md): one 6502 emulator, `nes1`;
every function of the Python machine moves into it; Python keeps only the orchestration. This note says how; D9 is decided: **B**, the portable core
moves into the `nes1` repository.

## 1. What exists today

| Code | Where | What it is | Limits |
|---|---|---|---|
| **`nes1`** | `../nes1` (`src/cpu.cpp`, `ppu.cpp`, `apu.cpp`, `nes1.cpp`; about 6,300 lines) | the original emulator, Windows/Win32 with a Visual Studio project; headless modes `--dump`, `--frametest`, `--scanlinetrace`, `--autotest` in `nes1.cpp`; its dump and comparison tools (`common/nesdump.h`, `tool/compare_dumps.py`, `find_divergence.py`) and FCEUX 2.6.6 with the dump instrumentation (`tool/fceux-2.6.6`) | mapper 0 only; Win32 headers and global objects in the program; built with MSVC only |
| **The portable core** ("nrt") | `nesrecomp1` history, tag `pre-restructure`: `runtime/` (C API `nrt.h`; `nrt_cpu.cpp`, `nrt_ppu.cpp`, `nrt_apu.cpp`, `nrt_mapper.cpp`, `nrt_machine.cpp`; about 2,800 lines), headless harness `tests/nrt_test.cpp` | `nes1`'s verified behaviour moved into a portable C++17 core with a C API: one machine in a caller-owned block, no allocation or I/O in the core, a hook before every instruction (`nrt_hooks`), state observation without side effects, FM2 and replay input; mappers 0, 1, 2, 3, 4, 5, 7, 91; identical to FCEUX on 26 games' movie starts; built with GCC, MSVC, Emscripten, ARM | no hook on individual bus accesses yet (needed to record the hardware accesses of a call) |
| **The Python machine** | `nesrecomp/machine/` (`cpu6502.py`, `nes_lite.py`), `vectors/record.py`, `vectors/trace.py`, the replay in `vectors/fuzz.py` | documented opcodes only, no cycle timing, just enough PPU/APU/pad, NROM-16K; the NMI is injected at the wait loop | slow (hours for the whole movie, 25 minutes with PyPy) |

## 2. Decision D9: which code is "`nes1`" (decided: B)

| Option | What | For | Against |
|---|---|---|---|
| **A** | make `nes1`'s own code portable (Linux build) and add the new modes to it | the code that was verified first stays the base | mapper 0 only: for the banked games (L7) the mappers must be ported again; Win32 coupling and global state must be removed first, which is what the portable core already did |
| **B (decided)** | move the portable core into the `nes1` repository as its core library (for example `nes1/core/`), add a portable headless tool (for example `nes1-run`) with the new modes; `nes1`'s Win32 program can later switch to the same core | one core, already portable, all mappers, already FCEUX-identical; the same core can serve the shared runtime of L2 (one NES implementation for recording, testing and playing) | the `nes1` repository gets a second code base until the Win32 program moves over; the core's own FCEUX checks must be re-run in its new home |

Decided on 2026-12-26: **B**.

## 3. Interfaces for `nesrecomp1`

One command-line tool in `nes1`, built with CMake on Linux (GCC) first, later MSVC. `nesrecomp1` calls it; it never links it.
All files are the formats `nesrecomp1` already uses, so the Python consumers do not change.

| Mode | Replaces | Input | Output |
|---|---|---|---|
| `record` | `vectors/record.py` + `machine/nes_lite.py` | ROM, movie (FM2), frame count, list of routine entry addresses and kinds | `vectors.bin` (VEC2) + `vectors.json`: per call entry/exit RAM, registers, the ordered hardware accesses, the exit address |
| `trace` | `vectors/trace.py` | ROM, movie, frame count | `trace.bin` (TRC1): all hardware accesses, NMI markers, RAM hash per frame |
| `call` (batch) | the replay in `vectors/fuzz.py`, used by the generator, `vectors/explain.py`, `check/triage.py` | ROM and a file of call requests: entry, unit kind, entry RAM and registers, recorded reads or a read policy | per request: exit RAM, registers, hardware accesses, exit address, instructions visited, RAM bytes read before written, why it stopped; with `--trace` the instruction trace |
| `nestest` | `check/nestest.py` | `nestest.nes` | comparison with the nestest log (exists in `nes1` today) |

Python keeps the decisions: the generator's strategy (which inputs to mutate, which calls to keep) sends batches to `call`;
the triage rules, fact sheets, harness, LLM step stay. Afterwards `machine/cpu6502.py`, `machine/nes_lite.py`, the movie
code in `vectors/record.py` and `vectors/trace.py`, and the Python replay are deleted.

## 4. Behaviour to decide

1. **Interrupt timing in `record` and `trace`.** The core runs with real timing: an NMI can arrive in the middle of a routine
   when a frame overruns. Proposal: record such calls with a flag "interrupted"; the unit tests (harness) skip them, the
   whole-program trace still covers them; report their number per routine. If they are frequent, model the NMI inside the
   unit test instead. The first run tells.
2. **`call` mode is CPU-only.** It runs the 6502 with a bus whose hardware reads come from the request (recorded values or
   the policy), exactly like the Python replay today, not the full PPU. Then every one of today's 12,958 vectors must be
   reproduced exactly: a strong check that the move is correct.
3. **Unofficial opcodes and cycle timing.** The core has all opcodes and exact cycles; the Python core had documented
   opcodes only. Records may differ where the game relies on either; such differences are explained, not hidden.
4. **Bus access hook.** The core needs a hook on every CPU bus access to $2000-$401F (and mapper registers later) to record
   the hardware accesses of a call; small addition next to `nrt_hooks`.

## 5. Steps and gates

1. Move the core into `nes1` (B), build `nes1-run` on the VM, re-run the core's own checks there (nestest, a few FCEUX
   digests). Gate: identical to the results it had in `nesrecomp1`.
2. `call` mode. Gate: all 12,958 vectors of the 36,000-frame Pac-Man test set reproduced exactly (same exit RAM, registers,
   accesses, exit address) as the Python replay.
3. `record` mode. Gate: on the 36,000-frame Pac-Man run, the records compared with the Python ones; every difference
   classified (interrupted calls, timing, unofficial opcodes); the whole-movie run of 2026-12-26 is the second reference.
4. `trace` mode. Gate: the lifted program reproduces the `nes1` trace, or the differences are explained.
5. Switch `nesrecomp1` to `nes1-run` (a config entry `NESRECOMP_NES1`, default `../nes1`), delete the Python machine. Gate:
   the Pac-Man pipeline gives the same test results (or explained differences), smoke tests pass, docs updated.

Consequence for hosts: every stage that emulates the 6502 (`tests`, `lift`'s triage, `check`) then needs a host that may
run built programs; this Mac only orchestrates.

## 6. Results (VM, Pac-Man)

| Step | Result |
|---|---|
| 1 core moved (`nes1` `a708b8c`, `5e86c3a`) | nestest 8,991/8,991; Pac-Man frame buffers 120/120 equal to `games/pacman/frontend_golden.json`; isolation test ok |
| 2 `call` mode (`nes1` `cb65a51`) | all 1,316 real + 11,642 generated vectors of the 36,000-frame set reproduced exactly (6.8 s) |
| 3 `record` mode | bus watch in the core (`nrt_set_bus_watch`: architectural accesses only, no dummy reads, no OAM DMA reads) and `nes1-run record`; nesrecomp1 `vectors/record.py` uses it when `NESRECOMP_NES1_RUN` is set. Whole movie: 5 min 45 s (Python with PyPy: 25 min), 1,800 vectors; **all 77 routines observed** (Python: 71), uncovered instructions 267 (Python: 1,027); liveness the same as Python's for 76 routines (`sub_D1EB` gains output A). **No call is interrupted by an NMI** outside a wait loop (0 of 4.7 million), so section 4.1 needs no further model. Read values are now the real ones ($2002 status bits, open-bus bits 6-7 on $4016/$4017). |
| 4 `trace` mode | `nes1-run trace`; `vectors/trace.py` uses it. Whole movie 1 min 49 s: 15,028,529 events, 112,957 NMIs; **the lifted program of the whole-movie run reproduces it: PASS** (also the 36,000-frame trace). |
| 5 switch over | `config.NES1` (`NESRECOMP_NES1`, default `../nes1`), `NES1_RUN` (default `<NES1>/build/core/nes1-run`, built by `prepare` with CMake); nestest by `nes1-run` and `nes1/tool/check_nestest.py`; deleted: `machine/cpu6502.py`, `machine/nes_lite.py`, the Python replay in `vectors/fuzz.py`, the movie code of `vectors/record.py` and `vectors/trace.py`, `check/nestest.py`, `check/nes1_parity.py` (the one-time step 2 gate), `tests/data/nestest/`; kept in Python: the opcode table (`machine/opcodes.py`).. Pipeline on the VM with the Python machine gone: `prepare` builds `nes1-run`, nestest 8,991/8,991; `tests` records the whole movie in 341 s, replays 1,800/1,800 real vectors exactly, generates 12,215; `check` with the lifted C of 2026-12-26: 59 routines pass every vector, 15 have generated-only mismatches, **`sub_D1EB` fails real calls** (98/129 pass): `nes1` shows that its caller reads A afterwards (the Python recording never saw that), the C of 2026-12-26 does not return it, a real finding for the lift. 39 real entry states fall outside the profile's value ranges (`DOMAIN`), which were drawn from the Python recording. |

Found on the way: the core read the zero-page byte before a zero-page store (no effect on the machine, but the watch saw a read
and called the byte an input); fixed in the core (a store reads nothing). Call counts and coverage differ from the Python
recording because the Python model left the movie at frame 11,059 (see the L1 finding in [roadmap.md](roadmap.md)); in `nes1`
the movie plays stages 0-22 with stage clears and intermissions.
