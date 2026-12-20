#!/usr/bin/env python3
"""Run fault cases in fresh guests, grouping compatible cases on one timeline."""
import argparse
import csv
import json
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

from readalong import APP, KIT, ROOT, TOOLS, discard_staging, launch, stage, validate
from readalong_trace import decode
from sfx_check import grade


def opening():
    smoke = json.loads((TOOLS / "readalong-smoke.json").read_text())
    return smoke[:smoke.index(["wait", 5000])]


def timeline(profile):
    steps = opening()
    checkpoints = []
    for case in profile["cases"]:
        for item in case["steps"]:
            if item[0] == "repeat":
                steps.extend(item[2] * item[1])
            else:
                steps.append(item)
        checkpoints.append((case, len(steps)))
        steps.append(["assert-trace", "^RAOPEN "])
    validate(steps)
    return steps, checkpoints


def check(work, checkpoints):
    from PIL import Image
    guest = next(work.glob("nano7-run-*"))
    log = (guest / "boot.err").read_text()
    with (work / "out.wav.csv").open() as f:
        audio = list(csv.DictReader(f))
    # The storage timeline must remain continuous throughout both faults.
    clean = None
    if any("continuous" in c["pass"] for c, _ in checkpoints):
        clean = not grade(work / "out.wav", min_ms=12000)["issues"]
    previous = 0
    results = {}
    for case, i in checkpoints:
        text = decode((guest / f"ring-{i}.bin").read_bytes())[2]
        pos = [int(n, 0) for n in re.findall(r"^RAPOS +(0x\w+) 0x00000001", text, re.M)]
        reports = re.findall(r"^\[nano7-fault\] lba=.*extra_us=(\d+) jitter_us=(\d+)", log, re.M)
        checks = {
            "continuous": lambda: clean and not re.search(r"^(RAUND|RADEC|RAERR) +", text, re.M),
            "read-delay": lambda: bool(reports) and all(int(a) > int(b) > 0 for a, b in reports),
            "playing": lambda: len(pos) >= 2 and pos[-1] > pos[0] and "RASTART " in text,
            "power-during-read": lambda: all(f"power={v} pending=1" in log for v in (1, 0)),
            "dark-then-awake": lambda: Image.open(guest / "dark.png").getbbox() is None and
                                    Image.open(guest / "awake.png").getbbox() is not None,
            "progress": lambda: bool(pos) and pos[-1] > previous and "RAERR " not in text,
            "tap-count": lambda: len(re.findall(r"\[nano7-touch\].* down at \(18[45], 32[56]\)", log)) == 12,
            "pair-count": lambda: all(log.count(f"pair fetched state={s}") == 6 for s in (3, 5)),
            "memory-refusal": lambda: bool(re.search(r"^RAERR +0x00000004 0x00040000", text, re.M))
                                      and not pos and "RASTART " not in text,
            "home": lambda: "button home pressed" in log and "XEXIT " in text,
            "voice-drained": lambda: len(audio) > 2 and audio[-2]["event"] == "empty"
                                     and audio[-1]["event"] == "exit" and "RAUNLD " in text,
        }
        results[case["name"]] = {rule: checks[rule]() for rule in case["pass"]}
        previous = pos[-1] if pos else 0
    return results


def run_profile(profile, app, repo, timeout=160):
    steps, checkpoints = timeline(profile)
    work = Path(tempfile.mkdtemp(prefix="ra-", dir=ROOT / "runs"))
    print("Profile", profile["name"], work, flush=True)
    args = SimpleNamespace(kit=KIT, repo=repo, app=app, package=None, fixed=True,
                           qemu=ROOT / "emulator/vendor/qemu-9.1.2/build/qemu-system-arm",
                           shift=2, read_us=250, timeout=timeout, **profile)
    try:
        stage(args, work)
        launch(args, work, steps)
        results = check(work, checkpoints)
        (work / "checks.json").write_text(json.dumps(results, indent=2))
        print(json.dumps(results), flush=True)
        return work, results
    finally:
        discard_staging(work)


def profiles():
    return json.loads((TOOLS / "readalong-faults.json").read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app", type=Path, default=APP / "dist/ReadAlong.zip")
    p.add_argument("--repo", type=Path, default=APP)
    p.add_argument("--profile", choices=[s["name"] for s in profiles()])
    args = p.parse_args()
    ok = True
    for profile in profiles():
        if not args.profile or args.profile == profile["name"]:
            _, result = run_profile(profile, args.app, args.repo)
            ok &= all(all(rules.values()) for rules in result.values())
    raise SystemExit(not ok)
