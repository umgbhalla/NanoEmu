#!/usr/bin/env python3
"""Verify command-mode LCD latching and partial-window updates in QEMU."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

LCD = 0x38900000
DSIM = 0x3D800000
BRIDGE = 0x38300080
FB = 0x08010000
WIDTH, HEIGHT = 240, 432
HEADER = b"P6\n240 432\n255\n"


def verify(binary, directory):
    env = {**os.environ, "NANO7_LCD_AUDIT": "1", "NANO7_LCD_BRIDGE_ONLY": "1"}
    with subprocess.Popen([
        binary, "-M", "nano7,disp-dump=frames", "-accel", "qtest", "-display", "none",
        "-qtest", "stdio", "-qtest-log", "/dev/null", "-monitor", "none",
        "-serial", "none", "-nic", "none",
    ], cwd=directory, env=env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
       stderr=subprocess.DEVNULL) as qemu:
        def command(line):
            qemu.stdin.write(line + "\n")
            qemu.stdin.flush()
            assert qemu.stdout.readline().startswith("OK"), line

        def write(addr, value):
            command(f"writel {addr:#x} {value:#x}")

        def fill(color):
            for pixel in range(16):
                write(FB + pixel * 4, color)

        def address(cmd, first, last):
            data = bytes([cmd]) + first.to_bytes(2, "big") + last.to_bytes(2, "big")
            write(DSIM + 0x38, int.from_bytes(data[:4], "little"))
            write(DSIM + 0x38, data[4])
            write(DSIM + 0x34, 0x529)

        def transfer(x0, y0, x1, y1):
            write(BRIDGE, 1)
            address(0x2a, x0, x1)
            address(0x2b, y0, y1)
            write(DSIM + 0x34, 0x2c05)

        frames = directory / "frames"

        def expect(frame, partial):
            data = (frames / f"screen-{frame:07}.ppm").read_bytes()
            assert len(data) == len(HEADER) + WIDTH * HEIGHT * 3
            assert data.startswith(HEADER)
            red, blue = bytes([255, 0, 0]), bytes([0, 0, 255])
            rows = [red * 4 + bytes((WIDTH - 4) * 3) for _ in range(4)]
            if partial:
                rows[1] = rows[2] = red + blue * 2 + red + bytes((WIDTH - 4) * 3)
            expected = b"".join(rows) + bytes(WIDTH * (HEIGHT - 4) * 3)
            assert data[len(HEADER):] == expected, f"Unexpected pixels in frame {frame}"

        try:
            write(LCD + 0x20, 0x7ff)
            write(LCD + 0x24, FB)
            write(LCD + 0x28, 4)
            write(LCD + 0x30, 4 << 16 | 4)
            write(LCD + 4, 0x10)
            fill(0xffff0000)
            command("clock_step 50000000")
            assert not list(frames.glob("*.ppm")), "TE published before a transfer"
            transfer(0, 0, WIDTH - 1, HEIGHT - 1)
            expect(1, False)
            fill(0xff0000ff)
            command("clock_step 50000000")
            assert len(list(frames.glob("*.ppm"))) == 1, "TE published live RAM"
            transfer(1, 1, 2, 2)
            expect(2, True)
        finally:
            qemu.terminate()
    print("PASS LCD transfer boundary and partial-window pixel retention")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="nano7-lcd-") as scratch:
        verify(Path(sys.argv[1]).resolve(), Path(scratch))
