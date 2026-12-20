"""Session failure paths confined to disposable fake directories."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from readalong_device import APPDIR, DATA, ROOT, identity, install, collect, MEMBERS, LANTERN


class DeviceKit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT / "runs")
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.vol = self.out / "fake"
        self.resident = self.vol / "Library/resident.hbapp"
        self.resident.parent.mkdir(parents=True)
        self.resident.write_bytes(b"test")
        self.old = self.vol / APPDIR / "app.hbapp"
        self.old.parent.mkdir(parents=True)
        self.old.write_bytes(b"OLD")
        (self.vol / DATA).mkdir(parents=True)
        self.fixture = self.out / "fixture"
        self.fixture.mkdir()
        self.ident = identity(self.vol, True)
        self.zip = self.out / "ReadAlong.zip"
        with zipfile.ZipFile(self.zip, "w") as z:
            for n in MEMBERS:
                z.writestr(APPDIR.name + "/" + n, b"HRL1-test")

    def update(self):
        install(self.vol, self.out, self.fixture, self.ident, True)

    def test_bad_zip(self):
        with zipfile.ZipFile(self.zip, "a") as z:
            z.writestr("../Library/resident.hbapp", "bad")
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.old.read_bytes(), b"OLD")
        self.assertEqual(self.resident.read_bytes(), b"test")

    def test_backup_failure(self):
        with patch("readalong_device.checked_copy", side_effect=OSError("no space")):
            with self.assertRaises(OSError):
                self.update()
        self.assertEqual(self.old.read_bytes(), b"OLD")

    def test_remount_mismatch(self):
        self.update()
        self.resident.write_bytes(b"other")
        with self.assertRaises(ValueError):
            collect(self.vol, self.out, self.ident, True)
        self.assertFalse((self.out / "state").exists())

    def test_stale_state(self):
        state = self.vol / DATA / "state"
        state.mkdir()
        (state / (LANTERN + ".pos")).write_text(LANTERN + "\nch02\n\n48692\n1000\n")
        self.update()
        self.assertFalse(collect(self.vol, self.out, self.ident, True))

    def test_symlink(self):
        (self.vol / DATA / "state").symlink_to(self.fixture)
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.old.read_bytes(), b"OLD")

    def test_rollback(self):
        rename = Path.rename

        def fail(stage, dest):
            if stage.name == ".readalong-stage":
                raise OSError("simulated rename failure")
            return rename(stage, dest)

        with patch.object(Path, "rename", fail):
            with self.assertRaises(OSError):
                self.update()
        self.assertEqual(self.old.read_bytes(), b"OLD")
        self.assertEqual((self.out / "backup" / APPDIR / "app.hbapp").read_bytes(), b"OLD")


if __name__ == "__main__":
    unittest.main()
