# Runtime core (M1-C)

`runtime/` is the portable machine: a C++17 core behind a C API (`runtime/include/nrt.h`). It models an NTSC NES
with mappers 0, 1 (MMC1), 2 (UxROM), 3 (CNROM) and 7 (AxROM) and is bit-for-bit equal to FCEUX 2.6.6 on everything the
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
  through every game. Mappers 4 (MMC3, seven games), 5 (MMC5) and 91 are not implemented.
- Full-length movies (up to 713,500 frames) have not been run; mapper wave 1 was run for 3000 frames per movie, so
  the reset points far into the Solstice, RoboCop and Zelda movies are not yet reached.
- Solstice's walkthrough movie requires NewPPU; the vendored FCEUX runs the old PPU path only, so it is unused.
