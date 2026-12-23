# Runtime core (M1-C)

`runtime/` is the portable machine: a C++17 core behind a C API (`runtime/include/nrt.h`). It models an NTSC NES
with mappers 0, 1 (MMC1), 2 (UxROM), 3 (CNROM), 4 (MMC3), 5 (MMC5, no work RAM), 7 (AxROM) and 91 and is bit-for-bit equal to FCEUX 2.6.6 on everything the
parity work has checked. It is the engine that generated game code, the desktop, web and STM32 front ends share.
`nrt_test` runs it as a pure interpreter; `nrt_native` links generated code for games (see `recompiler.md`).

## Design

- One `nrt_machine` holds CPU, PPU, APU, bus and the frame scheduler. All state lives in a caller-supplied block
  (`nrt_machine_size()`, 8-byte aligned). No globals, no allocation, no file or console I/O, no
  host headers; two machines can be interleaved and a block can be re-initialised.
- ROM is passed as immutable views (`nrt_cart`): PRG up to 512 KB, CHR ROM up to 256 KB (or none: the machine then
  holds 8 KB CHR RAM), the iNES mapper number and the battery flag. The frame buffer is optional and
  caller-owned: 256x240 palette-index bytes (bits 0-5 NES colour, bits 6-7 an emphasis flag), written a line at a
  time. Colour conversion is the host's job.
- `nrt_hooks` give the observation points the parity tools use (before every instruction, after every visible
  line). `nrt_get_state` and the memory accessors read state without side effects.
- Cycle counts are 64-bit. Reset and power commands (`nrt_soft_reset`, `nrt_power_cycle`) follow nes1 spec O-41.

## Provenance

The code is a restructuring of the paths nes1 exercises (MIT): the lazy line renderer, the interpreter and the
CPU-visible APU. The opcode table and every instruction body in `nrt_cpu.cpp` are extracted mechanically from
nes1's `cpu.cpp`; only the memory-access macros differ (2 KB RAM + 8 KB work RAM + a read-only PRG view instead
of a flat 64 KB array). No FCEUX code is part of the runtime. FCEUX is only the oracle the tests run.

Not in the runtime yet: mappers 4, 5 and 91.

## Audio, video helper, battery RAM

- **Audio** (`runtime/src/nrt_audio.cpp`, API `nrt_audio_enable/read/available`): a separate model of the pulse x2,
  triangle, noise and DMC channels with the NES nonlinear mixer, a 40 Hz high-pass, a 14 kHz low-pass and rate conversion
  from the 1.789773 MHz CPU clock (box average), mono 16-bit at 8-96 kHz. It listens to the CPU's `$4000-$4017` writes
  and never touches CPU-visible APU state, so enabling it cannot change what a game observes (off by default; the
  parity harness never turns it on). The output is checked by measuring pitch (`tests/check_audio.py`), not by
  comparing samples with FCEUX; the two channels' timers, envelopes, sweeps, length counters, linear counter and DMC are
  written from the NESdev description. Not modelled in the synth: the DMC IRQ, the `$4017` write delay and the
  triangle's ultrasonic pop (periods below 2 are held at mid level).
- **Video** (`nrt_video.h`): `nrt_frame_to_argb` turns the palette-index frame into pixels with nes1's palette; colour
  emphasis is approximated by dimming because the frame buffer keeps only two flag bits.
- **Battery RAM**: `nrt_has_battery`, `nrt_wram`, `nrt_load_wram`. A power cycle clears the RAM exactly as the verified
  model does, so front ends keep it themselves across a power cycle.

- **Split carts** (`nrt_prg_pack`, `nrt_prg_region`, `nrt_code_ptr`, `nrt_prg_unpack`, `nrt_prg_track`): a cart may carry only the PRG
  bytes the game reads, as named regions, plus the words that hold addresses of translated code. `nrt_machine_init()` fills the image
  with `NRT_PRG_POISON`, copies the regions and writes the code pointers (little endian). `nrt_rom_hash()` leaves the PRG out for a
  pack. `nrt_prg_track()` records every PRG read and counts reads of absent bytes; `nrt_cpu_peek` is a debugger view and is not
  counted. See [code_data_split.md](code_data_split.md) and [data_block_discovery.md](data_block_discovery.md).

Front ends: [desktop.md](desktop.md), [web.md](web.md).

## Mappers (`runtime/src/nrt_mapper.cpp`)

The CPU, PPU and DMC see PRG through four 8 KB windows and CHR through eight 1 KB windows, so a board is a few
register writes that move window offsets. Boards are written from the documented hardware behaviour and then made
to agree with FCEUX 2.6.6 wherever the two differ; the probes below and the game movies are the check. Where the
behaviour was settled by reading FCEUX's board code (a GPL source that stays out of the runtime), the rule is
listed here in our own words.

| Board | Behaviour implemented (and checked against FCEUX) |
|---|---|
| all | CHR RAM powers on as `00 00 00 00 FF FF FF FF` repeated; the header's mirroring applies until the board has a say; a PPU line is drawn up to the CPU cycle of any write that changes CHR or mirroring (FCEUX's `setchr*`/`setmirror` do this), so a bank write moves the picture at that cycle. A game found this: Little Mermaid switches banks on scanline 20 and V differed there until the sync was added. |
| 0, 3 | $6000-$7FFF is 8 KB RAM. CNROM selects an 8 KB CHR bank with any write to $8000-$FFFF (bank number masked to the CHR size). **No bus conflicts**: FCEUX ignores them for iNES 1.0 images. |
| 2 | 16 KB switchable bank at $8000, last bank fixed at $C000, 8 KB CHR (ROM or RAM). **No work RAM**: $6000-$7FFF reads return the data bus and writes are ignored. |
| 7 | 32 KB bank (bits 0-3, wrapped to the PRG size) plus single-screen page (bit 4), decoded over **$4020-$FFFF**. No work RAM. Each page keeps its own nametable contents. |
| 1 | Serial port with the five-write shift register, control `$1F` at power-on, PRG modes 0-3, CHR 4 KB/8 KB, all four mirroring modes, registers decoded by address bits 13-14 only. The reset bit forces PRG mode 3 and ends the sequence. **The second write of a read-modify-write instruction is ignored only after a reset-bit write**, not after an ordinary write (the hardware rule is different; FCEUX is the target). PRG-register bit 4 disables the work RAM: writes are ignored and reads return the data bus. A soft reset leaves the board registers alone; a power cycle clears the work RAM. The PRG register alone does not draw the pending line (no CHR change). |
| 4 | MMC3: eight bank registers behind `$8000/$8001`, PRG mode (bit 6) and CHR inversion (bit 7), mirroring `$A000`, 8 KB work RAM at `$6000` always on (`$A001` is not modelled; FCEUX does not either). Only a changed mode bit reloads the windows it governs; CHR and mirroring writes draw the pending line first. **IRQ counter**: a clock reloads from the latch when the counter is 0 or a reload was requested, otherwise decrements, and raises the IRQ whenever the result is 0 (also after a reload with 0 - the later chip revision); `$E000` acknowledges and disables, `$E001` enables. The clock comes once per line at FCEUX's position (10 dots after the line's 256 visible dots, just after the horizontal bits are copied; rendering on and `(PPUCTRL & $38) != $18`; once on the pre-render line; at the end of the line if rendering was off when the point was decided). A soft reset restores the registers, clears the counter and releases the IRQ but keeps the mirroring register; a power cycle also clears the work RAM. Spec O-46..O-48. |
| 5 | MMC5, for boards **without work RAM** (Castlevania III): PRG modes 0-3 (`$5100`, `$5114-$5117`), CHR modes 0-3 with the A set (`$5120-$5127`, sprites) and B set (`$5128-$512B`, 8x16 background) and `$5130`, nametable mapping `$5105` (pages 0/1, ExRAM, fill) with `$5106/$5107`, ExRAM `$5C00-$5FFF` (read-only when `$5104` = 3), multiplier `$5205/$5206`, and the scanline IRQ `$5203/$5204` (FCEUX counts lines at the start of each visible line and clears the flags right after the last one). Pattern fetches go through `Mapper::chr_byte_bg` / `chr_byte_spr`. **Not modelled**: expansion audio, the vertical split (`$5200-$5202`), ExRAM extended attributes (`$5104` = 1), work RAM, and open-bus reads from a PRG window that selects RAM (bit 7 of its register clear: like FCEUX the window keeps its previous mapping, but its reads return ROM; Castlevania III does this transiently). Spec O-51..O-55. |
| 91 | Registers in `$6000-$7FFF`: four 2 KB CHR banks (`$6000-$6FFF`, address bits 0-1), 8 KB PRG banks at `$8000/$A000` (`$7000/$7001`), last two banks fixed, `$7002` clears and disables the IRQ counter, `$7003` enables it; the counter counts lines (MMC3 clock position) to 8 and raises the IRQ. No work RAM. FCEUX keeps the registers across a power cycle (only the first power-on starts from zero). Spec O-49, O-50. |

## Verification

Harness: `tests/nrt_test.cpp` takes nes1's dump command line and writes NESDUMP 3 files, so
`tool/find_divergence.py`, `compare_traces.py` and `run_parity.ps1 -Nes1 nrt_test.exe` compare it with FCEUX
unchanged. Windows (MSVC, `/W4 /WX`) is the primary host.

| Check | Result |
|---|---|
| Independent nestest log (`nestest.log`) | 8991 of 8991 instructions |
| 23-entry suite (nestest, Mappy, color test, 19 probes), 3000 frames, every scanline, vs FCEUX | identical |
| Opcode sweep, normal and I/O mode, 10 frames per ROM, vs FCEUX | identical |
| Reset/power probe (`check_reset_replay.py`), 90 frames, 150,320 trace instructions | identical |
| Controller serial, 5 attachments (`check_input_replay.py`) | identical |
| Movies via `tools/run_movie_gate.py --emulator nrt_test.exe`: 3000 frames at every scanline + line-by-line traces + native FM2 playback (Mappy TAS and walkthrough, Pac-Man, Son Son, Tennis, Excitebike x3, Ice Climber, Yie Ar Kung-Fu) | identical |
| Battle City misc, full 10,000 frames incl. its reset | identical |
| Mapper wave 1, interpreter `nrt_test`: the same movie gate on 17 movies of the 8 mapper-1/2/3/7 games (Adventure Island, Little Mermaid, Indy Heat, Bugs Bunny, Dr. Mario, RoboCop 3, Zelda x4, ...) | identical (Solstice's walkthrough needs NewPPU and is not run) |
| Mapper probes (`nes1/tool/make_mapper_probes.py`, 8 ROMs: bank select, MMC1 modes/serial/reset bit/RMW/WRAM, mirroring, bus-conflict candidates, soft reset and power cycle), 90 frames every scanline (`tools/run_probe_gate.py`) | identical |
| MMC3 (M6): 7 probes (`nes1/tool/make_mmc3_probes.py`: banks, IRQ counter, clock-position sweeps with rendering switched at every CPU-cycle offset, reset) at every scanline for 300 frames | identical; six single-point mutations of the model each make at least one probe differ (control run identical) |
| MMC3 movies: 15 movies of the 7 MMC3 games, interpreter `nrt_test`, 3000 frames at every scanline + traces + native FM2 playback; first movie of each game also on the generated build | identical (Kunio `goal3_playoff` was added after a converter fix, see the run report) |
| Mapper 91: 4 probes (`nes1/tool/make_mapper91_probes.py`), 300 frames every scanline; Street Fighter III 1800 frames of a synthetic replay (`tools/make_synthetic_input.py`; the game has no movie) vs FCEUX | identical |
| MMC5: 6 probes (`nes1/tool/make_mmc5_probes.py`: PRG, CHR + A/B, nametables/ExRAM/fill, drawn frames, scanline IRQ, reset), 300 frames every scanline; Castlevania III movies | identical (movie results: see the M8 status in `plan.md`) |
| Sound (`tests/check_audio.py`, 7 ROMs, measured from WAV files) | pitches exact to 0.1 Hz; silence and a muted channel give 0 |
| API contract (`tests/rt_isolation_test.cpp`): repeat, interleaved machines, re-init, power cycle, bad carts/storage | passes |

Portability (secondary, recorded separately): on the Linux VM the runtime builds warning-free with GCC 11, Clang and
Clang + ASan/UBSan, the isolation and smoke tests pass, and `nrt_test` digests for 22 ROMs plus one replay at 3000
frames are byte-identical to the MSVC build's. See `build_environment.md` for the sanitizer caveat on that VM.

Size data point (compile only, nothing was run on a device): the four source files are about 14.4 KB of Thumb-2 with
`arm-none-eabi-g++ -Os` for Cortex-M4/M7, with no static data; the machine state is 14.7 KB plus the optional 60 KB
frame buffer. Speed on real hardware is unmeasured.

## Known gaps

- The old block-level prototype `runtime/include/nesrt_ops.h` still has its own `nrt_cpu` state struct. It has to be
  reconciled with the interpreter's CPU state before generated code is linked (plan C6/C8).
- 8x16 sprites, left-column clipping and the other checked corners are covered through the suite and probes, not
  through every game.
- Full-length movies (up to 713,500 frames) have not been run; mapper wave 1 was run for 3000 frames per movie, so
  the reset points far into the Solstice, RoboCop and Zelda movies are not yet reached.
- Solstice's walkthrough movie requires NewPPU; the vendored FCEUX runs the old PPU path only, so it is unused.
