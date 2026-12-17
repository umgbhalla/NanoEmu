# RetailOS 39A10023 on NanoEmu

## Run and build

Run these commands from `runs/retailos-working-v2` on the Mac.

```sh
../../emulator/build.sh
./package-fixed.sh
./run-window.sh
```

`Start.command` and the `NanoEmu-fixed.app` launcher use the same script. The
original `NanoEmu.app` is the packaging base. Keep the built app in this
folder. Cocoa is the default. Use `SCREEN=sdl` for the SDL backend. Tap and
drag within the display with the macOS pointer. Click the five hardware
controls around the display or use the Device menu. H is Home, P is
Sleep/Wake, Space is Play/Pause, and Up and Down control volume.
`NANO7_FRAME=0` opens the display by itself.
The native launcher enables CoreAudio and leaves frame dumping off. The
assisted launcher pauses the guest CPU and clock during display standby.
Press Home or Sleep/Wake, or click the dark display, to wake it.
`HOST_AUDIO=0` disables host audio. `ICOUNT=shift=0,sleep=on` restores the old
instruction-count clock mode.

### Device dimensions

The front projection uses Apple's dated 7th-generation engineering drawing
at 240 pixels per 30.20 mm. The glass outline and hardware hit regions use
the same scale. The panel origin is rounded to a whole pixel for the
240 × 432 guest framebuffer.

| Feature | Apple's dimensions (mm) |
| --- | --- |
| Case, width × height × depth | 39.58 × 76.48 × 5.38 |
| Glass, width × height | 35.82 × 71.91 |
| Glass inset from left and top | 1.88 and 2.29 |
| Active screen, width × height | 30.20 × 54.40 |
| Active screen inset from left and bottom | 4.67 and 16.50 |
| Home diameter and center from bottom | 9.00 and 9.19 |
| Sleep/Wake width and inset from right | 8.10 and 1.33 |
| Volume and Play/Pause assembly length and inset from top | 28.12 and 5.96 |

The Play/Pause boundaries are measured from the drawing's left elevation.
The desktop adds pointer hit margins and labels outside the aluminum.
[Apple engineering drawing (archived Apple PDF)](https://web.archive.org/web/20121016070428id_/https://developer.apple.com/resources/cases/dimensions/iPod-nano-7th-gen-dimensions.pdf)

A live capture on the Retina display showed one uniform 2 × 2 block for
each of the 103,680 guest pixels. The Cocoa capture and QMP framebuffer
agreed within three levels per eight-bit color channel after ColorSync
conversion to sRGB. The render samples digital pixels. Physical subpixel
optics, backlight diffusion and cover glass are outside the model.

Node.js 22 or later and the three private inputs are required. The launcher
looks alongside itself for `NanoInspector-39A10023-SDRAM-32MiB.bin`,
`Firmware.MSE` and `bootrom-vrom.bin`. Set `CAPTURE`, `MSE` or `ROM` to
use another local path. The boot script checks each file against the expected
build. It clears captured state, restores overwritten stock entry points,
sets the MBX ID, and enables the touch interrupt mask after the first OS
window commit. Each process starts from a fresh data volume. NAND, FTL,
persistent snapshots and IPSW-only cold boot remain outside this model.

The launcher prints the private `nano7-run-*` directory. Its `boot.err` logs
button events, touch boundaries and display changes. Guest aborts also
record registers, the fault instruction and a short stack window.

Keep the inputs, `nano7-run-*` and `accept-out/` private. They contain live
memory, derived disk content, or screen and diagnostic captures. Git ignores
these inputs and outputs. The local branch is `retailos-stable`. `origin`
points to the [umgbhalla fork](https://github.com/umgbhalla/NanoEmu) and
`upstream` points to tenspav. The branch is local.

## Changes and evidence

| Path | Cause and change | Evidence |
| --- | --- | --- |
| LCD scanout | TE signals the guest to prepare its next frame. Sampling mutable guest memory at that interrupt could show the previous buffer or a work-in-progress surface. The model now latches the armed bridge at the DSI memory-write command and preserves panel pixels outside the address window. | The A8 manifest records the bridge event and exact console pixel match for each changed frame. The corruption was already visible in the owner's panel PPMs, before the native backend draws. |
| Display blending | The blitter treated the programmed opacity as the whole source factor during an icon fade. It now combines that factor with per-pixel alpha and handles inverted factors and solid fills. | The original Settings swipe frames show the rectangular icon defect. The replay checks that pattern on every frame. |
| MBX jobs | The model drew on `+0x6ec`. The job worker then wrote the new target, dimensions, stride, and its final `+0x680 = 1` pair. Rendering now starts at `+0x680`. The texture decoder also handles the observed linear framebuffer descriptor, and the FIFO parser recognizes a VGP upload following a state-only packet. | The Clock replay traced a 230x230 Clock scene into the wrong target and a later write into memory already allocated to Home. The former write produced corrupt transition frames. The latter overwrote a heap header, then the allocator reached its unlink path with `0xfffffff0`. |
| Guest guards | A captured constructor guard can claim an object is ready while its backing storage has been cleared. Scan all 864 guard-acquire call sites and reset initialized guards that lack a reset entry. The audit added two entries to the seven from the previous kit. | `audit-guards.py` resolved 864 of 864 sites, with zero missing initialized guards. |
| SPI0 codec | A codec byte write in polled mode does not send START. The model now provides an RX byte and reports RX level without waiting for START. | `verify-spi.py` reproduces the missing RX byte against the original app and passes against the fixed app. For a firmware-level reproduction, `CODEC_PIO_PROBE=1` selects the real polled branch for the first read of register `0x007b`. The original app spins at `0x083f50aa` while the fixed build completes the read and boots. The original user gesture remains unknown. Port 2 touch traffic uses START in the tested loader and report flows. Its no-START path is unimplemented. |
| AppKit and audio | Install native menus on the main thread. Activate the CoreAudio voice after the guest primes the PCM buffer. Keep the system pointer visible when Cocoa takes absolute mouse input. | The native app reached Home with CoreAudio configured and the cursor option enabled. A synthetic I2S test passed 7,000 stereo PCM frames to the QEMU WAV backend and its output matched the I2S capture byte for byte. RetailOS media playback still needs a known track in its library. |
| Cocoa presentation | AppKit now draws from one immutable bitmap copied under QEMU's display lock. Pixman owns each console surface through resize, and replacement surfaces are filled before publication. PPM export writes visible row bytes only. | The native case produced a packed 367 × 644 PPM and its 240 × 432 Home crop matched the guest reference. |
| Physical buttons | Apply pointer edges at input sync, after the absolute coordinates arrive. Latch a PMU interrupt for a new button transition even if another event holds the line low. Preserve a short press until the firmware samples the level, with a bounded timeout. | The native case delivered both edges for each of the five buttons. Power blanked the panel and Home woke it. `verify-pmu.py` covers an asserted line, delayed sampling and an unacknowledged button. |
| Display standby | After a long idle period, RetailOS polls for DRAM retention and enters a PMU power-off wait. Emulate the DRAM handshake. In assisted runs pause the guest CPU and clock while the panel is asleep. Home, Power or a click on the dark panel resumes them. | With frozen guest time alone, an idle firmware delay loop used 97.4% of one Mac core. Pausing the guest CPU brought that to 0.8% in a native test. Home woke the panel from the held state. Full PMU power-off and cold restart remain unimplemented. |
| Home triple-click | The RAM capture redirected RetailOS's Accessibility handler into the installed NanoApps resident. The launcher restores the original control flow before initializing a fresh heap. | Two owner sessions aborted with the resident hook as a register target. Three timed Home presses reached the restored RetailOS handler at `0x08241750` and the verification opened Music afterwards. |
| Boot clock callback | Profiling could delay early initialization until TCClock delivered a notification before its receiver was initialized. The fixed launcher skips a null receiver after the clock cache has been updated. | The original sampled failure had R0=0 at `0x084a05ec`. The profiled launch with the guard reached the first LCD commit. |
| Disk and clock | The assisted guest used a Node/GDB stop for each block read and write. The normal launcher now uses a local sparse image and a bounded MMIO block device. The native and test launchers use the wall-clock QEMU mode. | The model logged in-process reads and writes. The short speed probe reached all three visual endpoints. |

Before removing the original Clock work-around, a trace confirmed that
preventing the stale write alone avoided the allocator abort. The register
ordering supplies the cause of the stale write. The GPU still has paths with
completion stubs, including a transfer at `+0x838`. Match these to a guest
reproduction before assigning their register layout.

[Host audio, mic, Bluetooth, Lightning/USB, Fitness, FM and battery](../../docs/research/interfaces-feasibility.md)

## Verify

```sh
./accept.sh
./accept.sh --a8
./accept.sh --clock
./accept.sh --controls
./accept.sh --wake
./accept.sh --home-triple
./accept.sh --soak
./accept.sh --baseline
./accept.sh --speed
./accept.sh --check-frames nano7-run-IPWQz4/frames
python3 audit-guards.py --help
python3 verify-spi.py NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm
python3 verify-lcd.py NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm
python3 verify-pmu.py NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm
```

The full run includes A1 through A8. The baseline uses the original app and
legacy disk. `--speed` uses the fixed app without frame dumps. A8 drives
both exits for every visible app and also exercises nested back swipes in
Settings and Clock. It retains all changed frames across each transition,
including failed paths, and checks sequence, image size, bridge ownership,
console equivalence, partial-window invariance, blank frames and known
compositing faults. The tests sample the guest framebuffer through QMP and
compare its console surface. A different artifact can still require a
separate visual detector or hardware reference. Each run prints and writes
its evidence path and produces an `accept-out/.../summary.json`.

`--wake` leaves the dark guest in retained standby for two wall minutes
before sending a click. `--home-triple` checks that a rapid Home sequence
reaches the restored RetailOS handler and then opens Music.
`NANO7_HOLD_STANDBY=0` exposes the unassisted PMU power-off path for research.

| Probe | Original guest / wall seconds | Fixed guest / wall seconds |
| --- | ---: | ---: |
| Home swipe | 0.596 / 0.776 | 0.774 / 0.775 |
| Settings launch | 2.260 / 3.600 | 2.465 / 2.465 |
| Music launch | 2.106 / 2.744 | 2.587 / 2.587 |

The original profile shows QEMU's GDB packet handling during boot. The
fixed boot uses in-process reads and writes. The fixed guest clock follows
wall time between the measured visual endpoints. These probes do not measure
animation frame rate.

The supplied blank-volume boot showed eight distinct Home icons across two
pages. A2 retains the requested twelve-app requirement and reports the actual
count. The listed apps are Music, Videos, Fitness, Podcasts, Photos, Radio,
Settings and Clock. The conditional Voice Memos icon requires a supported
microphone or existing recordings in the guest. Audiobooks and iTunes U
require synced content. The Apple guide lists eight default icons and these
three conditional icons. [Apple iPod nano user guide, pages 5–6](https://cdsassets.apple.com/live/6GJYWVAV/user/ma1624_ipod_nano_2015_user_guide.pdf#page=6)
