<p align="center"><img src="assets/icon-256.png" width="112" alt="NanoEmu icon"></p>

<h1 align="center">NanoEmu</h1>

<p align="center"><strong>The seventh-generation iPod nano, running its own software in a Mac window.</strong></p>

<p align="center">
  <a href="#get-running">Get running</a> ·
  <a href="#controls">Controls</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#verification">Verification</a>
</p>

<p align="center"><img src="docs/images/nanoemu-macos.png" width="680" alt="NanoEmu displaying the iPod nano and its diagnostics panel on macOS"></p>

NanoEmu models the 2012 iPod nano in QEMU. Tap and swipe through RetailOS with the Mac pointer, or use the buttons on the case. The native case follows [Apple’s mechanical drawing](https://web.archive.org/web/20121016070428id_/https://developer.apple.com/resources/cases/dimensions/iPod-nano-7th-gen-dimensions.pdf), with a 240 × 432 LCD and five clickable controls. The assisted launcher follows the Mac’s local time and wakes with Home, Sleep/Wake, or a click on the dark display.

**You need your own iPod data.** Bring a compatible capture from a seventh-generation nano you own. [Capture tools](probe/) and the [macOS guide](docs/MACOS.md) describe the prerequisites. Keep RAM, boot ROM, disk images, and logs from your device on your machine.

## Get running

### Resume a device snapshot

Use the [upstream macOS release](https://github.com/tenspav/NanoEmu/releases/latest), or build the current source. The snapshot launcher reads `ram-full.bin`, `iram.bin`, `overlay.bin`, and `torn-map.bin` from `~/Library/Application Support/NanoEmu/snapshot/`. A matching `ipod-disk.dd` supplies apps and music. A capture needs resume files for its own layout. See the [macOS setup guide](docs/MACOS.md) before capturing or packaging.

This workflow supports the existing NanoSync homebrew import flow when the device snapshot and disk include NanoSync. Choose **File > Import Music**, restart the guest, then open **NanoSync** and choose **Import**. [NanoSync documentation](apps/nanosync-gl/) · [NanoSync for a real iPod](docs/NANOSYNC-MAC.md)

### Boot RetailOS 39A10023

The assisted boot starts RetailOS with a fresh data volume. It is the development path for transition capture, input tests, and the stability work in this fork. You need the matching local fixture described in the [RetailOS kit](runs/retailos-working-v2/README.md).

On Apple silicon macOS:

```sh
brew install pkg-config glib pixman sdl2 python@3.12 ninja node
./emulator/build.sh
cd runs/retailos-working-v2
QEMU="$PWD/../../emulator/vendor/qemu-9.1.2/build/qemu-system-arm" ./run-window.sh
```

Choose **English (US)** and **Done** to reach Home. Put local files in the kit’s `Files/` folder before launch to copy them onto the guest FAT32 volume. RetailOS Music reads a synced media database. [File staging and media format](runs/retailos-working-v2/FIXES.md#add-files) · [iTunes sync notes](docs/research/itunes-sync.md)

The general QEMU model also builds on Linux. For the macOS app bundle, run `./emulator/macos/make-app.sh` after building. [Build requirements](emulator/README.md)

## Controls

| iPod control | Native window | Keyboard |
| --- | --- | --- |
| Touch | Click or drag across the LCD | |
| Home | Round front button | `H` |
| Sleep/Wake | Top button | `P` |
| Play/Pause | Middle side button | `Space` |
| Volume | Upper and lower side buttons | Up and Down |

The snapshot launcher also has save states, screenshots, rotation, and an optional diagnostics panel. [Full shortcut list](docs/MACOS.md)

## How it works

- **RetailOS** runs on an emulated ARM processor with iPod-specific storage, I²C, touch, audio, and power devices. [Hardware map](docs/HARDWARE.md)
- **NanoGL** implements the PowerVR MBX Lite path. RetailOS submits a job after programming its target. The LCD then latches completed transfers, retains pixels outside partial writes, and hands Cocoa a complete frame. [GPU implementation](docs/NanoGL.md)
- **The assisted data disk** uses local sparse FAT32 storage and in-process block transfers. Display standby pauses the guest CPU while keeping host inputs available. [RetailOS fixes](runs/retailos-working-v2/FIXES.md)
- **Audio** reaches QEMU through emulated I²S. The Mac launcher selects CoreAudio, and the backend has a byte-for-byte PCM test. [Playback and interface status](docs/research/interfaces-feasibility.md)

## Verification

The test runner uses QMP to drive the guest and check captures. A8 inspects every changed frame across Home exits and back swipes. On the latest verified build it passed **969 frames across 34 transition captures**. It flagged 128 of 472 frames from the original regression session.

| Workload | Original guest seconds per wall second | Fixed guest seconds per wall second |
| --- | ---: | ---: |
| Home swipe | 0.768 | 0.999 |
| Settings launch | 0.628 | 1.000 |
| Music launch | 0.768 | 1.000 |

The standalone stability run completed 15 minutes and 572 random gestures without a guest fault. The stock app test covers all eight icons in a fresh data volume. Audiobooks, iTunes U, and Voice Memos depend on synced content, existing recordings, or microphone detection. [Apple user guide](https://cdsassets.apple.com/live/6GJYWVAV/user/ma1624_ipod_nano_2015_user_guide.pdf#page=6)

```sh
cd runs/retailos-working-v2
./accept.sh --apps      # boot and check all default Home icons
./accept.sh --a8        # capture and validate transitions
./accept.sh --soak      # seeded 15-minute stress test
```

See [test requirements and results](runs/retailos-working-v2/FIXES.md#verify), [interface feasibility](docs/research/interfaces-feasibility.md), and the [research index](docs/research/README.md) for open work on capture-free boot, microphone input, Bluetooth audio, and USB sync.

## Credits

NanoEmu began with [tenspav/NanoEmu](https://github.com/tenspav/NanoEmu) and builds on [QEMU](https://www.qemu.org/), [wInd3x](https://github.com/freemyipod/wInd3x), [S5Late](https://github.com/m-gsch/s5late), and the NanoApps and [freemyipod](https://github.com/freemyipod) communities. NanoGL also runs in [NanoOS](https://github.com/tenspav/NanoOS). The screenshot above is from the upstream snapshot launcher.

QEMU is GPLv2. NanoSync is [GPL-3.0](apps/nanosync-gl/LICENSE) with [third-party notices](apps/nanosync-gl/THIRD_PARTY.md). This is an independent project. iPod is a trademark of Apple Inc.
