#!/usr/bin/env python3
"""Cross a chapter, then seek repeatedly across a real 694-segment stream."""
import json
import re
import sys
import tempfile
from pathlib import Path
from readalong import APP, ROOT, main, discard_staging
from readalong_faults import opening
from readalong_trace import decode
from readalong_join import grade_join

BOOK = APP / "private/thinking-in-systems/package-stream"
TARGETS = [2, 0, 3, 1, 4, 2, 0, 1]


def steps():
    plan = opening() + [["wait", 30000], ["shot", "crossing.png"]]
    point = len(plan)
    plan += [["assert-trace", "^RACHHIT +0x00000001 "], ["tap", 185, 18, 160], ["wait", 600]]
    for i in TARGETS:
        plan += [["tap", 55, 64 + i*48, 180], ["wait", 560]]
    plan += [["tap", 185, 18, 180], ["wait", 3500], ["shot", "after.png"]]
    return plan, point


def verify(work, point):
    book = json.loads((BOOK / "manifest.json").read_text())
    targets = [book["chapters"][i]["start_ms"] for i in TARGETS]
    guest = next(work.glob("nano7-run-*"))
    before = decode((guest / f"ring-{point}.bin").read_bytes())[2]
    text = (work / "trace.txt").read_text()
    seeks = [int(x, 0) for x in re.findall(r"^RASEEK +(0x\w+)", text, re.M)]
    pos = [int(x, 0) for x in re.findall(r"^RAPOS +(0x\w+) 0x00000001", text.split("RASEEK")[-1], re.M)]
    join = grade_join(work, BOOK)
    checks = {
        "preloaded": bool(re.search(r"RACHPRE +0x00000001 .*RACHRDY +0x00000001 .*RACHHIT +0x00000001 ", before, re.S)),
        "uninterrupted": join["passed"],
        "targets": seeks == targets,
        "recovered": len(pos) >= 2 and targets[-1] <= pos[0] < pos[-1] <= targets[-1] + 6000,
        "errors_absent": not re.search(r"^(RAERR|RADEC|RAUND|RACHERR|RACHMISS) ", before + text, re.M),
    }
    result = dict(checks=checks, seeks=seeks, positions=pos, join=join)
    (work / "scale.json").write_text(json.dumps(result, indent=2))
    print(result)
    return all(checks.values())


if __name__ == "__main__":
    plan, point = steps()
    with tempfile.NamedTemporaryFile(dir=ROOT / "runs", mode="w") as f:
        json.dump(plan, f)
        f.flush()
        work = main([f.name, "--fixed", "--cache-book", "--package", str(BOOK), *sys.argv[1:]])
    discard_staging(work)
    raise SystemExit(not verify(work, point))
