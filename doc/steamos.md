# SteamOS / Steam Deck packaging (M9)

SteamOS is Arch Linux on x86-64, so the Linux desktop build ([desktop.md](desktop.md)) runs there natively and needs only the
system's SDL2. What exists is a **portable tarball**, not an AppImage or Flatpak, and it has not been run on a Deck.

## Make a package

On Linux (the build of [pipeline.md](pipeline.md), `-DNRT_DESKTOP=ON`, `game_<slug>` target built):

    tools/package_linux.sh build mappy dist        # -> dist/mappy-linux-x86_64.tar.gz

The script stages `bin/game_<slug>` (stripped), `run.sh`, `<slug>.desktop` and a `README.txt`, and tars them.

| File | Purpose |
|---|---|
| `run.sh` | Starts the game fullscreen and keeps the battery save in `${XDG_DATA_HOME:-~/.local/share}/nesrecomp1/<slug>.sav`; `NRT_PAR=1` selects the 8:7 pixel aspect; extra arguments are passed on |
| `<slug>.desktop` | Menu entry whose `Exec` resolves `run.sh` next to the file |
| `README.txt` | Keys, controllers and the "Add a Non-Steam Game" steps below |

A package contains the game's code and graphics: **keep it private** (plan section 12). Steam distribution is out of scope.

## Steam Deck, Gaming Mode

1. Copy and unpack the tarball on the Deck (Desktop Mode).
2. Steam > Games > *Add a Non-Steam Game to My Library* > Browse > choose `run.sh` (set "All files").
3. Set the controller layout to *Gamepad*; the player reads SDL game controllers, so Steam Input's gamepad mapping works as is
   (D-pad or left stick, south/west = B, east/north = A, Back = Select, Start = Start).
4. The screen is 1280x800: the player scales by an integer factor (3x = 768x720) and letterboxes; `--scale N` overrides it.

## What was checked

* The package builds and unpacks on the Ubuntu 22.04 VM (GCC 11, SDL2 2.0.20) and the unpacked `bin/game_mappy` plays a replay
  headless to the same frame digest as the build tree (`--hash`); the executable is 0.9 MB stripped, the tarball 0.2 MB.
* The same digests on SDL's dummy video and audio drivers and under Xvfb are in `desktop.md`.

## Not done

* No run on a Steam Deck or any machine with a display and a sound card; the window, fullscreen switch, gamepad and audio
  device paths are only exercised through dummy drivers.
* No AppImage or Flatpak (both need a packaging toolchain that is not on the VM); the tarball depends on the system SDL2,
  which SteamOS has. A static SDL2 build would remove that dependency.
* No Steam Input configuration file or artwork.
