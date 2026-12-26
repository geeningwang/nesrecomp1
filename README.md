# nesrecomp1

Re-compiles NES games, given as ca65 disassemblies ([geeningwang/NES-Games-Disassembly](https://github.com/geeningwang/NES-Games-Disassembly)),
into native programs for Windows, Linux (incl. SteamOS), the web (WebAssembly) and STM32 microcontrollers.
The target is **bit-exactness against FCEUX 2.6.6**, using the parity tooling of
[geeningwang/nes1](https://github.com/geeningwang/nes1).

How the whole process fits together, from the disassembly to a verified native game: [doc/pipeline.md](doc/pipeline.md).

Status: M0 foundation tests pass on Windows; M1 deterministic replay and NESDUMP 3 are verified against FCEUX;
the portable runtime core (interpreter, mapper 0) matches FCEUX on the suite and nine NROM movies
([doc/runtime.md](doc/runtime.md)), and the first static recompiler (exact, one C function per instruction) produces
linked native games that match FCEUX with 99.99998% generated execution ([doc/recompiler.md](doc/recompiler.md)).
Mapper wave 1 (mappers 1, 2, 3, 7; 17 games in all), MMC3 (7 games, 15 movies), mapper 91 and MMC5 (Castlevania III, without its unmodelled extras) are verified the same way. The STM32H743 firmware reproduces FCEUX's digests on Renode ([doc/stm32.md](doc/stm32.md)); SteamOS packaging is a tarball ([doc/steamos.md](doc/steamos.md)). A build without a ROM image (code translated, only the data blocks the game reads kept as named arrays) is done for Mappy ([doc/code_data_split.md](doc/code_data_split.md), method in [doc/data_block_discovery.md](doc/data_block_discovery.md)). The desktop player
([doc/desktop.md](doc/desktop.md): SDL2, sound, gamepads, battery saves, Windows and Linux) and the WebAssembly player
([doc/web.md](doc/web.md): canvas, AudioWorklet, Gamepad API, IndexedDB, a public demo ROM of our own) run those games and
reproduce FCEUX's frames exactly. See [doc/plan.md](doc/plan.md).

```
deps/disassembly   the 26 game disassemblies (git submodule)
deps/nes1          emulator + FCEUX oracle + comparison tools (git submodule)
tools/             Python tools: ROM rebuild, CDL/dbg readers, analysis, code generator
tools/tier2/       readable function-level C written by an LLM (Copilot CLI) and checked by tests: doc/tier2.md
runtime/           C++17 core with C ABI (nrt.h); generated game code remains C
platform/          platform layers: hal/, desktop/ (SDL2), web/, stm32/
games/<game>/      per-game annotations (game.toml)
doc/               plan, design, build environment, fidelity notes
```

Nothing derived from the games (ROMs, generated C, binaries) is ever committed (`generated/`, `out/` are ignored).
Clone with `git clone --recurse-submodules`.

## Stage A: rebuild a ROM from its disassembly

```
python tools/build_rom.py "Mappy"          # needs ca65/ld65 (cc65) on PATH, or --ca65/--ld65
python tools/build_rom.py --all
```
Writes `out/<game>/game.nes`, `game.dbg`, `game.map`, `rom_info.json`. 25 of the 26 games reproduce the SHA-1 recorded
by the disassembly; Nuts & Milk does not reproduce it even with the disassembly's own script (see `doc/m0_report.md`).

## Stage B: analysis

```
python tools/analyze.py "Super C"
```

## Stage C: recompile and link (exact mode)

```
python tools/gen_insn.py --game "Mappy"          # generated/mappy/nrt_game_code.c + nrt_game_data.c
python tools/gen_registry.py mappy
cmake -S . -B build -DNES1_DIR=<nes1> -DNRT_GAMES=mappy && cmake --build build --target nrt_native
```
`nrt_native` is the headless harness with the game's generated code and ROM image linked in; it takes the same
command line as nes1/FCEUX. See [doc/recompiler.md](doc/recompiler.md).

## Play it

```
cmake -S . -B build -DNRT_DESKTOP=ON -DNRT_GAMES="mappy" && cmake --build build --config Release
build/platform/desktop/game_mappy          # or: nrt_play any.nes
```
Web: see [doc/web.md](doc/web.md). Both need generated code for commercial games, which is never committed; the web demo
ROM `platform/web/demo/nrt_demo.nes` is ours and may be published.

## M1: normalize movie input

```
python tools/make_input.py movie.fm2 --rom game.nes --output replay.in --frames 3000
python -m unittest discover -s tests -p "test_*.py" -v
```

The converter preserves controller attachment, four pads and reset/power bits, and validates
the FM2 ROM checksum. Both headless runners execute reset and power commands; FDS commands are
rejected. `tools/run_movie_gate.py` runs the whole oracle gate for one game and movie. See
[doc/replay.md](doc/replay.md) for the contract and evidence.
