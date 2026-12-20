"""Worker for nano-ci. Only one app is installed on the private disk."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile

from readalong import ROOT, PATH, RESERVED, discard_staging, launch, stage_bootstrap
from readalong_perf import SESSION_1
from readalong_ui import grade as panels
from sfx_check import grade as audio


def timing(source):
    if not source:
        return dict(shift=2, read_us=250)
    if source == "session-1":
        return SESSION_1.copy()
    report = json.loads(Path(source).read_text())
    if not isinstance(report, dict) or not isinstance(report.get("model"), dict):
        raise ValueError("expected a calibration report containing a model")
    raw = report["model"]
    bounds = dict(shift=(0, 5), read_us=(0, 100000), cpu_permille=(1000, 2000),
                  file_us=(0, 10000), scheduler_ms=(1, 2))
    model = {}
    for key, (lo, hi) in bounds.items():
        value = raw[key]
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"invalid calibration field {key}")
        model[key] = value
    return model


def stage_app(kit, app, work, data=None):
    files = work / "Files"
    base = kit / "nanoapps-disk/Files"
    for folder in ("Library", "Data", "iOS"):
        shutil.copytree(base / folder, files / folder)
    if data:
        shutil.copytree(data, files / "Data", dirs_exist_ok=True)
    apps = files / "Apps"
    with ZipFile(app) as archive:
        members = [item for item in archive.infolist()
                   if not item.filename.startswith("__MACOSX/") and not item.is_dir()
                   and not Path(item.filename).name.startswith("._")]
        bundles, seen = set(), set()
        for item in members:
            name = Path(item.filename)
            if (name.is_absolute() or ".." in name.parts or len(name.parts) < 2
                    or not name.parts[0].endswith(".nanoapp")):
                raise ValueError(f"expected one .nanoapp directory, got {name}")
            if str(name).casefold() in seen:
                raise ValueError(f"duplicate app file {name}")
            seen.add(str(name).casefold())
            bundles.add(name.parts[0])
        if len(bundles) != 1:
            raise ValueError("expected one .nanoapp bundle")
        archive.extractall(apps, members)
    bundle = apps / bundles.pop()
    for name in ("manifest.napp", "icon.bin", "app.hbapp"):
        if not (bundle / name).is_file():
            raise ValueError(f"missing {name}")
    slot = files / PATH.lstrip("/")
    slot.parent.mkdir(exist_ok=True, parents=True)
    with slot.open("xb") as stream:
        stream.write(RESERVED)
    return bundle.name


def startup(model):
    steps = [["wait", 2600], ["tap", 139, 110, 180], ["wait", 700], ["tap", 180, 50, 180],
             ["wait", 10500 if model.get("file_us") else 6500]]
    # With only one bundle the resident adds it just below Clock.
    steps += [["swipe", 210, 216, 25, 216, 350], ["wait", 850],
              ["tap", 64, 210, 180], ["wait", 1300], ["assert-trace", "^APPRELO "]]
    return steps


def main(work):
    start = time.monotonic()
    cfg = json.loads((work / "request.json").read_text())
    app, kit = Path(cfg["app"]), Path(cfg["kit"])
    checks = {}
    report = dict(checks=checks, model=cfg["model"])
    try:
        with app.open("rb") as source, (work / "input.zip").open("xb") as dest:
            shutil.copyfileobj(source, dest)
        app = work / "input.zip"
        with app.open("rb") as source:
            report["sha256"] = hashlib.file_digest(source, "sha256").hexdigest()
        stage_bootstrap(kit, work)
        shutil.copyfile(ROOT / "runs/retailos-working-v2/boot.cjs", work / "boot.cjs")
        report["bundle"] = stage_app(kit, app, work, cfg.get("data"))
        model = cfg["model"]
        opts = SimpleNamespace(fixed=True, kit=kit, ci_bootstrap=True, qemu=Path(cfg["qemu"]),
                               timeout=cfg["timeout"], shift=model["shift"],
                               read_us=model["read_us"], model=model)
        steps = startup(model) + cfg["steps"]
        (work / "steps.json").write_text(json.dumps(steps, indent=2))
        launch(opts, work, steps)
        checks["launch"] = True  # startup checks before the ring can wrap
        checks["replay"] = True
        if cfg.get("golden"):
            checks["panels"] = panels(Path(cfg["golden"]), work, cfg["steps"])
        if cfg.get("readalong_check"):
            from readalong_e21 import grade
            report["playback"] = grade(work, cfg["readalong_check"])
            checks["playback"] = report["playback"]["passed"]
        if cfg.get("audio_ms"):
            result = audio(work / "out.wav", min_ms=cfg["audio_ms"], allow_end=True)
            (work / "audio.json").write_text(json.dumps(result, indent=2))
            checks["audio"] = not result["issues"]
    except (BadZipFile, OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        checks["execution"] = False
    finally:
        (work / "input.zip").unlink(missing_ok=True)
        discard_staging(work)
    report["seconds"] = round(time.monotonic() - start, 3)
    report["passed"] = bool(checks) and all(checks.values())
    (work / "result.json").write_text(json.dumps(report, indent=2))
    print("PASS" if report["passed"] else "FAIL", json.dumps(report))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
