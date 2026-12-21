"""Operator-run ReadAlong session. Dry runs use only a fresh local directory."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from readalong import APP, ROOT, TOOLS, prepare_book

SDK = APP.parent / "ipod-nano7-repos/nfzerox__NanoApps"
RESIDENT = {
    "c79da25880cecb0f39f0f7da395b9f8b00dc374fa4c3d9a56f9e26f4fefb2091": "stock-backup",
    "eea4c2d6e7cae78c6aab17e64686579ea2724575ee4c30b0cdc42127ad376cb8": "patched",
    "15fcecc6131a9469d6ddacbd1fdd6567206e39bf7c01822d702fd67d9e95e7c0": "platform-rc3-p2-p8",
}
APPDIR = Path("Apps/ReadAlong.nanoapp")
DATA = Path("Data/ReadAlong")
LANTERN = "the-lantern-keeper"
MEMBERS = {"manifest.napp", "app.hbapp", "icon.bin"}
SESSION_CHECKS = {
    "crossing": "Play Thinking in Systems from zero for 60 s. Listen across 25.86 s for gaps.",
    "pages": "Turn pages both ways. Tap a narrated sentence and check the seek.",
    "contents": "Swipe up from the bottom edge. Check Contents and choose a chapter.",
    "settings": "Swipe down from the top edge. Check Settings and return.",
    "figure": "Open a figure and pinch out and in if the fixture supports it.",
    "library": "Swipe right from the left edge. Library opens and narration continues.",
    "library_key": "In Library, pause and resume with the side key. Return via Now reading.",
    "single": "One Play/Pause click pauses. Another resumes. Check the feedback tile.",
    "double": "Two quick clicks advance one narrated sentence. Check the tile.",
    "triple": "Three quick clicks go back one sentence or restart it if over 2 s in. Check the tile.",
    "wake": "Sleep for 10 s and wake. Check progress and that ReadAlong stays visible.",
    "routing": "No stock Music or Now Playing on any Play/Pause gesture or at wake.",
    "stock": "Check stock hold, volume overlay and Home. After closing, the side key is stock again.",
}
CHECKLIST = "Session 2. Leave USB attached. Record each result separately.\n" + "\n".join(
    f"{i}. {text}" for i, text in enumerate(SESSION_CHECKS.values(), 1))


def operator_results(out):
    results = {}
    for key, prompt in SESSION_CHECKS.items():
        choices = ("y", "n", "skip") if key == "figure" else ("y", "n")
        while True:
            reply = input(f"{prompt} Passed? [{' / '.join(choices)}] ").strip().lower()
            if reply in choices:
                break
        results[key] = reply
        (out / "operator.json").write_text(json.dumps(results, indent=2))
    return {"operator_" + k: v == "y" for k, v in results.items() if v != "skip"}


def wait_remount(root, ident, timeout=120):
    """Wait for mount discovery. Reject a different mounted identity immediately."""
    deadline = time.monotonic() + timeout
    print(f"Waiting up to {timeout} s for {root} to remount.", flush=True)
    while True:
        if root.is_mount():
            try:
                current = identity(root, False)
            except (FileNotFoundError, subprocess.CalledProcessError):
                # Disk Arbitration can publish the mount before its files are visible.
                pass
            else:
                require(current == ident, "different volume or resident after remount")
                return
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"timed out waiting for {root} after {timeout} s")
        time.sleep(min(1, left))


def require(test, message):
    if not test:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sidecar(name):
    return name == ".DS_Store" or name.startswith("._")


def inventory(tree):
    require(tree.is_dir() and not tree.is_symlink(), f"invalid folder {tree}")
    files = {}
    for p in tree.rglob("*"):
        require(not p.is_symlink() and (p.is_file() or p.is_dir()), f"unsafe entry {p}")
        rel = p.relative_to(tree)
        if not any(sidecar(part) for part in rel.parts):
            files[str(rel)] = sha(p) if p.is_file() else None
    return files


def checked_copy(src, dest):
    expected = inventory(src)
    # copytree applies copystat to directories even with copyfile. On FAT
    # this creates AppleDouble records. Create bare directories instead.
    dest.mkdir(parents=True)
    for rel, digest in expected.items():
        target = dest / rel
        if digest is None:
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / rel, target)
    require(inventory(dest) == expected, f"copy mismatch {dest}")
    return expected


def clear_stage(stage):
    # Only the two disposable paths, after a verified backup. Never remove
    # .readalong-previous, which can be the only recoverable installed app.
    require(stage.name in (".lantern-stage", ".readalong-stage"), "unknown stage")
    if stage.exists():
        require(stage.is_dir() and not stage.is_symlink(), f"invalid stage {stage}")
        shutil.rmtree(stage)


def sweep(tree):
    for path in tree.rglob("*"):
        if sidecar(path.name) and path.is_file() and not path.is_symlink():
            path.unlink(missing_ok=True)


def identity(root, fake):
    require(root.is_absolute() and root == root.resolve(), "use the exact mount path")
    for rel in ["Apps", "Data", "Library", "Library/resident.hbapp",
                "Library/lasttrace.bin", DATA, APPDIR]:
        require(not (root / rel).is_symlink(), f"symlink at {rel}")
    if fake:
        return ("fake", sha(root / "Library/resident.hbapp"))
    require(sys.platform == "darwin" and root.parent == Path("/Volumes") and root.is_mount(),
            "expected an external macOS mount")
    info = plistlib.loads(subprocess.check_output(["diskutil", "info", "-plist", root]))
    require(info.get("MountPoint") == str(root) and info.get("Internal") is False and
            info.get("BusProtocol") == "USB" and info.get("VolumeUUID") and
            info.get("FilesystemType") == "msdos", "not an external USB FAT volume")
    resident = sha(root / "Library/resident.hbapp")
    require(resident in RESIDENT, "unknown resident hash, stopped before writing")
    return (info["VolumeUUID"], resident)


def unpack(archive, dest):
    dest.mkdir()
    with zipfile.ZipFile(archive) as z:
        names = {APPDIR.name + "/" + n for n in MEMBERS}
        require(len(z.infolist()) == len(names) and set(z.namelist()) == names,
                "unexpected app ZIP paths")
        for item in z.infolist():
            require(0 < item.file_size <= 8 << 20, "invalid app member size")
            (dest / Path(item.filename).name).write_bytes(z.read(item))
    require((dest / "app.hbapp").read_bytes()[:4] == b"HRL1", "bad app header")


def install(root, out, fixture, ident, fake):
    source = out / "new-app"
    unpack(out / "ReadAlong.zip", source)
    backup = out / "backup"
    backup.mkdir()
    snapshots = {}
    for rel in (Path("Apps"), DATA):
        if rel == DATA and not (root / rel).exists():
            continue
        snapshots[str(rel)] = checked_copy(root / rel, backup / rel)
    pos = root / DATA / "state" / (LANTERN + ".pos")
    snapshots["lantern_mtime_ns"] = pos.stat().st_mtime_ns if pos.exists() else None
    snapshots["resident_sha256"] = ident[1]
    snapshots["resident_variant"] = "fake" if fake else RESIDENT[ident[1]]
    (backup / "inventory.json").write_text(json.dumps(snapshots, indent=2))
    require(identity(root, fake) == ident, "volume changed during backup")
    data = root / DATA
    require(not (data / ".mock_clock").exists(), "remove demo clock before collecting evidence")
    target = data / "books" / LANTERN
    tmp = target.with_name(".lantern-stage")
    clear_stage(tmp)
    if target.exists():
        require(inventory(target) == inventory(fixture), "existing calibration book differs")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        checked_copy(fixture, tmp)
        tmp.rename(target)
    (data / "state").mkdir(exist_ok=True)
    dest = root / APPDIR
    stage, old = dest.with_name(".readalong-stage"), dest.with_name(".readalong-previous")
    require(not old.exists(), "unfinished update, inspect Apps before retry")
    clear_stage(stage)
    checked_copy(source, stage)
    if dest.exists():
        require(dest.is_dir(), "invalid previous app")
        dest.rename(old)
    try:
        stage.rename(dest)
        sweep(dest)
        sweep(target)
        require(inventory(dest) == inventory(source), "app readback mismatch")
        require(identity(root, fake) == ident, "resident or volume changed")
    except Exception:
        if dest.exists():
            dest.rename(stage)
        if old.exists():
            old.rename(dest)
        raise
    if old.exists():
        shutil.rmtree(old)
    print("Verified backup", backup, "and app", sha(out / "ReadAlong.zip"), flush=True)


def live(out, name):
    result = subprocess.run([sys.executable, APP / "tools/live_trace.py", SDK],
                            capture_output=True, text=True, timeout=30)
    (out / (name + ".log")).write_text(result.stderr)
    require(result.returncode == 0, "live capture failed, see " + name + ".log")
    m = re.search(r"boot=(\d+) entries=(\d+) retained=(\d+)", result.stderr)
    require(m is not None, "missing boot and record counts")
    (out / (name + ".txt")).write_text(result.stdout)
    return tuple(map(int, m.groups()))


def key_positions(text):
    """Report only the three fresh touch coordinates, in physical key order."""
    taps = [(int(a, 16), int(b, 16)) for a, b in re.findall(
        r"^RAKEYY +(0x[0-9a-f]+) +(0x[0-9a-f]+)$", text, re.M)]
    require([slot for slot, y in taps] == [0, 1, 2], "missing or repeated key-position tap")
    ys = [y for slot, y in taps]
    require(0 <= ys[0] < ys[1] < ys[2] < 432, "invalid key positions")
    return dict(zip(("volume_up", "play_pause", "volume_down"), ys))


def capture_keys(out, boot, before):
    input("Key position calibration. Tap the blue strip beside the centre of Volume +, "
          "Play/Pause and Volume - in order. When the reader returns, press Return. ")
    seq, end, kept = live(out, "key-taps")
    require(seq == boot and 0 < end - before <= kept, "stale or incomplete key capture")
    rows = (out / "key-taps.txt").read_text().splitlines()
    result = key_positions("\n".join(rows[-(end-before):]))
    (out / "key-positions.json").write_text(json.dumps(result, indent=2))
    print("Measured key positions in screen pixels", result, flush=True)
    return end


def collect(root, out, ident, fake):
    require(identity(root, fake) == ident, "different volume or resident after remount")
    require(inventory(root / APPDIR) == inventory(out / "new-app"), "installed app changed")
    # The disk file contains the previous boot. Archive only, never grade it.
    previous = root / "Library/lasttrace.bin"
    if previous.is_file():
        shutil.copyfile(previous, out / "previous-boot.bin")
    state = checked_copy(root / DATA / "state", out / "state")
    pos = LANTERN + ".pos"
    if pos not in state:
        return False
    backup = json.loads((out / "backup/inventory.json").read_text())
    if (backup.get(str(DATA), {}).get("state/" + pos) == state[pos] and
            backup["lantern_mtime_ns"] == (root / DATA / "state" / pos).stat().st_mtime_ns):
        return False
    lines = (out / "state" / pos).read_text().splitlines()
    return (len(lines) >= 5 and lines[0] == LANTERN and lines[3].isdigit() and
            lines[4].isdigit() and 0 <= int(lines[4]) <= 1000)


def eject(root, ident, out):
    """Allow Spotlight to release the volume before escalating an mds dissent."""
    def disk_id():
        info = plistlib.loads(subprocess.check_output(["diskutil", "info", "-plist", root]))
        disk = info.get("ParentWholeDisk") or info.get("DeviceIdentifier", "")
        match = re.fullmatch(r"(disk[0-9]+)(?:s[0-9]+)?", disk)
        require(match and info.get("MountPoint") == str(root) and
                info.get("VolumeUUID") == ident[0] and info.get("Internal") is False and
                info.get("BusProtocol") == "USB", "eject target changed")
        return match[1]

    def log(message):
        print(message, flush=True)
        with (out / "eject.log").open("a") as f:
            print(message, file=f)

    disk = disk_id()
    subprocess.run(["sync"], check=True)
    deadline = time.monotonic() + 45
    delay = 1
    attempt = 0
    while True:
        attempt += 1
        require(disk_id() == disk, "disk changed before eject")
        result = subprocess.run(["diskutil", "eject", root], capture_output=True, text=True)
        if result.returncode == 0:
            log(f"Normal eject succeeded on attempt {attempt} ({disk})")
            return
        reason = (result.stdout + result.stderr).strip()
        log(f"Eject attempt {attempt} failed ({disk}) {reason}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(delay, remaining))
        delay = min(delay * 2, 8)

    require(re.search(r"\bmds(?:_stores)?\b", reason, re.I),
            "eject blocked by something other than Spotlight, see eject.log")
    log(f"Spotlight still holds {disk} after 45 s. Syncing before forced unmount and eject.")
    subprocess.run(["sync"], check=True)
    require(identity(root, False) == ident and disk_id() == disk, "disk changed before unmount")
    subprocess.run(["diskutil", "unmountDisk", "force", disk], check=True)
    subprocess.run(["diskutil", "eject", disk], check=True)
    log(f"Eject after forced unmount succeeded ({disk})")


def session(args, out):
    fake = args.dry_run is not None
    root = out / "fake-volume" if fake else args.install
    if fake:
        (root / APPDIR).mkdir(parents=True)
        (root / APPDIR / "old").write_bytes(b"previous")
        (root / "Apps/Other.nanoapp").mkdir()
        (root / DATA / "state").mkdir(parents=True)
        (root / DATA / "state/other.pos").write_bytes(b"unrelated")
        (root / "Library").mkdir()
        (root / "Library/resident.hbapp").write_bytes(b"fake resident")
        (root / "Library/lasttrace.bin").write_bytes(b"stale")
    else:
        require(sys.stdin.isatty(), "human terminal required")
        require((SDK / "tools/macos/ipod_sg_raw").is_file(), "missing SDK reader")
    ident = identity(root, fake)
    shutil.copyfile(args.app, out / "ReadAlong.zip")
    fixture, manifest = prepare_book(APP / "fixture/dist" / LANTERN, out, APP)
    require(manifest["book"]["id"] == LANTERN, "wrong fixture")
    install(root, out, fixture, ident, fake)
    if not fake:
        eject(root, ident, out)
        input("Leave USB attached. At the Home screen press Return before launching ReadAlong. ")
        boot, count, _ = live(out, "before")
    print("Play The Lantern Keeper from zero to EOF (~49 s) without touching the controls.")
    if fake:
        shutil.copyfile(args.dry_run, out / "lantern.txt")
    else:
        input("At EOF press Return before tapping the screen, even if Key positions appears. ")
        seq, end, kept = live(out, "lantern")
        require(seq == boot and end > count, "stale or different boot")
        path = out / "lantern.txt"
        lines = path.read_text().splitlines()
        path.write_text("\n".join(lines[-min(kept, end-count):]) + "\n")
        ruler = "RAKEYCAL " in path.read_text()
        if ruler or args.key_positions:
            end = capture_keys(out, boot, end)
        else:
            print("Key position calibration unavailable in this build. No estimates recorded.")
    print(CHECKLIST)
    if fake:
        (root / DATA / "state" / (LANTERN + ".pos")).write_text(LANTERN+"\nch02\n\n48692\n1000\n")
        checks = {"backup": (out / "backup" / APPDIR / "old").read_bytes() == b"previous",
                  "preserved": (root / DATA / "state/other.pos").read_bytes() == b"unrelated"
                  and (root / "Apps/Other.nanoapp").is_dir()}
    else:
        input("After the checklist, leave USB attached and press Return to capture the live trace. ")
        checks = {}
        if ruler or args.key_positions:
            checks["key_positions"] = (out / "key-positions.json").is_file()
        seq2, end2, _ = live(out, "interactive")
        checks["fresh_interactive"] = seq2 == boot and end2 > end
        rows = (out / "interactive.txt").read_text().splitlines()
        active = "\n".join(rows[-max(1, end2-end):])
        checks["interactive_audio"] = bool(re.search(r"^RATICK ", active, re.M)) and not re.search(
            r"^(RAUND|RADEC|RAERR|RACHERR|RAHWERR) ", active, re.M)
        checks.update(operator_results(out))
        input("Now unplug and reconnect USB. Press Return to wait for remount. ")
        wait_remount(root, ident)
    checks["state"] = collect(root, out, ident, fake)
    trace = out / "lantern.txt"
    with (out / "trace.json").open("w") as f:
        checks["trace"] = subprocess.run([sys.executable, APP / "tools/trace_check.py", trace,
             "--require-hwpos", "--require-perf", "--json"], stdout=f).returncode == 0
    checks["complete"] = bool(re.search(r"^RAEND +0x0000be34 ", trace.read_text(), re.M))
    with (out / "calibration.log").open("w") as f:
        checks["calibration"] = subprocess.run([TOOLS / "readalong-calibrate", trace, "--app",
            out / "ReadAlong.zip"], stdout=f, stderr=subprocess.STDOUT).returncode == 0
    return checks


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", type=Path, metavar="EMULATOR_TRACE")
    mode.add_argument("--install", type=Path, metavar="MOUNT", help="operator only, updates the mounted app")
    p.add_argument("--app", type=Path, default=APP / "dist/ReadAlong.zip")
    p.add_argument("--key-positions", action="store_true",
                   help="require the session 2 key ruler after EOF")
    args = p.parse_args()
    if args.key_positions and args.dry_run:
        p.error("key positions require an interactive capture")
    out = Path(tempfile.mkdtemp(dir=ROOT / "runs", prefix="ra-session-"))
    print("Session", out, flush=True)
    try:
        checks = session(args, out)
    except (OSError, ValueError, EOFError, subprocess.SubprocessError, zipfile.BadZipFile,
            KeyboardInterrupt) as exc:
        print("Stopped", str(exc), file=sys.stderr)
        checks = {"completed": False}
    mode = "DRY RUN" if args.dry_run else "DEVICE"
    passed = all(checks.values())
    report = dict(mode=mode, passed=passed, checks=checks)
    positions = out / "key-positions.json"
    if positions.is_file():
        report["key_y_px"] = json.loads(positions.read_text())
    (out / "verdict.json").write_text(json.dumps(report, indent=2))
    print(mode, "PASS" if passed else "FAIL", checks, out)
    return int(not passed)
