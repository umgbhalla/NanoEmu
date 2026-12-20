import unittest

from readalong_soak import summarize


class Trend(unittest.TestCase):
    def test_decline_and_recovery(self):
        rows = [dict(played_ms=i * 3600000, largest_free=n, chapter=1, segments=i,
                     max_drift_ms=0, underruns=0, starves=0)
                for i, n in enumerate([4096, 3840, 3584])]
        report = summarize(rows)
        self.assertEqual(report["bytes_per_hour"], -256)
        self.assertEqual(report["net_bytes"], -512)
        rows[2]["largest_free"] = 4096
        report = summarize(rows)
        self.assertEqual(report["bytes_per_hour"], 0)
        self.assertFalse(report["flat"])
        self.assertEqual(report["low_bytes"], 3840)
        with self.assertRaises(ValueError):
            summarize(rows[::-1])


if __name__ == "__main__":
    unittest.main()
