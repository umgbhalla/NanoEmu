# RetailOS on NanoEmu

This kit starts RetailOS 39A10023 with a fresh data volume. From this directory, run `./run-window.sh` or open `Start.command`. Choose **English (US)** and **Done** on a new boot.

The launcher uses `NanoEmu-fixed.app` from this directory when present. To use an emulator built from source, set `QEMU` to the absolute path of `qemu-system-arm`. See the [main build instructions](../../README.md#get-running).

## Local fixture

The assisted path is tied to the 39A10023 capture layout. It requires these matching files from a compatible device and its local bring-up. Keep all five outside Git.

| Local file | Contents | Override |
| --- | --- | --- |
| `NanoInspector-39A10023-SDRAM-32MiB.bin` | SDRAM capture | `CAPTURE` |
| `Firmware.MSE` | Matching firmware file | `MSE` |
| `bootrom-vrom.bin` | Boot ROM | `ROM` |
| `reset.txt` | Local reset list for the captured layout | `RESET` |
| `fixture.json` | Capture-specific checks and reference hashes | `NANO7_FIXTURE` |

The manifest uses `inputs.cap`, `inputs.fw`, and `inputs.rom` for the three SHA-256 input digests. The local restore check uses `homeTriple.expected` and `homeTriple.restore` for the matching 20-byte entry and 10-byte restoration, encoded as hex. Acceptance needs `languageHash` and the two-element `homeHashes` array. Generate these last three SHA-256 values from the RGB888 frame bytes below row 26 of the 240 × 432 capture.

`timerDoneHash` lets the soak driver recognise and dismiss the English Timer Done prompt. Hash the title rectangle (x 68–171, y 176–192) in row-major order. Write one byte per pixel with value `1` if all three channels are at least 235, or `0` otherwise.

## Use the window

Click to tap and drag to swipe. Use **H** for Home, **P** for Sleep/Wake, **Space** for Play/Pause, and **Up** and **Down** for volume. The equivalent buttons on the case also work. Put files in `Files/` before launch to stage them in the guest data volume.

[Verification, file staging, and known issues](FIXES.md)
