"""Session failure paths confined to disposable fake directories."""
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from readalong_device import SESSION_CHECKS, operator_results, wait_remount
from readalong_device import APPDIR, DATA, ROOT, identity, install, collect, MEMBERS, LANTERN, RESIDENT, sha, eject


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

    def test_appledouble_retry(self):
        book = self.vol / DATA / "books" / LANTERN
        for stage in (book.with_name(".lantern-stage"), self.old.parent.with_name(".readalong-stage")):
            stage.mkdir(parents=True)
            (stage / "._stale").write_bytes(b"metadata")
        (self.fixture / "manifest.json").write_bytes(b"book")
        (self.fixture / ".DS_Store").write_bytes(b"finder")
        (self.old.parent / "._app.hbapp").write_bytes(b"sidecar")
        copy = shutil.copyfile

        def fat_copy(src, dest):
            copy(src, dest)
            if self.vol in dest.parents:
                dest.with_name("._" + dest.name).write_bytes(b"generated")
            return dest

        with patch("readalong_device.shutil.copyfile", side_effect=fat_copy), \
             patch("shutil.copystat", side_effect=AssertionError("metadata copied")):
            self.update()
        self.assertEqual({p.name for p in self.old.parent.iterdir()}, MEMBERS)
        self.assertEqual([p.name for p in book.iterdir()], ["manifest.json"])
        self.assertEqual((book / "manifest.json").read_bytes(), b"book")
        self.assertEqual((self.out / "backup" / APPDIR / "app.hbapp").read_bytes(), b"OLD")

    def fake_eject(self, errors):
        info = plistlib.dumps(dict(MountPoint=str(self.vol), Internal=False, BusProtocol="USB",
                                    VolumeUUID="fake", ParentWholeDisk="disk42"))
        now = [0]
        commands = []

        def command(cmd, **kw):
            commands.append(cmd)
            if cmd == ["diskutil", "eject", self.vol] and errors:
                return subprocess.CompletedProcess(cmd, 1, "", errors.pop(0))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with patch("readalong_device.subprocess.check_output", return_value=info), \
             patch("readalong_device.subprocess.run", side_effect=command), \
             patch("readalong_device.identity", return_value=self.ident), \
             patch("readalong_device.time.monotonic", side_effect=lambda: sum(now)), \
             patch("readalong_device.time.sleep", side_effect=now.append):
            eject(self.vol, self.ident, self.out)
        return commands, sum(now)

    def test_spotlight_retry(self):
        commands, elapsed = self.fake_eject(["Unmount dissented by PID 385 mds"] * 2)
        self.assertEqual(elapsed, 3)
        self.assertEqual(commands, [["sync"]] + [["diskutil", "eject", self.vol]] * 3)

    def test_spotlight_force(self):
        commands, elapsed = self.fake_eject(["Unmount dissented by PID 385 mds"] * 20)
        self.assertEqual(elapsed, 45)
        self.assertEqual(commands[-3:], [["sync"], ["diskutil", "unmountDisk", "force", "disk42"],
                                        ["diskutil", "eject", "disk42"]])
        self.assertIn("forced unmount succeeded", (self.out / "eject.log").read_text())

    def test_early_return_then_remount(self):
        with patch.object(Path, "is_mount", side_effect=[False, False, True, True]), \
             patch("readalong_device.identity", side_effect=[FileNotFoundError(), self.ident]), \
             patch("readalong_device.time.sleep") as sleep:
            wait_remount(self.vol, self.ident)
            self.assertEqual(sleep.call_count, 3)

    def test_wrong_remount_and_timeout(self):
        with patch.object(Path, "is_mount", return_value=True), \
             patch("readalong_device.identity", return_value=("other", self.ident[1])):
            with self.assertRaisesRegex(ValueError, "different volume"):
                wait_remount(self.vol, self.ident)
        with patch.object(Path, "is_mount", return_value=False):
            with self.assertRaises(TimeoutError):
                wait_remount(self.vol, self.ident, timeout=0)

    def test_separate_gesture_results(self):
        replies = dict.fromkeys(SESSION_CHECKS, "y")
        replies.update(double="n", routing="n", figure="skip")
        with patch("builtins.input", side_effect=replies.values()):
            checks = operator_results(self.out)
        self.assertEqual(json.loads((self.out / "operator.json").read_text()), replies)
        self.assertFalse(checks["operator_double"])
        self.assertFalse(checks["operator_routing"])
        self.assertTrue(checks["operator_triple"])
        self.assertNotIn("operator_figure", checks)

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

    def test_resident_allowlist_and_exact_remount(self):
        stock = "c79da25880cecb0f39f0f7da395b9f8b00dc374fa4c3d9a56f9e26f4fefb2091"
        patched = "eea4c2d6e7cae78c6aab17e64686579ea2724575ee4c30b0cdc42127ad376cb8"
        self.assertEqual(RESIDENT, {stock: "stock-backup", patched: "patched"})
        info = plistlib.dumps(dict(MountPoint=str(self.vol), Internal=False,
                                    BusProtocol="USB", VolumeUUID="mock", FilesystemType="msdos"))
        def local_path(name):
            return self.vol.parent if name == "/Volumes" else Path(name)

        # Run the mount checks on a temporary tree. No disk or transport tools.
        with patch("readalong_device.sys.platform", "darwin"), \
             patch("readalong_device.Path", side_effect=local_path), \
             patch.object(Path, "is_mount", return_value=True), \
             patch("readalong_device.subprocess.check_output", return_value=info), \
             patch("readalong_device.sha", side_effect=lambda p: digest if p == self.resident else sha(p)):
            digest = "0" * 64
            with self.assertRaisesRegex(ValueError, "unknown resident"):
                identity(self.vol, False)
            digest = patched
            ident = identity(self.vol, False)
            self.assertEqual(ident, ("mock", patched))
            install(self.vol, self.out, self.fixture, ident, False)
            saved = json.loads((self.out / "backup/inventory.json").read_text())
            self.assertEqual(saved["resident_variant"], "patched")
            self.assertEqual(saved["resident_sha256"], patched)
            digest = stock
            self.assertEqual(identity(self.vol, False), ("mock", stock))
            with self.assertRaisesRegex(ValueError, "different volume or resident"):
                collect(self.vol, self.out, ident, False)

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
