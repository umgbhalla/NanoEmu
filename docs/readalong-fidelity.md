# ReadAlong on assisted RetailOS 39A10023

## E1. Play and grade one LPCM voice

Build with `bash emulator/build.sh`. Use this checkout's boot.cjs as the
input to ReadAlong's patch_boot.py. Set `NANO7_SFX=1 PCM=/absolute/out.wav`
on the launcher. Keep host audio off for measurement. The original capture
sets up a voice but never writes its samples to I2S. With the option off,
stock playback and boot code are unchanged.

The shim intercepts SFXPlayer::play at 0x0841828c. Its Thumb code and one
voice occupy the unused body of the assisted disk read function. Unsupported
formats fall through to the original prologue. The model accepts untrimmed
signed 16-bit PCM (stereo 22050/44100 Hz or mono 44100 Hz), uses volume and
reads live samples every guest millisecond. It duplicates 22050 Hz frames
for the 44100 Hz output. Mono uses bytes/2 source frames and sends each
sample once to both channels. This models timing and in-place fades. It does not
reproduce Apple's interpolation filter, concurrent mixing or analog output.
A new play replaces the current voice. Do not use save states in this mode.

| Field | Meaning | Firmware evidence |
| --- | --- | --- |
| desc+0x40 | initial source frames | 0x086300b4 |
| desc+0x48 / +0x64 | voice pointer / held byte | 0x0862fdd0, 0x08631574 |
| voice+0x50 | remaining source frames | 0x086326c8 |
| voice+0x48 | extra output frames after source exhaustion | 0x086313ac, 0x0863149c, 0x08631554 |
| desc+0x54 | NEXT read at completion, including self-loops | 0x08631584 |

The adjacent CSV uses guest nanoseconds and zero-based WAV frame offsets.
A terminal drain latches I2S status bit 15 (write one to clear). This is a
model signal for SFX only. Restarts include elapsed silence in the WAV.
The checker treats padding, unexpected drains, replacement, gaps, truncated
captures and dropped bytes as failures. It ignores silence in the source.
Use one continuous play interval. For known EOF, include a duration floor.

```sh
python3 emulator/tools/sfx_check.py out.wav --allow-end --min-ms 48692
```

The initial segmented Lantern run correctly failed with 153 completions,
five 7056-frame zero spans, 2182608 frames (49492.245 ms) and no dropped
bytes. The unmodified guest reported 48692 ms at EOF. Without the model
it stayed at 0 and the WAV had only a header.

## E3 and E4. Input on a running guest

```sh
N=runs/retailos-working-v2/nano.cjs
node "$N" --run "$RUN" pinch 80 200 159 200 40 200 199 200 300
node "$N" --run "$RUN" button volume-up button volume-down button play-pause \
  button power wait 2000 shot off.png button power wait 1500 shot on.png button home
```

Pinch takes start x1 y1 x2 y2, end x1 y1 x2 y2, and ms. Send both slots in
one QMP input-send-event with mtt begin/update/end and x/y data per slot.
The SPI report carries both records. The resident writes the snapshot at
shared+40. Look up HBSH version 2 and check TSNP at +40 on each boot.
In a live run QMP xp showed magic 0x504e5354 and sequences 114, 115, 116.
IDs 0 and 1 moved from x=80/159 to 40/199 at y=200. Both statuses went
0, 2, 1. This proves the mailbox path through the guest driver.
The paired API expects both slots in each report.

| Button | QMP qcode |
| --- | --- |
| play-pause | spc |
| home | h |
| volume-up | up |
| volume-down | down |
| power (sleep or wake) | p |

The existing PMU path logged one press/release per key. Power produced
display off then on in boot.err. The off PNG had all RGB values zero and
the on PNG showed the reader. Keep NANO7_HOLD_STANDBY unset to let the
guest continue while dark. Key delivery does not prove app ownership.

## E2. Guest timing and calibration limits

The runner defaults to fixed ICOUNT shift 2 (4 ns per emulated instruction)
and 250 us per 4096-byte user-volume sector. The latter is an assumed
16.384 MB/s. Set `--shift 3` to double CPU cost or `--read-us 0` to remove
the disk charge. With boot.cjs directly, use `ICOUNT=shift=2,sleep=on` and
`NANO7_READ_US=250`. The disk stub polls in guest time with interrupts
available. Reads are synchronous and do not reproduce NAND caching or
contention. LVGL runs on the guest CPU. ICOUNT accounts for its instructions,
not cache misses. Input is ordered and guest-clock paced but host QMP
delivery can overshoot deadlines. This is not bit-exact input replay.

Compare playing positions for the same app generation:

```sh
python3 emulator/tools/readalong_compare.py \
  ../ipod-readalong/evidence/device/trace-20261220-launch-audio.txt runs/ra/baseline.txt
```

| First 20 playing RAPOS records | Device | Shift 2 baseline |
| --- | ---: | ---: |
| RAHWPOS block (frames) | 7056 | 7056 |
| Median step (ms) | 960 | 960 |
| Maximum step (ms) | 1280 | 1280 |
| Position span (ms) | 18880 | 19520 |

The original app's padding behavior produced the same summary both
before the disk delay and with 250 us/sector plus the LVGL clock fix.
The emulator span was 3.39% longer. The device used a different
book. RAPOS is sampled about once per second and quantized by the app.
The trace has no independent draw, read or CPU timings. It bounds playhead
behavior only. Shift and throughput remain provisional until matched
device RAPERF/RASEG measurements are available. The timed smoke run logged
2654750 us charged for 10619 user-volume sectors in boot.err.

A separate full Lantern A/B run with shift 2 produced 153 completions each.
The original duration logic added four 160 ms tails (49332.245 ms total).
The zero-tail build played 2147328 frames (48692.245 ms). After removing
the marked padding, all 8589312 PCM bytes matched. The count of initial
tails depends on when the app's overrun fallback triggers.

## E5. Read the current trace

```sh
python3 emulator/tools/readalong_trace.py "$RUN/retail-disk.raw" > current.txt
python3 emulator/tools/readalong_trace.py --snapshot "$RUN/trace-ring.bin"
```

RUN is the printed guest directory. The reader opens only a regular image
and uses the assisted FAT32 partition at block 0xc07f. The resident keeps
the current HBTR ring in RAM. Its optional /Library/lasttrace.bin is from
the previous boot. To read that file explicitly add
`--path /Library/lasttrace.bin`. A missing or inconsistent ring fails.

The scenario runner snapshots 4112 bytes via the validated RTP2 boot-report
pointer at 0x086c9b84+0x150. After QEMU exits it copies that snapshot to a
slot reserved during staging at /Data/ReadAlong/emu-trace.bin, then verifies
the FAT readback against the snapshot. This file is an emulator export.
The guest does not write it. The decoder prints the last 256 entries in
chronological order and reports total entries on stderr. The smoke test
read 297 entries total, retained 256 and ended with RAUNLD. For long runs,
place assertions before the markers roll out of the ring.

## E6. Run from ReadAlong tools

```sh
T=/Users/zeus/hub/NanoEmu-codex/emulator/tools
python3 "$T/readalong.py" "$T/readalong-smoke.json" --app ../dist/ReadAlong.zip
```

The command above assumes the current directory is ReadAlong's tools/.
Omit --app to use the sibling ipod-readalong/dist/ReadAlong.zip. Use
--repo, --kit, --package or --qemu to override the paths. Build QEMU first.
The runner needs Python 3, Node, ffmpeg, the existing kit bootstrap blob
and its private 39A10023 inputs. It stages a private disk, segments the
default Lantern narration if necessary, uses real audio, then drives the
stock language and Home screens. The six swipes assume the official disk
icon order. Everything goes under a new runs/ra-* directory. Each run
keeps a sparse 16 GB logical image, about 225 MiB allocated for Lantern.

Use a JSON array of steps. Coordinates are 0..239 and 0..431. Times are
guest milliseconds. The process timeout defaults to 240 host seconds.

| Step | Action |
| --- | --- |
| `["tap",60,410,180]` | Tap with optional hold time |
| `["swipe",210,216,25,216,350]` | Drag with optional duration |
| `["pinch",[[80,200],[159,200]],[[40,200],[199,200]],300]` | Move a pair |
| `["key","sleep"]` | Request and check display off. Use wake to restore, or a button from E4 |
| `["wait",4500]` | Wait on the guest timer |
| `["shot","reader.png"]` | Save a PNG or PPM in the guest directory |
| `["assert-trace","^RASTART "]` | Match a multiline JavaScript regex against the current ring |

The run directory contains boot.log, trace.txt, out.wav and out.wav.csv.
The nested guest directory contains boot.err, shots, trace-ring.bin and
retail-disk.raw. PASS means all steps and FAT readback succeeded. Use the
separate SFX check for audio. The smoke run exercised all seven operations.
For firmware-free regression checks run `python3 emulator/tools/test_readalong.py -v`.
The qtest case links NEXT mid-block, verifies ownership and source counters,
then withholds a refill for 100 ms. It checks 4410 missing frames, a
441-frame tail, W1C status and the exact stereo bytes.

### Timer and interaction regression

The NanoApps LVGL tick callback reads 0x3c700484. Before the fix it read
0xffffffff indefinitely even while 0x3c700084 advanced. Both now return
the low word of the guest microsecond clock. The qtest above also checks
that a 16 KiB read at 250 us per sector is busy at 999999 ns and ready at
1000000 ns while audio advances.

On the same threaded app build, the earlier reader and wake screenshots
were identical. With the timer alias, a 4500 ms black-screen hold and wake
advanced the reader from 0:41 to 0:34 left, with the third cue highlighted.
Two taps at (60,410) produced Paused then Playing and matching RAPAUS and
RARESUM at 0x3974. Home produced RAJOIN. A deliberate pause replaced the
voice, so grade uninterrupted audio separately. This test used the
emulator's stock resident. It cannot certify a physical key claim,
hardware timing or panel behavior.

## E7. Five cold boots

The E2-final guest logged `shutdown cause: host-qmp-quit` and `QEMU exit: 0`.
The client sent SIGTERM to the Node launcher as it was closing, then treated
a nonzero launcher status as a guest failure. The runner now waits for exit
after QMP quit. It only sends SIGTERM for a process still alive on cleanup.
Missing traces and failed launcher exits have separate errors.

```sh
nice -n 10 python3 emulator/tools/readalong_smoke.py /path/to/ReadAlong.zip
```

The smoke script pins the app once, prints its SHA-256 and starts five
fresh sequential guests. Each must pass the seven-operation smoke scenario,
FAT comparison and explicit QMP shutdown checks. It stops on the first
failure. After successful checks it removes disposable inputs and images,
leaving the trace, screenshots, PCM, timestamps and logs.

## E8. Fixed input and operation costs

Use `--fixed` with the rebuilt emulator. The default driver still uses QMP.
Fixed mode compiles the steps before boot into schedule.txt. A QEMU
virtual timer delivers each input, captures each requested panel frame
and reads HBTR at the scheduled microsecond. The driver verifies every
observed deadline and saves replay.json. It uses fixed ICOUNT with
sleep=off. The Mac's clock only limits the host timeout. This mode uses
Python regular expressions and Pillow for shots. Sleep and wake are
power presses with a fixed settle interval. Begin with the display on.

```sh
nice -n 10 env JOBS=2 bash emulator/build.sh
nice -n 10 python3 emulator/tools/readalong.py --fixed emulator/tools/readalong-smoke.json
python3 emulator/tools/readalong_perf.py --compare DEVICE.txt GUEST.txt
```

Three boots of the same VFP app and 28.54 s input plan produced byte-identical
trace.txt, out.wav, out.wav.csv and replay.json. One run had a deliberate
2 s host SIGSTOP of its own QEMU process. WAV SHA-256 was
3020d6774ca8152ec62525a9f1d3b8b489e2efe604df6400607573cd49255ebf.
Repeatability does not prove PCM order. Use a decoded reference for that.

| Operation | Basis | Shift 2, 250 us per sector |
| --- | --- | ---: |
| MP3 frame, Thumb soft | 1977034 instructions | 7908.136 us |
| MP3 frame, ARM VFP | 177904.5 instructions | 711.618 us |
| FAT data, 1 KiB amortized | 1/4 of a 4096-byte sector | 62.5 us |
| LVGL flush inner loop | 7 instructions/pixel | 28 ns/pixel |

The decoder medians are from ReadAlong docs/research/G8.md, eight sampled
Lantern frames. The local Thumb flush_cb at 0xd5fc..0xd614 uses compare,
branch, load, increment, OR, store and branch. Row setup, drawing and
compositing cost extra. The CPU already executes this work. The table in
costs.json estimates it without charging twice. Adjust --shift and
--read-us to fit matched device traces, then test on held-out runs.

Use the same build, package, actions and trace interval. The comparator
requires matching RAPERF window counts and RASEG event IDs. It reports
loop, tick, read and cumulative underrun differences. With S3 monitoring,
no RAUND means zero reported underruns. Device zero must match exactly.
Exit 0 requires worst and average loop times and underruns within 20%.
Exit 1 indicates a miss. Exit 2 indicates insufficient or unmatched
evidence. The launch-only device trace lacks both S3 markers. See E13 for paired
session 1 results. Independent device validation remains open.

## E9. Fault scenarios

```sh
nice -n 10 python3 emulator/tools/readalong_faults.py --app /path/to/ReadAlong.zip
```

The six cases in emulator/tools/readalong-faults.json share three sequential
cold boots. Select one with --profile storage, pressure or controls. The
runner preserves checks.json and evidence and removes the private disk.
Each case has its own observation point and pass rules.

| Case | Injected condition | Required observation |
| --- | --- | --- |
| slow-jittery-fat | 1600 us extra per sector plus seeded jitter up to 3700 us per request | targeted reads charged, playhead advances |
| sleep-mid-load | first s0001.mp3 read held 400 ms | both PMU edges pending during read, black frame, wake and progress |
| low-heap | report at most 256 KiB largest block during book open | RAERR 4 with limit, no playback, clean Home |
| tap-storm | 12 taps, 45 ms down and up | 12 presses and playback |
| pinch-storm | 6 paired spreads | guest SPI fetches 6 paired starts and ends, playhead advances |
| home-mid-play | Home while narration active | XEXIT, RAUNLD and voice drain |

Storage uses 256-frame segments to exercise a crossing early. The importer
maps the second segment to its actual FAT sectors. The heap test changes
the largest-block query in the private assisted OS only while RAOPEN is in
the recent trace. It exercises refusal logic, not allocator fragmentation.
The packaged app, resident and loader checks stay intact. Both storage cases require at least 12 seconds of continuous PCM across
the entire profile, no early drain, gap, padding, replacement or dropped
bytes, and no RAUND, RADEC or RAERR at either checkpoint. A separate
uninterrupted run grades complete playback through EOF.

## E10. Merge gate

Run this command directly from NanoEmu-codex. The wrapper submits one
trochia job under the ReadAlong bus root with `nice -n 10`. It checks
for an occupied QEMU slot, runs four guests in sequence, streams the
job log and returns the worker's exit code. The wrapper stops the job
at 295 seconds. Reserve the slot for the entire run.

```sh
emulator/tools/readalong-gate --repo ../ipod-readalong-claude --app ../ipod-readalong-codex/build/s5vfp.zip
```

From a ReadAlong checkout or its tools directory, call
`/Users/zeus/hub/NanoEmu-codex/emulator/tools/readalong-gate`.
It defaults to that checkout and dist/ReadAlong.zip. Use --repo to
select a checkout with the Lantern fixture, tools/trace_check.py,
tools/pcm_check.c and app/minimp3_impl.c. Use --app to select a built
ZIP. The worker copies and hashes the ZIP once for all profiles. Build
NanoEmu first. The gate needs Python 3 with Pillow, Node, cc and trochia.

The first three boots run the six E9 cases. The fourth plays the whole
Lantern recording without faults and must reach RAEND. The gate checks
the WAV clock and gaps with a 48692 ms floor, then checks the raw guest
trace with `trace_check.py --require-hwpos --json`. It passes through
the app's RATICK timestamps unchanged. Older apps without RATICK use
the trace checker's cadence estimate. A separate continuous MP3 decode
with ReadAlong's PCM checker must match every stereo sample, including
the start fade and the segment boundary. This last check can detect
reordered blocks even when timing and frame count pass.

The printed runs/ra-gate-* directory contains request.json, result.json
with the ZIP digest and evidence paths, wav.json, trace.json and pcm.txt.
The sibling directory ending in -audio retains trace.txt, out.wav and
out.wav.csv. Each fault profile keeps checks.json. A nonzero exit, a
missing report or a false check blocks the merge. These results describe
the assisted guest. Physical timing still needs the matched E8 comparison.

Run r2c1045 passed all ten checks in 70.09 s with s5vfp.zip
(SHA-256 957fc0317f27a48b64e0afbb5ffba92bd61ba8b4adc9185311135475b46d9f2b).
Its 153 descriptors produced 2147328 exact frames. The 44 measured
intervals ran at 1.000x with zero reported underruns. As a negative
control, the PCM checker rejected vfp.zip with 20800 differing frames
starting at frame 28224, despite a clean gap report.

## E13. Capture once and fit the timing model

### Human operator only

Use the already installed diagnostic build with S3 markers. Keep its exact
ZIP. Use the stock two-segment Lantern package, at position zero, with no
mock clock. Keep the cable attached and eject the iPod in Finder. On the
iPod open ReadAlong, start Lantern from the beginning and let it finish
once without interaction. Stay in the reader. Immediately run the following
on the Mac before exiting, reconnecting or rebooting. The SDK's ejected
reader must already be built. It reads the current boot's last 255 records.
If the read fails, stop. Do not switch modes or write to the device.

```sh
cd /Users/zeus/hub/NanoEmu-codex
sdk=/Users/zeus/hub/ipod-nano7-repos/nfzerox__NanoApps
ra=/Users/zeus/hub/ipod-readalong-codex
capture=$(mktemp -d "$PWD/runs/ra-device-XXXXXXXX")
python3 "$ra/tools/live_trace.py" "$sdk" > "$capture/trace.txt" &&
  emulator/tools/readalong-calibrate "$capture/trace.txt" --app "$ra/build/merged0.zip"
```

Replace merged0.zip with the exact installed ZIP. With the matching
dist/ReadAlong.zip in ipod-readalong, simply run
`emulator/tools/readalong-calibrate DEVICE_TRACE`. The calibrator only
reads saved text and launches serial guests via the bus. It requires
RAEND, at least three RAPERF windows and RASEG timing. A truncated ring,
different window count or different segment sequence cannot be paired.
Check the ZIP digest, start position and package before comparing.

The first guest uses shift 2 and 250 us per sector. When the median loop
is 38..44 ms there and 18..23 ms on the device, the fitter selects the
session 1 profile. The RetailOS refill task sleeps for 20 ms. The old
500 Hz scheduler took about 40 ms to do that. The profile runs timer B
at 6 MHz (1 ms per 6000 counts), leaving the microsecond and SFX clocks
on guest time. A fractional multiplier scales instruction time between
ICOUNT shifts. A timed FOBJ_READ trampoline charges each OS read, even on
cache hits. Media transfers still pay per 4096-byte sector. These are
effective costs for this assisted boot. They do not measure a crystal
frequency, NAND latency or physical CPU clock.

For other cadences the previous fit still uses median maximum tick and
segment-duration ratios. Each prediction boots a fresh guest. Failed
prefetch, missing EOF or a different sequence invalidates a Lantern pair.
Exit 0 requires both loop measures and cumulative underruns within 20%
on each workload. Check every diagnostic in result.json too. An observed
zero requires an exact match. Exit 1 indicates a miss. Incomplete or
unmatched evidence fails the command.

To reproduce the two-workload fit on the private session 1 evidence, run

```sh
D=runs/ra-session-y4u6x7h1
emulator/tools/readalong-calibrate "$D/lantern.txt" --app "$D/ReadAlong.zip" \
  --interactive "$D/interactive.txt"
python3 emulator/tools/readalong_perf.py --session-1
python3 emulator/tools/test_readalong_replay.py
```

Use --book to override the local Thinking in Systems package. This
interactive plan is specific to session 1. It restores 19 s, crosses to
chapter 2 and seeks to 19, 80, 76 and 76 s. It uses taps for the last
four Play/Pause toggles. It checks all six pause positions within 2 s,
five RAPERF windows and both completed prefetch IDs. Only the guest's
initial synchronous open falls outside the captured device ring. This
reconstructs the workload approximately. It cannot verify physical key
routing. Run --refine 1..4 to try additional cost adjustments on fresh
guests. The search favors passing both E8 gates and then the smallest
worst relative error. The command saves trials and the winning settings
under runs/ra-calibrate-*/result.json. Allow one boot per workload per
trial, plus one baseline. Use --session-1 with readalong.py to apply
the checked-in table. Allow 10500 ms after the second launcher tap
instead of 6500 ms when scheduling the first swipe.

Session 1 training run r6d3e0a (app 03b6c3ec, build r07eb5f) selected
5.9 ns/instruction, 390 us/sector and 1300 us/file read. Both E8 gates
passed. Eleven of twelve diagnostics fell within 20%. The interactive
peak read was 43.9% low. Keep using real captures for long-tail latency.
The two traces were used during fitting. A new capture is needed to
check predictive accuracy.

| Measurement | Lantern device | Lantern guest | Interactive device | Interactive guest |
| --- | ---: | ---: | ---: | ---: |
| Average loop ms | 20.44 | 20.44 | 20.8 | 20.6 |
| Maximum loop ms | 130 | 127 | 117 | 101 |
| Maximum tick ms | 14.2 | 14.9 | 16.5 | 17.9 |
| Total segment ms | 78 | 64 | 133 | 141 |
| Slowest read ms | 28.1 | 26.4 | 10.7 | 6.0 |
| Reported underruns | 0 | 0 | 0 | 0 |

The raw report is runs/ra-calibrate-vy7i3a72/result.json. This run used
--refine 1 from bac93e4. Its initial 1150 us/file trial repeated r48dc97
(runs/ra-calibrate-qmntohyy/result.json) byte for byte on both trace,
WAV and replay outputs. The 1300 us trial brought Lantern segment total
from 62 to 64 ms. For earlier G2 comparisons, retain the 1150 us report.
New --session-1 runs start with the selected 1300 us cost.

To install the ReadAlong gate wrapper from that project's root, run
`install -m 755 /Users/zeus/hub/NanoEmu-codex/emulator/tools/readalong-integration/gate tools/gate`.
Set NANOEMU to override the default checkout.

## E11. Panel regression

```sh
nice -n 10 python3 emulator/tools/readalong_ui.py --app ../ipod-readalong-codex/build/merged0.zip
python3 emulator/tools/readalong_ui.py --work runs/ra-oh0ebmq8
python3 emulator/tools/test_readalong_ui.py
```

Submit the first command via the bus. The second regrades a saved run
offline. The reviewed Lantern baseline uses merged0.zip (98715bf9),
shift 2 and 250 us per sector. Independent replay r749958 passed five
screens and sixteen regions. Library, light Reader and Contents have
distinct layouts. Both pinch directions reached the guest SPI handler.
This build treats the spread as a sentence seek. Its two post-gesture
images are equal. They establish the pre-zoom behavior only.

Each --golden directory pairs steps.json with reviewed PNGs and regions.json.
Rows give the label, exclusive-end rectangle, maximum RGB channel delta
and allowed number of pixels above that delta. Every pixel must be covered.
A failed region produces a 4x difference image and a nonzero exit. See
pixels.json for counts. Review new renders before copying them from the
guest directory. The test never updates expectations automatically.

### Theme regression

```sh
nice -n 10 python3 emulator/tools/readalong_ui.py --golden emulator/tools/goldens/theme --app /path/to/F4.zip
```

The F4 baseline (1259dbfb) extends the Lantern path through Library's
top-right Dark action, then reopens the book and its Contents. Run
r3ac568 matched all eight panels and 24 regions after a fresh boot.
The light Library and dark Library must show opposite theme actions.
This profile predates F2 figures and F1 replacement fonts.

## E12. Two-hour engine soak

```sh
nice -n 10 python3 emulator/tools/readalong_soak.py
```

Submit via the bus. The native target compiles the sibling ReadAlong
checkout's ra_audio, ra_audio_out, minimp3, chapter loader and core with
its S5 simulated voice and file hooks. It streams the private Thinking
in Systems segments in order. The virtual clock charges 712 us per decoded
frame, 250 us per 4 KiB, 250 us per read and 2500 us per open. It advances
through 20 ms worker sleeps and the 32-bit microsecond wrap. The two views
load text and cues 20 seconds ahead. The driver checks chapter readiness,
chain continuity, mixer time against consumed frames, and the app's reported
position. It samples a first-fit 4 MiB arena every five seconds in samples.csv
and requires full recovery after the final voice releases its buffer.

Run rb0ff55 took 2.48 wall seconds including compilation. Across 7200019 ms,
1441 samples showed 3411744 bytes largest free, zero playhead drift, zero
underruns or starves, seven chapter crossings and 215 segment prefetches.
This is native engine coverage. It omits LVGL pagination, OS scheduling,
the RetailOS allocator and other apps. It cannot establish device G7.
Use the ARM scenario for actual rendering and the hardware trace for G7.

## E14. Real-book FAT clone and seeks

```sh
nice -n 10 python3 emulator/tools/readalong_scale.py --app ../ipod-readalong-codex/build/merged0.zip
```

Submit via the bus. This uses ipod-readalong/private/thinking-in-systems/
package-stream. The general runner accepts --cache-book --package DIR
for presegmented books on a clone-capable filesystem. The first launch
imports the package once into a sparse runs/ra-book-*.raw. The key covers
fixture, boot and importer inputs, package paths, inode, size and timestamps.
Each boot clones that template with APFS clonefile or Linux FICLONE and
adds its own app, settings, and trace slot. Only the clone goes to QEMU.
The runner fails if cloning is unavailable. Keep templates and guest
evidence private. A new app ZIP can reuse the same book. Delete unused
templates while idle to reclaim space.

Cold run r2c2e9c imported 694 distinct MP3 segments. Warm run rf1f376
cloned the template without importing a segment. At 25860 ms the ARM
reader switched to chapter 2 with RACHPRE, RACHRDY, RACHHIT and continuous
PCM. The Contents storm sought to all eight expected chapter times and
the playhead then advanced from 25954 to 29183 ms. scale.json records
the checks. Deliberate seeks are excluded from the continuity interval.

## E15. Volume and battery events

```sh
nice -n 10 python3 emulator/tools/readalong_events.py --app ../ipod-readalong-codex/build/merged0.zip
```

Rebuild first and submit via the bus. In --fixed JSON, use
`["key","volume-up"]` or `["key","volume-down"]` for the active-low
volume GPIOs. `["battery",3620]` disconnects modeled external power and
sets the channel 4 ADC input to 3620 mV. Supported values are 3450..4200.
`["battery",0]` restores external power and the full battery. The override
supersedes any drain ramp. The OS chooses when to poll the ADC.

Run rc4ccbc passed all four checks. Both GPIOs changed on press and
release, and RetailOS sampled 3620 mV five times beginning at guest
40.371 s. The playhead advanced through the transition without a gap.
The panel capture showed the playing reader. No warning or audible
gain change is inferred from ADC and GPIO observations.

ReadAlong docs/research/U2.md distinguishes the stock MediaPlayer session,
Lightning accessory logic and the separate SFX voice. This kit lacks a
verified analog jack detect signal, a playing Music queue and concurrent
mixer routing. Unplug, competing Music, system volume gain and ducking
remain human listening tests. Home would exit the app. Neither Home nor
a second SFX descriptor is a substitute for starting Music mid-play.

## E16. One human-operated device session

### Rehearse without a device

```sh
python3 emulator/tools/test_readalong_device.py
nice -n 10 emulator/tools/readalong-device-session --dry-run runs/ra-gate-tkxi92n4-audio/trace.txt --app ../ipod-readalong-codex/build/catch2.zip
```

Dry mode creates its own fake mounted tree under runs/ra-session-*.
It never invokes diskutil or a USB reader. Supply a complete uninterrupted
Lantern emulator trace and the matching app. The script uses synthetic
state, installs the real ZIP into the fake directory, runs the real
trace checker and submits both calibration boots via the ReadAlong bus.
Run r37bb6f passed this control. The failure tests cover a bad archive,
a symlink, backup failure, a failed swap, stale progress and a different
resident on return. Neither test exercises physical USB.

### Human only, on the Mac with one authorized iPod

Use the existing NanoApps installation documented in ReadAlong
docs/device-install.md. The script accepts only the verified stock backup (c79da258...fb2091)
and ReadAlong-patched n7airpods (eea4c2d6...376cb8) SHA-256 values.
backup/inventory.json records resident_variant and the full resident_sha256.
Changing between those two builds during a session fails the remount check.
Have the SDK macOS reader built, Python 3.11+, ffmpeg, the QEMU build,
the two installed real books and enough free space for the backup.
Confirm that ipod-readalong/dist/ReadAlong.zip is the intended diagnostic
build. The following command updates the mounted app.

```sh
cd /Users/zeus/hub/NanoEmu-codex
nice -n 10 emulator/tools/readalong-device-session --install /Volumes/IPOD
```

1. The script checks the external USB FAT mount, volume UUID and resident
   hash. It copies Apps and Data/ReadAlong into a private host directory,
   verifies the backup, adds the matching Lantern book if absent and
   replaces only Apps/ReadAlong.nanoapp. A conflicting Lantern package
   stops the update. The resident is read only. The prior app remains
   available in backup/Apps. A failed swap attempts to restore it.
2. After automatic eject, keep the USB cable attached. At Home press
   Return for the initial boot and ring count. Open ReadAlong and play
   Lantern from zero without interruption. Press Return at EOF, about
   49 s later, before leaving the reader. For the E21 key probe, capture
   EOF first and then follow the three ruler prompts before step 3.
3. Follow the printed session-2 checklist. Check all three edge swipes,
   continued Library narration and the side key's single, double and
   triple clicks. Stock Music and Now Playing must stay away during each
   gesture and wake. Press Return to capture the live ring before answering
   each prompt. operator.json preserves individual results. Only an absent
   figure fixture can be skipped.
4. Disconnect and reconnect USB when prompted. Return starts a 120 s poll
   for the original mount. A different UUID or resident fails. The script checks
   identity and app contents again, collects state and archives any
   Library/lasttrace.bin as previous-boot.bin. Reconnection can exit
   the app. Only the separately saved live Lantern trace is suitable
   for calibration. Never substitute the previous boot's trace.

Read verdict.json in the printed directory. PASS requires operator
confirmation, fresh live records from the same boot, a new or updated
Lantern state file, successful trace_check with hardware position and
performance markers, EOF and the E13 prediction check. An incomplete
session fails. Keep the backup and reports private. If calibration alone
is interrupted, retry readalong-calibrate with the saved lantern.txt
and --app pointing to the session's ReadAlong.zip. Eject through Finder
after inspection. No firmware operation is part of this workflow.

## E18. Sample-accurate G5 join

```sh
nice -n 10 python3 emulator/tools/readalong_scale.py --app ../ipod-readalong-codex/build/mono1.zip
nice -n 10 env RA_JOIN_WORK=runs/ra-fdx18808 python3 emulator/tools/test_readalong_join.py -v
```

Submit these commands as separate bus jobs. The scale runner requires
the ordered chapter prefetch, ready and hit markers. It reads the join
from the first two contiguous chapter entries on the same track. It
checks every descriptor and timestamp from playback start through at
least one second beyond the join. It also compares the entire WAV prefix
with an independent continuous decode of complete source MP3 frames
using ReadAlong's pcm_check.c. A splice, wrong sample, unpaired descriptor,
padding or drain fails. Silence already in the book is valid.

On the 694-segment book, r3ac962 (mono1) and rf402f7 (seek1) crossed at
25860 ms, output frame 1140426. Both had zero gap frames and matched
1185408/1185408 stereo frames. See join.json and scale.json. Run rd821a7
changed one bit at the join in a temporary WAV copy. The checker identified
the exact bad frame. The eight later manual seeks are graded separately.

## E19. Largest free block over the real book

```sh
nice -n 10 python3 emulator/tools/readalong_soak.py
nice -n 10 python3 emulator/tools/readalong_soak.py --full
python3 emulator/tools/test_readalong_soak.py
```

Run the two soaks separately via the bus. Both compile ReadAlong's
native engine and stream the private 694-segment package in order.
The default stops after two hours. --full continues through EOF and checks
the exact frame count, all 693 prefetches, all 14 chapter transitions and
the final voice drain. The same allocator and virtual clock limits as E12
apply. These samples cover native engine allocations only.

Each run writes samples.csv every five virtual seconds, minutes.csv with
minimum and maximum largest-free bytes, and trend.json with net change,
extrema and the least-squares slope in bytes/hour. The gate requires a
flat series. A transient dip fails even if the slope is zero.

| Run | Played ms | Samples | Chapters crossed | Largest free (bytes) | Bytes/hour | Wall seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| r3da08f | 7200025 | 1441 | 7 | 3411744 | 0 | 2.262 |
| r9ebc7b | 23187696 | 4639 | 14 | 3411744 | 0 | 6.525 |

Both runs used the mono-capable S5 hooks at ReadAlong b9f90f1. The
two-hour series matched the first two hours of the full run. Both had
zero observed playhead drift, underruns and starves.

## E17. Font screenshots

```sh
nice -n 10 python3 emulator/tools/readalong_ui.py --golden emulator/tools/goldens/fonts --app /path/to/F1.zip
```

Use the bus for the ARM replay. This profile makes a temporary Lantern
copy, substitutes sample.txt for the first sentence and updates the cue
with ReadAlong's own text ID function. The narration is unchanged, so
use this profile for typography only. The sample covers the 15 non-ASCII
book code points in the F1 font inventory. The guest must publish
RAFONT 0x0000003f 0x00008014 (six probes, 128 characters, 20 px line
height). The two reader panels show the sample on highlighted and plain
backgrounds. Library and Contents exercise the heading and smaller UI
fonts in both themes. The profile also checks two paired touch sequences.

Run r659e0d with ARM ZIP 78c5e135 matched eight reviewed screenshots and
24 regions. The Reader pinch screenshots document sentence selection
before the F2 viewer. They do not certify figure zoom.

### E17. F2 figure regression

Use the Lantern figures package built by ReadAlong d7a7e2e and the
corresponding ReadAlong.zip (SHA-256 prefix 710b1c8b). Run via the bus.

```sh
ra=../ipod-readalong-claude
nice -n 10 python3 emulator/tools/readalong_ui.py \
  --golden emulator/tools/goldens/figures --app "$ra/dist/ReadAlong.zip" \
  --package "$ra/fixture/dist/the-lantern-keeper-figures"
```

The seven reviewed screens cover the marker, fit, spread, pan, inward
pinch, Fit and Back. The higher-resolution asset remains loaded after
zooming out. RAFIGT must show 256 to 460 to 256 in Q8 units, and RAPOS
must advance beyond 16 s after Back. The fixed replay rb580d6 delivered
both pairs and 883499 WAV frames in 20.034 s with no SFX issues.
Independent boot rddbd60 matched all 21 regions and emitted the same
883499 frames without a reported SFX issue.

## E20. General NanoApp gate

See [nano-ci](nano-ci.md) for the one-command ZIP runner. Calculator
r7c4474 matched its reviewed panel. ReadAlong r18d261 used the session 1
cost table and passed trace and SFX checks.

## E21. Session 2 and the cost of Edge Press

### Operator key positions

Build from the intended ReadAlong revision. Use the key probe only for
the human session. It shows a ruler at the first EOF and makes no change
to playback code. The separate dent build forces expensive redraws for
measurement and stays in the emulator. Both builds use disposable source
and SDK copies under runs/. The builder checks its insertion points and
stops if the app source has changed. Use a prepared SDK with LVGL and
packaging dependencies already present. Submit heavy builds via the bus.

```sh
ra=../ipod-readalong-claude
sdk=../ipod-nano7-repos/nfzerox__NanoApps
nice -n 10 env MAKEFLAGS=-j2 python3 emulator/tools/readalong_probe.py keys "$ra" "$sdk"
nice -n 10 env MAKEFLAGS=-j2 python3 emulator/tools/readalong_probe.py dent "$ra" "$sdk"
python3 emulator/tools/readalong_probe.py fixture "$ra"
```

Keep the two printed ZIP paths separate. The fixture command prints the
Data overlay for nano-ci. Use the exact key ZIP with the E16 operator
command by adding `--app "$keys" --key-positions`. Only a human may do
this. Keep USB attached. After Lantern ends, press Return on the Mac
**before touching the ruler** so the uninterrupted run is saved. When
prompted, tap the left blue strip level with the centre of Volume +,
Play/Pause and Volume - in order. When the reader returns press Return.
The script saves the fresh same-boot records in key-taps.txt, records
the three y values in key-positions.json and includes key_y_px in
verdict.json. Now do the interactive checklist. Ordinary builds without
RAKEYCAL can still run E16 without a ruler. Missing, stale, repeated
or unordered taps cannot substitute for measurements.

### Emulator checks

Use the printed Data path as $data. Use the regular app for F2. These
commands submit serial low-priority jobs automatically.

```sh
tools=emulator/tools
"$tools/nano-ci" "$ra/dist/ReadAlong.zip" "$tools/scenarios/readalong-figures.json" \
  --data "$data" --calibration session-1 --audio-ms 18000 --readalong-check figures
"$tools/nano-ci" "$dent" "$tools/scenarios/readalong-dent.json" \
  --data "$data" --calibration session-1 --audio-ms 10000 --readalong-check dent
"$tools/nano-ci" "$keys" "$tools/scenarios/readalong-keys.json" \
  --data "$data" --calibration session-1 --audio-ms 48000
python3 emulator/tools/test_readalong_e21.py
```

The two playback grades require RAPERF, positive minimum lead, no RAUND
loss or starvation and a clean SFX timeline. See result.json and
audio.json. The figure grade checks open, load, spread, higher resolution,
a changed viewport after panning, inward pinch, close and advancing
playback. The Fit button resets zoom. An inward pinch can end above 1x.

| Run | Evidence |
| --- | --- |
| ra01cb2, eb4e0f91 | Integrated F2, RATHREAD 1, 44.1 kHz. Four windows, minimum lead 594 ms, zero underruns or starves. Zoom Q8 469 then 260. Seven reviewed panels. 891305 frames and 63 completions over 20.211 s. |
| rc4c17b, 710b1c8b | Earlier F2 without the refill worker. Minimum 148 ms occurred before opening the figure. Do not use it for integrated timing. |
| r372d9c, 20c7af0b | Six 6 by 80 px LVGL flushes while playing. Minimum lead 594 ms, zero underruns or starves, 539387 frames. |
| rd684fe, 92a1e7b9 | Ruler appeared at EOF and returned to the reader. Injected y 47, 121, 195 yielded 46, 120, 194 through the guest touch path. These are synthetic inputs. Only the human run establishes key centres. |

For the dent, the probe precomputes a 72 px span and 26 px flat centre.
At 6 s of playback it paints an ARGB canvas over the reader at y=115.
It measures pixel updates, invalidation and synchronous LVGL refresh on
the guest microsecond clock. RADENT records step and exact flush count,
then elapsed microseconds. Extra or differently sized flushes fail.
The steps took 2466, 2461, 2475, 2460, 2476 and 2454 us, totalling
14.792 ms over a 233 ms animation. This excludes setup, scanout and
stock composition. The probe deliberately forces all six steps. Keep
the production guard that skips animation below two 320 ms blocks.
A five-second minimum does not show lead at the exact instant of a tap.
