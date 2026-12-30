# How nesrecomp1 works

nesrecomp1 takes the disassembly of one NES game and produces, for that game:

1. **readable C**, one function per assembly routine, with structured control flow and a named RAM layout (`lifted_c/src`);
2. **evidence** that this C behaves like the original 6502 code (test calls, a triage of every failing call, a whole-program
   replay, optionally a mutation test);
3. a **playable game**: the lifted C built on the shared, hand-written runtime of `nes1` (picture, sound, controllers; SDL2
   window, web page, headless player; [l2_shared_runtime.md](l2_shared_runtime.md), decisions D10-D12).

An LLM writes all of the C (through the Gemini CLI or the GitHub Copilot CLI, section 5). Tools that are written once, by hand, and contain no LLM decide whether the C is accepted.

## 1. Who writes what

| Output | Written by | Accepted when |
|---|---|---|
| `lifted_c/src/*.c`, `notes/*.md` | the LLM agent (`lift` stage, section 5), one agent per routine | the C harness replays every recorded and generated call of the routine; no real call fails, and every failing generated call is judged `impossible` by a reviewed verdict (triage, section 2); the whole program reproduces the recorded trace (`check`) |
| `games/<game>/verdicts.json` | a person, from proposals of the triage (optionally drafted by the LLM agent with `--draft`) | reviewed by a person (`"reviewed": true`) |
| `lifted_c/runtime/`, `CMakeLists.txt`, `program/game_entry.c` | `package`: a copy of `nes1`'s shared runtime (hand-written, no LLM) and the build of the game on it | `check/runtime.py` (run by `package`): the game plays the movie on the runtime and equals the original in `nes1` NMI by NMI |
| vectors, fact sheets, headers, harness, trace, spec, prompts | the tools of this repository (Python and C, no LLM) | nestest, oracle replay of every recorded call (`prepare`, `tests`) |

Behaviour oracle: the original 6502 code, run by `nes1` (`../nes1`, its portable core and headless tool `nes1-run`,
FCEUX-identical; its CPU is compared with the nestest log in `prepare`). It is the only 6502 emulator of the project
(decision D8): it plays the movie for the recording and the trace, and replays single calls for the generator and the triage.
Picture oracle: `nes1` playing the original ROM (every frame's digest); as a check of the oracle itself, 120 frames of a
3,000-frame replay from the FCEUX-verified runtime are committed as `games/pacman/reference_frames.json` (hashes only).

## 2. The workflow

### The whole pipeline in one picture

Five stages, `python3 -m nesrecomp [stage ...]` (default: all five, in this order). `<OUT>` is the output folder (default
`../pacman_review`), `<WORK>` the scratch folder (default `out/pacman`), see section 7.

```mermaid
flowchart LR
    subgraph IN["Inputs"]
        DIS["NES-Games-Disassembly/Pac-Man<br/>bank_FF.asm, bank_ram.inc, _misc/*.fm2"]
        PROF["games/pacman/<br/>profile.py, pacman_ram.h"]
        VER["games/pacman/verdicts.json<br/>reviewed triage verdicts"]
        NT["../nes1<br/>emulator core, nes1-run, nestest"]
    end

    P["1 prepare<br/>copy disassembly, rebuild ROM,<br/>convert movie, self-test"]
    T["2 tests<br/>record real calls, generate calls,<br/>unit list, fact sheets"]
    L["3 lift<br/>LLM writes each routine (main cycle),<br/>verify all, triage every failing call"]
    C["4 check<br/>all routines against all calls,<br/>whole-program trace, (--mutate)"]
    K["5 package<br/>output folder, the game built<br/>on nes1's shared runtime,<br/>runtime check (NMI by NMI)"]

    DIS --> P
    NT --> P
    P --> T --> L --> C --> K
    PROF --> T
    VER --> T
    VER --> L

    T ==> VEC[("WORK/vectors/vectors_all.bin<br/>real + generated calls,<br/>expected results from the original 6502 code")]
    VEC ==>|"harness tests every attempt;<br/>the agent never sees the vectors"| L
    VEC ==>|"final check"| C

    L -->|"probably-real calls:<br/>automatic repair pass"| L
    L -.->|"unobserved calls: proposals<br/>WORK/results/verdicts_proposed.json,<br/>a person reviews them"| VER

    P -.-> O1["OUT/source/<br/>disassembly, rom, replay"]
    L -.-> O4["OUT/lifted_c/src, notes<br/>WORK/results/triage.md"]
    K -.-> O5["OUT/lifted_c/<br/>include, program, verification, ROUTINE_MAP.md"]
```

Thick arrows: how the test calls are used. `vectors_all.bin` holds every test call of every routine, the recorded (real) ones
and the generated ones. The expected result of each call was computed by running the **original 6502 code** on it, so the
file is the definition of "correct". `lift` (inside each attempt and in its final verification) and `check` run the lifted C
against it; in repair rounds `vectors/explain.py` shows the agent the failing call and the original's instruction trace.

The loop back to `verdicts.json` is the triage (below): when a generated call fails on an input value the game never showed,
a person decides, with a written reason, that the game cannot have that value; the verdict narrows the value range, and the
next `tests` run no longer generates such calls.

### The main cycle: lifting one routine

The heart of the pipeline is the loop inside `lift` (`nesrecomp/lift/lift.py`, function `process`). It runs once per
routine. Routines go in **waves, callees first** (a routine is lifted only after the routines it calls, so the agent can use
their headers and notes), up to `--jobs` routines in parallel (default 3). A routine whose C already exists and passes every
**real** call is kept (`--redo` lifts it again); calls it fails that are all generated are left to the triage, so working C is
not thrown away for a state the game may never have.

```mermaid
flowchart TD
    A["Work folder for one routine<br/>STYLE.md, fact sheet, pacman_ram.h, nes_io.h,<br/>nes_platform.h, pacman_units.h, bank_FF.asm,<br/>guide, headers and notes of lifted callees"]
    A --> B["Round 1: LLM agent, first-attempt model<br/>(gemini-helium) with the lift prompt<br/>(lift/prompts/lift_routine.md)"]
    B --> C{"lifted/label.c<br/>written?"}
    C -->|no| F["failure.txt: missing file"]
    C -->|yes| D{"compiles?<br/>-Wall -Wextra -Werror,<br/>syntax check"}
    D -->|no| F2["failure.txt: compiler errors"]
    D -->|yes| E["copy .c .h .notes.md into OUT/lifted_c<br/>build harness.c + this routine + its lifted callees<br/>(ASan, UBSan)"]
    E --> G{"harness, every call of this routine<br/>in vectors_all.bin: same result as the original?<br/>(a crash on a generated call is counted,<br/>not failed; a crash on a real call fails)"}
    G -->|yes| P["PASS: next routine"]
    G -->|no| F3["failure.txt: harness output +<br/>first failing call explained<br/>(vectors/explain.py: inputs, expected vs got,<br/>the original's instruction trace)"]
    F --> R{"round < 3?"}
    F2 --> R
    F3 --> R
    R -->|yes| S["Next round: next model of the cascade (round 2 gemini-4-neon,<br/>round 3 gemini-4-carbon) with the repair prompt; a new session when the model changes,<br/>else the same session (--resume latest / --continue) (lift/prompts/repair_routine.md);<br/>the agent reads failure.txt"]
    S --> C
    R -->|no| X["still failing after 3 rounds:<br/>a new routine keeps its last attempt;<br/>a repair of existing C is undone<br/>(the C from before is put back);<br/>the triage decides"]
```

What the agent sees and what it does not: it gets the fact sheet (annotated source, named RAM operands, a few observed calls,
the untested paths) and, in repair rounds, **only one failing call** with its explanation. It never gets `vectors_all.bin`
itself, so it cannot fit the C to the tests. What decides is always the harness, never the agent's own report.

Each call runs in its own child process, so undefined behaviour on an odd state cannot stop the run. A crash on a generated
call therefore does not fail the harness, but it is listed and triaged like a mismatch.

### The triage: what a failing generated call means

After all routines are lifted, `lift` verifies every routine against all calls (`check/verify.py`, which lists every
failing call) and triages each failing call (`check/triage.py`):

| Verdict | When | What happens |
|---|---|---|
| `real-failure` | a real call (recorded from the game) fails | always a bug in the C; the routine must be repaired |
| `probably-real` | a generated call fails and every input value it uses (RAM bytes the original reads before writing them, registers it reads) also occurs in real calls | probably a real difference: `lift` runs `--triage-rounds` automatic repair passes (default 1) with that call (`lift.py --repair-from`) |
| `unobserved` | a generated call fails with at least one input value that never occurs in real calls (of this routine, or of any routine if the recording never calls it) | needs a verdict: the triage writes a proposal to `<WORK>/results/verdicts_proposed.json` (`--draft`: the LLM agent drafts the reason) |
| `impossible` | the input value lies outside a **reviewed** verdict of `games/<game>/verdicts.json` | accepted: the game cannot have this state |

A verdict is: routine, input (`$0089` or `A`/`X`/`Y`), the values the game can have there, the reason from the code, and
`"reviewed": true` (with `reviewed_by`). Example: `sub_C821`, `$0089`, `0-4`, "`$C6F2`/`$C77A` set `$0089` to 0 when a cartoon
phase starts and it counts the four ghosts". Reviewed verdicts narrow the value ranges of the test generator (`config.py`
merges them into `LOCAL_DOMAIN` and `REG_DOMAIN`). A verdict may carry a condition, `"when": {"$001A": "$01-$7F"}`: it then
holds only for calls whose entry values of those inputs are in the given sets (a value that is real in one state of the
routine and impossible in another, e.g. `$0089 = 4` is real in phase 1 of the cartoon but not while Pac-Man moves right).
Conditional verdicts only judge failing calls; they do not narrow the generator's ranges. The opposite case, an input value
the recording never reached but the game can have, is a verdict with `"possible": true` (its values are reachable): a
failing call whose only unobserved inputs are covered by it counts as `probably-real`, and `lift` repairs the routine
(example: `sub_D0EF`, the phase index past 7 on stages 21-22, whose schedule has no `$FF` end mark).

**Acceptance rule of `lift`:** every routine has no real failure, and every failing generated call is `impossible`. "Kept after
3 rounds without explanation" is not accepted. When the rule is not met, `lift` stops with `triage.md`; the person repairs the
real failures or reviews the proposals, then runs `tests` and `lift` again (routines that pass are kept, so this is cheap).

## 3. Stages: modules, inputs and outputs

| Stage | Steps and modules in `nesrecomp/` | Reads | Writes | Needs |
|---|---|---|---|---|
| `prepare` | copy the disassembly; `prepare/build_rom.py`; copy the movie and `prepare/make_input.py`; build `nes1-run` (CMake, `../nes1/build/core`); self-test: tools, inputs, `nes1-run` against the nestest log (`nes1/tool/check_nestest.py`) | `<NESRECOMP_DISASSEMBLY>/<game>/` (default `../NES-Games-Disassembly`) and the collection's `README.md` (expected ROM hashes), `<NESRECOMP_NES1>` (default `../nes1`) | `<OUT>/source/disassembly/` (byte for byte), `source/rom/` (`game.nes` SHA-1 checked, `game.dbg`, `game.map`, `rom_info.json`, `build.log`), `source/replay/` (`.fm2`, 3,000-frame `.in`) | `ca65`, `ld65`, Python 3, CMake and a C++17 compiler (for `nes1-run`), a host that may run built programs |
| `tests` | `vectors/record.py` (`nes1-run record` plays the whole movie unless `--frames N`; `asm_model.py`); `vectors/fuzz.py` (calls replayed by `nes1-run call`, `machine/nes1.py`); `lift/units.py`; `lift/facts.py` (after `fuzz`, so the sheets list the coverage) | ROM, movie, `bank_FF.asm`, `bank_ram.inc`, profile (`LABELS`, `DOMAIN`, `LOCAL_DOMAIN`), reviewed verdicts, `pacman_ram.h`, `<OUT>/docs/disassembly_guide.md` | `<WORK>/vectors/vectors.bin`, `vectors.json`, `vectors_all.bin`, `coverage.json`; `<WORK>/include_gen/pacman_units.h`, `<WORK>/registry.h`, `<WORK>/facts/<label>.md` | Python |
| `lift` | `lift/lift.py` (main cycle; `lift/prompts/`, `lift/STYLE.md`, `harness/harness.c`, `vectors/explain.py`); `check/verify.py`; `check/triage.py`; repair passes (`lift.py --repair-from`) | fact sheets, headers, `bank_FF.asm`, the guide, notes of lifted callees; `vectors_all.bin` for the harness and the triage; `games/<game>/verdicts.json` | `<OUT>/lifted_c/src/<label>.c/.h`, `lifted_c/notes/<label>.notes.md`; `<WORK>/lift/report.md`; `<WORK>/results/final_verification.json`, `.md`, `triage.json`, `.md`, `verdicts_proposed.json` | the LLM agent (Gemini or Copilot CLI), a C compiler, a host that may run built programs |
| `check` | `check/verify.py`; `vectors/trace.py`, `lift/trampoline.py`, `harness/trace_test.c`; with `--mutate` `check/mutate.py` | `lifted_c/src/`, `vectors_all.bin`, ROM, movie | `<WORK>/results/final_verification.json`, `.md`, `<WORK>/trace.bin`, `<WORK>/build/trace/pacman_main.c`, PASS/FAIL | same |
| `package` | `package.py`; `check/runtime.py` | `lifted_c/src/`, `<WORK>/results/`, `<WORK>/trace.bin` (+ `.nmi`, `.in`), `nes1`'s `core/`, `core/lifted/`, `platform/lifted/`, `common/`, `games/pacman/reference_frames.json` | `<OUT>/lifted_c/include/`, `program/` (with `game_entry.c`), `runtime/`, `CMakeLists.txt`, `verification/` (with the triage and `reports/runtime_check.md`), `ROUTINE_MAP.md`; `<WORK>/results/runtime_check.md` | Python, CMake, a C/C++ compiler; SDL2 and Emscripten optional (window, web page) |

Options: `--labels`, `--llm`, `--cli`, `--model`, `--effort`, `--context`, `--jobs`, `--rounds`, `--redo`, `--triage-rounds`, `--draft`,
`--frames`, `--attempts`, `--borrow`, `--seed`, `--mutate`, `--rerecord`, `--dry-run`,
`--fake-from DIR` (see `--help`). Old stage names (`record`, `fuzz`, `verify`, `trace`, `platform`, ...) are refused with the
name of the stage they are now part of. Every step is also a module that runs alone, for example
`python3 -m nesrecomp.vectors.fuzz` or `python3 -m nesrecomp.check.triage`; `python3 -m nesrecomp.check.tables` (every
constant table in the lifted C is a slice of the ROM) is run by hand.

## 4. Code map

| Path | What it is | Used by |
|---|---|---|
| `nesrecomp/__main__.py` | the command line; the five stages | all |
| `nesrecomp/config.py` | paths, defaults, environment variables; loads the game profile and the reviewed verdicts | all |
| `nesrecomp/llm.py` | the LLM agent: Gemini CLI or Copilot CLI, with the same tool limits; the call log and its summary (`python3 -m nesrecomp.llm`) | `lift`, `package --frontend` |
| `nesrecomp/machine/asm_model.py` | parser of the ca65 disassembly: routines, labels, jump tables, units | `tests`, `lift`, `check` |
| `nesrecomp/machine/nes1.py` | client of `nes1-run call`: single calls replayed on nes1's CPU | `tests`, `lift` (triage), `check` |
| `nesrecomp/machine/opcodes.py` | the table of documented opcodes (no emulation) | `tests`, `lift` |
| `nesrecomp/prepare/` | ROM rebuild from the disassembly, `.fm2` to input file | `prepare` |
| `nesrecomp/vectors/` | `record.py` real calls, `fuzz.py` generated calls, `trace.py` whole-program trace, `explain.py` the original's trace of one call | `tests`, `lift`, `check` |
| `nesrecomp/lift/` | `units.py` unit list and header, `facts.py` fact sheets, `lift.py` the LLM step and repair passes, `trampoline.py` the main loop, `STYLE.md`, `prompts/` (`lift_routine.md`, `repair_routine.md`, `triage_reason.md`) | `tests`, `lift`, `check` |
| `nesrecomp/check/` | `verify.py` (lists every failing call), `triage.py` (verdicts), `mutate.py`, `tables.py` | `lift`, `check` |
| `nesrecomp/harness/` | `harness.c` (replays calls on one routine; with `NESRECOMP_LIST_BAD` one line per failing call), `trace_test.c` (replays the trace on the whole program), `main.h` | `lift`, `check` |
| `nesrecomp/include/` | `nes_io.h`, `nes_platform.h`: the interface between lifted C and a runtime | `lift`, `check`, `package` |
| `nesrecomp/package.py` | assembles the output package | `package` |
| `games/pacman/` | `profile.py` (routines, value ranges, labels, names), `verdicts.json` (triage verdicts), `include/pacman_ram.h` (RAM layout), `reference_frames.json` (reference frame hashes) | all |
| `tests/` | `test_smoke.py` (imports, command line, verdict parsing, triage rules) | `python3 -m unittest tests.test_smoke` |

## 5. The LLM step

`nesrecomp/llm.py` runs the agent; two backends, chosen with `--llm` or the environment variable `NESRECOMP_LLM`:

| | Gemini CLI (default) | GitHub Copilot CLI |
|---|---|---|
| Install | `npm install -g @google/gemini-cli` (Node.js 20 or later; tested with 0.74.1) | `copilot` |
| Authentication | environment variable `GEMINI_API_KEY`, or `~/.gemini/.env` (mode 600); never in the repository, a prompt or a log; delete it from a shared host afterwards | `copilot login --device-code`; on a host without a keychain set `{"storeTokenPlaintext": true}` in `~/.copilot/settings.json` first, delete `~/.copilot/config.json` and `settings.json` afterwards |
| Command | `gemini -p PROMPT --model M --approval-mode yolo --policy FILE --skip-trust --output-format json` | `copilot -p PROMPT --no-ask-user --model M --reasoning-effort E --context C ...` |
| Model | a cascade: round 1 `gemini-helium` (`config.GEMINI_MODEL`, env `GEMINI_MODEL`, `--model`); round 2 `gemini-4-neon`; round 3 `gemini-4-carbon` (`config.GEMINI_REPAIR_MODELS`, env `GEMINI_REPAIR_MODELS`, `--repair-model "gemini-4-neon,gemini-4-carbon"`; a triage repair starts at Neon). A `:low`/`:medium`/`:high` suffix asks for a thinking level; the Gemini CLI 0.74 ignores it in headless runs (tested: model-config overrides had no effect, not even temperature 99), so Carbon runs at its default (medium) | `config.COPILOT_MODEL` (`gemini-4-hydrogen`) for all rounds unless `--repair-model`; `--effort`, `--context` |
| Limits | a Policy Engine file outside the work folder: shell commands denied unless they start with an allowed program (`gcc`, `cc`, `clang`, `python3`; more for the front end); `rm`, `git`, network tools, `ssh`, `sudo`, web fetch and search, memory denied; a workspace settings file selects API-key login and switches off telemetry and checkpointing | `--allow-tool=write,shell(gcc:*),...`, `--deny-tool=shell(rm),shell(git),...`, built-in MCP servers off |
| Repair rounds | the next model of the cascade; the session is continued (`--resume latest`) only while the model stays the same, so with the cascade every round starts a new session (the work folder holds the current C and `failure.txt`) | the same rule (`--continue`) |
| Token use | from the JSON output, kept in each round's transcript | the CLI's usage summary |

The agent works in a private folder and can read only what the orchestrator copied there. The lift report
(`<WORK>/lift/report.md`) lists the model of every round.

**The call log, for later analysis of the agent.** Every LLM call (lift, repair, triage repair, `--draft`) appends
one JSON line to `<WORK>/llm/calls.jsonl` (environment variable `NESRECOMP_LLM_LOG` to put it elsewhere):

| Field | Content |
|---|---|
| `kind`, `time`, `seconds`, `game` | `call`, start time (UTC), duration |
| `purpose`, `meta` | `lift`, `repair`, `triage-repair`, `triage-draft`; routine, round, callees, triage vector |
| `backend`, `model`, `repair`, `continued_session` | which CLI and model, whether it was a repair round and continued a session |
| `workdir`, `shell_allowed`, `command` | where it ran, which programs it could run, the command line (the prompt as `<prompt>`) |
| `prompt` | the full prompt |
| `exit`, `answer`, `response`, `error` | exit code, the answer as the pipeline saw it, Gemini's response text and error |
| `stats` | Gemini's full statistics: per model requests, latency, tokens (input, cached, output, thinking, tool) |
| `session_id`, `session_file` | the Gemini CLI session and a copy of its own transcript (every message and tool call) in `<WORK>/llm/sessions/` |
| `stdout`, `stderr` | the raw output of the CLI |

After each lift round a second line of `kind` `outcome` records what that round's C did in the checks: `pass`,
`tests-failed`, `compile-failed` or `missing-file`, with the harness output. `python3 -m nesrecomp.llm` prints a summary
(calls, failures, passing rounds, seconds and tokens per purpose and model). The key is never written; any text containing it
is redacted. The log contains the game's code (prompts, answers) and stays in the work folder, out of git.

**Why Helium first; the repair models.** Since 2026-12-30 the repair rounds are a cascade, Neon then Carbon (the owner's
choice; he asked for Carbon with high thinking, which the Gemini CLI cannot set yet; from 2026-12-29 Carbon alone, before that Neon; Carbon was not part of the comparison below,
which chose Neon at the time). On 2026-12-26 the three hardest Pac-Man routines of the previous run
(`sub_DA5C`, `ofs_003_CCE6_0C`, `sub_EA20`) were lifted again from scratch by three models, 3 rounds each, same inputs:

| Model | Passed | Notes | Estimated cost* |
|---|---|---|---|
| `gemini-4-neon` | 2 of 3 (`sub_DA5C` in round 1, `ofs_003_CCE6_0C` in round 2) | slowest | about $5.15 |
| `gemini-helium` | 1 of 3 (`sub_DA5C` in round 1) | fastest; its last `ofs_003_CCE6_0C` did not build | about $2.83 |
| `gemini-4-hydrogen` | 0 of 3 | the same failures as in the previous run | about $4.20 |

\* tokens times list prices, cached input assumed at 10%; not a bill. All three models failed the same 14 generated calls of
`sub_EA20` (never reached in the recording), which points at the calls, not the C: a case for the triage. Three routines and
one run per model: a direction, not a statistic. Hence: the cheap, fast model writes every routine first (most routines pass
in round 1), the stronger model takes over when a round fails. The model change starts a new session on purpose: the
context cache belongs to one model, so continuing Helium's session with Neon would bill the whole history of round 1
(estimated 100,000-300,000 tokens, about $0.3-0.8 per escalated routine) without a cache hit; a new session sends only
the repair prompt, and Neon reads the files it needs (the current C, `failure.txt`, the fact sheet).
- **Per routine (`lift`):** `nesrecomp/lift/STYLE.md`, the fact sheet, the three headers, the original assembly, the reader's
  guide, and the headers and notes of already lifted callees. The agent does **not** get the test vectors. Prompts:
  `nesrecomp/lift/prompts/`.
- **Triage reasons (`lift --draft`):** the proposals, the assembly and the guide; the agent writes a value range and a reason
  per proposal into `proposals.json` and may never set `reviewed` (prompt `lift/prompts/triage_reason.md`).

## 6. The tests

1. **Vectors (VEC2).** A record is the entry and exit RAM (2 KB each), registers and flags, the exit address (routines that jump
   away instead of returning) and the ordered list of PPU/APU/pad accesses with values (an OAM DMA page is hashed).
2. **Oracle replay.** `vectors/fuzz.py` first replays every real vector on the Python 6502 and must reproduce it exactly. The NMI
   is injected at the spin loops. Generated vectors keep register and RAM values inside the value ranges of the game profile
   (`DOMAIN`, `LOCAL_DOMAIN`, jump-table sizes, sound pointers) and of the reviewed verdicts. Routines the recording never
   reaches (`--borrow N`) start from RAM images of other real calls.
3. **C harness (`harness/harness.c`).** Runs the lifted function on every vector and compares RAM (except the stack page and
   scratch bytes nobody reads afterwards), the outputs the caller used, every hardware access and the exit address.
   `check/verify.py` reports `pass`, `fuzz-only` (0 failures on real calls) or `fail`, and lists every failing call.
4. **Triage (`check/triage.py`).** Gives every failing call a verdict (section 2); the acceptance rule of `lift`.
5. **Whole-program trace (`harness/trace_test.c`).** All units plus a generated main loop (`lift/trampoline.py`) run from the reset
   unit. Reads return the recorded values, writes must match, RAM must hash equal at every NMI.
6. **Mutation test, table check.** `check --mutate` (`check/mutate.py`); `check/tables.py` (every constant table in the C is a
   slice of the ROM).
7. **Runtime check (`check/runtime.py`, run by `package`).** Builds the output folder's CMake project (the lifted C on
   `runtime/`), plays the whole movie in its headless player with the pads given per NMI, and compares, NMI by NMI, the
   picture, nametables, palette and sprite memory with `nes1` playing the original. All must be equal except around a screen
   drawn with the NMI off (D12: the NMI before and the two after). Also: `nes1`'s run of the original against the 120
   committed reference frames.

## 7. Where things go

Everything derived from a game stays out of this repository. `NESRECOMP_OUT` (default `../pacman_review`) is the output folder.
Everything in it except `docs/` is written by this repository's tools; `docs/` (the guides, the README, the provenance) is
written afterwards, when the folder is complete, by the AI agent outside the workspace ([roadmap.md](roadmap.md), section 2a):

```
docs/               written afterwards: README, provenance, reader's guide to the disassembly (en, zh), notes on the result
source/disassembly/ prepare: the game's disassembly, byte for byte
source/rom/         prepare: game.nes (rebuilt, SHA-1 checked), game.dbg, game.map, rom_info.json, build.log
source/replay/      prepare: the movie and its converted input file
lifted_c/src, notes lift: the readable C and the agents' notes
lifted_c/include, program, ROUTINE_MAP.md, verification/
                    package: headers, the generated main loop and trace test, the routine map, the verification and the
                    triage, verification/reports/ (stage logs, lift report, coverage, LLM usage)
lifted_c/runtime, CMakeLists.txt, program/game_entry.c
                    package: nes1's shared runtime and the build of the playable game (SDL2, web, headless)
```

`NESRECOMP_WORK` (default `out/pacman` in the repository, ignored by git) holds vectors, fact sheets, harness builds, traces,
`results/` (verification, triage, verdict proposals), `logs/` (one log per stage: everything the stage and the programs it ran
printed) and `llm/` (the call log `calls.jsonl` and the Gemini session transcripts). `NESRECOMP_GAME` selects the profile in `games/<game>/profile.py`; the
game's reviewed verdicts are in `games/<game>/verdicts.json` (committed: they contain no game data, only ranges and reasons).

## 8. Limits and what is still Pac-Man specific

- Until 2026-12-27 the movie was played by a Python model of the NES, which went out of step with it (game over on stage 0
  after about two minutes, then attract mode); results from before then (the runs of 2026-12-26) have no real calls from
  stage clear, the intermissions and later stages. `nes1` plays the movie as FCEUX does: stages 0-22, all 77 routines get
  real calls ([l3a_nes1_emulator.md](l3a_nes1_emulator.md), section 6).
- The evidence is one walkthrough movie plus generated calls. `tests` and `check` now play the whole movie (Pac-Man:
  113,002 frames, 31 minutes; the run of 2026-12-26 used only the first 36,000). Routines the recording never reaches (stage clear,
  intermissions) are tested on borrowed states only. The triage can show that a failing input never occurred in the
  recording, not that it can never occur; that needs the written reason of a reviewed verdict.
- Frame timing (D11, D12): time passes only at the frame and in vblank polls; a screen the game draws with the NMI off takes
  no time (Pac-Man: 51 such screens, 42 frames over the movie), so the game is identical to the original NMI by NMI but runs
  up to a frame ahead after each such screen; replays of FCEUX movies use pads per NMI. Frame identity is roadmap L3b.
- Sound is the `nes1` APU's (FCEUX-identical); it has not been compared sample by sample with the original's run. Names in the C are the agents' choices; nobody has reviewed them.
- Since L4 the generated names (`<slug>_units.h`, `<slug>_run`, `<slug>_main.c`, `game_config.h`), the scratch zero-page
  range, the polarity of the NMI wait loop (BNE or BEQ) and the IRQ label come from the game profile; the reader's guide is
  optional. Still built into the code:
  - ROM layout: mapper 0 with 16 KB PRG mirrored at `$8000`/`$C000` and 8 KB CHR (`config.cpu_rom()`; `nes1` itself has the mappers);
  - assembly conventions of this disassembly collection (`tbl_`, `_off`, `bra_` labels, `JMP (ram_indirect_jmp)` dispatch,
    `machine/asm_model.py`);
  - the program model: one stack, page `$01xx` holds only the stack, every routine returns to its caller (Mappy breaks all
    three, see roadmap L5).
- The goals of the original plan, what is missing and the order of work: [roadmap.md](roadmap.md).
- A second game needs a profile (`games/<game>/profile.py`: routine list, vectors, NMI wait variable and branch, value ranges,
  RAM layout header). `games/mappy/` is the second profile: `prepare` and `tests` run to the end (2,795 of 2,819 real calls
  replay exactly); lifting it needs the three structures listed in roadmap L5.
