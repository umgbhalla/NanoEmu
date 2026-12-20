"""Firmware-free regression tests. Build emulator/build.sh first."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import wave

from readalong import validate
from readalong_trace import decode, find_ring
from sfx_check import grade

ROOT = Path(__file__).resolve().parents[2]
QEMU = ROOT / 'emulator/vendor/qemu-9.1.2/build/qemu-system-arm'


class ReadAlong(unittest.TestCase):
    def test_steps(self):
        validate([["tap", 239, 431], ["key", "sleep"], ["assert-trace", "^RASTART "]])
        for bad in [["wait", -1], ["tap", 240, 0], ["pinch", [], []], ["assert-trace"]]:
            with self.assertRaises(ValueError):
                validate([bad])

    def test_ring(self):
        slots = [struct.pack('<8sII', b'RAPOS   ', i or 256, 1) for i in range(256)]
        ring = struct.pack('<4I', 0x48425452, 1, 257, 7) + b''.join(slots)
        seq, count, text = decode(find_ring(b'RTBH' + bytes(30) + ring))
        self.assertEqual((seq, count), (7, 257))
        self.assertEqual(text.splitlines()[0], 'RAPOS    0x00000001 0x00000001')
        self.assertEqual(text.splitlines()[-1], 'RAPOS    0x00000100 0x00000001')
        with self.assertRaises(ValueError):
            decode(ring[:-1])

    def test_chain(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'runs') as work:
            wav = Path(work) / 'voice.wav'
            with (Path(work) / 'test.raw').open('wb') as image:
                image.truncate(0xc083 * 4096)
            with subprocess.Popen([QEMU, '-M', 'nano7,audio-out=voice.wav,retail-disk=test.raw',
                                   '-display', 'none', '-accel', 'qtest', '-qtest', 'stdio',
                                   '-qtest-log', '/dev/null', '-serial', 'none', '-monitor', 'none',
                                   '-nic', 'none'], cwd=work, env=dict(os.environ, NANO7_SFX='1', NANO7_READ_US='250'),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
                def command(line):
                    print(line, file=proc.stdin, flush=True)
                    answer = proc.stdout.readline().split()
                    self.assertEqual(answer[0], 'OK')
                    return int(answer[1], 0) if len(answer) > 1 else None

                def write(a, v):
                    command(f'writel {a:#x} {v:#x}')

                def read(a):
                    return command(f'readl {a:#x}')

                def step(ms):
                    command(f'clock_step {ms * 1000000}')

                a, b, mailbox = 0x09100000, 0x09101000, 0x3ca00ff0
                first, second = 0x1234fedc, 0x7010c030
                try:
                    for d, value in [(a, first), (b, second)]:
                        for off, val in [(4, d+256), (12, 441*4), (20, 22050),
                                         (24, 2), (28, 16), (36, 32767), (80, 256)]:
                            write(d+off, val)
                        command(f'write {d+256:#x} {441*4} 0x' + struct.pack('<I', value).hex()*441)
                    write(mailbox, a)
                    self.assertEqual(read(mailbox), 1)
                    voice = read(a+0x48)
                    self.assertEqual(read(a+0x40), 441)
                    # Four sectors cost 1 ms, while the voice keeps playing.
                    disk = 0x38a00f00
                    write(disk+4, 0xc07f)
                    write(disk+8, 4)
                    write(disk+12, 0x09200000)
                    write(disk, 2)
                    command("clock_step 999999")
                    self.assertEqual(read(disk), 2)
                    command("clock_step 1")
                    self.assertEqual(read(disk), 0)
                    step(9)
                    self.assertEqual(read(voice+0x50), 221)
                    self.assertEqual(read(0x3c700484), read(0x3c700084))
                    self.assertEqual(read(0x3c700484), 10000)
                    write(a+0x54, b)  # late link must be seen at completion
                    step(10)
                    self.assertEqual(read(a+0x64), 0)
                    self.assertEqual(read(b+0x64), 1)
                    self.assertEqual(read(voice+0x78), b)
                    step(20)
                    self.assertEqual(read(b+0x64), 0)
                    self.assertEqual(read(0x3ca0003c), 1 << 15)
                    write(0x3ca0003c, 1 << 15)
                    self.assertEqual(read(0x3ca0003c), 0)
                    step(100)  # deliberately miss the refill deadline
                    write(b+0x34, 10)
                    write(mailbox, b)
                    step(25)
                    self.assertEqual(read(voice+0x48), 221)
                    step(5)
                    # An odd source count also checks the last halfword.
                    write(b+0x34, 0)
                    write(b+12, 441*2)
                    write(b+20, 44100)
                    write(b+24, 1)
                    write(mailbox, b)
                    self.assertEqual(read(b+0x40), 441)
                    step(5)
                    self.assertEqual(read(voice+0x50), 221)
                    step(5)
                    self.assertEqual(read(b+0x64), 0)
                finally:
                    proc.terminate()
                    proc.wait(timeout=10)
            with wave.open(str(wav)) as stream:
                pcm = stream.readframes(stream.getnframes())
            self.assertEqual(pcm, struct.pack('<I', first)*882 + struct.pack('<I', second)*882 +
                             bytes(4410*4) + struct.pack('<I', second)*882 + bytes(441*4) +
                             struct.pack('<II', 0xc030c030, 0x70107010)*220 +
                             struct.pack('<I', 0xc030c030))
            result = grade(wav, allow_end=True)
            self.assertEqual([r['event'] for r in result['issues']], ['empty', 'gap', 'padding', 'empty'])


if __name__ == '__main__':
    unittest.main()
