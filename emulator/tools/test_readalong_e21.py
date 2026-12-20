"""Session 2 key-position checks with no device access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from readalong import ROOT
from readalong_device import capture_keys, key_positions


def taps(ys):
    return "".join(f"RAKEYY   {slot:#010x} {y:#010x}\n" for slot, y in enumerate(ys))


class E21(unittest.TestCase):
    def test_key_trace(self):
        with TemporaryDirectory(dir=ROOT / "runs") as tmp:
            work = Path(tmp)
            (work / "key-taps.txt").write_text(taps([10, 20, 30]) + taps([46, 120, 194]))
            with patch("builtins.input"), patch("readalong_device.live", return_value=(1, 106, 6)):
                self.assertEqual(capture_keys(work, 1, 103), 106)
                self.assertEqual(json.loads((work / "key-positions.json").read_text()),
                                 dict(volume_up=46, play_pause=120, volume_down=194))
                for boot, before in [(2, 103), (1, 104), (1, 106), (1, 99)]:
                    with self.assertRaises(ValueError):
                        capture_keys(work, boot, before)

    def test_key_order(self):
        for ys in ([1, 2], [20, 20, 90], [100, 90, 110], [20, 110, 432], [1, 2, 3, 4]):
            with self.assertRaises(ValueError):
                key_positions(taps(ys))


if __name__ == "__main__":
    unittest.main()
