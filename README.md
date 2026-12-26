# nesrecomp

Turns the disassembly of an NES game into **readable C, one function per assembly routine, checked automatically against the
original 6502 code, plus a playable front end** (desktop window or browser). An LLM (GitHub Copilot CLI) writes all of the C;
tools written once, by hand, decide whether it is accepted.

Today the only game is **Pac-Man (J, V1.1)**. The code is organised so that another game from the
[disassembly collection](https://github.com/geeningwang/NES-Games-Disassembly) (cloned next to this repository) is a new folder under
`games/`, but only Pac-Man has been run end to end; the places where Pac-Man is still built in are listed in
[docs/overview.md](docs/overview.md#limits-and-what-is-still-pac-man-specific).

```
nesrecomp/          the toolchain (python package, stdlib only, plus C test harness)
  machine/            6502 CPU, a minimal NES model, the assembly parser
  prepare/            copy the disassembly, rebuild the ROM with ca65/ld65, convert the movie
  vectors/            record real calls, fuzz them, record the whole-program trace
  lift/               fact sheets, unit list, main-loop generator, the Copilot CLI step, prompts, style rules
  check/              verification against the vectors, mutation test, table check, nestest
  frontend/           specification and gate for the generated front end, prompts
  harness/            C test harness and trace test
  include/            headers shared by the lifted C and the front end
  package.py          assemble the output folder
games/pacman/       game profile: routine list, value domains, RAM layout (pacman_ram.h), golden frame hashes
tests/              smoke tests, nestest files
docs/overview.md    how the whole process works, how to run it, limits
```

Output goes to a separate folder (default `../pacman_review`, set with `NESRECOMP_OUT`), never into this repository:
nothing derived from a game is committed.

```
pacman_review/
  docs/        reader's guide to the disassembly (English, Chinese), description of the generation process
  source/      the disassembly, the rebuilt ROM, the replay
  lifted_c/    the readable C, notes, the playable front end, test programs, verification reports
```

## Run it

```
git clone <this repository>
git clone https://github.com/geeningwang/NES-Games-Disassembly   # next to it (or set NESRECOMP_DISASSEMBLY)
python3 -m nesrecomp prepare check record fuzz units   # Python only, about an hour
python3 -m nesrecomp lift                               # Copilot CLI writes the C (needs `copilot login`)
python3 -m nesrecomp verify trace package               # needs a host that may run freshly built programs, and gcc or clang
python3 -m nesrecomp platform --install                 # Copilot CLI writes the front end, the gate checks it
python3 -m unittest tests.test_smoke                    # smoke tests
```

`prepare` needs `ca65` and `ld65` (cc65). The full description is in [docs/overview.md](docs/overview.md).

The earlier instruction-level recompiler, runtime, players and per-game files of this repository are in git history; the tag
`pre-restructure` marks the last commit that has them.
