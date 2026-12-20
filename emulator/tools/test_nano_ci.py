import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from readalong import PATH, RESERVED, ROOT
from readalong_nano_ci import stage_app, timing
from readalong_perf import SESSION_1


class NanoCI(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT / "runs")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.kit = self.work / "kit"
        for name in ("Library", "iOS", "Data"):
            (self.kit / "nanoapps-disk/Files" / name).mkdir(parents=True)
        self.app = self.work / "input.zip"

    def package(self, *extra):
        with ZipFile(self.app, "w") as archive:
            for item in ("manifest.napp", "app.hbapp", "icon.bin"):
                archive.writestr("Probe.nanoapp/" + item, item)
            for item in extra:
                archive.writestr(item, "extra")

    def test_isolated_app_and_data(self):
        self.package("__MACOSX/Probe.nanoapp/._app.hbapp", "Probe.nanoapp/._meta")
        data = self.work / "overlay"
        data.mkdir()
        (data / "record").write_text("sample")
        self.assertEqual(stage_app(self.kit, self.app, self.work, data), "Probe.nanoapp")
        files = self.work / "Files"
        self.assertEqual((files / "Data/record").read_text(), "sample")
        self.assertEqual((files / PATH.lstrip("/")).read_bytes(), RESERVED)
        self.assertEqual(len(list((files / "Apps/Probe.nanoapp").iterdir())), 3)

    def test_ambiguous_bundle(self):
        self.package("Other.nanoapp/app.hbapp")
        with self.assertRaises(ValueError):
            stage_app(self.kit, self.app, self.work)

    def test_path_escape(self):
        self.package("Probe.nanoapp/../../other")
        with self.assertRaises(ValueError):
            stage_app(self.kit, self.app, self.work)

    def test_timing(self):
        self.assertEqual(timing(None), dict(shift=2, read_us=250))
        path = self.work / "result.json"
        path.write_text(json.dumps({"model": SESSION_1}))
        self.assertEqual(timing(path), timing("session-1"))
        path.write_text(json.dumps({"model": dict(SESSION_1, scheduler_ms=0)}))
        with self.assertRaises(ValueError):
            timing(path)


if __name__ == "__main__":
    unittest.main()
