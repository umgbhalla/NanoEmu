#!/usr/bin/env python3
"""Run two hours of native ReadAlong engine time using the private stream."""
import argparse
import csv
import json
from pathlib import Path
from statistics import linear_regression
import subprocess
import tempfile
import time
from readalong import ROOT, APP, TOOLS

BOOK = APP / "private/thinking-in-systems/package-stream"


def summarize(rows):
    if len(rows) < 2:
        raise ValueError("need at least two heap samples")
    times = [row["played_ms"] for row in rows]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("nonmonotonic sample times")
    sizes = [row["largest_free"] for row in rows]
    return dict(samples=len(rows), played_ms=times[-1], first_bytes=sizes[0],
                last_bytes=sizes[-1], low_bytes=min(sizes), high_bytes=max(sizes),
                net_bytes=sizes[-1]-sizes[0], flat=min(sizes) == max(sizes),
                bytes_per_hour=round(linear_regression(times, sizes).slope * 3600000, 4),
                max_drift_ms=max(r["max_drift_ms"] for r in rows),
                chapter_crossings=rows[-1]["chapter"]-1, prefetched=rows[-1]["segments"],
                underruns=max(r["underruns"] for r in rows),
                starves=max(r["starves"] for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="also play all 694 segments through EOF")
    args = parser.parse_args()
    start = time.monotonic()
    out = Path(tempfile.mkdtemp(dir=ROOT / "runs", prefix="ra-soak-"))
    print(out, flush=True)
    app = APP / "app"
    tests = app / "tests"
    cc = ["cc", "-O2", "-std=c11", "-ffp-contract=off", "-I", tests / "stubs",
          "-I", tests, "-I", app, "-I", APP / "third_party", "-I", APP / "core"]
    subprocess.run([*cc, "-DRA_HOST_TEST", "-include", tests / "host_hooks.h", "-c",
                    app / "ra_audio.c", app / "ra_audio_out.c"], cwd=out, check=True)
    subprocess.run([*cc, TOOLS / "readalong_soak.c", "ra_audio.o", "ra_audio_out.o",
                    app / "minimp3_impl.c", app / "ra_chapter.c", APP / "core/readalong.c",
                    "-o", "soak"], cwd=out, check=True)
    book = json.loads((BOOK / "manifest.json").read_text())
    s = book["audio"]["files"][0]["stream"]
    chapters = book["chapters"]
    if [s[k] for k in ("sample_rate", "frames_per_segment", "preroll_frames", "pattern", "dir")] != [
            22050, 1280, 4, "s%04d.mp3", "audio/seg"]:
        raise ValueError("unexpected stream layout")
    lines = [f'{s["total_frames"]} {s["segment_count"]} {s["duration_ms"]} {len(chapters)}']
    for c in chapters:
        lines.append(f'{c["start_ms"]} {c["end_ms"]} {c["text"]} {c["cues"]}')
    with (out / "samples.csv").open("w") as output:
        proc = subprocess.run([out / "soak"] + (["--full"] if args.full else []),
                              cwd=BOOK, input="\n".join(lines)+"\n", stdout=output,
                              text=True, timeout=580)
    with (out / "samples.csv").open() as f:
        rows = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(f)]
    # Include the first measurement at or beyond two hours, even on a full run.
    stop = next((i+1 for i, r in enumerate(rows) if r["played_ms"] >= 7200000), None)
    result = dict(engine="native S5", allocator="4 MiB first-fit", book=book["book"]["id"],
                  stream_segments=s["segment_count"], full=args.full, exit_code=proc.returncode,
                  two_hours=summarize(rows[:stop]) if stop else None,
                  total=summarize(rows) if len(rows) >= 2 else None,
                  wall_seconds=round(time.monotonic() - start, 3))
    result["passed"] = bool(proc.returncode == 0 and stop and result["total"]["flat"]
                            and result["wall_seconds"] < 600)
    (out / "trend.json").write_text(json.dumps(result, indent=2))
    with (out / "minutes.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(["minute", "min_largest_bytes", "max_largest_bytes", "samples"])
        minutes = {}
        for r in rows:
            minutes.setdefault(r["played_ms"] // 60000, []).append(r["largest_free"])
        for minute, values in minutes.items():
            writer.writerow([minute, min(values), max(values), len(values)])
    print(json.dumps(result))
    raise SystemExit(not result["passed"])


if __name__ == "__main__":
    main()
