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
folder. Cocoa is the default. Use `SCREEN=sdl` for the SDL backend. Click to
tap and drag to swipe. The macOS pointer stays visible while it is over the
window. H is Home, P is Power, Space is Play, and the Up and
Down arrows control volume. H wakes the display after normal idle sleep.
The native launcher enables CoreAudio and leaves frame dumping off.
`HOST_AUDIO=0` disables host audio. `ICOUNT=shift=0,sleep=on` restores the old
instruction-count clock mode.

Node.js 22 or later and the three private inputs are required. The launcher
looks alongside itself for `NanoInspector-39A10023-SDRAM-32MiB.bin`,
`Firmware.MSE` and `bootrom-vrom.bin`. Set `CAPTURE`, `MSE` or `ROM` to
use another local path. The boot script checks each file against the expected
build. It clears captured state, restores overwritten stock entry points,
sets the MBX ID, and enables the touch interrupt mask after the first OS
window commit. Each process starts from a fresh data volume. NAND, FTL,
persistent snapshots and IPSW-only cold boot remain outside this model.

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
./accept.sh --baseline
./accept.sh --speed
./accept.sh --check-frames nano7-run-IPWQz4/frames
python3 audit-guards.py --help
python3 verify-spi.py NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm
python3 verify-lcd.py NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm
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

The supplied blank-volume boot showed eight distinct Home icons across two
pages. A2 retains the requested twelve-app requirement and reports the actual
count. The listed apps are Music, Videos, Fitness, Podcasts, Photos, Radio,
Settings and Clock. The conditional Voice Memos icon requires a supported
microphone or existing recordings in the guest. Audiobooks and iTunes U
require synced content. The Apple guide lists eight default icons and these
three conditional icons. [Apple iPod nano user guide, pages 5–6](https://cdsassets.apple.com/live/6GJYWVAV/user/ma1624_ipod_nano_2015_user_guide.pdf#page=6)
