# Build environment

Same constraint as the nes1 project: the development Mac kills freshly compiled executables
("Killed: 9"), so **nothing compiled is run on the Mac**. What the Mac can do:

* run all Python tools (3.9+),
* *compile without running* for foreign targets with Apple clang, which includes the ARM Thumb and WebAssembly
  back ends: `clang --target=thumbv7em-none-eabihf -mcpu=cortex-m7 -Os -ffreestanding -c x.c` and
  `clang --target=wasm32 -Os -ffreestanding -c x.c`; object sizes via
  `/Library/Developer/CommandLineTools/usr/bin/llvm-size`. This is how the STM32 / web code-size spikes are measured.

Everything that must run happens on VMs:

| VM | Role | Access |
|----|------|--------|
| `nes1-win-vm` (Windows Server 2022, existing) | MSVC builds, FCEUX oracle, cc65 for ROM rebuilds (`C:\work\nr\cc65\ca65.exe`, `ld65.exe`, taken from the disassembly repo), portable Python `C:\work\python\python.exe` | SSH as `nesuser`, see nes1 `doc/build_environment.md` |
| `nesrecomp1-linux-vm` (Ubuntu 22.04, e2-standard-4, created) | GCC 11 / Clang builds, sanitizers, `arm-none-eabi-gcc` 10.3; later Emscripten, Renode, Xvfb, Playwright | SSH as the OS Login user `admin_jingnw_altostrat_com`: straight to the external IP (`ssh -i ~/.ssh/google_compute_engine admin_jingnw_altostrat_com@<ip>`, which the firewall allows only from the owner's registered public IP, and that IP changes), or through IAP (`gcloud compute ssh nesrecomp1-linux-vm --tunnel-through-iap`, `gcloud compute scp ... --tunnel-through-iap`), which works from any address and was used on 2026-12-23 after the public IP had changed. An earlier 502 on the IAP route is not reproducible. |

## Foundation tests

```
python -m unittest discover -s tests -p "test_*.py" -v
cmake -S . -B build -A x64 -DPython3_EXECUTABLE=C:\work\python\python.exe
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

The smoke target compiles operation macros as C and calls them from a C++17 adapter with C
linkage. MSVC treats warnings as errors except C4127: constant flag masks are intentional in
these generated-operation macros. This is a linkage/arithmetic test, not full runtime parity.

## Rebuilding ROMs on the Windows VM

```
cd C:\work\nr
C:\work\python\python.exe tools\build_rom.py --all --ca65 C:\work\nr\cc65\ca65.exe --ld65 C:\work\nr\cc65\ld65.exe
```
(the repo is copied there with `tar`; the disassembly's `_misc` folders are not needed for the build).
The outputs are copied back to the Mac for the Python analysis (`out/` is git-ignored).

## Disk space on the Windows VM

Scanline-level gate runs (`run_movie_gate.py --level scanline`, the default) write several GB per movie into `--work`.
Delete each work folder after the gate has passed. Twice the VM's disk filled up (about 100 GB): the second time `sshd`
stopped answering ("Connection timed out during banner exchange" while the TCP port still connected) and the VM had to
be reset with `gcloud compute instances reset`; a gate that hits `No space left on device` reports `FAILED (2)`, which
is an environment error, not a divergence.

## SDL2 on the Windows VM

Download `SDL2-devel-<version>-VC.zip` from libsdl.org (2.30.9 was used), unzip it, and configure with
`-DNRT_DESKTOP=ON -DSDL2_DIR=<SDL2>/cmake`; copy `lib/x64/SDL2.dll` next to `game_*.exe` / `nrt_play.exe`. The VM has no
interactive session, so run with `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy` (see `doc/desktop.md`).

## Linux VM

Startup script (installs once, then touches `/var/lib/nesrecomp1-ready`):

```
apt-get install -y build-essential cmake ninja-build python3 python3-pip git clang gcc-arm-none-eabi \
  libsdl2-dev xvfb unzip curl
```
cc65 is not installed there: ROMs are rebuilt on the Windows VM and copied over. Installed on top for M3/M4 (in the
home directory, no root needed except `apt` and the browser libraries):

```
curl -sSL https://nodejs.org/dist/v20.18.0/node-v20.18.0-linux-x64.tar.xz | tar xJ -C ~/node --strip-components=1
git clone --depth 1 https://github.com/emscripten-core/emsdk.git ~/emsdk && ~/emsdk/emsdk install 3.1.74 && ~/emsdk/emsdk activate 3.1.74
cd tests/web && npm install && npx playwright install chromium && sudo env PATH=$PATH npx playwright install-deps chromium
```
Renode is installed when M7 starts. The VM's ssh address changes after every stop/start.

Two things that cost time and are worth knowing:

- **ASan/UBSan crash at start-up on this kernel** (random `Segmentation fault` with no report, about one run in
  four) because the kernel's `vm.mmap_rnd_bits` is larger than the sanitizer runtime supports. Run
  `sudo sysctl -w vm.mmap_rnd_bits=28` before sanitizer runs (0 failures in 120 runs afterwards) and set
  `ASAN_OPTIONS=detect_leaks=0`.
- GCC is stricter than MSVC and Clang about the C macros of `runtime/include/nesrt_ops.h`; it rejected the
  prototype's `ADC`/`SBC` macros (`-Wmisleading-indentation`) the first time anything was built with GCC.

The Linux build-and-compare procedure that produced the numbers in `doc/runtime.md` is: build `nrt_test` with GCC,
Clang and Clang+ASan/UBSan (`cmake -G Ninja -DNES1_DIR=<nes1 checkout>`), run it on the 23 suite ROMs and one
replay with `--frames 3000 --digest --dump-frames all`, and `cmp` each `digest.txt` against the file produced by
the MSVC build on the Windows VM.

## Code/data split gate on the Linux VM

`tools/split_gate.py` runs on the Linux VM (4 cores, gcc, cmake). It needs `out/<slug>/game.nes` and `game.dbg` (built on the Windows
VM and copied over, as for the other gates), `deps/disassembly/<Game>/_misc/*.fm2` and `*.cdl`, and `deps/nes1/common`, `deps/nes1/tool/*.py`.
Sources are copied with a tar of `CMakeLists.txt runtime tools tests platform doc games/<slug>/blocks.json`; the work folder is
`~/split/split_work/<slug>`.

* A full run for one NROM game takes about 8 minutes: the all-code build (about 3 minutes, the generated C is 10 MB per game), the
  movie replays with read-set and index recording, the first split build (about 3 minutes) and the checks (about 4 minutes).
* `--reuse` keeps the full build, the read sets and the full-build dumps: a change that touches only names, comments or data
  recompiles one small file and takes under 2 minutes (the generator rewrites `nrt_game_code.c` only when its content changes).
  A change to the generated functions (constants, code pointers, the analysis) recompiles the code file, about 3 minutes.
* `--clean` deletes the build folders and dumps when the run ends; by default they are kept.
* The Linux VM's disk is large enough for this (11 GB used of 49 GB with the work folders of one game); on the Windows VM the gate
  is not used.

