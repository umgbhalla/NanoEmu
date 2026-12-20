import tempfile
from pathlib import Path
import unittest

from readalong import validate
from readalong_calibrate import fit, interactive_values, score
from readalong_perf import SESSION_1, compare, costs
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

    def test_scheduler_fit(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, g = Path(tmp) / "device", Path(tmp) / "guest"
            trace = ("RAPERF 0x00640014 0x00100009\n" * 3 +
                     "RASEG 0x01000000 0x00140002\nRAEND 0x1 0x1\n")
            d.write_text(trace)
            g.write_text(trace.replace("00640014", "00640029"))
            model = fit(d, g)
            self.assertEqual(model["costs"], costs(**SESSION_1))
            self.assertEqual(model["scheduler_ms"], 1)
            self.assertEqual(model["costs"]["ns_per_instruction"], 4 * model["cpu_permille"] / 1000)
            g.write_text(trace + "RASEG 0x04000001 0x0\n")
            with self.assertRaises(ValueError):
                fit(d, g)

    def test_interactive_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace"
            trace = ("RAPERF 0x00640014 0x00100009\n" * 5 +
                     "RACHHIT 0x1 0x0\nRASEG 0x02000001 0x0054003b\nRASEG 0x02000002 0x006b004a\n")
            for tag, values in (("RASEEK", [19000, 80000, 76000, 76000]),
                                ("RAPAUS", [23923, 36666, 37656, 79278, 81178, 87805])):
                trace += "".join(f"{tag} {value:#x} 0x1\n" for value in values)
            path.write_text(trace)
            ref = interactive_values(path)
            path.write_text("RASEG 0x01000000 0x00ff001a\n" + trace)
            self.assertEqual(ref, interactive_values(path))
            for bad in (trace.replace("0x13880", "0x0"), trace.replace("02000002", "04000002"),
                        trace + "RAPERF 0x0 0x0\n"):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    interactive_values(path)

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
            self.assertGreater(score(dict(prediction=compare(a, b))),
                               score(dict(prediction=compare(a, a))))
            b.write_text(trace.replace("0064000a", "0079000a"))
            self.assertEqual(compare(a, b)["status"], "fail")


if __name__ == "__main__":
    unittest.main()
