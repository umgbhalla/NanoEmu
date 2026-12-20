"""Estimate clock and storage costs, then measure a fresh prediction."""
import hashlib
import json
import math
from pathlib import Path
import shutil
from statistics import median
import sys
from types import SimpleNamespace

from readalong import KIT, ROOT, discard_staging, launch, stage
from readalong_faults import opening
from readalong_perf import measurements, costs, compare


def check_trace(path):
    loops, reads, _ = measurements(path)
    if len(loops) < 3 or not reads or not median(t[2] for t in loops):
        raise ValueError("need at least three timed RAPERF windows and timed RASEG")
    if not any(row.startswith("RAEND ") for row in path.read_text().splitlines()):
        raise ValueError("missing RAEND, capture through EOF")
    return loops, reads


def fit(device, baseline):
    d, g = check_trace(device), check_trace(baseline)
    if compare(device, baseline)["status"] == "unmatched":
        raise ValueError("window counts or segment IDs differ, check app, book and start position")
    # Median max tick avoids fitting a single blocking seek or startup burst.
    scale = median(x[2] for x in d[0]) / median(x[2] for x in g[0])
    shift = min(5, max(0, round(2 + math.log2(scale))))
    ratios = [a[1] / b[1] for a, b in zip(d[1], g[1]) if a[1] and b[1]]
    if not ratios:
        raise ValueError("missing segment durations")
    read_us = min(100000, max(1, round(250 * median(ratios))))
    return dict(tick_ratio=scale, read_ratio=median(ratios), shift=shift,
                read_us=read_us, costs=costs(shift, read_us))


def play(out, cfg, name, shift, read_us):
    work = out.parent / (out.name + "-" + name)
    work.mkdir()
    args = SimpleNamespace(kit=KIT, repo=Path(cfg["repo"]), app=out / "ReadAlong.zip",
                           package=None, fixed=True, shift=shift, read_us=read_us, timeout=125,
                           qemu=ROOT / "emulator/vendor/qemu-9.1.2/build/qemu-system-arm")
    try:
        stage(args, work)
        launch(args, work, opening() + [["wait", 51500]])
        check_trace(work / "trace.txt")
        return work / "trace.txt"
    finally:
        discard_staging(work)


def main(out):
    cfg = json.loads((out / "request.json").read_text())
    device = out / "input.txt"
    shutil.copyfile(cfg["trace"], device)
    app = out / "ReadAlong.zip"
    shutil.copyfile(cfg["app"], app)
    try:
        baseline = play(out, cfg, "before", 2, 250)
        model = fit(device, baseline)
        report = dict(sha256=hashlib.sha256(app.read_bytes()).hexdigest(), model=model,
                      baseline=compare(device, baseline))
        pred = play(out, cfg, "after", model["shift"], model["read_us"])
        report["prediction"] = compare(device, pred)
        (out / "result.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
        return {"pass": 0, "fail": 1}.get(report["prediction"]["status"], 2)
    finally:
        app.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
