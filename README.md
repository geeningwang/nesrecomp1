# nesrecomp1

Turns the disassembly of an NES game into **readable C, one function per assembly routine, checked automatically against the
original 6502 code, playable on a shared, hand-written runtime** (desktop window or browser). An LLM (through the Gemini CLI or the GitHub Copilot CLI) writes all of the C;
tools written once, by hand, decide whether it is accepted.

Goal: every game of the collection (26 games, mappers 0, 1, 2, 3, 4, 5, 7 and 91) on Windows, Linux/SteamOS and the web (STM32
later), on one shared runtime, identical to FCEUX at frame and scanline level. Today the only game is **Pac-Man (J, V1.1)**; the gaps and the proposed order of work are in
[docs/roadmap.md](docs/roadmap.md). The code is organised so that another game from the
[disassembly collection](https://github.com/geeningwang/NES-Games-Disassembly) (cloned next to this repository) is a new folder under
`games/` (select it with `NESRECOMP_GAME=<game>`). Only Pac-Man has been run end to end; Mappy, the second profile, runs
`prepare` and `tests`. What is still built in is listed in
[docs/overview.md](docs/overview.md#8-limits-and-what-is-still-pac-man-specific).

```
nesrecomp/          the toolchain (python package, stdlib only, plus C test harness)
  machine/            the assembly parser, the opcode table, the client of nes1's call mode
  prepare/            copy the disassembly, rebuild the ROM with ca65/ld65, convert the movie
  vectors/            record real calls, fuzz them, record the whole-program trace
  lift/               fact sheets, unit list, main-loop generator, the LLM step, prompts, style rules
  llm.py              the LLM agent: Gemini CLI (default) or GitHub Copilot CLI
  check/              verification against the vectors, triage of failing calls, mutation test, table check
  harness/            C test harness and trace test
  include/            headers shared by the lifted C and the runtime
  package.py          assemble the output folder
games/pacman/       game profile: routine list, value ranges, triage verdicts, RAM layout (pacman_ram.h), reference frame hashes
games/mappy/        second profile (prepare and tests only; see roadmap L5)
tests/              smoke tests
docs/overview.md    how the whole process works, how to run it, limits
docs/roadmap.md     goals carried over from the original plan, gaps, proposed roadmap, open decisions
```

All 6502 emulation (playing the movie, the whole-program trace, replaying single calls) is done by
[nes1](https://github.com/geeningwang/nes1), cloned next to this repository (`NESRECOMP_NES1`): the `prepare` stage builds its
headless tool `nes1-run` with CMake. Stages that run it need a host that may execute built programs.

Output goes to a separate folder (default `../pacman_review`, set with `NESRECOMP_OUT`), never into this repository:
nothing derived from a game is committed.

```
pacman_review/
  docs/        reader's guide to the disassembly (English, Chinese), description of the generation process
  source/      the disassembly, the rebuilt ROM, the replay
  lifted_c/    the readable C, notes, nes1's shared runtime and the CMake build of the playable game, test programs, verification reports
```

## Run it

```
git clone <this repository>
git clone https://github.com/geeningwang/NES-Games-Disassembly   # next to it (or set NESRECOMP_DISASSEMBLY)
git clone https://github.com/geeningwang/nes1                    # next to it (or set NESRECOMP_NES1): the emulator and runtime
python3 -m nesrecomp prepare tests       # builds nes1-run (CMake), records the movie in nes1; prepare needs ca65/ld65
python3 -m nesrecomp lift                # the LLM agent writes the C (Gemini CLI + GEMINI_API_KEY), then verification and triage
python3 -m nesrecomp check package       # whole-program trace; output folder with the game on nes1's runtime, runtime check
cmake -S ../pacman_review/lifted_c -B build && cmake --build build && build/pacman ../pacman_review/source/rom/game.nes   # play
python3 -m unittest tests.test_smoke     # smoke tests
```

`python3 -m nesrecomp` alone runs all five stages (`prepare tests lift check package`). The agent is the Gemini CLI by default (`npm install -g @google/gemini-cli`, key in `GEMINI_API_KEY`);
`--llm copilot` selects the GitHub Copilot CLI (docs/overview.md, section 5). All stages except `lift`'s LLM calls run
built programs (nes1-run, the harness, the game): they need a host that may run them, gcc or clang, and CMake; the window
needs SDL2, the web page Emscripten. When `lift` stops because the triage found failing calls
without a verdict, review `<WORK>/results/triage.md` and `verdicts_proposed.json`, add the accepted verdicts to
`games/<game>/verdicts.json`, and run `tests lift` again.

`prepare` needs `ca65` and `ld65` (cc65). The full description is in [docs/overview.md](docs/overview.md).

The earlier instruction-level recompiler, runtime, players and per-game files of this repository are in git history; the tag
`pre-restructure` marks the last commit that has them.
