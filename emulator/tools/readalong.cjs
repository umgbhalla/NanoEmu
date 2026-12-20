// QMP driver for readalong.py. All scenario durations are in guest ms.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {connect, sleep} = require('../../runs/retailos-working-v2/nano.cjs');

async function run(dir, steps) {
  const q = await connect(dir, () => {}, {guestTime: true});
  const snapshot = path.join(dir, 'trace-ring.bin');
  const words = async (addr, count) =>
    (await q.xp(addr, count)).match(/0x[0-9a-f]{8}/gi).map(Number);
  async function trace() {
    const report = await words(0x086c9b84, 85);
    const addr = report[84];
    if (report[11] !== 0x32505452 || !(addr >= 0x08d00000 && addr <= 0x0c000000 - 4112))
      throw Error('resident boot report missing');
    const err = await q.hmp('pmemsave ' + addr + ' 4112 trace-ring.bin');
    if (err.trim()) throw Error(err);
    return execFileSync('python3', [path.join(__dirname, 'readalong_trace.py'),
      '--snapshot', snapshot], {encoding: 'utf8'});
  }
  async function power(target) {
    const state = () => fs.readFileSync(path.join(dir, 'boot.err'), 'utf8')
      .match(/\[nano7-ui\] display (on|off)/g)?.at(-1)?.endsWith('off') ? 'off' : 'on';
    if (state() !== target) await q.button('power');
    for (let i = 0; i < 50; i++) {
      if (state() === target) return;
      await q.guestWait(100);
    }
    throw Error('display did not switch ' + target);
  }
  try {
    for (let i = 0; i < 500 && !(await q.qmp('query-status')).running; i++) await sleep(10);
    for (const [op, ...args] of steps) {
      console.log(await q.guestUsec(), op, ...args);
      switch (op) {
        case 'tap': await q.tap(...args); break;
        case 'swipe': await q.swipe(...args); break;
        case 'pinch': await q.pinch(...args); break;
        case 'key':
          if (args[0] === 'sleep') await power('off');
          else if (args[0] === 'wake') await power('on');
          else await q.button(...args);
          break;
        case 'wait': await q.guestWait(args[0]); break;
        case 'shot':
          if (!/^[\w-]+\.(png|ppm)$/.test(args[0])) throw Error('expected shot basename');
          await q.shot(path.join(dir, args[0]));
          break;
        case 'assert-trace':
          if (!new RegExp(args[0], 'm').test(await trace())) throw Error('trace mismatch: ' + args[0]);
          break;
        default: throw Error('unknown step ' + op);
      }
    }
    await trace();
  } finally {
    try { await q.qmp('quit'); } finally { q.close(); }
  }
}
run(process.argv[2], JSON.parse(fs.readFileSync(0, 'utf8'))).catch(e => {
  console.error(e.message);
  process.exitCode = 1;
});
