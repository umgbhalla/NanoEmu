#!/usr/bin/env python3
"""Read a NanoApps HBTR ring from a private FAT image or a QMP RAM snapshot."""
import argparse
from pathlib import Path
import struct
import sys

from disk_patch import Fat32

SIZE = 4112
PATH = "/Data/ReadAlong/emu-trace.bin"
MAGIC = 0x48425452
RESERVED = b"NanoEmu: reserved for current HBTR".ljust(SIZE, b"\0")


def decode(data):
    if len(data) != SIZE:
        raise ValueError("wrong trace length")
    magic, index, count, seq = struct.unpack_from("<4I", data)
    if magic != MAGIC or not count or index != count % 256:
        raise ValueError("empty or inconsistent HBTR ring")
    lines = []
    for i in range(max(0, count - 256), count):
        tag, a, b = struct.unpack_from("<8sII", data, 16 + i % 256 * 16)
        # A few stock records contain binary tags. Preserve their bytes.
        name = tag.decode() if tag.isascii() and tag.decode().isprintable() else tag.hex()
        lines.append(f"{name} 0x{a:08x} 0x{b:08x}\n")
    return seq, count, "".join(lines)


def find_ring(data):
    best = None
    offset = 0
    while (offset := data.find(b"RTBH", offset)) >= 0:
        ring = data[offset:offset + SIZE]
        offset += 4
        try:
            seq, count, _ = decode(ring)
        except ValueError:
            continue
        if best is None or (seq, count) > best[:2]:
            best = seq, count, ring
        elif (seq, count) == best[:2] and ring != best[2]:
            raise ValueError("ambiguous HBTR rings")
    if not best:
        raise ValueError("no valid HBTR in snapshot")
    return best[2]


def disk_ring(image, path=PATH, capture=None):
    if not image.is_file() or image.is_symlink():
        raise ValueError("expected private regular image")
    with image.open("r+b" if capture else "rb") as f:
        fat = Fat32(f, 0xc040 + 63)
        if (fat.bps, fat.spc) != (4096, 4):
            raise ValueError("not an assisted RetailOS FAT32 image")
        cluster, size = fat.lookup(path)
        if size != SIZE or cluster < 2:
            raise ValueError("expected a 4112-byte HBTR file")
        off = fat.coff(cluster)
        if capture:
            decode(capture)
            if path != PATH or fat.read(off, SIZE) != RESERVED:
                raise ValueError("slot is not reserved for this capture")
            f.seek(fat.base + off)
            if f.write(capture) != SIZE:
                raise OSError("short trace write")
        return fat.read(off, SIZE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--path", default=PATH, help="guest HBTR path on FAT")
    parser.add_argument("--snapshot", action="store_true", help="scan QMP dump instead of FAT")
    args = parser.parse_args()
    data = find_ring(args.file.read_bytes()) if args.snapshot else disk_ring(args.file, args.path)
    seq, count, lines = decode(data)
    print(f"boot={seq} entries={count} retained={min(count, 256)}", file=sys.stderr)
    sys.stdout.write(lines)


if __name__ == "__main__":
    main()
