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
stereo signed 16-bit PCM at 22050 or 44100 Hz, uses descriptor volume and
reads live samples every guest millisecond. It duplicates 22050 Hz frames
for the 44100 Hz output. This models timing and in-place fades. It does not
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
