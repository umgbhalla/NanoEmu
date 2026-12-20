#!/usr/bin/env python3
"""Require GPIO volume edges, PMU ADC sampling and ongoing narration."""
import json
import re
import sys
import tempfile
from readalong import ROOT, main, discard_staging
from readalong_faults import opening
from sfx_check import grade


def check(work):
    guest = next(work.glob("nano7-run-*"))
    log = (guest / "boot.err").read_text()
    trace = (work / "trace.txt").read_text()
    pos = [int(x, 0) for x in re.findall(r"^RAPOS +(0x\w+) 0x00000001", trace, re.M)]
    report = grade(work / "out.wav", min_ms=29500)
    checks = {
        "volume": all(f"button {button} {edge}" in log for button in ("volup", "voldown")
                      for edge in ("pressed", "released")),
        "low_battery_sampled": "battery ADC 3620 mV" in log,
        "progress": len(pos) >= 2 and pos[-1] > 29000 and pos[-1] > pos[0],
        "continuous": not report["issues"] and not re.search(r"^(RAUND|RADEC|RAERR) ", trace, re.M),
    }
    print(checks)
    (work / "events.json").write_text(json.dumps(checks, indent=2))
    return all(checks.values())


if __name__ == "__main__":
    plan = opening() + [
        ["wait", 3500], ["key", "volume-up"], ["wait", 250], ["key", "volume-down"],
        ["wait", 1000], ["battery", 3620], ["wait", 22500], ["shot", "low.png"],
        ["battery", 0], ["wait", 5000], ["shot", "restored.png"],
    ]
    with tempfile.NamedTemporaryFile(dir=ROOT / "runs", mode="w") as f:
        json.dump(plan, f)
        f.flush()
        work = main([f.name, "--fixed", *sys.argv[1:]])
    discard_staging(work)
    raise SystemExit(not check(work))
