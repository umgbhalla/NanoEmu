"""Negative controls for chapter transition evidence. No QEMU required."""
from pathlib import Path
import shutil
import tempfile
import unittest

from readalong import ROOT
from readalong_join import coverage, grade_join, RATE
from readalong_scale import BOOK


class Join(unittest.TestCase):
    def test_timeline(self):
        rows = [dict(frame=0, guest_ns=0, event="take", frames=RATE, descriptor="A"),
                dict(frame=RATE, guest_ns=10**9, event="complete", frames=0, descriptor="A")]
        self.assertTrue(coverage(rows, RATE))
        self.assertFalse(coverage(rows, RATE+1))
        for field, value in (("frame", RATE-1), ("descriptor", "B"),
                             ("guest_ns", 10**9+1), ("event", "gap")):
            self.assertFalse(coverage([rows[0], dict(rows[1], **{field: value})], RATE))

    def test_one_frame_corruption(self):
        import os
        if "RA_JOIN_WORK" not in os.environ:
            self.skipTest("set RA_JOIN_WORK to a completed scale run")
        src = Path(os.environ["RA_JOIN_WORK"])
        with tempfile.TemporaryDirectory(dir=ROOT / "runs") as tmp:
            work = Path(tmp)
            for name in ("out.wav", "out.wav.csv"):
                shutil.copyfile(src / name, work / name)
            result = grade_join(work, BOOK)
            self.assertTrue(result["passed"], result)
            with (work / "out.wav").open("r+b") as f:
                offset = 44 + result["join_frame"] * 4
                f.seek(offset)
                sample = f.read(1)
                f.seek(offset)
                f.write(bytes([sample[0] ^ 1]))
            failure = grade_join(work, BOOK)
            self.assertFalse(failure["passed"])
            self.assertIn("different=1 ", failure["pcm"])
            self.assertIn("first mismatch at " + str(result["join_frame"]), failure["pcm"])


if __name__ == "__main__":
    unittest.main()
