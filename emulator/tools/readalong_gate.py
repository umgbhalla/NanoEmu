"""Worker for readalong-gate. All output stays under this checkout's runs/."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

from readalong import KIT, ROOT, discard_staging, launch, stage
from readalong_faults import opening, profiles, run_profile
from sfx_check import grade


def audio_gate(out, repo, app, timeout):
    work = out.parent / (out.name + "-audio")
    work.mkdir()
    args = SimpleNamespace(kit=KIT, repo=repo, app=app, package=None, fixed=True,
                           qemu=ROOT / "emulator/vendor/qemu-9.1.2/build/qemu-system-arm",
                           shift=2, read_us=250, timeout=timeout)
    try:
        stage(args, work)
        launch(args, work, opening() + [["wait", 51500], ["shot", "end.png"]])
        wav = work / "out.wav"
        report = grade(wav, min_ms=48692, allow_end=True)
        (out / "wav.json").write_text(json.dumps(report, indent=2))
        trace = subprocess.run([sys.executable, repo / "tools/trace_check.py",
                                work / "trace.txt", "--require-hwpos", "--json"],
                               capture_output=True, text=True, timeout=10)
        (out / "trace.json").write_text(trace.stdout)
        if trace.stderr:
            print(trace.stderr)
        checker = out / "pcm-check"
        subprocess.run(["cc", "-O2", "-ffp-contract=off", "-Ithird_party", "tools/pcm_check.c",
                        "app/minimp3_impl.c", "-o", checker], cwd=repo, check=True, timeout=20)
        segments = sorted((work / "Files/Data/ReadAlong/books").glob("*/audio/seg/s*.mp3"))
        pcm = subprocess.run([checker, wav, *segments], capture_output=True, text=True, timeout=15)
        (out / "pcm.txt").write_text(pcm.stdout + pcm.stderr)
        checker.unlink()
        print("WAV", report["frames"], "frames,", len(report["issues"]), "issues")
        print(pcm.stdout, pcm.stderr)
        return {"wav": not report["issues"], "trace_check": trace.returncode == 0,
                "pcm_order": pcm.returncode == 0, "eof": "RAEND " in (work / "trace.txt").read_text()}
    finally:
        discard_staging(work)


def main(out):
    start = time.monotonic()
    config = json.loads((out / "request.json").read_text())
    repo, app = Path(config["repo"]), out / "ReadAlong.zip"
    shutil.copyfile(config["app"], app)
    digest = hashlib.sha256(app.read_bytes()).hexdigest()
    results = {"sha256": digest, "checks": {}, "evidence": {}}
    print("Testing", digest)
    try:
        for profile in [*profiles(), {"name": "audio"}]:
            name = profile["name"]
            remaining = int(265 - (time.monotonic() - start))
            if remaining <= 0:
                results["checks"]["timeout"] = False
                break
            try:
                if name == "audio":
                    results["checks"].update(audio_gate(out, repo, app, remaining))
                    results["evidence"][name] = str(out) + "-audio"
                else:
                    work, cases = run_profile(profile, app, repo, remaining)
                    results["evidence"][name] = str(work)
                    results["checks"].update({k: all(v.values()) for k, v in cases.items()})
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                results["checks"][name] = False
                print("FAIL", name, error)
            (out / "result.json").write_text(json.dumps(results, indent=2))
    finally:
        app.unlink(missing_ok=True)
    results["seconds"] = round(time.monotonic() - start, 2)
    passed = all(results["checks"].values()) and len(results["checks"]) == 10
    results["passed"] = passed
    (out / "result.json").write_text(json.dumps(results, indent=2))
    print("PASS" if passed else "FAIL", json.dumps(results["checks"]), results["seconds"], "s")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
