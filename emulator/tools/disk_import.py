#!/usr/bin/env python3
"""disk_import.py -- put new files into a folder of the emulated iPod's disk.
Output a N7PATCH1 patch for run.sh --nand-patch (the format of disk_patch.py),
or write directly to a new, offline image with --write-image.

  disk_import.py IMG [FILE ...] [--tree FOLDER] {-o PATCH | --write-image}
                 [--part-block 63] [--lba-offset 49216]

Each FILE gets a directory entry (long name + 8.3 alias) in --dir, a cluster
chain taken from the free clusters at the END of the volume (the OS's FAT
cache, captured in the RAM snapshot, holds the sectors it used last, near
the start and the recent writes; the end of the FAT is never in it), and
both FAT copies are updated. The FSInfo free count is left alone (the OS
keeps its own copy in RAM). The default folder is the one the NanoSync
homebrew app imports MP3s from."""
import argparse
import os
import shutil
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from disk_patch import Fat32, BLK  # noqa: E402


def lfn_checksum(short):
    s = 0
    for b in short:
        s = (((s & 1) << 7) + (s >> 1) + b) & 0xff
    return s


def lfn_entries(name, short):
    u = name.encode('utf-16-le')
    chars = [u[i:i + 2] for i in range(0, len(u), 2)]
    n = (len(chars) + 12) // 13
    chars += [b'\0\0'] + [b'\xff\xff'] * (n * 13)
    chars = chars[:n * 13]
    ck = lfn_checksum(short)
    out = []
    for seq in range(n, 0, -1):          # stored last piece first
        part = chars[(seq - 1) * 13:seq * 13]
        e = bytearray(32)
        e[0] = seq | (0x40 if seq == n else 0)
        e[1:11] = b''.join(part[0:5])
        e[11] = 0x0f
        e[13] = ck
        e[14:26] = b''.join(part[5:11])
        e[28:32] = b''.join(part[11:13])
        out.append(bytes(e))
    return out


def dos_time(t):
    lt = time.localtime(t)
    d = ((lt.tm_year - 1980) << 9) | (lt.tm_mon << 5) | lt.tm_mday
    tm = (lt.tm_hour << 11) | (lt.tm_min << 5) | (lt.tm_sec // 2)
    return tm, d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('img')
    ap.add_argument('files', nargs='*')
    ap.add_argument('--tree', help='copy this folder’s contents, including subfolders')
    output = ap.add_mutually_exclusive_group(required=True)
    output.add_argument('-o', '--out')
    output.add_argument('--write-image', action='store_true',
                        help='edit a fresh offline image in place')
    ap.add_argument('--dir', default='/Apps/Data/Importar')
    ap.add_argument('--part-block', type=int, default=63)
    ap.add_argument('--lba-offset', type=int, default=49216)
    a = ap.parse_args()
    if bool(a.files) == bool(a.tree):
        ap.error('supply file paths or one --tree folder')

    f = open(a.img, 'r+b' if a.write_image else 'rb')
    fat = Fat32(f, a.part_block)
    if fat.bps != BLK:
        sys.exit('expected 4 KB sectors, got %d' % fat.bps)
    bs = fat.read(0, 512)
    fatsz = struct.unpack_from('<I', bs, 36)[0]
    nfats = bs[16]
    totsec = struct.unpack_from('<I', bs, 32)[0]
    if a.write_image and fat.base + totsec * BLK > os.fstat(f.fileno()).st_size:
        sys.exit('FAT32 partition exceeds image size')
    nclus = (totsec - fat.data_off // fat.bps) // fat.spc + 2

    # the folder
    c = fat.root
    for p in [x for x in a.dir.split('/') if x]:
        for name, clus, size, attr in fat.entries(c):
            if name.lower() == p.lower() and attr & 0x10:
                c = clus
                break
        else:
            sys.exit('%s: %r not found' % (a.dir, p))
    # FAT, read lazily per 4 KB sector; changes collected here
    fatcache = {}

    def fat_sector(sec):
        if sec not in fatcache:
            fatcache[sec] = bytearray(fat.read(fat.fat_off + sec * BLK, BLK))
        return fatcache[sec]

    def fat_get(cl):
        s = fat_sector(cl * 4 // BLK)
        return struct.unpack_from('<I', s, cl * 4 % BLK)[0] & 0x0fffffff

    def fat_set(cl, v):
        s = fat_sector(cl * 4 // BLK)
        old = struct.unpack_from('<I', s, cl * 4 % BLK)[0]
        struct.pack_into('<I', s, cl * 4 % BLK, (old & 0xf0000000) | v)

    # free clusters from the end of the volume down
    def free_from_end():
        cl = nclus - 1
        while cl >= 2:
            if fat_get(cl) == 0:
                yield cl
            cl -= 1
    free = free_from_end()

    staged_data = None if a.write_image else tempfile.TemporaryFile()
    block_count = 0

    def write_block(off, data):
        nonlocal block_count
        if off < 0 or off + BLK > totsec * BLK or off % BLK or len(data) != BLK:
            sys.exit('FAT32 block exceeds partition bounds or is misaligned')
        pos = fat.base + off
        if a.write_image:
            f.seek(pos)
            f.write(data)
        else:
            lba = pos // BLK + a.lba_offset
            staged_data.write(struct.pack('<Q', lba) + data)
        block_count += 1

    tm, dt = dos_time(time.time())

    def allocate(size, name):
        needed = max(1, (size + fat.csize - 1) // fat.csize)
        chain = [cl for _, cl in zip(range(needed), free)]
        if len(chain) != needed:
            sys.exit('no room left for %s' % name)
        chain.reverse()
        for i, cl in enumerate(chain):
            fat_set(cl, chain[i + 1] if i + 1 < needed else 0x0fffffff)
        return chain

    def write_cluster(cl, data):
        for j in range(0, fat.csize, BLK):
            write_block(fat.coff(cl) + j, data[j:j + BLK])

    def short_entry(short, first, size, attr):
        e = bytearray(32)
        e[:11] = short
        e[11] = attr
        struct.pack_into('<7HI', e, 14, tm, dt, dt, first >> 16, tm, dt, first & 0xffff, size)
        return e

    def populate(cluster, items, parent=None):
        if parent is None:
            chain = fat.chain(cluster)
            directory = bytearray(b''.join(fat.read(fat.coff(cl), fat.csize) for cl in chain))
            existing = {name.casefold(): (first, attr) for name, first, _, attr in fat.entries(cluster)}
        else:
            chain = [cluster]
            directory = bytearray(fat.csize)
            directory[:32] = short_entry(b'.          ', cluster, 0, 0x10)
            directory[32:64] = short_entry(b'..         ', parent, 0, 0x10)
            existing = {}
        shorts = {bytes(directory[i:i + 11]) for i in range(0, len(directory), 32)}
        for filename, is_dir in items:
            name = os.path.basename(filename)
            if (len(name.encode('utf-16-le')) > 510 or name.rstrip(' .') != name or
                    any(ord(ch) < 32 or ch in '<>:"/\\|?*' for ch in name)):
                sys.exit('%s is not a valid FAT32 name' % name)
            key = name.casefold()
            if key in existing:
                first, attr = existing[key]
                if is_dir and attr & 0x10:
                    populate(first, scan(filename))
                else:
                    print('skip (already there): %s' % name)
                continue
            if is_dir:
                entries = allocate(0, name)
                populate(entries[0], scan(filename), 0 if cluster == fat.root else cluster)
                size = 0
            else:
                with open(filename, 'rb') as src:
                    size = os.fstat(src.fileno()).st_size
                    if size > 0xffffffff:
                        sys.exit('%s exceeds FAT32 file size' % name)
                    entries = allocate(size, name)
                    # Fixed replay can target a segment without guessing FAT LBAs.
                    if (a.write_image and name == os.getenv("NANO7_FAULT_SEGMENT")
                            and "/Data/ReadAlong/books/" in filename):
                        if entries[-1] - entries[0] + 1 != len(entries):
                            raise ValueError("fault segment must be contiguous")
                        first = (fat.base + fat.coff(entries[0])) // BLK
                        with open("segment.lba", "x") as out:
                            print(first, (size + BLK - 1) // BLK, file=out)
                    for i, cl in enumerate(entries):
                        amount = min(fat.csize, size - i * fat.csize)
                        chunk = src.read(amount)
                        if len(chunk) != amount:
                            sys.exit('%s shrank while staging' % name)
                        write_cluster(cl, chunk.ljust(fat.csize, b'\0'))
                    if src.read(1):
                        sys.exit('%s grew while staging' % name)

            ext = os.path.splitext(name)[1][1:].upper()
            ext = bytes(ord(ch) if ch in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' else 95
                        for ch in ext[:3]).ljust(3, b' ')
            for number in range(10000):
                short = b'NSIM%04d' % number + ext
                if short not in shorts:
                    break
            else:
                sys.exit('no short names left for %s' % name)
            shorts.add(short)

            attr = 0x10 if is_dir else 0x20
            records = lfn_entries(name, short)
            records.append(short_entry(short, entries[0], size, attr))
            available = 0
            for offset in range(0, len(directory), 32):
                available = available + 1 if directory[offset] in (0, 0xe5) else 0
                if available == len(records):
                    break
            else:
                more = allocate(0, 'directory')[0]
                fat_set(chain[-1], more)
                chain.append(more)
                offset = len(directory) + (len(records) - available - 1) * 32
                directory.extend(bytes(fat.csize))
            end_marker_used = directory[offset] == 0
            begin = offset - (len(records) - 1) * 32
            directory[begin:offset + 32] = b''.join(records)
            if end_marker_used and offset + 32 < len(directory):
                directory[offset + 32] = 0
            existing[key] = (entries[0], attr)
            print('add %s: %d bytes, cluster %d' % (filename, size, entries[0]))
        for index, cl in enumerate(chain):
            start = index * fat.csize
            write_cluster(cl, directory[start:start + fat.csize])

    def scan(folder):
        with os.scandir(folder) as entries:
            return sorted((entry.path, entry.is_dir(follow_symlinks=False)) for entry in entries
                          if (entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False))
                          and entry.name != '.DS_Store' and not entry.name.startswith('._'))

    populate(c, scan(a.tree) if a.tree else [(file, False) for file in a.files])
    for sec, data in fatcache.items():
        if bytes(data) != fat.read(fat.fat_off + sec * BLK, BLK):
            for k in range(nfats):
                write_block(fat.fat_off + (k * fatsz + sec) * BLK, bytes(data))
    f.close()

    if staged_data:
        with staged_data, open(a.out, 'wb') as o:
            o.write(b'N7PATCH1')
            staged_data.seek(0)
            shutil.copyfileobj(staged_data, o)
    print('%s: %d blocks' % (a.out or a.img, block_count))


if __name__ == '__main__':
    main()
