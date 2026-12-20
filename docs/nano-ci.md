# nano-ci

Run an app ZIP against assisted RetailOS 39A10023. The command creates a
private FAT image, boots one guest, opens the only installed NanoApp,
runs the JSON actions and prints the verdict and artifact path. It does
not mount a volume or talk to a device.

## Set up

Build the emulator with `bash emulator/build.sh`. Install Python 3, Pillow,
Node and trochia. Use a local kit with fixture.json, reset.txt, the pinned
SDRAM, MSE and boot ROM inputs, nanoapps-bootstrap/ and nanoapps-disk/Files/.
The kit stays read-only. The wrapper uses the existing ReadAlong bus at
/Users/zeus/hub/ipod-readalong, runs nice -n 10 and refuses an occupied
guest slot. Coordinate with the bus before starting a run. The default kit
is ../NanoEmu/runs/retailos-working-v2. Override it with --kit.

## Run

The ZIP must contain one Name.nanoapp/ with manifest.napp, app.hbapp and
icon.bin. Use --data DIR to copy the contents of DIR into the guest Data
directory before startup. Supply the app's actual data layout. The runner
does not invent a book, audio stream or app-specific settings.

```sh
printf '%s\n' '[["wait",800],["shot","ready.png"]]' > runs/ready.json
emulator/tools/nano-ci /path/to/App.zip runs/ready.json
```

Use the scenario for app actions only. Times and holds are milliseconds
on the guest clock. The screen is 240 by 432. Every fixed replay checks
the guest timestamps. Choose the checks that apply to your app.

| Action | JSON example |
| --- | --- |
| Tap | `["tap",120,218,160]` |
| Swipe | `["swipe",210,200,20,200,350]` |
| Pinch | `["pinch",[[80,200],[159,200]],[[40,200],[199,200]],300]` |
| Button | `["key","volume-up",180]` |
| Pause | `["wait",600]` |
| Screenshot | `["shot","panel.png"]` |
| Trace assertion | `["assert-trace","^MYEVENT +0x0*1 "]` |
| Battery mV | `["battery",3620]` |

Keys include home, play-pause, volume-up, volume-down, sleep and wake.
Omit the hold for sleep and wake. A trace assertion uses Python multiline
regular expressions on the resident ring at that step. Check events before
they roll out of the 256-record window.

## Grade

* Add --golden DIR for reviewed PNGs with the same names as all scenario
  shots and a regions.json. Each row gives a name, [left, top, right,
  bottom], an RGB channel tolerance and a changed-pixel budget. Regions
  must cover the whole screen. A minimal strict file is
  `{"default":[["screen",[0,0,240,432],0,0]]}`. Inspect a first run before
  saving expected images. A failed comparison writes a magnified diff.
* Add --audio-ms 3000 for at least three seconds of uninterrupted SFX.
  The grader checks the frame clock, chain gaps, replacement, invalid
  descriptors and WAV size. A terminal drain is allowed. Intentional
  pauses need separate scenarios. No audio check runs by default.
* Add --calibration session-1 or --calibration PATH/result.json to use
  the E13 instruction, scheduler and storage costs. See
  [the calibration measurements](readalong-fidelity.md#e13-capture-once-and-fit-the-timing-model).
  The clock model is reusable. The fitting traces came from ReadAlong.
  Validate timing separately for your app.

The command returns zero only if the launch, replay and requested checks
pass. See result.json, steps.json, costs.json, replay.json, boot.log and
trace.txt in the printed runs/ directory. The nano7-run-* child contains
frames, ring snapshots and the QEMU log. Audio evidence includes out.wav
and its timestamp CSV. A failed run may have only partial artifacts.
Treat captures, logs and app data as private. The default check proves
loading and replay. Use a specific trace or reviewed panel to prove app
behavior. This single-voice model cannot verify physical routing or sound.

## Verification

With the kit's Calculator.nanoapp zipped at the archive root, r3beb63
opened Calculator and displayed zero. A second boot r7c4474 matched
every pixel of the reviewed screen. ReadAlong 710b1c8b in r18d261 used
the Lantern figures overlay and r48dc97 calibration result. The reader
reported position progress and emitted 290354 frames over 6.584 s with
20 completions and no SFX issues. Staging tests run without the kit
with `python3 emulator/tools/test_nano_ci.py`.

For the illustrated Lantern scenario and the six-step redraw probe,
see [E21](readalong-fidelity.md#e21-session-2-and-the-cost-of-edge-press).
Use `--readalong-check figures` or `--readalong-check dent` with
`--audio-ms` to include queue and action checks in result.json.
