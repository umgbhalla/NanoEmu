"""Estimate clock and storage costs, then measure a fresh prediction."""
import hashlib
import json
import math
import re
from pathlib import Path
import shutil
from statistics import median
import sys
from types import SimpleNamespace

from readalong import KIT, ROOT, discard_staging, launch, stage
from readalong_faults import opening
from readalong_perf import SESSION_1, measurements, costs, compare, compare_values


def check_trace(path):
    loops, reads, _ = measurements(path)
    if len(loops) < 3 or not reads or not median(t[2] for t in loops):
        raise ValueError("need at least three timed RAPERF windows and timed RASEG")
    text = path.read_text()
    if any(int(v, 16) >> 24 >= 4 for v in re.findall(r"^RASEG +(0x\w+)", text, re.M)):
        raise ValueError("failed or disabled prefetch")
    if not any(row.startswith("RAEND ") for row in text.splitlines()):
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
    # The stock 20 ms refill sleep takes 40 ms on the old 500 Hz clock.
    # A CPU shift alone cannot correct a scheduler tick mismatch.
    avg = [median(x[1] for x in trace[0]) for trace in (d, g)]
    model = dict(shift=shift, read_us=read_us, cpu_permille=1000, file_us=0, scheduler_ms=2)
    if 18 <= avg[0] <= 23 and 38 <= avg[1] <= 44:
        model = SESSION_1.copy()
    return dict(tick_ratio=scale, read_ratio=median(ratios), **model, costs=costs(**model))


def interactive_steps(steps):
    """Replay session 1 by reader controls, including the final four toggles."""
    toggle = ["tap", 53, 410, 180]
    steps += [["wait", 6250], ["shot", "first.png"], toggle, ["wait", 800],
              ["tap", 76, 130, 160], ["wait", 1250], toggle, ["wait", 17700],
              ["shot", "ch2.png"], ["assert-trace", "^RACHHIT "], toggle,
              ["wait", 650], toggle, ["wait", 1000], toggle, ["wait", 800]]
    for i in range(3):
        steps += [["tap", 189, 364, 180], ["wait", 550], ["shot", f"page{i}.png"]]
    steps += [["tap", 78, 245, 180], ["wait", 1300], ["tap", 78, 70, 180],
              ["wait", 1300], ["tap", 78, 70, 180], ["wait", 1100], toggle,
              ["wait", 3500], ["shot", "end.png"]]
    for delay in (1500, 1850, 1100, 5600, 500):
        steps += [toggle, ["wait", delay]]
    return steps


def interactive_values(path):
    # The device ring starts after the initial open. Require the same chapter,
    # seeks and pauses before comparing all timing windows and both prefetches.
    text = path.read_text()

    def events(tag):
        return [int(x, 16) for x in re.findall(rf"^{tag} +(0x\w+)", text, re.M)]

    pauses = events("RAPAUS")
    if (events("RASEEK") != [19000, 80000, 76000, 76000] or events("RACHHIT") != [1]
            or len(pauses) != 6 or any(abs(a - b) > 2000 for a, b in zip(
                pauses, (23923, 36666, 37656, 79278, 81178, 87805)))):
        raise ValueError("interactive session 1 needs matching seeks, pauses and chapter crossing")
    loops, reads, underruns = measurements(path)
    prefetch = [0x02000001, 0x02000002]
    if len(loops) != 5 or events("RASEG") not in (prefetch, [0x01000000] + prefetch):
        raise ValueError("expected five interactive windows and both completed prefetches")
    return loops, reads[-2:], underruns


def play(out, cfg, name, model, interactive=False):
    work = out.parent / (out.name + "-" + name)
    work.mkdir()
    args = SimpleNamespace(kit=KIT, repo=Path(cfg["repo"]), app=out / "ReadAlong.zip",
                           package=Path(cfg["book"]) if interactive else None,
                           cache_book=interactive, fixed=True, model=model,
                           shift=model["shift"], read_us=model["read_us"], timeout=125,
                           qemu=ROOT / "emulator/vendor/qemu-9.1.2/build/qemu-system-arm")
    steps = opening()
    if model.get("file_us"):
        # A cold launcher reads every installed app before it displays Home.
        steps[4] = ["wait", 10500]
    try:
        stage(args, work)
        if interactive:
            state = work / "Files/Data/ReadAlong/state/thinking-in-systems.pos"
            state.write_text("thinking-in-systems\nch01\nch01-d8afd867\n19000\n1\n")
            steps = interactive_steps(steps)
        else:
            steps.append(["wait", 51500])
        launch(args, work, steps)
        trace = work / "trace.txt"
        if not interactive:
            check_trace(trace)
        return trace
    finally:
        discard_staging(work)


def evaluate(out, cfg, name, model):
    pred = play(out, cfg, name, model)
    result = dict(name=name, model=model, prediction=compare(out / "input.txt", pred))
    if cfg.get("interactive"):
        trial = play(out, cfg, name + "-interactive", model, interactive=True)
        result["interactive"] = compare_values(interactive_values(out / "interactive.txt"),
                                               interactive_values(trial))
    return result


def score(result):
    # Prefer passing the E8 gate on both workloads, then minimize the worst
    # remaining relative error. Zero underruns must match exactly.
    errors = []
    misses = 0
    for key in ("prediction", "interactive"):
        if key not in result:
            continue
        comp = result[key]
        if comp["status"] not in ("pass", "fail") or not comp["within_20_pct"]["underruns"]:
            return (99, math.inf)
        misses += comp["status"] == "fail"
        errors.extend(abs(e) for e in comp["error_pct"].values() if e is not None)
    return misses, max(errors)


def main(out):
    cfg = json.loads((out / "request.json").read_text())
    device = out / "input.txt"
    shutil.copyfile(cfg["trace"], device)
    if cfg.get("interactive"):
        shutil.copyfile(cfg["interactive"], out / "interactive.txt")
        interactive_values(out / "interactive.txt")
    app = out / "ReadAlong.zip"
    shutil.copyfile(cfg["app"], app)
    try:
        baseline = play(out, cfg, "before", dict(shift=2, read_us=250))
        estimate = fit(device, baseline)
        report = dict(sha256=hashlib.sha256(app.read_bytes()).hexdigest(),
                      baseline=compare(device, baseline), trials=[])
        model = {k: v for k, v in estimate.items() if k in SESSION_1}
        best = evaluate(out, cfg, "after", model)
        report["trials"].append(best)
        for i in range(cfg.get("refine", 0)):
            if score(best)[1] <= 20:
                break
            field, delta = (("file_us", 150), ("read_us", 25),
                            ("cpu_permille", 25), ("file_us", -100))[i]
            candidate = best["model"].copy()
            candidate[field] += delta
            if not (0 <= candidate["file_us"] <= 10000 and candidate["read_us"] <= 100000):
                continue
            try:
                trial = evaluate(out, cfg, f"trial-{i}", candidate)
            except ValueError as exc:
                report["trials"].append(dict(model=candidate, rejected=str(exc)))
                continue
            report["trials"].append(trial)
            best = min((best, trial), key=score)
        report.update(best)
        report["model"] = dict(best["model"], costs=costs(**best["model"]))
        (out / "result.json").write_text(json.dumps(report, indent=2))
        print(json.dumps({k: v for k, v in report.items() if k != "trials"}, indent=2))
        return 2 if any(best[k]["status"] == "unmatched" for k in
                        ("prediction", "interactive") if k in best) else int(score(best)[0] != 0)
    finally:
        app.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
