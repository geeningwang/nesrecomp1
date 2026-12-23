# STM32 target (M7): bring-up, results and limits

The runtime core is portable C++ without heap, exceptions, RTTI or host headers (`runtime/`, see `runtime.md`), so the STM32 port
is a thin layer: a start-up file, a linker script, a HAL header and a `main` that drives the machine. This document records what
was built and measured **without hardware**: the firmware runs on Renode's STM32H743 model, not on a board.

## What exists

| Path | Content |
|---|---|
| `cmake/arm-none-eabi.cmake` | Toolchain file: Cortex-M7, Thumb-2, soft float, `-fsigned-char`, no exceptions / RTTI, `-ffunction-sections` |
| `platform/hal/nrt_hal.h` | What a board must provide: `nrt_hal_init`, `nrt_hal_putc`, `nrt_hal_present(frame)`, `nrt_hal_ticks_us` |
| `platform/stm32/startup.c`, `stm32h743.ld` | Vector table, reset handler (copies `.data`, clears `.bss`), linker script (flash `0x08000000` 2 MB, AXI SRAM `0x24000000` 512 KB, DTCM `0x20000000` 128 KB) |
| `platform/stm32/main.cpp` | Runs the public demo game (`platform/web/demo`, our own ROM) for 600 frames of a built-in replay and prints the frame digests on USART3 |
| `platform/stm32/run_renode.sh` | Runs the firmware on Renode's `stm32h743.repl` and prints the USART3 console |
| `tests/check_stm32.py` | Compares the console with `platform/web/demo/golden.json` (the FCEUX 2.6.6 digests) |
| `tools/make_stm32_input.py` | Turns a replay into the C table the firmware plays |

`main.cpp` also builds for a host (`-DNRT_HOST`, console on stdout), so the same digest code can be compared without a target.

## Build and run

    python tools/gen_insn.py --rom platform/web/demo/nrt_demo.nes --name nrt_demo
    cmake -S . -B build-stm32 -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake -DNRT_STM32=ON -DCMAKE_BUILD_TYPE=MinSizeRel
    cmake --build build-stm32                                    # build-stm32/platform/stm32/nrt_stm32
    sh platform/stm32/run_renode.sh build-stm32/platform/stm32/nrt_stm32 80 > console.log
    python tests/check_stm32.py console.log                      # PASS when every digest equals FCEUX's

The Linux VM of `build_environment.md` has `arm-none-eabi-gcc` 10.3 and Renode 1.17.1 (`~/renode`); `pipeline.md` explains how
to reach it. `-DNRT_STM32_DEBUG=ON` prints the CPU state with every digest.

## Result

All ten reported frames (1, 2, 3, 60, 100, 200, 300, 400, 500, 600) of the demo game are **identical to the FCEUX digests**;
5,850,319 instructions ran as generated code and none were interpreted. The host build of the same `main` prints the same
digests. Size of the firmware (`arm-none-eabi-size`): text 143 KB (runtime about 21 KB at `-Os`, the rest the demo's generated code
and data), bss 108 KB (machine 48 KB, frame buffer 60 KB). The machine needs 48 KB because the PPU's nametable storage holds four
1 KB pages for the MMC5's ExRAM and fill nametable.

One bug found on the way: on ARM plain `char` is unsigned, and both the interpreter and the generated branches compute
`(char)offset`; the firmware must be built with `-fsigned-char` (decision D20 of the M5-M9 run).

## Does every game fit? (flash and RAM, measured)

Every game was recompiled with `tools/gen_insn.py` and its `nrt_game_code.c` / `nrt_game_data.c` compiled for
`-mcpu=cortex-m7 -mthumb -mfloat-abi=soft -Os` and measured with `arm-none-eabi-size` (all 26 games). "Total" adds the runtime (21 KB) and start-up code (2 KB).
The data column is the PRG and CHR bytes **without** the code/data split (`code_data_split.md`), which would shrink it. The
STM32H743 has 2 MiB of flash and 512 KB of AXI SRAM plus 128 KB of DTCM; the RAM need is the same for every game (about 110 KB),
the generated code lives in flash.

| Game | Mapper | PRG / CHR (KB) | Functions | Code (KB) | Data (KB) | Total (KB) | of 2 MiB flash |
|---|---|---|---|---|---|---|---|
| Adventure Island | 3 | 32 / 32 | 6996 | 294 | 64 | 381 | 19 % |
| Battle City | 0 | 16 / 8 | 5084 | 167 | 24 | 214 | 10 % |
| Bugs Bunny Crazy Castle | 1 | 64 / 32 | 7201 | 318 | 96 | 437 | 21 % |
| Captain America and The Avengers | 4 | 128 / 128 | 28906 | 1011 | 256 | 1290 | 63 % |
| Castlevania 3 | 5 | 256 / 128 | 48325 | 1390 | 384 | 1797 | 86 % |
| Contra Force | 4 | 128 / 128 | 23169 | 903 | 256 | 1182 | 58 % |
| Danny Sullivan's Indy Heat | 7 | 128 / 0 | 12319 | 598 | 128 | 749 | 37 % |
| Double Dragon II | 4 | 128 / 128 | 22984 | 798 | 256 | 1077 | 53 % |
| Dr. Mario | 1 | 32 / 32 | 6146 | 270 | 64 | 357 | 17 % |
| Excitebike | 0 | 16 / 8 | 5583 | 234 | 24 | 281 | 14 % |
| Felix the Cat | 4 | 128 / 128 | 15694 | 648 | 256 | 927 | 45 % |
| Ice Climber | 0 | 16 / 8 | 6948 | 275 | 24 | 322 | 16 % |
| Kunio-kun no Nekketsu Soccer League | 4 | 128 / 128 | 29837 | 968 | 256 | 1247 | 61 % |
| Mappy | 0 | 16 / 8 | 5371 | 184 | 24 | 231 | 11 % |
| Nuts & Milk | 0 | 16 / 8 | 5688 | 183 | 24 | 230 | 11 % |
| Pac-Man | 0 | 16 / 8 | 4661 | 163 | 24 | 210 | 10 % |
| RoboCop 3 | 1 | 128 / 128 | 10110 | 524 | 256 | 803 | 39 % |
| Solstice | 7 | 128 / 0 | 13051 | 642 | 128 | 793 | 39 % |
| Son Son | 0 | 32 / 8 | 8168 | 258 | 40 | 321 | 16 % |
| Street Fighter 3 | 91 | 128 / 512 | 7280 | 445 | 640 | 1108 | 54 % |
| Super C | 4 | 128 / 128 | 28438 | 1028 | 256 | 1307 | 64 % |
| Tecmo World Cup Soccer | 4 | 64 / 64 | 12159 | 415 | 128 | 566 | 28 % |
| Tennis | 0 | 16 / 8 | 5295 | 207 | 24 | 254 | 12 % |
| The Legend of Zelda | 1 | 128 / 0 | 17958 | 711 | 128 | 862 | 42 % |
| The Little Mermaid | 2 | 128 / 0 | 12432 | 571 | 128 | 722 | 35 % |
| Yie Ar Kung-Fu | 0 | 16 / 8 | 5044 | 191 | 24 | 238 | 12 % |

All 26 fit into the H743's flash; the largest is Castlevania III at 86 % (Super C, Captain America and Kunio about 64 %). A part with less flash would need
the code/data split for the data column; the `-Os` code size is the limit for the code column.

## Speed (estimate only)

Renode counted about 3.9 million CPU cycles per emulated NES frame for the demo game (2.35 x 10^9 cycles for 600 frames), which
would be about 8 ms per frame at 480 MHz against the 16.6 ms frame time. This is Renode's instruction count and the model's
timing, not a measurement on a chip: flash wait states, the instruction cache and bus contention are not modelled well enough to
rely on it. The firmware's `elapsed_us` output is the same Renode estimate. Measure on a board before drawing conclusions.

## Bring-up checklist for a real board

1. Clock tree: `startup.c` does not configure the PLL (Renode does not need it); set the 480 MHz system clock, the flash latency and the USART3 baud rate for the board.
2. USART3 carries the digests (the Nucleo-H743ZI's ST-LINK virtual COM port); run the firmware and `tests/check_stm32.py` on the capture.
3. Video: implement `nrt_hal_present` (LTDC or SPI display); the frame buffer is 256 x 240 palette indices.
4. Audio: `nrt_audio_*` produces 16-bit samples; feed them from a timer and DMA to the DAC or SAI.
5. Input: call `nrt_set_pads` once per frame from GPIO.
6. Timing: pace `nrt_run_frame` to 60.0988 Hz from a timer; the core is frame-exact and has no clock of its own.
7. Save RAM: `nrt_wram` / `nrt_load_wram` for battery games (flash or external storage).

## Limits

* No hardware was used; Renode's STM32H743 model is the only target seen.
* The clock tree, display, audio and GPIO are not implemented; only the console is.
* Speed is an estimate (above).
* The firmware plays one built-in replay of one game; another game needs the `gen_insn.py` output for it and its own replay table (`make_stm32_input.py`).
