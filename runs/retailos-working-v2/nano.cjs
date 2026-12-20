#!/usr/bin/env node
'use strict';

const net = require('node:net');
const fs = require('node:fs');
const path = require('node:path');
const { once } = require('node:events');

const W = 240;
const H = 432;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function connect(run, onEvent = () => {}, { guestTime = false } = {}) {
  const socket = net.createConnection(path.join(path.resolve(run), 'qmp.sock'));
  const pending = new Map();
  let buffer = '';
  let nextId = 0;
  function rejectAll(error) {
    for (const call of pending.values()) call.reject(error);
    pending.clear();
  }
  function qmp(execute, args = {}) {
    if (socket.destroyed) return Promise.reject(Error('QMP disconnected'));
    return new Promise((resolve, reject) => {
      const id = ++nextId;
      const timeout = setTimeout(() => {
        pending.delete(id);
        reject(Error(`QMP timeout for ${execute}`));
      }, guestTime ? 30000 : 5000);
      pending.set(id, {
        resolve: value => { clearTimeout(timeout); resolve(value); },
        reject: error => { clearTimeout(timeout); reject(error); },
      });
      socket.write(JSON.stringify({ execute, arguments: args, id }) + '\n');
    });
  }

  socket.on('error', rejectAll);
  socket.on('close', () => rejectAll(Error('QMP disconnected')));
  socket.on('data', bytes => {
    const lines = (buffer + bytes).split('\n');
    buffer = lines.pop();
    for (const line of lines) {
      if (!line.trim()) continue;
      const message = JSON.parse(line);
      if (message.QMP) socket.emit('ready');
      if (message.event) onEvent(message);
      const call = pending.get(message.id);
      if (!call) continue;
      pending.delete(message.id);
      if (message.error) call.reject(Error(message.error.desc));
      else call.resolve(message.return);
    }
  });

  const ready = AbortSignal.timeout(5000);
  try {
    await once(socket, 'ready', { signal: ready });
    await qmp('qmp_capabilities');
  } catch (error) {
    socket.destroy();
    throw error;
  }
  const axis = (axis, v, max) => ({
    type: 'abs', data: { axis, value: Math.max(0, Math.min(32767, Math.round(v / max * 32767))) },
  });
  const pos = (x, y) => [axis('x', x, W), axis('y', y, H)];
  const btn = down => ({ type: 'btn', data: { button: 'left', down } });
  async function sendInput(command, args) {
    const deadline = Date.now() + 5000;
    for (;;) {
      try {
        return await qmp(command, args);
      } catch (error) {
        // The legacy disk stops the VM briefly at its GDB callbacks.
        // This rejection precedes delivery, so the input can be retried.
        if (error.message !== 'VM not running' || Date.now() >= deadline) throw error;
        await sleep(20);
      }
    }
  }
  const input = events => sendInput('input-send-event', { events });

  async function tap(x, y, hold = 200) {
    await input(pos(x, y));
    await delay(30);
    await input([...pos(x, y), btn(true)]);
    await delay(hold);
    await input([...pos(x, y), btn(false)]);
  }
  async function swipe(x1, y1, x2, y2, ms = 400) {
    const steps = Math.max(4, Math.round(ms / 25));
    await input(pos(x1, y1));
    await delay(30);
    await input([...pos(x1, y1), btn(true)]);
    for (let i = 1; i <= steps; i++) {
      await delay(ms / steps);
      await input(pos(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps));
    }
    await input([...pos(x2, y2), btn(false)]);
  }
  const key = (data, hold = 200) => sendInput('send-key', {
    keys: [{ type: 'qcode', data }], 'hold-time': hold,
  });
  const shot = out => qmp('screendump', {
    filename: path.resolve(out), format: out.endsWith('.png') ? 'png' : 'ppm',
  });
  const hmp = command => qmp('human-monitor-command', { 'command-line': command });
  const xp = (address, words) => hmp(`xp /${words}wx ${address}`);
  async function guestUsec() {
    const data = await xp('0x3c700080', 2);
    const words = data.match(/0x[0-9a-f]{8}/gi);
    if (words?.length !== 2) throw Error(`Cannot read guest timer: ${data.trim()}`);
    return Number(words[0]) * 2 ** 32 + Number(words[1]);
  }
  // One QMP report contains both contacts. The guest maps hardware IDs
  // 1 and 2 to NanoApps slots 0 and 1 through the normal SPI/IRQ path.
  async function pair(type, points) {
    if (!['begin', 'update', 'end', 'cancel'].includes(type) || points.length !== 2)
      throw Error('expected contact phase and two points');
    const events = [];
    points.forEach(([x, y], slot) => {
      if (!(x >= 0 && x < W && y >= 0 && y < H)) throw Error('contact outside screen');
      const add = (type, axis = 'x', value = 0) => events.push({
        type: 'mtt', data: { type, slot, 'tracking-id': slot + 1, axis, value },
      });
      add(type);
      add('data', 'x', Math.round(x * 32767 / (W - 1)));
      add('data', 'y', Math.round(y * 32767 / (H - 1)));
    });
    await input(events);
  }
  async function pinch(from, to, ms = 400, observe = () => {}) {
    const n = Math.max(2, Math.round(ms / 25));
    await pair('begin', from);
    try {
      await observe('begin');
      for (let i = 1; i <= n; i++) {
        await delay(ms / n);
        await pair('update', from.map((p, j) =>
          p.map((v, k) => v + (to[j][k] - v) * i / n)));
      }
      await observe('update');
      await delay(30);
    } finally {
      await pair('end', to);
    }
    await observe('end');
  }
  const buttons = new Map([
    ['home', 'h'], ['play-pause', 'spc'], ['volume-up', 'up'],
    ['volume-down', 'down'], ['power', 'p'],
  ]);
  async function button(name, hold = 200) {
    if (!buttons.has(name)) throw Error('unknown Nano button ' + name);
    await key(buttons.get(name), hold);
    await delay(hold + 50);
  }
  async function guestWait(ms) {
    const target = await guestUsec() + ms * 1000;
    let last = 0, changed = Date.now();
    for (;;) {
      const now = await guestUsec();
      if (now >= target) return;
      if (now > last) changed = Date.now();
      if (Date.now() - changed > 5000) throw Error('guest timer stopped');
      last = now;
      await sleep(Math.min(200, Math.max(1, (target - now) / 2000)));
    }
  }
  const delay = guestTime ? guestWait : sleep;
  return { qmp, tap, swipe, key, button, pair, pinch, guestWait, shot, hmp, xp, guestUsec, close: () => socket.destroy() };
}

async function main(argv) {
  let run;
  if (argv[0] === '--run') {
    run = argv[1];
    argv = argv.slice(2);
  } else {
    run = fs.readdirSync(__dirname).filter(n => n.startsWith('nano7-run-'))
      .map(n => path.join(__dirname, n)).filter(n => fs.existsSync(path.join(n, 'qmp.sock')))
      .sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs)[0];
  }
  if (!run) throw Error('Use --run with the Test directory printed by the launcher');
  const nano = await connect(run);
  try {
    const num = () => Number(argv.shift());
    while (argv.length) {
      const command = argv.shift();
      switch (command) {
        case 'tap': await nano.tap(num(), num()); break;
        case 'taph': await nano.tap(num(), num(), num()); break;
        case 'swipe': await nano.swipe(num(), num(), num(), num()); break;
        case 'pinch': {
          const points = () => [[num(), num()], [num(), num()]];
          await nano.pinch(points(), points(), num());
          break;
        }
        case 'button': await nano.button(argv.shift()); break;
        case 'home': await nano.key('h'); break;
        case 'key': await nano.key(argv.shift()); break;
        case 'shot': await nano.shot(argv.shift()); break;
        case 'wait': await sleep(num()); break;
        case 'xp': process.stdout.write(await nano.xp(argv.shift(), num())); break;
        case 'hmp': process.stdout.write(await nano.hmp(argv.shift())); break;
        case 'clock': console.log(await nano.guestUsec()); break;
        case 'state': console.log(JSON.stringify(await nano.qmp('query-status'))); break;
        default: throw Error(`Unknown command ${command}`);
      }
    }
  } finally {
    nano.close();
  }
}

module.exports = { connect, sleep, W, H };
if (require.main === module) main(process.argv.slice(2)).catch(error => {
  console.error('nano:', error.message);
  process.exitCode = 1;
});
