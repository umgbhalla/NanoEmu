#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawn, spawnSync } = require('node:child_process');
const { performance } = require('node:perf_hooks');
const { connect, sleep, W, H } = require('./nano.cjs');

if (process.argv[2] === '--check-frames') {
  const dir = process.argv[3];
  let bad = 0;
  for (const file of fs.readdirSync(dir).filter(name => name.endsWith('.ppm')).sort()) {
    const data = readPPM(path.join(dir, file));
    const reason = hasHomeIconTile(data) ? 'opaque icon rectangle' :
      hasClockBands(data) ? 'repeated diagonal bands' : '';
    if (!reason) continue;
    bad++;
    console.log(`FAIL ${file} ${reason}`);
  }
  if (!bad) console.log('PASS no known icon rectangles or diagonal Clock bands');
  process.exit(bad > 0 ? 1 : 0);
}

const here = __dirname;
const options = new Set(process.argv.slice(2));
for (const option of options) {
  if (!['--smoke', '--a8', '--baseline', '--speed', '--clock', '--controls', '--wake', '--soak', '--home-triple', '--apps'].includes(option)) {
    throw Error(`Unknown option ${option}`);
  }
}
const baseline = options.has('--baseline');
const speedOnly = baseline || options.has('--speed');
const clockOnly = options.has('--clock');
const controlsOnly = options.has('--controls');
const wakeOnly = options.has('--wake');
const soakOnly = options.has('--soak');
const homeTripleOnly = options.has('--home-triple');
const appsOnly = options.has('--apps');
const suite = options.size ? 'focused' : 'full';
const root = path.join(here, 'accept-out');
fs.mkdirSync(root, { recursive: true, mode: 0o700 });
const out = fs.mkdtempSync(path.join(root, suite + '-'));
const launchLog = path.join(out, 'boot.log');
const tempFrame = path.join(out, 'current.ppm');
const binary = path.resolve(process.env.QEMU || path.join(here,
  baseline ? 'NanoEmu.app' : 'NanoEmu-fixed.app', 'Contents/MacOS/qemu-system-arm'));
fs.accessSync(binary, fs.constants.X_OK);
const apps = [
  { name: 'Music', x: 60, y: 85, page: 0 },
  { name: 'Videos', x: 180, y: 85, page: 0 },
  { name: 'Fitness', x: 60, y: 215, page: 0 },
  { name: 'Podcasts', x: 180, y: 215, page: 0 },
  { name: 'Photos', x: 60, y: 340, page: 0 },
  { name: 'Radio', x: 180, y: 340, page: 0 },
  { name: 'Settings', x: 180, y: 85, page: 1 },
  { name: 'Clock', x: 60, y: 85, page: 1 },
];
const { homeHashes, languageHash, timerDoneHash } = JSON.parse(fs.readFileSync(
  path.resolve(here, process.env.NANO7_FIXTURE || 'fixture.json'), 'utf8'));
const requiredApps = Number(process.env.NANO7_EXPECT_APPS ?? apps.length);
assert(Number.isInteger(requiredApps) && requiredApps >= apps.length,
  `NANO7_EXPECT_APPS must be an integer of at least ${apps.length}`);
const dotHash = data => crypto.createHash('sha256').update(data).digest('hex');
const stride = W * 3;
const hash = data => dotHash(data.subarray(27 * stride));
function readPPM(filename) {
  const heading = 'P6\n240 432\n255\n';
  const file = fs.readFileSync(filename);
  if (file.length !== heading.length + W * H * 3 ||
      !file.subarray(0, heading.length).equals(Buffer.from(heading))) {
    throw Error(`Invalid 240x432 console frame ${filename}`);
  }
  return file.subarray(heading.length);
}

const env = {
  ...process.env, QEMU: binary, SCREEN: 'none', NO_WEB: '1',
  NANO7_ZOOM: '1', NANO7_FRAME: '0', HOST_AUDIO: '', MS: '',
  ICOUNT: process.env.ICOUNT || (baseline ? 'shift=0,sleep=on' : 'off'),
};
delete env.NANO7_HUD;
if (homeTripleOnly) env.PTS = [env.PTS, '8241750'].filter(Boolean).join(',');
if (!baseline) {
  if (!speedOnly) env.NANO7_LCD_AUDIT = '1';
  env.NANO7_LCD_BRIDGE_ONLY = '1';
} else {
  env.KEEP_FRAMES = '1';
  env.LEGACY_DISK = '1';
}
const started = performance.now();
const boot = spawn('./reproduce-here.sh', [], { cwd: here, env, stdio: ['ignore', 'pipe', 'pipe'] });
const fd = fs.openSync(launchLog, 'w', 0o600);
const presentations = new Map();
const consoleChecks = new Map();
const completedDumps = new Set();
const cases = {};
const metrics = [];
const closed = new Promise(resolve => boot.once('close', resolve));
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => boot.kill('SIGTERM'));
}
let run, nano, finished, fault, lastPresent = 0, dark = false, standbyHeld = false;
let homeTripleHandled = false;
let nextPrune = 512, retainFrames = false;
let logTail = '';
const frameFile = i => 'screen-' + String(i).padStart(7, '0') + '.ppm';
function logBytes(bytes) {
  fs.writeSync(fd, bytes);
  const lines = (logTail + bytes.toString()).split('\n');
  logTail = lines.pop();
  for (const line of lines) {
    const dir = /^Test directory: (.*)$/.exec(line);
    if (dir) run = dir[1];
    if (/ABORT regs|guest reboot:|assert |Assertion failed|drive bounds|bad read/.test(line)) {
      fault ||= line;
    }
    // The guest stops the LCD controller during reconfiguration as well as
    // sleep. Only PMU panel power changes blank and unblank the console.
    if (line === '[nano7-ui] display off') dark = true;
    if (line === '[nano7-ui] display on') dark = false;
    if (line === 'RetailOS entered the restored Home triple-click handler') homeTripleHandled = true;
    if (/display standby held/.test(line)) standbyHeld = true;
    if (/display standby released/.test(line)) standbyHeld = false;
    const p = /present (\d+) (\w+) TE (\d+) region (.+)/.exec(line);
    if (p) {
      lastPresent = Number(p[1]);
      presentations.set(lastPresent, { cause: p[2], te: Number(p[3]), region: p[4] });
      // Transition frames are retained by hard link. Bound the unneeded
      // rolling capture during long waits and the 15-minute soak.
      if (run && !retainFrames && lastPresent >= nextPrune) {
        nextPrune = lastPresent + 512;
        const dir = path.join(run, 'frames');
        for (const name of fs.readdirSync(dir)) {
          if (/^screen-\d{7}\.ppm$/.test(name) && name < frameFile(lastPresent - 180)) {
            fs.unlinkSync(path.join(dir, name));
          }
        }
      }
    }
    const c = /console (\d+) (match|mismatch)/.exec(line);
    if (c) consoleChecks.set(Number(c[1]), c[2] === 'match');
    const dump = /-> frames\/screen-(\d{7})\.ppm$/.exec(line);
    if (dump) completedDumps.add(Number(dump[1]));
  }
}
boot.stdout.on('data', logBytes);
boot.stderr.on('data', logBytes);
boot.on('error', error => { fault ||= error.message; });
boot.on('close', (code, signal) => {
  finished = true;
  fault ||= `emulator exited (${code ?? signal})`;
  fs.closeSync(fd);
});
function assert(condition, detail) {
  if (!condition) throw Error(detail);
}
function healthy() {
  assert(!fault, fault);
}
const evidence = name => path.join(out, `${name}.png`);

async function readFrame() {
  healthy();
  await nano.shot(tempFrame);
  return readPPM(tempFrame);
}
async function until(fn, detail, timeout = 20000) {
  const deadline = performance.now() + timeout;
  do {
    healthy();
    const result = await fn();
    if (result) return result;
    await sleep(160);
  } while (performance.now() < deadline);
  const registers = await nano?.hmp('info registers').catch(() => '');
  if (registers) fs.appendFileSync(path.join(out, 'timeouts.log'), `${detail}\n${registers}\n`);
  throw Error(detail);
}
function chromaticPixels(data) {
  let color = 0;
  for (let i = 100 * stride; i < 320 * stride; i += 12) {
    if (Math.max(data[i], data[i + 1], data[i + 2]) -
        Math.min(data[i], data[i + 1], data[i + 2]) > 24) color++;
  }
  return color;
}

async function waitHome(page, retry = false) {
  let dismissAfter = 0;
  let retryAt = performance.now() + 2400;
  return until(async () => {
    const data = await readFrame();
    const found = homeHashes.indexOf(hash(data));
    const prompt = found < 0 && knownPrompt(data);
    if (prompt && performance.now() >= dismissAfter) {
      dismissAfter = performance.now() + 750;
      await dismissPrompt(prompt);
    }
    if (!dark && found >= 0 && (page === undefined || page === found)) {
      return { data, page: found };
    }
    if (retry && found < 0 && !prompt && performance.now() >= retryAt) {
      retryAt = performance.now() + 2400;
      await nano.key('h', 260);
    }
  }, `Home page ${page ?? '1 or 2'} did not settle`);
}
function hasBackTip(data) {
  const sample = (x, y) => Array.from(data.subarray((y * W + x) * 3, (y * W + x + 1) * 3));
  const blue = ([r, g, b]) => r < 70 && g > r && b - g > 20;
  return [11, 228].every(x => sample(x, 211)[0] > 190) &&
    [30, 210].every(x => blue(sample(x, 212))) &&
    sample(30, 227)[0] > 100;
}
function knownPrompt(data) {
  if (hasBackTip(data)) return 'Back-swipe tip';
  // Match the bright core of the English Timer Done title. The modal
  // dims the app beneath it, so the title mask survives background changes.
  const title = Buffer.alloc(104 * 17);
  let n = 0;
  for (let y = 176; y < 193; y++) {
    for (let x = 68; x < 172; x++) {
      const i = y * stride + x * 3;
      title[n++] = data[i] >= 235 && data[i + 1] >= 235 && data[i + 2] >= 235;
    }
  }
  if (dotHash(title) === timerDoneHash) {
    return 'Timer Done';
  }
}
async function dismissPrompt(prompt) {
  const tap = [120, 244];
  await nano.tap(...tap);
  fs.appendFileSync(path.join(out, 'ui-prompts.jsonl'), JSON.stringify({
    ms: Math.round(performance.now() - started), prompt, tap,
  }) + '\n');
}
async function goHome() {
  // Pushing H when already at Home page two returns to page one. Use the
  // currently displayed page when positioning an icon.
  const data = await readFrame();
  if (!dark && homeHashes.includes(hash(data))) return homeHashes.indexOf(hash(data));
  await nano.key('h');
  return (await waitHome(undefined, true)).page;
}
const pageSwipe = page => page ? nano.swipe(213, 215, 20, 215) : nano.swipe(20, 215, 213, 215);
async function turnHomePage(page) {
  // The target page can be drawn before the Home transition finishes
  // handling input. Give the guest time to settle and, if still on the
  // opposite page, repeat the swipe within the normal input deadline.
  let nextSwipe = performance.now() + 600;
  return until(async () => {
    const current = homeHashes.indexOf(hash(await readFrame()));
    if (dark || current < 0) return false;
    if (current === page) return true;
    if (performance.now() >= nextSwipe) {
      await pageSwipe(page);
      nextSwipe = performance.now() + 1200;
    }
    return false;
  }, `Home page ${page + 1} did not settle`);
}
function homeOutsideIcon(data, home, app) {
  // A pressed icon can stay dark until the guest begins its transition.
  // Check the pixels outside that tile so a highlighted Home isn't an app.
  for (let y = 27; y < H; y++) {
    const row = y * stride;
    let start = row;
    let end = row + stride;
    if (Math.abs(y - app.y) < 64) {
      if (app.x < W / 2) start += stride / 2;
      else end -= stride / 2;
    }
    if (!data.subarray(start, end).equals(home.subarray(start, end))) return false;
  }
  return true;
}
async function enter(app) {
  let home;
  async function pressIcon(current) {
    if (current !== app.page) {
      await turnHomePage(app.page);
    }
    // The final Home pixels can precede RetailOS accepting icon input.
    await sleep(600);
    const data = await readFrame();
    if (!dark && hash(data) === homeHashes[app.page]) {
      home = data;
      await nano.tap(app.x, app.y);
    }
  }
  await pressIcon(await goHome());
  let previous = '', repeats = 0;
  const opened = performance.now();
  let retryAt = opened + 2400;
  let dismissAt = opened;
  return until(async () => {
    const data = await readFrame();
    const key = hash(data);
    const prompt = knownPrompt(data);
    if (prompt) {
      if (performance.now() >= dismissAt) {
        await dismissPrompt(prompt);
        dismissAt = performance.now() + 750;
      }
      return;
    }
    const page = homeHashes.indexOf(key);
    if (page >= 0 && performance.now() >= retryAt) {
      await pressIcon(page);
      retryAt = performance.now() + 2400;
      return;
    }
    repeats = key === previous ? repeats + 1 : 0;
    previous = key;
    // A running stopwatch or timer updates too often for identical hashes.
    // All three Clock views have the same three indicators along the bottom.
    const clockTabs = app.name === 'Clock' && performance.now() - opened > 900 &&
      [106, 120, 134].every(x => data[420 * stride + x * 3] > 100) &&
      data[420 * stride + 96 * 3] < 80;
    if (!homeHashes.includes(key) && key !== languageHash &&
        !(home && homeOutsideIcon(data, home, app)) &&
        data.some(v => v) && ((repeats >= 2 && performance.now() - opened > 850) || clockTabs)) {
      return { key, data };
    }
  }, `${app.name} did not open to a stable screen`);
}
async function measure(name, action) {
  const w0 = performance.now();
  const g0 = await nano.guestUsec();
  await action();
  const guest = ((await nano.guestUsec()) - g0) / 1e6;
  const wall = (performance.now() - w0) / 1000;
  assert(guest > 0 && wall > 0, 'Guest timer did not advance');
  metrics.push({ name, guest, wall, ratio: guest / wall });
}
async function test(name, action) {
  try {
    healthy();
    const detail = await action();
    healthy();
    cases[name] = { status: 'PASS', detail };
  } catch (error) {
    if (nano && !finished) await nano.shot(evidence(`FAIL-${name}`)).catch(() => {});
    cases[name] = { status: 'FAIL', detail: error.message };
  }
  console.log(`${cases[name].status} ${name} ${cases[name].detail || ''} [${out}]`);
}

// The incorrect constant-opacity blend left a dark rectangular icon tile
// topped by a bright stripe during the Settings-to-Home back swipe.
function hasHomeIconTile(data) {
  const gray = (x, y) => {
    const i = (y * W + x) * 3;
    return Math.max(data[i], data[i + 1], data[i + 2]) -
      Math.min(data[i], data[i + 1], data[i + 2]) < 3 ? data[i] : -1;
  };
  const bg = gray(2, 35);
  return bg >= 32 && bg <= 60 && gray(2, 157) === bg &&
    gray(6, 35) >= 0 && gray(6, 35) < bg - 10 &&
    gray(5, 157) === gray(6, 35) && gray(10, 32) > 150;
}

function hasClockBands(data) {
  const white = (x, y) => {
    const i = (y * W + x) * 3;
    return data[i] >= 85 && data[i] === data[i + 1] && data[i] === data[i + 2];
  };
  if ([0, 359 * W * 3, 359 * W * 3 + (W - 1) * 3].some(i => data[i] > 12)) return false;
  // The reported Clock corruption introduced repeated near-horizontal white
  // lines across the black dial. A clean dial has only radial tick marks.
  let first = -1;
  for (let y = 240; y < 375; y++) {
    let hits = 0;
    for (let x = 4; x < 236; x += 2) {
      const row = y - Math.round(x * 0.09);
      if (white(x, row) || white(x, row - 1) || white(x, row + 1)) hits++;
    }
    if (hits >= 65) {
      if (first >= 0 && y - first >= 14) return true;
      if (first < 0) first = y;
    }
  }
  return false;
}

function outsideRegionChanged(previous, data, region) {
  if (!previous || region === '0,0-240,432') return false;
  const [x0, y0, x1, y1] = region.split(/[,-]/).map(Number);
  if (!(0 <= x0 && x0 < x1 && x1 <= W && 0 <= y0 && y0 < y1 && y1 <= H)) return true;
  for (let y = 0; y < H; y++) {
    const row = y * stride;
    const spans = y < y0 || y >= y1 ? [[row, row + stride]] :
      [[row, row + x0 * 3], [row + x1 * 3, row + stride]];
    if (spans.some(([a, b]) => !previous.subarray(a, b).equals(data.subarray(a, b)))) return true;
  }
  return false;
}

async function auditTransition(app, action, finish, label) {
  const start = lastPresent;
  let failed;
  retainFrames = true;
  try {
    await action();
    await finish();
  } catch (error) {
    failed = error;
  }
  // The last PPM write follows publication in the same QEMU callback.
  await sleep(140);
  const end = lastPresent;
  // Console verification and the closed PPM may still be in the log pipe
  // when its preceding present line has already arrived.
  if (!fault && end > start) {
    try {
      await until(() => consoleChecks.has(end) && completedDumps.has(end),
        `No completed console and PPM for frame ${end}`);
    } catch (error) {
      failed ||= error;
    }
  }
  const dest = path.join(out, 'A8', app, label);
  fs.mkdirSync(dest, { recursive: true, mode: 0o700 });
  const results = [];
  const previousFile = path.join(run, 'frames', frameFile(start));
  let previous = fs.existsSync(previousFile) ? readPPM(previousFile) : undefined;
  for (let i = start + 1; i <= end; i++) {
    const file = frameFile(i);
    const source = path.join(run, 'frames', file);
    if (!fs.existsSync(source)) {
      results.push({ frame: i, error: 'missing frame' });
      continue;
    }
    const captured = path.join(dest, file);
    fs.linkSync(source, captured);
    const data = readPPM(captured);
    const info = presentations.get(i);
    const error = info?.cause !== 'bridge' ? 'no completed transfer' :
      !consoleChecks.get(i) ? 'panel and displayed console differ' :
      outsideRegionChanged(previous, data, info.region) ? 'pixel changes outside the transfer rectangle' :
      !data.some(v => v) ? 'blank frame during on-screen transition' :
      hasHomeIconTile(data) ? 'opaque icon rectangle' :
      app === 'Clock' && hasClockBands(data) ? 'repeated diagonal Clock bands' : undefined;
    results.push({ frame: i, ...info, digest: dotHash(data), error });
    previous = data;
  }
  fs.writeFileSync(path.join(dest, 'frames.json'), JSON.stringify(results, null, 2) + '\n');
  retainFrames = false;
  const corrupt = results.find(result => result.error);
  if (corrupt) {
    throw Error(`${path.join(dest, frameFile(corrupt.frame))} ${corrupt.error}` +
      (failed ? ` / ${failed.message}` : ''));
  }
  if (failed) throw failed;
  assert(results.length > 0, `No changed frame captured in ${dest}`);
  return results.length;
}

async function initialize() {
  await until(() => run && fs.existsSync(path.join(run, 'qmp.sock')),
    'QMP socket did not start', 12000);
  nano = await connect(run, message => {
    if (message.event === 'RESET' || message.event === 'GUEST_PANICKED' ||
        (message.event === 'SHUTDOWN' && message.data?.guest)) {
      fault ||= JSON.stringify(message);
    }
  });
  await until(async () => hash(await readFrame()) === languageHash, 'Expected Language screen',
    Math.max(0, 60000 - (performance.now() - started)));
  const bootWall = (performance.now() - started) / 1000;
  assert(bootWall <= 60, `Language arrived after ${bootWall.toFixed(2)} s`);
  await nano.shot(evidence('A1-language'));
  await nano.tap(139, 110);
  await sleep(600);
  await nano.tap(180, 50);
  const home = await waitHome(0);
  assert(chromaticPixels(home.data) > 500, 'Home icons did not render');
  await nano.shot(evidence('A1-home'));
  return `Language ${bootWall.toFixed(2)} s, English (US), verified Home pixels`;
}

async function testApps() {
  const seen = new Set();
  const failures = [];
  for (const app of apps) {
    try {
      const screen = await enter(app);
      assert(!seen.has(screen.key), `${app.name} duplicated an earlier app screen`);
      seen.add(screen.key);
      await nano.shot(evidence(`A2-${app.name}`));
      await nano.key('h');
      await waitHome();
    } catch (error) {
      failures.push(`${app.name} ${error.message}`);
      if (fault) break;
    }
  }
  fs.writeFileSync(path.join(out, 'A2-apps.json'), JSON.stringify({ screens: seen.size,
    requiredApps, stockApps: apps.map(app => app.name), failures }, null, 2));
  const result = `Verified ${seen.size}/${requiredApps} distinct app screens.`;
  assert(seen.size === requiredApps && !failures.length,
    `${result} ${failures.join(' / ')}`.trim());
  return result;
}

async function a8() {
  const failures = [];
  let frames = 0;
  async function record(app, label, action, finish) {
    try {
      await auditTransition(app.name, action, finish, label);
    } catch (error) {
      failures.push(`${app.name} ${label}: ${error.message}`);
    } finally {
      retainFrames = false;
      const manifest = path.join(out, 'A8', app.name, label, 'frames.json');
      if (fs.existsSync(manifest)) {
        frames += JSON.parse(fs.readFileSync(manifest)).filter(frame => frame.digest).length;
      }
    }
  }
  for (const app of clockOnly ? [apps[7]] : apps) {
    for (const label of ['home', 'back-swipe']) {
      let opened = false;
      await record(app, `open-before-${label}`, async () => {
        await enter(app);
        opened = true;
      }, async () => {});
      if (fault) break;
      if (!opened) continue;
      const action = label === 'home' ? () => nano.key('h') :
        () => nano.swipe(16, 224, 216, 224, 440);
      await record(app, label, action, () => waitHome());
      if (fault) break;
    }
    if (fault) break;
  }
  if (!fault) {
    const nested = [
      [apps[6], () => nano.tap(140, 245)],
      [apps[7], () => nano.swipe(210, 224, 20, 224)],
    ];
    for (const [app, openNested] of clockOnly ? nested.slice(1) : nested) {
      try {
        const screen = await enter(app);
        await openNested();
        await until(async () => {
          const data = await readFrame();
          return hash(data) !== screen.key && !homeHashes.includes(hash(data));
        }, `${app.name} did not change to the nested screen`);
        await sleep(550);
        await record(app, 'nested-back-swipe', () => nano.swipe(18, 225, 216, 225),
          async () => { await sleep(1600); await nano.shot(evidence(`A8-${app.name}-nested-back`)); });
        await goHome();
      } catch (error) {
        failures.push(`${app.name} nested back-swipe: ${error.message}`);
        if (fault) break;
      }
    }
  }
  fs.writeFileSync(path.join(out, 'A8-summary.json'), JSON.stringify({ frames, failures }, null, 2));
  assert(!failures.length, failures.join(' / '));
  return `Captured ${frames} changed frames across ${clockOnly ? 'Clock' : 'the 8 available apps'}`;
}

async function testIdleWake() {
  await goHome();
  await until(() => dark, 'Display did not idle to sleep', 160000);
  assert(!(await readFrame()).some(value => value), 'Idle panel did not blank');
  await nano.shot(evidence('A5-screen-off'));
  await until(() => standbyHeld, 'Assisted standby did not hold the guest clock');
  const asleep = await nano.guestUsec();
  await sleep(wakeOnly ? 120000 : 2500);
  assert(await nano.guestUsec() === asleep, 'Guest clock advanced during standby');
  if (wakeOnly) await nano.tap(120, 215);
  else await nano.key('h', 250);
  await until(() => !dark, 'Input did not wake the screen after standby');
  await waitHome();
  for (const app of [apps[0], apps[1], apps[4]]) {
    await enter(app);
    await nano.shot(evidence(`A5-${app.name}`));
  }
  return `Idle screen-off, held guest clock, ${wakeOnly ? 'click' : 'Home'} wake, Music, Videos and Photos`;
}

async function testSoak() {
  const seed = Number(process.env.SEED || 3910023) >>> 0;
  let rng = seed || 1;
  const random = () => {
    rng ^= rng << 13; rng ^= rng >>> 17; rng ^= rng << 5;
    return (rng >>> 0) / 2 ** 32;
  };
  const eventLog = path.join(out, 'A6-input.jsonl');
  const started = performance.now();
  const elapsed = () => Math.round(performance.now() - started);
  const record = event => fs.appendFileSync(eventLog, JSON.stringify({ ms: elapsed(), ...event }) + '\n');
  record({ seed });
  let count = 0;
  for (;;) {
    if (elapsed() >= 900000) break;
    const app = apps[Math.floor(random() * apps.length)];
    record({ open: app.name });
    await enter(app);
    for (let i = 0; i < 4 && elapsed() < 900000; i++) {
      healthy();
      const x = 12 + Math.floor(random() * 216), y = 28 + Math.floor(random() * 370);
      if (random() < 0.5) {
        record({ tap: [x, y] });
        await nano.tap(x, y);
      } else {
        const end = 15 + Math.floor(random() * 210);
        record({ swipe: [x, y, end, y] });
        await nano.swipe(x, y, end, y);
      }
      count++;
      await sleep(300);
    }
    await goHome();
  }
  await nano.shot(evidence('A6-finish'));
  return `900 wall seconds, seed ${seed}, ${count} logged random gestures`;
}

async function main() {
  await test('A1', initialize);
  if (!nano || cases.A1.status !== 'PASS') return;
  if (homeTripleOnly) {
    await test('Home-triple', async () => {
      await goHome();
      await sleep(800);
      for (let press = 0; press < 3; press++) {
        await nano.key('h', 100);
        await sleep(330);
      }
      await until(() => homeTripleHandled, 'RetailOS did not dispatch the triple-click');
      await enter(apps[0]);
      await nano.shot(evidence('Home-triple-then-Music'));
      return 'Triple-click reached the restored RetailOS handler and Music opened';
    });
    return;
  }
  if (soakOnly) {
    await test('A6', testSoak);
    return;
  }
  if (wakeOnly) {
    await test('A5', testIdleWake);
    return;
  }
  if (options.has('--a8') || clockOnly) {
    await test('A8', a8);
    return;
  }
  if (appsOnly) {
    await test('A2', testApps);
    return;
  }
  if (!speedOnly && !controlsOnly) await test('A2', testApps);
  if (!speedOnly) {
    await test('A3', async () => {
      await goHome();
      for (let cycle = 1; cycle <= 5; cycle++) {
        await nano.key('p', 300);
        await until(() => dark && standbyHeld, `Power did not reach standby on cycle ${cycle}`);
        assert(!(await readFrame()).some(value => value), `Panel did not blank on cycle ${cycle}`);
        await nano.shot(evidence(`A3-sleep-${cycle}`));
        await nano.key('h', 220);
        await until(() => !dark, `Home did not wake the screen on cycle ${cycle}`);
        await waitHome();
      }
      await enter(apps[0]);
      await nano.shot(evidence('A3-after-5-cycles'));
      return '5 Power/Home cycles and Music launch';
    });
    await test('A4', async () => {
      for (const app of [apps[0], apps[5]]) {
        await enter(app);
        for (const [key, count] of [['up', 10], ['down', 10], ['spc', 5]]) {
          for (let i = 0; i < count; i++) {
            healthy();
            await nano.key(key, 180);
            await sleep(300);
          }
        }
        await nano.shot(evidence(`A4-${app.name}`));
        await nano.key('h');
        await waitHome();
      }
      return 'Music and Radio accepted 25 key events each and returned Home';
    });
    await test('A5', testIdleWake);
    if (controlsOnly) return;
    await test('A8', a8);
  }
  await test('A7', async () => {
    if (!speedOnly) {
      const check = spawnSync('python3', [path.join(here, 'verify-lcd.py'), binary],
        { encoding: 'utf8', timeout: 8000 });
      fs.writeFileSync(path.join(out, 'A7-lcd-qtest.log'),
        (check.stdout || '') + (check.stderr || '') + (check.error?.message || ''));
      assert(check.status === 0, 'LCD partial-window QTest failed');
    }
    if (await goHome() !== 0) { await pageSwipe(0); await waitHome(0); }
    await measure('Home swipe', async () => { await pageSwipe(1); await waitHome(1); });
    await measure('Settings launch', () => enter(apps[6]));
    await goHome();
    await measure('Music launch', () => enter(apps[0]));
    fs.writeFileSync(path.join(out, 'speed.json'), JSON.stringify(metrics, null, 2) + '\n');
    for (const sample of metrics) {
      console.log(`${sample.name} ${sample.guest.toFixed(3)} guest / ${sample.wall.toFixed(3)} wall s = ${sample.ratio.toFixed(3)}x`);
    }
    if (!speedOnly) {
      assert(presentations.size > 0 && [...consoleChecks.values()].some(Boolean),
        'No completed panel transfers with console pixel matches');
      assert(cases.A8?.status === 'PASS', 'A8 rendering coverage incomplete; see A8 evidence');
    }
    return 'Guest timer deltas and wall times recorded';
  });
  if (suite === 'full') await test('A6', testSoak);
}

main().catch(error => { console.error(error); process.exitCode = 1; }).finally(async () => {
  nano?.close();
  if (!finished) boot.kill('SIGTERM');
  await closed;
  const expected = homeTripleOnly ? ['A1', 'Home-triple'] :
    speedOnly ? ['A1', 'A7'] : wakeOnly ? ['A1', 'A5'] :
    soakOnly ? ['A1', 'A6'] : appsOnly ? ['A1', 'A2'] : controlsOnly ? ['A1', 'A3', 'A4', 'A5'] :
    options.has('--a8') || clockOnly ? ['A1', 'A8'] :
    ['A1', 'A2', 'A3', 'A4', 'A5', ...(suite === 'full' ? ['A6'] : []), 'A7', 'A8'];
  for (const id of expected) {
    if (!cases[id]) {
      cases[id] = { status: 'FAIL', detail: 'Prerequisite failed' };
      console.log(`FAIL ${id} prerequisite failed [${out}]`);
    }
  }
  fs.writeFileSync(path.join(out, 'summary.json'), JSON.stringify({ suite, cases, run, metrics }, null, 2) + '\n');
  if (Object.values(cases).some(value => value.status !== 'PASS')) process.exitCode = 1;
});
