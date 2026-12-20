#!/usr/bin/env python3
"""Grade one uninterrupted Nano7 SFX run. Source silence is not a gap."""
import argparse
import csv
import json
from pathlib import Path
import wave


def grade(path, min_ms=0, allow_end=False):
    with Path(str(path) + ".csv").open() as f:
        rows = list(csv.DictReader(f))
    if not rows or rows[0]["event"] != "take" or rows[-1]["event"] != "exit":
        raise ValueError("missing playback or incomplete timestamps")
    with wave.open(str(path)) as wav:
        frames = wav.getnframes()
        rate = wav.getframerate()
        if (rate, wav.getnchannels(), wav.getsampwidth()) != (44100, 2, 2):
            raise ValueError("expected 44100 Hz stereo s16")
        if frames != int(rows[-1]["frame"]) or path.stat().st_size != 44 + frames * 4:
            raise ValueError("truncated WAV or timestamp mismatch")
        origin = int(rows[0]["guest_ns"])
        issues = []
        last = 0
        for row in rows:
            start, size = int(row["frame"]), int(row["frames"])
            event = row["event"]
            if not last <= start <= frames or int(row["guest_ns"]) != origin + start * 10**9 // rate:
                raise ValueError("bad frame clock")
            last = start
            if event in ("padding", "gap"):
                wav.setpos(start)
                if any(wav.readframes(min(frames - start, size))):
                    raise ValueError("nonzero PCM in marked silence")
            if event in ("padding", "gap", "invalid", "replace") or (
                    event == "empty" and not (allow_end and start == frames)):
                issues.append(row)
        if int(rows[-1]["frames"]):
            issues.append("dropped bytes")
        if not frames or frames * 1000 < min_ms * rate:
            issues.append("short playback")
        return dict(frames=frames, duration_ms=round(frames * 1000 / rate, 3),
                    completed=sum(r["event"] == "complete" for r in rows), issues=issues)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("--min-ms", type=int, default=0)
    parser.add_argument("--allow-end", action="store_true", help="allow a final chain drain")
    args = parser.parse_args()
    result = grade(args.wav, args.min_ms, args.allow_end)
    print(json.dumps(result))
    raise SystemExit(bool(result["issues"]))
