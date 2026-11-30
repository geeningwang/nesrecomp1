// nrt-web.js - page glue for the WebAssembly build: canvas drawing, AudioWorklet output, keyboard and Gamepad input,
// IndexedDB battery saves, and a deterministic test API (?test=1) the Playwright check drives.
import createNrt from './nrt_web.js';

const AUDIO_RATE = 48000;
const FRAME_HZ = 60.0988;
const KEYS = {
  KeyX: [0, 0x01], KeyZ: [0, 0x02], ShiftRight: [0, 0x04], Backspace: [0, 0x04], Enter: [0, 0x08],
  ArrowUp: [0, 0x10], ArrowDown: [0, 0x20], ArrowLeft: [0, 0x40], ArrowRight: [0, 0x80],
  KeyO: [1, 0x01], KeyU: [1, 0x02], ControlRight: [1, 0x04], KeyH: [1, 0x08],
  KeyI: [1, 0x10], KeyK: [1, 0x20], KeyJ: [1, 0x40], KeyL: [1, 0x80],
};

function openDb() {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open('nrt-saves', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('sav');
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}
async function dbGet(key) {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const q = db.transaction('sav').objectStore('sav').get(key);
    q.onsuccess = () => resolve(q.result || null);
    q.onerror = () => reject(q.error);
  });
}
async function dbPut(key, value) {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('sav', 'readwrite');
    tx.objectStore('sav').put(value, key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

const hex8 = (v) => (v >>> 0).toString(16).toUpperCase().padStart(8, '0');

// Parse a NESINPUT 1 replay (nes1 doc/state_dump.md) into [{cmd, pads:[p1,p2]}], one entry per frame.
export function parseReplay(text) {
  const lines = text.split(/\r?\n/);
  if (lines[0].trim() !== 'NESINPUT 1') throw new Error('not a NESINPUT 1 replay');
  const frames = [];
  let data = false;
  for (const raw of lines.slice(1)) {
    const l = raw.trim();
    if (!l) continue;
    if (!data) { if (l === 'data') data = true; continue; }
    const v = l.split(/\s+/).map((x) => parseInt(x, 16));
    frames.push({ cmd: v[0], pads: [v[1], v[2]] });
  }
  return frames;
}

export class NrtPlayer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.keys = [0, 0];
    this.running = false;
    this.acc = 0;
    this.last = 0;
    this.fill = -1;
    this.audio = null;
    this.saveKey = null;
    this.frameCount = 0;
    addEventListener('keydown', (e) => this.key(e, true));
    addEventListener('keyup', (e) => this.key(e, false));
  }

  async init() {
    const m = await createNrt();
    this.mod = m;
    const w = (n, r, a) => m.cwrap(n, r, a);
    this.api = {
      init: w('nrt_web_init', 'number', ['number', 'number', 'number']),
      initEmbedded: w('nrt_web_init_embedded', 'number', ['number']),
      error: w('nrt_web_error', 'string', []),
      generated: w('nrt_web_generated', 'number', []),
      frame: w('nrt_web_frame', null, ['number', 'number']),
      pixels: w('nrt_web_pixels', 'number', []),
      audio: w('nrt_web_audio', 'number', []),
      audioCount: w('nrt_web_audio_count', 'number', []),
      hashLo: w('nrt_web_hash_lo', 'number', []),
      hashHi: w('nrt_web_hash_hi', 'number', []),
      reset: w('nrt_web_soft_reset', null, []),
      power: w('nrt_web_power_cycle', null, []),
      battery: w('nrt_web_battery', 'number', []),
      wram: w('nrt_web_wram', 'number', []),
      loadWram: w('nrt_web_load_wram', null, ['number', 'number']),
      idLo: w('nrt_web_rom_id_lo', 'number', []),
      idHi: w('nrt_web_rom_id_hi', 'number', []),
    };
  }

  // rom: Uint8Array of a .nes file, or null for the game linked into this build.
  async load(rom, rate = AUDIO_RATE) {
    let rc;
    if (rom) {
      const ptr = this.mod._malloc(rom.length);
      this.mod.HEAPU8.set(rom, ptr);
      rc = this.api.init(ptr, rom.length, rate);
      this.mod._free(ptr);
    } else {
      rc = this.api.initEmbedded(rate);
    }
    if (rc !== 0) throw new Error(this.api.error() || `the runtime refused the ROM (${rc})`);
    this.frameCount = 0;
    this.saveKey = null;
    if (this.api.battery()) {
      this.saveKey = 'sav:' + hex8(this.api.idHi()) + hex8(this.api.idLo());
      const saved = await dbGet(this.saveKey);
      if (saved) {
        const p = this.mod._malloc(saved.length);
        this.mod.HEAPU8.set(saved, p);
        this.api.loadWram(p, saved.length);
        this.mod._free(p);
      }
    }
    this.draw();
  }

  async saveBattery() {
    if (!this.saveKey) return;
    const p = this.api.wram();
    await dbPut(this.saveKey, this.mod.HEAPU8.slice(p, p + 0x2000));
  }

  key(e, down) {
    const k = KEYS[e.code];
    if (k) {
      if (down) this.keys[k[0]] |= k[1]; else this.keys[k[0]] &= ~k[1];
      e.preventDefault();
    } else if (down && e.code === 'F1') { this.api.reset(); e.preventDefault(); }
    else if (down && e.code === 'F2') { this.api.power(); e.preventDefault(); }
  }

  // Keyboard plus the first two standard-mapping gamepads.
  pads() {
    const out = [this.keys[0], this.keys[1]];
    const list = navigator.getGamepads ? navigator.getGamepads() : [];
    let slot = 0;
    for (const g of list) {
      if (!g || !g.connected || slot > 1) continue;
      const b = (i) => g.buttons[i] && g.buttons[i].pressed;
      let p = 0;
      if (b(1) || b(3)) p |= 0x01;   // east / north -> A
      if (b(0) || b(2)) p |= 0x02;   // south / west -> B
      if (b(8)) p |= 0x04;
      if (b(9)) p |= 0x08;
      if (b(12) || (g.axes[1] || 0) < -0.5) p |= 0x10;
      if (b(13) || (g.axes[1] || 0) > 0.5) p |= 0x20;
      if (b(14) || (g.axes[0] || 0) < -0.5) p |= 0x40;
      if (b(15) || (g.axes[0] || 0) > 0.5) p |= 0x80;
      out[slot++] |= p;
    }
    return out;
  }

  step(pads) {
    this.api.frame(pads[0], pads[1]);
    this.frameCount++;
    if (this.audio) {
      const n = this.api.audioCount();
      if (n > 0) {
        const s16 = new Int16Array(this.mod.HEAPU8.buffer, this.api.audio(), n);
        const f = new Float32Array(n);
        for (let i = 0; i < n; i++) f[i] = s16[i] / 32768;
        this.audio.port.postMessage(f, [f.buffer]);
      }
    }
  }

  draw() {
    const p = this.api.pixels();
    const img = new ImageData(new Uint8ClampedArray(this.mod.HEAPU8.buffer.slice(p, p + 256 * 240 * 4)), 256, 240);
    this.ctx.putImageData(img, 0, 0);
  }

  async startAudio() {
    if (this.audio) return;
    const ac = new AudioContext({ sampleRate: AUDIO_RATE });
    await ac.audioWorklet.addModule('audio-worklet.js');
    const node = new AudioWorkletNode(ac, 'nrt-audio', { numberOfInputs: 0, outputChannelCount: [1] });
    node.port.onmessage = (e) => { if (e.data && e.data.fill !== undefined) this.fill = e.data.fill; };
    node.connect(ac.destination);
    this.ac = ac;
    this.audio = node;
    if (ac.state === 'suspended') await ac.resume();
  }

  run() {
    if (this.running) return;
    this.running = true;
    this.last = performance.now();
    const tick = (now) => {
      if (!this.running) return;
      this.acc += ((now - this.last) / 1000) * FRAME_HZ;
      this.last = now;
      let n = Math.floor(this.acc);
      this.acc -= n;
      if (n > 4) n = 4;
      if (this.fill >= 0) {   // nudge by the audio buffer level (samples)
        if (this.fill < 1200) n++;          // under 25 ms queued: run an extra frame
        else if (this.fill > 4800 && n > 0) n--;   // over 100 ms queued: skip one
      }
      for (let i = 0; i < n; i++) this.step(this.pads());
      if (n > 0) this.draw();
      this.saveTimer = (this.saveTimer || 0) + n;
      if (this.saveTimer > 300) { this.saveTimer = 0; this.saveBattery(); }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  stop() { this.running = false; }

  // Deterministic run for tests: replay frames (parseReplay output) and the digest after the listed frames.
  runFrames(count, replay, hashAt) {
    const out = {};
    for (let f = 1; f <= count; f++) {
      const r = replay && replay[f - 1];
      if (r) {
        if (r.cmd & 2) this.api.power();
        if (r.cmd & 1) this.api.reset();
      }
      this.step(r ? r.pads : [0, 0]);
      if (hashAt.includes(f) || f === count) out[f] = hex8(this.api.hashHi()) + hex8(this.api.hashLo());
    }
    this.draw();
    return out;
  }
}
