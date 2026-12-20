# NanoEmu handoff for ReadAlong

Checkpoint on 2026-12-21, updated after the session 1 repair. The
emulator can catch block ordering, stalls and UI regressions. The first
device session exposed timing errors. Start with the two saved traces
under runs/ra-session-y4u6x7h1. Never access the physical iPod as an agent.

## Session 1 follow-up

E16 6e34d4e waits up to 120 s for the same mount, checks identity and
records the session 2 gestures separately. Thirteen mocked tests passed.
E13 r6d3e0a, runs/ra-calibrate-vy7i3a72/result.json, passed both loop and
underrun gates. Maximum loops were 127/130 ms and 101/117 ms (guest/device).
Interactive peak read was 6.0/10.7 ms. See readalong-fidelity.md E13 for
the two-trace command, limitations and cost refinements. E20 [nano-ci](nano-ci.md)
passed Calculator and calibrated ReadAlong in r7c4474 and r18d261.

## Intent and goal

Make ReadAlong regressions reproducible before human proof on RetailOS
39A10023. The gate must pass ten checks in under five minutes. For timing,
compare matched guest and device workloads. Require both loop measures
and underruns within 20%, including exact zero when the device reports zero.
Show read and tick errors too. Keep training and independent verification
distinct.

## State of play

The initial checkpoint was a48de97 on codex/readalong-fidelity. Claude fast-forwards retailos-stable. Do not edit the other
worktrees. The following evidence is local unless explicitly marked device.

| Goal | Implementation and evidence | Commit |
| --- | --- | --- |
| E1 | SFX NEXT and remaining counters, 44.1 kHz timestamped WAV, stereo 22.05/44.1 and mono 44.1. Bad vfp.zip had 20800 wrong frames despite zero gaps. | 7887d3f, 2cdf4c5 |
| E2 | ICOUNT and FAT delays, LVGL timer alias fixed. Initial shift 2 gives 4 ns/instruction and 250 us/4 KiB. | da61360, 585303d |
| E3 | Two QMP contacts reached TSNP 0x504e5354, IDs 0/1, statuses 0,2,1. | a7af33a |
| E4 | Home, Play/Pause, volume, power. Black off frame and visible wake. Ownership needs device proof. | a7af33a |
| E5 | HBTR RAM capture mirrored to private FAT, compared bytewise. 256 records retained from 297. | 95d83d9, aca1121 |
| E6 | JSON tap, swipe, pinch, key, wait, shot, assert-trace, private stage and logs. | aca1121 |
| E7 | Wait for clean QMP quit before fallback SIGTERM. Five consecutive cold boots passed r3bda04. | 20dbed4, 13c0b5c |
| E8 | Fixed guest deadlines. Three 28.54 s replays identical including a 2 s host pause. VFP estimate 711.618 us/frame, Thumb 7908.136, flush 28 ns/pixel. | 61ec278 |
| E9 | Six cases across three boots. Reject transient drains and audio errors including pfafter's 737-frame storage gap. | b123c6c, 758a680 |
| E10 | ReadAlong tools/gate submits one nice job. RC1 03b6c3ec passed 10/10 in 73.01 s, r744628, 2147328 frames. | fc20e07, 9607300 |
| E11 | Regional RGB thresholds and changed-pixel budgets. F4 light/dark Library, Reader and Contents, eight panels, 24 regions. | a96e359, 93f1519 |
| E12 | Native app, minimp3, chapter loader, S5 voice and first-fit heap. Two virtual hours within seconds. | b2657fb |
| E13 | Session 1 initially failed (+100%, -38%, +79%). Two matched replays now pass E8. The final profile uses 1300 us/file read. Check the remaining read errors above. | 4eb93f0 |
| E14 | FAT clonefile cache, 694 distinct segments. Warm clone imports none. Eight out-of-order seeks recovered. | 3b865b0 |
| E15 | Volume GPIO edges and five 3620 mV ADC samples. Jack detection, Music coexistence and ducking are hardware-only. | cde7b95 |
| E16 | Operator kit, backups and two live captures. Two pinned resident hashes, AppleDouble handling, Spotlight eject retry. Thirteen mocked tests, verified remount polling and session 2 checklist. | ee38969 through 6e34d4e |
| E17 | F1 RAFONT 0x3f / 0x8014, 15 extended glyphs, eight panels and 24 regions passed r659e0d. F2 fixed replay rddbd60 matched seven panels and 21 regions including both pinch directions. | c1c35b7, 718f8d7 |
| E18 | Join at 25860 ms, frame 1140426. 1185408 exact frames, zero gap on mono1 and seek1. One-bit mutation caught. | 5f47265 |
| E19 | Native full book 23187696 ms, 694 segments, 14 crossings in 6.525 s. 4639 samples, largest free 3411744, slope 0 B/h. Two-hour prefix identical. | 6c6b4d5 |

## Learnings and limits

- Use only /Users/zeus/hub/NanoEmu-codex. The shared kit at
  ../NanoEmu/runs/retailos-working-v2 is read only. Never flash, mount,
  modify a resident, or run --install as an agent. Leave USB to the human.
- Keep all private ZIPs, traces, disks and real book material under ignored
  runs/. The session backup contains user data. Do not publish it.
- The ejected live ring is current. Replug can exit the app. lasttrace.bin
  is from a previous boot. Never splice interactive seeks into uninterrupted
  Lantern timing or synthesize RATICK. A full ring can lose early events.
- A fixed replay proves repeatability. The 4 MiB native heap model omits
  RetailOS allocator behavior and LVGL. Device G7 remains open. The single
  SFX voice also cannot establish system mixer or audible output behavior.
- The ReadAlong bus uses automatic identity. A background wait may advance
  the cursor. Check runs/ra/bus.log as well as read. One guest at a time,
  one heavy build at a time, nice 10. Honor device-session holds.

## Pointers and commands

See [readalong-fidelity.md](readalong-fidelity.md) for input syntax,
evidence and human steps. The customer owns ../ipod-readalong, ../ipod-readalong-claude
and ../ipod-readalong-codex. Confirm the ZIP digest, since dist may lag a
candidate. RC1 is runs/ra/rc1-03b6c3ec.zip. Its guest trace is
runs/ra-gate-3vebdsoz-audio/trace.txt. E18 evidence is runs/ra-f9gndr9v.
E19 trend.json and samples.csv are under runs/ra-soak-nc2zkj9a.

```sh
git status -sb
trochia --root /Users/zeus/hub/ipod-readalong read
tail -8 runs/ra/bus.log
trochia --root /Users/zeus/hub/ipod-readalong runs
# Keep one listener armed. Do not duplicate an existing one.
trochia --root /Users/zeus/hub/ipod-readalong wait -t 600
# Run only when the slot is free and device holds are lifted.
trochia --root /Users/zeus/hub/ipod-readalong run --background --cwd "$PWD" --label build -- nice -n 10 env JOBS=2 bash emulator/build.sh
trochia --root /Users/zeus/hub/ipod-readalong run --background --cwd "$PWD" --label scale -- nice -n 10 python3 emulator/tools/readalong_scale.py --app runs/ra/rc1-03b6c3ec.zip
# Each wrapper below submits its own job. Run separately.
emulator/tools/readalong-gate --repo ../ipod-readalong --app runs/ra/rc1-03b6c3ec.zip
emulator/tools/readalong-calibrate runs/ra-session-y4u6x7h1/lantern.txt --app runs/ra-session-y4u6x7h1/ReadAlong.zip
# Offline checks
python3 emulator/tools/test_readalong_device.py
python3 emulator/tools/test_readalong_replay.py
python3 emulator/tools/readalong_perf.py --compare runs/ra-session-y4u6x7h1/lantern.txt runs/ra-gate-3vebdsoz-audio/trace.txt
```

## E21 closeout

Final scope per bus 1439. See [E21 commands and probe limitations](readalong-fidelity.md#e21-session-2-and-the-cost-of-edge-press).
The probe builds live only under ignored runs/. They copy the selected
ReadAlong and SDK sources. Regenerate the keys build on the exact intended
session revision. The diagnostic app displays the ruler at EOF.

| Commit | Run and evidence |
| --- | --- |
| f7a5009 | Key ruler rd684fe, runs/ra-nano_ci-u5sz7_3j. Three synthetic taps reached RAKEYY and the parser. Human y coordinates still unknown. Use --key-positions with the key build for session 2. |
| f7a5009 | Forced edge redraw r372d9c, runs/ra-nano_ci-nciccdy7. Six 6x80 flushes cost 14.792 ms combined, peak 2.476 ms, zero underruns. Keep the low-lead guard. |
| 5aad2ca | Calibrated F2 ra01cb2, runs/ra-nano_ci-zacjub9u, eb4e0f91. Min lead 594 ms, worst loop 140 ms, 891305 frames, zero underruns or starves. Earlier 148 ms came from a build without the refill worker. |

The human must capture Lantern before touching the ruler, then tap the
blue strip beside Volume +, Play/Pause and Volume - and press Return.
The script saves key-positions.json before the rest of the checklist and
includes key_y_px in its final verdict.json. A separate live read isolates these taps.
Do not use simulated coordinates for the physical UI.

## Next steps and open questions

1. Keep the session 1 pair as training evidence. On a new capture, use
   the matching app ZIP and check each diagnostic. Watch peak interactive
   reads, total segment time and any prefetch fallback. An added 4650 us
   file-open cost caused an unwanted sync fallback (r457b7e). A 3100 us
   trial missed one timing window (rc224a9). Neither was retained.
2. Session 2 still requires a human. Verify the actual remount, Library
   with narration, Contents, Settings, clicks and no stock Now Playing.
   Never use the operator install path from an agent.
3. Run the F2 figure checks against a matching fixture and build. Review
   changed pixels before updating any references. Never publish the
   private book or real-device session backups.
4. Use the rooted bus for slot ownership, test evidence and verified
   SHAs. Keep the listener armed. Use --me codex-2 if a shared process
   causes an identity collision with codex-platform.
