# Web player (M4): WebAssembly

`platform/web/` builds the same runtime for browsers with Emscripten. `web_main.cpp` exports a small C interface, the page
(`www/index.html`, `nrt-web.js`, `audio-worklet.js`) owns everything the browser owns.

```
python tools/gen_insn.py --rom platform/web/demo/nrt_demo.nes --name nrt_demo
python tools/gen_registry.py --file registry_web.c nrt_demo
emcmake cmake -S . -B build-web -DNRT_WEB=ON -DNRT_GAMES=nrt_demo && cmake --build build-web
# build-web/platform/web/www/ is the whole site: serve it with any static server (wasm must be application/wasm)
```
A build without `-DNRT_GAMES` runs everything in the interpreter. Any `.nes` the user picks runs there (their file never
leaves the browser); a ROM that matches a linked game runs its recompiled code.

## What is in the page

- **Video**: canvas 2D, nearest-neighbour scaling, 256x240 RGBA from `nrt_frame_to_argb`.
- **Audio**: an `AudioWorklet` ring buffer fed from the main thread by `postMessage`; the worklet reports its fill level
  and the page runs one frame more or fewer to keep about 25-100 ms queued, so the audio clock paces the game.
- **Input**: keyboard (same keys as the desktop player) and the Gamepad API (standard mapping, two pads).
- **Saves**: battery RAM in IndexedDB keyed by the ROM identity, saved every 300 frames and on `pagehide`.
- **Test mode**: `?test=1` skips audio and the animation loop and exposes `window.nrtTest.run(frames, replayText, hashAt)`.

## The public demo

`platform/web/demo/nrt_demo.nes` is **our own** program (`tools/make_demo_rom.py`): a scrolling grid, a ball you move with
the D-pad, and three sounds (A: pulse beep following the ball's X, B: noise, Select: triangle). It is the only content a
public page may carry. Commercial games' web builds stay private (plan section 12): a private build is made the same way
with their slug (`-DNRT_GAMES=mappy`, then `?game=embedded`), and `generated/` and the resulting `.wasm` are ignored by git.
`golden.json` next to the demo holds the oracle digests of its scripted 600-frame replay (`nrt_demo.in`).

## Verification (Linux VM, Emscripten 3.1.74, headless Chromium through Playwright)

`tests/web/run.mjs` serves the site, drives it, and compares with the FCEUX-recorded digests:

| Check | Demo (recompiled in the browser) | Mappy (private build, recompiled) |
|---|---|---|
| Frame digests after 10 / 8 listed frames of a 600-frame replay equal FCEUX's | 10 of 10 | 8 of 8 |
| Live loop frame rate over 5 s (rAF + audio feedback) | 60.2 fps | 60.0 fps |
| AudioWorklet reports its buffer level | yes | yes |
| Canvas shows a picture, no page errors | yes | yes |
| Battery RAM written by a cart survives a page reload (IndexedDB) | yes (MMC1 probe) | - |

Sizes: the public module is 99 KB of wasm; the Mappy build 322 KB.

Not verified: other browsers than Chromium, mobile browsers, Safari's AudioWorklet, SharedArrayBuffer audio (the worklet
uses `postMessage`, which needs no cross-origin isolation), and listening to the result.
