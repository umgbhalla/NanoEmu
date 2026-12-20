#!/usr/bin/env python3
"""Run JSON steps on a disposable, headless ReadAlong guest."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from readalong_trace import PATH, RESERVED, decode, disk_ring

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "emulator/tools"
KIT = ROOT.parent / "NanoEmu/runs/retailos-working-v2"
APP = ROOT.parent / "ipod-readalong"


def prepare_book(package, work, repo, segment_frames=1280):
    manifest = json.loads((package / "manifest.json").read_text())
    book = manifest["book"]["id"]
    if not book or book in (".", "..") or Path(book).name != book:
        raise ValueError("invalid book id")
    audio = manifest["audio"]["files"][0]
    if "stream" not in audio:
        shutil.copytree(package, work / "book")
        package = work / "book"
        metadata = work / "stream.json"
        subprocess.run(["python3", repo / "tools/stream_prep.py", "--audio",
                        package / audio["file"], "--out-dir", package / "audio",
                        "--metadata-out", metadata, "--frames-per-segment",
                        str(segment_frames)], check=True)
        audio["stream"] = json.loads(metadata.read_text())
        (package / "manifest.json").write_text(json.dumps(manifest))
    return package, manifest


def stage_bootstrap(kit, work):
    for name in ("fixture.json", "reset.txt"):
        shutil.copyfile(kit / name, work / name)
    blob = work / "nanoapps-bootstrap"
    blob.mkdir()
    for name in ("meta.json", "disk_bootstrap.relocated.bin"):
        shutil.copyfile(kit / "nanoapps-bootstrap" / name, blob / name)


def stage(args, work):
    stage_bootstrap(args.kit, work)
    bootstrap = args.repo / "emulator-bootstrap"
    subprocess.run(["python3", bootstrap / "patch_boot.py", "--kit-boot",
                    ROOT / "runs/retailos-working-v2/boot.cjs", "--out", work / "boot.cjs"], check=True)
    package = args.package or args.repo / "fixture/dist/the-lantern-keeper"
    package, manifest = prepare_book(package, work, args.repo, getattr(args, "segment_frames", 1280))
    book = manifest["book"]["id"]
    if getattr(args, "cache_book", False):
        if args.package is None or package != args.package or getattr(args, "read_fault", None):
            raise ValueError("cache requires a presegmented package without sector faults")
        # Key the immutable book volume independently of the app/state overlay.
        key = hashlib.sha256()
        for source in [work / "fixture.json", work / "boot.cjs", TOOLS / "disk_import.py"]:
            key.update(source.read_bytes())
        for path in sorted(package.rglob("*")):
            if path.is_symlink():
                raise ValueError("book cache requires regular files")
            if path.is_file():
                st = path.stat()
                key.update(str((str(path.resolve()), st.st_ino, st.st_size, st.st_mtime_ns,
                                st.st_ctime_ns)).encode())
        args.book_base = ROOT / "runs" / ("ra-book-" + key.hexdigest() + ".raw")
        if not args.book_base.exists():
            dest = work / "book/Data/ReadAlong/books" / book
            shutil.copytree(package, dest)
        package = work / "metadata"
        package.mkdir()
        (package / "manifest.json").write_text(json.dumps(manifest))
    subprocess.run(["python3", bootstrap / "stage_demo.py", "--base-disk",
                    args.kit / "nanoapps-disk/Files", "--app", args.app or args.repo / "dist/ReadAlong.zip",
                    "--package", package, "--out", work / "Files", "--no-mock", "--no-autolaunch"], check=True)
    if getattr(args, "book_base", None):
        shutil.rmtree(work / "Files/Data/ReadAlong/books" / book)
    (work / "Files" / PATH.lstrip("/")).write_bytes(RESERVED)


def launch(args, work, steps):
    # Catch simultaneous invocations and callers outside the bus. Keep the
    # lock until the launcher has reaped QEMU, even on a failed assertion.
    with (ROOT / "runs/.readalong.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        commands = subprocess.check_output(["ps", "-axo", "comm"], text=True)
        if any(Path(cmd.strip()).name == "qemu-system-arm" for cmd in commands.splitlines()):
            raise RuntimeError("QEMU slot occupied")
        _launch(args, work, steps)


def _launch(args, work, steps):
    env = dict(os.environ, NANO7_FILES=str(work / "Files"), NANO7_RTC="snapshot",
               NANO7_SFX="1", NANO7_READ_US=str(args.read_us), HOST_AUDIO="0",
               SCREEN="none", NO_WEB="1", PCM="out.wav", MS="0",
               ICOUNT=f"shift={args.shift},sleep=on")
    for key in ("NANO7_HOLD_STANDBY", "NANOAPPS_BOOTSTRAP_DIR", "NANO7_FIXTURE",
                "BUTTONS", "RESET", "LEGACY_DISK", "WATCH", "PTS",
                "NANO7_READ_FAULT", "NANO7_FAULT_SEGMENT"):
        env.pop(key, None)
    env.pop("NANO7_CI_BOOTSTRAP", None)
    if getattr(args, "ci_bootstrap", False):
        env["NANO7_CI_BOOTSTRAP"] = "1"
    env.pop("NANO7_BOOK_BASE", None)
    if getattr(args, "book_base", None):
        env["NANO7_BOOK_BASE"] = str(args.book_base)
    env.pop("NANO7_HEAP_LIMIT", None)
    if getattr(args, "heap_limit", None) is not None:
        env["NANO7_HEAP_LIMIT"] = str(args.heap_limit)
    if getattr(args, "read_fault", None):
        fault = args.read_fault
        env["NANO7_FAULT_SEGMENT"] = "s%04d.mp3" % fault["segment"]
        env["NANO7_READ_FAULT"] = "%d,%d,%d" % (
            fault["extra_us"], fault["jitter_us"], int(fault["sleep"]))
    fixed = getattr(args, "fixed", False)
    for key in ("NANO7_REPLAY", "NANO7_CPU_PERMILLE", "NANO7_FILE_US", "NANO7_SCHED_1MS"):
        env.pop(key, None)
    if fixed:
        import readalong_replay
        from readalong_perf import costs
        model = getattr(args, "model", None) or dict(shift=args.shift, read_us=args.read_us)
        if model.get("scheduler_ms") == 1:
            env["NANO7_SCHED_1MS"] = "1"
        if model.get("file_us"):
            env["NANO7_FILE_US"] = str(model["file_us"])
        if model.get("cpu_permille"):
            env["NANO7_CPU_PERMILLE"] = str(model["cpu_permille"])
        (work / "costs.json").write_text(json.dumps(costs(**model), indent=2))
        readalong_replay.prepare(work, steps, env)
    cmd = ["node", "boot.cjs", args.qemu.resolve(), args.kit / "NanoInspector-39A10023-SDRAM-32MiB.bin",
           args.kit / "Firmware.MSE", args.kit / "bootrom-vrom.bin"]
    log = work / "boot.log"
    with log.open("w") as out:
        proc = subprocess.Popen(cmd, cwd=work, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            for _ in range(1200):
                run = next(work.glob("nano7-run-*"), None)
                if run and (run / "qmp.sock").is_socket() and "paused T05" in log.read_text():
                    break
                if proc.poll() is not None:
                    raise RuntimeError(f"boot failed, see {log}")
                time.sleep(.05)
            else:
                raise TimeoutError(log)
            print("Guest directory", run, flush=True)
            if fixed:
                proc.wait(timeout=args.timeout)
                readalong_replay.collect(run, steps)
            else:
                result = subprocess.run(["node", TOOLS / "readalong.cjs", run],
                                        input=json.dumps(steps), text=True, timeout=args.timeout)
                # The driver issued QMP quit. Let Node flush logs and observe
                # the guest exit before sending any fallback termination signal.
                proc.wait(timeout=15)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)
    ring = run / "trace-ring.bin"
    if ring.exists():
        # The stock resident only exports the previous boot. Mirror this run
        # to our reserved slot after the guest has closed its private image.
        image = run / "retail-disk.raw"
        disk_ring(image, capture=ring.read_bytes())
        data = disk_ring(image)
        if data != ring.read_bytes():
            raise RuntimeError("FAT readback mismatch")
        (work / "trace.txt").write_text(decode(data)[2])
    if not fixed:
        result.check_returncode()
    if proc.returncode:
        raise RuntimeError(f"launcher exit {proc.returncode}, see {log}")
    if not ring.exists():
        raise RuntimeError(f"no final trace, see {log}")


def discard_staging(work):
    """Drop only this invocation's disposable inputs after QEMU has exited."""
    if work.parent != ROOT / "runs" or not work.name.startswith("ra-") or work.is_symlink():
        raise ValueError("expected a private ReadAlong work directory")
    for name in ("book", "Files", "nanoapps-bootstrap"):
        if (work / name).is_dir():
            shutil.rmtree(work / name)
    for guest in work.glob("nano7-run-*"):
        if not guest.is_symlink():
            for name in ("prefix.bin", "iram-region.bin", "bootrom-vrom.bin", "retail-disk.raw"):
                (guest / name).unlink(missing_ok=True)


def validate(steps):
    """Reject incomplete steps before staging or booting."""
    def number(n):
        return type(n) is int and 0 <= n <= 2**31 - 1

    def point(p):
        return (isinstance(p, list) and len(p) == 2 and all(map(number, p))
                and p[0] < 240 and p[1] < 432)

    def pair(ps):
        return isinstance(ps, list) and len(ps) == 2 and all(map(point, ps))

    if not isinstance(steps, list) or not steps:
        raise ValueError("expected a nonempty JSON step array")
    for step in steps:
        if not isinstance(step, list) or not step:
            raise ValueError(f"invalid step {step!r}")
        op, *a = step
        if op in ("tap", "swipe", "pinch"):
            n = 4 if op == "swipe" else 2
            ok = len(a) in (n, n + 1) and (len(a) == n or number(a[-1]))
            if op == "pinch":
                ok = ok and all(map(pair, a[:2]))
            else:
                ok = ok and all(point(a[j:j+2]) for j in range(0, n, 2))
        elif op == "key":
            ok = (len(a) in (1, 2) and isinstance(a[0], str) and
                  (len(a) == 1 or (number(a[1]) and a[0] not in ("sleep", "wake"))))
        elif op == "battery":
            ok = len(a) == 1 and number(a[0]) and (a[0] == 0 or 3450 <= a[0] <= 4200)
        elif op == "wait":
            ok = len(a) == 1 and number(a[0])
        else:
            ok = op in ("assert-trace", "shot") and len(a) == 1 and isinstance(a[0], str) and a[0]
        if not ok:
            raise ValueError(f"invalid step {step!r}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--kit", type=Path, default=KIT)
    parser.add_argument("--repo", type=Path, default=APP)
    parser.add_argument("--app", type=Path)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--cache-book", action="store_true", help="clone the immutable book FAT image")
    parser.add_argument("--qemu", type=Path, default=ROOT / "emulator/vendor/qemu-9.1.2/build/qemu-system-arm")
    parser.add_argument("--fixed", action="store_true", help="schedule input on virtual deadlines")
    parser.add_argument("--session-1", action="store_true", help="fixed replay with the measured E13 cost table")
    parser.add_argument("--shift", type=int, choices=range(6), default=2)
    parser.add_argument("--read-us", type=int, default=250)
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args(argv)
    args.kit = args.kit.resolve()
    if args.session_1:
        from readalong_perf import SESSION_1
        args.fixed, args.model = True, SESSION_1
        args.shift, args.read_us = SESSION_1["shift"], SESSION_1["read_us"]
    if not 0 <= args.read_us <= 100000 or args.timeout <= 0:
        parser.error("invalid read cost or timeout")
    steps = json.loads(args.scenario.read_text())
    validate(steps)
    if not args.fixed and any(s[0] == "battery" for s in steps):
        parser.error("battery requires --fixed")
    work = Path(tempfile.mkdtemp(prefix="ra-", dir=ROOT / "runs"))
    print("Run", work, flush=True)
    stage(args, work)
    launch(args, work, steps)
    print("PASS", work, flush=True)
    return work


if __name__ == "__main__":
    main()
