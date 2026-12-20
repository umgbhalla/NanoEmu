"""Session 2 report and redraw checks with no device access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from readalong import ROOT
from readalong_device import capture_keys, key_positions
from readalong_e21 import measure


def taps(ys):
    return "".join(f"RAKEYY   {slot:#010x} {y:#010x}\n" for slot, y in enumerate(ys))


PERF = "RAPERF   0x00220015 0x00950252\nRAPERF   0x00230014 0x00960280\n"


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

    def test_dent(self):
        data = PERF + "".join(f"RADENT   0x000{i}0001 0x000009a2\n" for i in range(1, 7))
        result = measure(data, "dent")
        self.assertTrue(result["passed"])
        self.assertEqual(result["min_lead_ms"], 594)
        self.assertEqual(result["total_us"], 6 * 2466)
        for bad in (data.replace("00030001", "00030002"), data.replace("00950252", "00950000"),
                    data + "RAUND 0x1 0x0\n", data + "RAUND 0x0 0x10000\n"):
            self.assertFalse(measure(bad, "dent")["passed"])
        with self.assertRaises(ValueError):
            measure("", "dent")

    def test_figures(self):
        data = PERF + "".join(f"RAFIG    0x0{i}000000 0x0\n" for i in (1, 2, 6, 3, 5))
        data += "RAFIGT   0x2 0x000401ef\nRAFIGT   0x2 0x000e01a7\n"
        self.assertTrue(measure(data, "figures")["passed"])
        self.assertFalse(measure(data.replace("01a7", "01ef"), "figures")["passed"])
        self.assertFalse(measure(data.replace("05000000", "04000000"), "figures")["passed"])


if __name__ == "__main__":
    unittest.main()
