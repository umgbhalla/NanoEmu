#!/usr/bin/env python3
"""Check the codec's register protocol in both polled and START modes."""
import argparse
from pathlib import Path
import subprocess
import tempfile

BASE = 0x3C300000


def run(binary):
    with tempfile.TemporaryDirectory(prefix="nano7-spi-") as directory, subprocess.Popen([
        str(binary), "-M", "nano7", "-accel", "qtest", "-display", "none",
        "-qtest", "stdio", "-qtest-log", "/dev/null", "-monitor", "none",
        "-serial", "none", "-nic", "none",
    ], cwd=directory, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
       stderr=subprocess.DEVNULL) as qemu:
        def command(text):
            qemu.stdin.write(text + "\n")
            qemu.stdin.flush()
            reply = qemu.stdout.readline().strip().split()
            if not reply or reply[0] != "OK":
                raise RuntimeError(f"{text}: {reply}")
            return int(reply[1], 0) if len(reply) > 1 else None

        def write(reg, value):
            command(f"writel {BASE + reg:#x} {value:#x}")

        def read(reg):
            return command(f"readl {BASE + reg:#x}")

        def transfer(packet, polled):
            write(0x00, 0xc)
            write(0x0c, 0)
            if not polled:
                write(0x34, len(packet))
                write(0x4c, len(packet))
                write(0x04, 0)
                write(0x04, 0x100)
            data = []
            for index, byte in enumerate(packet):
                write(0x10, byte)
                if polled:
                    assert (read(0x08) >> 11) & 31 == 1, f"No RX for byte {index}"
                    data.append(read(0x20))
            if not polled:
                command("clock_step 100000")
                assert (read(0x08) >> 11) & 31 == len(packet)
                data = [read(0x20) for _ in packet]
            assert (read(0x08) >> 11) & 31 == 0
            write(0x0c, 2)
            return data

        try:
            transfer([0x6c, 0x12, 0x34, 0, 0xa5], True)
            assert transfer([0x6d, 0x12, 0x34, 0, 0], True) == [0, 0, 0, 0, 0xa5]
            assert transfer([0x6d, 0, 0x2f, 0, 0], True)[4] & 0x80
            assert transfer([0x6d, 0x12, 0x34, 0, 0], False)[4] == 0xa5
            print("PASS SPI0 polled write, read, status, byte FIFO, and START readback")
        finally:
            qemu.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("qemu", type=Path)
    run(parser.parse_args().qemu.resolve())
