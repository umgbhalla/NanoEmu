#!/usr/bin/env python3
"""Audit the 39A10023 Thumb guard-acquire calls against the local reset list."""
import argparse
from pathlib import Path
import re
import struct
import subprocess

BASE = 0x08000000
TEXT_BYTES = 0x800000
ACQUIRE = 0x0842D3C8


def calls(dump):
    code = memoryview(dump)[:TEXT_BYTES].cast("H")
    for i, (high, low) in enumerate(zip(code, code[1:])):
        if high & 0xF800 != 0xF000 or low & 0xD000 != 0xD000:
            continue
        sign = high >> 10 & 1
        j1, j2 = low >> 13 & 1, low >> 11 & 1
        offset = ((sign << 24) | ((1 ^ j1 ^ sign) << 23) |
                  ((1 ^ j2 ^ sign) << 22) | ((high & 1023) << 12) | ((low & 2047) << 1))
        if sign:
            offset -= 1 << 25
        address = BASE + i * 2
        if address + 4 + offset == ACQUIRE:
            yield address


def word(dump, addr):
    return struct.unpack_from("<I", dump, addr - BASE)[0]


def instructions(image, begin, end):
    result = subprocess.check_output([
        "arm-none-eabi-objdump", "-D", "-b", "binary", "-marm", "-Mforce-thumb",
        f"--adjust-vma={BASE}", f"--start-address={begin}", f"--stop-address={end}", image,
    ], text=True)
    return [
        (int(address, 16), name, operands)
        for address, name, operands in re.findall(
            r"^\s*([\da-f]+):\t[\da-f ]+\t(\S+)\s*([^\n]*)$", result, re.MULTILINE)
    ]


def resolve(image, dump, address):
    # Only accept a PC-relative source literal reaching the call argument.
    # Decode both possible alignments before the caller to handle Thumb-2.
    for start in (address - 80, address - 82, address - 198, address - 200):
        ins = instructions(image, start, address + 4)
        if not ins or ins[-1][0] != address or ins[-1][1] != "bl":
            continue
        register, displacement = "r0", 0
        for pc, opcode, operands in reversed(ins[:-1]):
            if operands.split(",", 1)[0].strip() != register:
                continue
            literal = re.search(r"\[pc, #(-?\d+)\]", operands)
            if opcode.startswith("ldr") and literal:
                guard = word(dump, ((pc + 4) & ~3) + int(literal[1])) + displacement
                if BASE <= guard < BASE + len(dump) - 3 and guard % 4 == 0:
                    return guard
                break
            registers = r"(r\d+|sl|fp|ip)"
            source = re.search(r", " + registers + r"(?:, #(\d+))?", operands)
            if opcode.startswith(("add", "sub", "mov")) and source:
                register = source[1]
                displacement += int(source[2] or 0)
                continue
            immediate = re.match(r"[^,]+, #(\d+)", operands)
            if opcode.startswith(("add", "sub")) and immediate:
                displacement += int(immediate[1]) * (-1 if opcode.startswith("sub") else 1)
                continue
            if opcode.startswith(("cmp", "tst", "str", "cbz", "cbnz", "push")):
                continue
            break
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("reset", type=Path)
    args = parser.parse_args()
    dump = args.image.read_bytes()
    reset = {int(line, 16) for line in args.reset.read_text().splitlines() if line.startswith("0x")}
    unresolved, missing = [], set()
    count = 0
    for address in calls(dump):
        count += 1
        guard = resolve(args.image, dump, address)
        if guard is None:
            unresolved.append(address)
            print(f"{address:08x} unresolved")
            continue
        value = word(dump, guard)
        if value == 1 and guard not in reset:
            missing.add(guard)
        print(f"{address:08x} {guard:08x} {value:08x} {'reset' if guard in reset else 'retain'}")
    print(f"calls {count}, unresolved {len(unresolved)}, set missing {len(missing)}")
    for address in sorted(missing):
        print(f"missing 0x{address:08x}")
    return bool(unresolved or missing)


if __name__ == "__main__":
    raise SystemExit(main())
