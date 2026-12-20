import tempfile
import unittest
from pathlib import Path
from PIL import Image
from readalong_ui import compare


class Regions(unittest.TestCase):
    def test_strict_and_tolerant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "run"
            work.mkdir()
            image = Image.new("RGB", (240, 432))
            image.save(root / "a.png")
            regions = [["title", [0, 0, 240, 36], 0, 0], ["rest", [0, 36, 240, 432], 2, 1]]
            image.putpixel((0, 0), (0, 0, 1))
            image.putpixel((0, 40), (0, 3, 0))
            image.putpixel((0, 42), (2, 2, 2))
            image.save(work / "a.png")
            report = compare(root, work, "a.png", regions)
            self.assertFalse(report["title"]["passed"])
            self.assertTrue(report["rest"]["passed"])
            self.assertEqual(report["rest"]["changed"], 1)
            self.assertTrue((work / "diff-a.png").exists())
            with self.assertRaises(ValueError):
                compare(root, work, "a.png", regions[:1])


if __name__ == "__main__":
    unittest.main()
