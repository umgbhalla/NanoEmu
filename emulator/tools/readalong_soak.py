#!/usr/bin/env python3
"""Run two hours of native ReadAlong engine time using the private stream."""
import csv
import json
from pathlib import Path
import subprocess
import tempfile
import time
from readalong import ROOT, APP, TOOLS

BOOK = APP / "private/thinking-in-systems/package-stream"


def main():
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
        subprocess.run([out / "soak"], cwd=BOOK, input="\n".join(lines)+"\n", stdout=output,
                       text=True, check=True, timeout=580)
    with (out / "samples.csv").open() as f:
        rows = list(csv.DictReader(f))
    print(len(rows), "samples", rows[-1], round(time.monotonic() - start, 2), "wall seconds")


if __name__ == "__main__":
    main()
