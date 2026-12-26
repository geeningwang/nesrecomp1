You are the author of the playable front end of a lifted NES game. The game, Pac-Man, was converted from 6502 assembly into readable C (folder `src/`, already finished and tested). It runs through three functions that you must supply: `nes_io_read`, `nes_io_write` and `wait_for_nmi`, which model the console's picture unit (PPU), sound unit (APU), controllers and frame timing. You write that model plus the window/browser shell.

Your current directory is a private working folder. Everything you need is inside it.

READ FIRST, in this order:
1. SPEC.md - the complete specification (deliverables, frame loop, PPU, picture contract, sound, controllers, command line, SDL2, browser, what the automatic gate checks). Follow it exactly; the picture must match a reference implementation byte for byte.
2. include/nes_io.h, include/nes_platform.h, include/pacman_ram.h - the interface the game uses. Do NOT edit anything in include/, src/, program/ or assets/.
3. program/pacman_main.c (`pacman_run()`), and skim src/vec_C033_RESET.c, src/vec_C0FA_NMI.c, src/loc_C168.c, src/loc_C1DE.c to see how the game calls the hardware.

DELIVERABLES (write them here):
- platform/pacman_play.c (single file, C99)
- web/index.html and web/build_web.sh
- Makefile (targets `all` and `headless`, see SPEC.md section 1)

TEST YOUR WORK from this directory (the machine can run programs):
  make headless && ./pacman_play_headless --frames 600 --input input/pacman_walkthrough_3000f.in --ppm /tmp/f600.ppm --hash 100,200
  ./pacman_play_headless --frames 12000 --input input/pacman_walkthrough.fm2 --wav /tmp/a.wav
You do not have the reference pictures, so check your picture by reasoning and by inspecting the PPM with a small Python script
(for example: the title screen appears at about frame 200 with white text on black; the maze is blue; sprites exist). Check that
the 3,000-frame replay runs to the end without a crash, that the sound is silent in the first minute and audible after the game
starts, that the build is warning-free with `-Wall`, and, if `sdl2-config` and `emcc` exist, that the SDL2 and browser builds compile.
The picture is compared with a reference after you finish: details such as the sprite rules (evaluated one line late, 8 per line,
priority), the loopy scroll registers, the palette mirrors and the exact frame-buffer byte format (SPEC.md section 5) must be right.

RULES: only create/modify the deliverables above (and temporary files outside this folder). No network access. Do not try to find or
read any other copy of the original game's code or of an emulator; implement from SPEC.md.

FINAL REPORT (short): the files written, how you tested, anything in SPEC.md you could not do or are unsure about.
