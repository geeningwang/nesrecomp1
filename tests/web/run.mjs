// Playwright check of the WebAssembly build.
//
//   node run.mjs --www DIR --replay REPLAY.in --golden GOLDEN.json [--frames 600] [--embedded] [--battery-rom ROM.nes]
//
// 1. Deterministic: the page's ?test=1 API replays the input and the digest of the listed frames must equal the oracle's
//    (hashes recorded from FCEUX, see tests/check_frame_hash.py --write-golden).
// 2. Live: the normal page starts on a key press, the animation-frame loop must run near 60.1 frames per second and the
//    AudioWorklet must report its buffer level; the canvas must show a picture.
// 3. Battery saves (when --battery-rom is given): RAM written by the program survives a page reload through IndexedDB.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { chromium } from 'playwright';

const args = Object.fromEntries(process.argv.slice(2).reduce((a, v, i, all) => {
  if (v.startsWith('--')) a.push([v.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : true]);
  return a;
}, []));
const www = path.resolve(args.www);
const golden = JSON.parse(fs.readFileSync(args.golden, 'utf8')).frames;
const replay = fs.readFileSync(args.replay, 'utf8');
const frames = Number(args.frames || 600);
const types = { '.html': 'text/html', '.js': 'text/javascript', '.wasm': 'application/wasm', '.nes': 'application/octet-stream' };
const extra = args['battery-rom'] ? { '/battery.nes': path.resolve(args['battery-rom']) } : {};

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x').pathname;
  const file = extra[url] || path.join(www, url === '/' ? 'index.html' : url);
  if (!file.startsWith(www) && !extra[url]) { res.writeHead(403).end(); return; }
  fs.readFile(file, (err, data) => {
    if (err) { res.writeHead(404).end('not found'); return; }
    res.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream' }).end(data);
  });
}).listen(0);
const base = `http://127.0.0.1:${server.address().port}`;

let failed = 0;
const check = (ok, msg) => { console.log(`${ok ? 'ok  ' : 'FAIL'}  ${msg}`); if (!ok) failed++; };

const browser = await chromium.launch({ args: ['--autoplay-policy=no-user-gesture-required'] });
try {
  // 1. deterministic digests
  {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(`${base}/index.html?test=1${args.embedded ? '&game=embedded' : ''}`);
    await page.waitForFunction(() => window.nrtReady === true, null, { timeout: 30000 });
    const want = Object.keys(golden).map(Number).filter((f) => f <= frames);
    const got = await page.evaluate(([n, text, list]) => window.nrtTest.run(n, text, list), [frames, replay, want]);
    for (const f of want) check(got[f] === golden[f], `frame ${f}: page ${got[f]} oracle ${golden[f]}`);
    const generated = await page.evaluate(() => window.nrtTest.generated());
    console.log(`info  the page ran ${generated ? 'recompiled' : 'interpreted'} code`);
    check(errors.length === 0, `no page errors ${errors.join('; ')}`);
    await page.close();
  }
  // 2. live loop, audio worklet, canvas
  {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(`${base}/index.html${args.embedded ? '?game=embedded' : ''}`);
    await page.waitForFunction(() => window.nrtPlayer && window.nrtPlayer.api && document.getElementById('overlay') && document.getElementById('overlay').textContent.includes('Click'), null, { timeout: 30000 });
    await page.keyboard.press('Space');
    await page.waitForFunction(() => window.nrtPlayer.running, null, { timeout: 10000 });
    await page.waitForTimeout(3000);   // the audio buffer settles
    const f0 = await page.evaluate(() => window.nrtPlayer.frameCount);
    await page.waitForTimeout(5000);
    const f1 = await page.evaluate(() => window.nrtPlayer.frameCount);
    const fps = (f1 - f0) / 5;
    check(fps > 58 && fps < 62.5, `live frame rate ${fps.toFixed(1)} fps`);
    const fill = await page.evaluate(() => window.nrtPlayer.fill);
    check(fill >= 0, `AudioWorklet reported its buffer level (${fill} samples)`);
    const lit = await page.evaluate(() => {
      const d = document.getElementById('screen').getContext('2d').getImageData(0, 0, 256, 240).data;
      const seen = new Set();
      for (let i = 0; i < d.length; i += 4) seen.add((d[i] << 16) | (d[i + 1] << 8) | d[i + 2]);
      return seen.size;
    });
    check(lit >= 3, `the canvas shows a picture (${lit} distinct colours)`);
    check(errors.length === 0, `no page errors ${errors.join('; ')}`);
    await page.close();
  }
  // 3. battery RAM through IndexedDB
  if (args['battery-rom']) {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    await page.goto(`${base}/index.html?test=1&rom=battery.nes`);
    await page.waitForFunction(() => window.nrtReady === true, null, { timeout: 30000 });
    await page.evaluate(() => window.nrtTest.run(60, null, []));
    const first = await page.evaluate(async () => {
      const p = window.nrtPlayer;
      const ptr = p.api.wram();
      const before = p.mod.HEAPU8.slice(ptr, ptr + 4);
      await p.saveBattery();
      return { key: p.saveKey, before: Array.from(before) };
    });
    check(first.key !== null && first.before[0] === 0xA5, `the program wrote battery RAM ${first.before.map((x) => x.toString(16)).join(' ')} and it was saved as ${first.key}`);
    const page2 = await ctx.newPage();
    await page2.goto(`${base}/index.html?test=1&rom=battery.nes`);
    await page2.waitForFunction(() => window.nrtReady === true, null, { timeout: 30000 });
    const restored = await page2.evaluate(() => { const p = window.nrtPlayer; const ptr = p.api.wram(); return Array.from(p.mod.HEAPU8.slice(ptr, ptr + 4)); });
    check(restored[0] === 0xA5, `after a reload the RAM came back from IndexedDB (${restored.map((x) => x.toString(16)).join(' ')}) before any frame ran`);
    await ctx.close();
  }
} finally {
  await browser.close();
  server.close();
}
console.log(failed ? `${failed} check(s) failed` : 'all web checks passed');
process.exit(failed ? 1 : 0);
