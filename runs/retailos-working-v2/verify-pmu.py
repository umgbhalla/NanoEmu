#!/usr/bin/env python3
"""Verify PMU button notification and delayed guest sampling."""
import argparse
from pathlib import Path
import subprocess
import tempfile

GPIO_PENDING = 0x397000AC
GPIO_MASK = 0x397000CC
GPIO_PMU_PENDING = 1 << 14
GPIO_PMU_LEVEL = 0x3CF00144
GPIO_PMU_PIN = 1 << 6
I2C = 0x3C900000
PMU_ADDRESS = 0x73


def verify(binary):
    with tempfile.TemporaryDirectory(prefix="nano7-pmu-") as directory, subprocess.Popen([
        binary, "-M", "nano7,buttons=0.1:play:100/1:home:250", "-accel", "qtest",
        "-display", "none", "-qtest", "stdio", "-qtest-log", "/dev/null",
        "-monitor", "none", "-serial", "none", "-nic", "none",
    ], cwd=directory, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
       stderr=subprocess.DEVNULL) as qemu:
        def command(text):
            qemu.stdin.write(text + "\n")
            qemu.stdin.flush()
            reply = qemu.stdout.readline().split()
            assert reply and reply[0] == "OK", f"{text}: {reply}"
            return int(reply[1], 0) if len(reply) > 1 else None

        def read(address):
            return command(f"readl {address:#x}")

        def write(address, value):
            command(f"writel {address:#x} {value:#x}")

        def step(ns):
            command(f"clock_step {ns}")

        def i2c_start(receive):
            write(I2C + 0xc, (PMU_ADDRESS << 1) | receive)
            write(I2C + 4, 0xb0 if receive else 0xf0)
            step(20000)

        def i2c_send(value):
            write(I2C + 0xc, value)
            write(I2C, 0x81)
            step(20000)

        def pmu_read(register):
            i2c_start(False)
            i2c_send(register)
            write(I2C + 4, 0xd0)
            i2c_start(True)
            write(I2C, 0)
            step(20000)
            value = read(I2C + 0xc)
            write(I2C + 4, 0x90)
            return value

        try:
            write(GPIO_MASK, GPIO_PMU_PENDING)
            step(300000000)
            assert read(GPIO_PENDING) & GPIO_PMU_PENDING, "Play did not latch PMU IRQ"
            assert not read(GPIO_PMU_LEVEL) & GPIO_PMU_PIN, "PMU line was not asserted"

            # Clear only the GPIO latch. Nobody has acknowledged Play at the PMU.
            write(GPIO_PENDING, GPIO_PMU_PENDING)
            assert not read(GPIO_PENDING) & GPIO_PMU_PENDING, "GPIO latch did not clear"
            assert not read(GPIO_PMU_LEVEL) & GPIO_PMU_PIN, "GPIO clear released the PMU line"

            step(710000000)
            assert read(GPIO_PENDING) & GPIO_PMU_PENDING, "Home vanished behind an earlier PMU event"
            assert not read(GPIO_PMU_LEVEL) & GPIO_PMU_PIN, "Home released the PMU line"

            step(540000000)
            assert pmu_read(8) & 0x02, "Unobserved Play release exceeded its bound"
            assert pmu_read(3) & 0x01, "Home event was lost before sampling"
            assert not pmu_read(7) & 0x10, "Home level released before the guest sampled it"

            i2c_start(False)
            i2c_send(3)
            i2c_send(1)
            write(I2C + 4, 0xd0)
            step(20000000)
            assert not pmu_read(7) & 0x10, "Home released during guest debounce"
            step(70000000)
            assert pmu_read(7) & 0x10, "Home remained pressed after sampling and acknowledgment"
        finally:
            qemu.terminate()
    print("PASS PMU relatch, delayed Home sampling, and bounded release")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("qemu", type=Path)
    verify(parser.parse_args().qemu.resolve())
