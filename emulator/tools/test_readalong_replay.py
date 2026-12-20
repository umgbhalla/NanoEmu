import tempfile
from pathlib import Path
import unittest

from readalong import validate
from readalong_calibrate import fit
from readalong_perf import compare, costs
from readalong_replay import schedule


class Replay(unittest.TestCase):
    def test_schedule(self):
        plan = schedule([["wait", 5], ["tap", 200, 1, 10],
                         ["swipe", 20, 30, 40, 50, 100],
                         ["pinch", [[10, 10], [20, 20]], [[5, 5], [25, 25]], 40]])
        self.assertEqual(plan[0], (5000, "touch", 200, 1, 1, 0, 0))
        self.assertEqual(plan[1][0], 15000)
        self.assertEqual(plan[-3], (155000, "pair", 5, 5, 25, 25, 0))
        self.assertEqual(plan[-1][1], "finish")
        self.assertEqual(sorted(plan, key=lambda r: r[0]), plan)

    def test_battery(self):
        steps = [["battery", 3620], ["wait", 2000], ["battery", 0]]
        validate(steps)
        rows = schedule(steps)
        self.assertEqual(rows[:2], [(0, "battery", 3620, 0, 0, 0, 0),
                                    (2000000, "battery", 0, 0, 0, 0, 0)])
        for mv in (1, 3449, 4201, False, "low"):
            with self.assertRaises(ValueError):
                validate([["battery", mv]])

    def test_costs(self):
        self.assertEqual(costs(2, 250)["fat_us_per_KiB"], 62.5)
        self.assertEqual(costs(3, 250)["lvgl_flush_ns_per_pixel"], 56)
        self.assertEqual(costs(3, 250)["vfp_decode_us_per_frame"],
                         2 * costs(2, 250)["vfp_decode_us_per_frame"])

    def test_fit(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, g = Path(tmp) / "device", Path(tmp) / "guest"
            trace = ("RAPERF 0x0064000a 0x00100009\n" * 3 +
                     "RASEG 0x01000000 0x00140002\nRAEND 0x1 0x1\n")
            g.write_text(trace)
            d.write_text(trace.replace("00100009", "00200009").replace("00140002", "00140006"))
            model = fit(d, g)
            self.assertEqual((model["shift"], model["read_us"]), (3, 750))
            d.write_text(trace.replace("01000000", "01000001"))
            with self.assertRaises(ValueError):
                fit(d, g)
            d.write_text(trace.split("RAEND")[0])
            with self.assertRaises(ValueError):
                fit(d, g)

    def test_calibration(self):
        trace = "RAPERF 0x0064000a 0x00100009\nRASEG 0x01000000 0x00140002\n"
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "device", Path(tmp) / "guest"
            a.write_text(trace)
            b.write_text("")
            self.assertEqual(compare(a, b)["status"], "unmeasured")
            b.write_text(trace.replace("0064000a", "0078000c"))
            self.assertEqual(compare(a, b)["status"], "pass")
            b.write_text(trace + "RAUND 0x00000001 0x00000000\n")
            self.assertEqual(compare(a, b)["status"], "fail")
            b.write_text(trace.replace("0064000a", "0079000a"))
            self.assertEqual(compare(a, b)["status"], "fail")


if __name__ == "__main__":
    unittest.main()
