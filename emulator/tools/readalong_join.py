"""Grade the first Thinking in Systems chapter join against the source PCM."""
import csv
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import wave

from readalong import APP, ROOT

RATE = 44100


def coverage(rows, stop):
    """Check the descriptor timeline up to the graded prefix, excluding later seeks."""
    origin = int(rows[0]["guest_ns"])
    cursor, active = 0, None
    for row in rows:
        at, size = int(row["frame"]), int(row["frames"])
        if int(row["guest_ns"]) != origin + at * 10**9 // RATE:
            return False
        if at != cursor:
            return False
        if row["event"] == "take" and not active and size > 0:
            active = row["descriptor"]
            cursor += size
        elif row["event"] == "complete" and active == row["descriptor"]:
            active = None
            if cursor >= stop:
                return True
        else:
            return False
    return False


def grade_join(work, book):
    manifest = json.loads((book / "manifest.json").read_text())
    first, second = manifest["chapters"][:2]
    join_ms = second["start_ms"]
    if first["end_ms"] != join_ms or first["audio_id"] != second["audio_id"]:
        raise ValueError("need contiguous chapters on the same track")
    join = join_ms * RATE // 1000
    # Round up to a complete MPEG2 frame at least one second past the join.
    data = (book / "audio/seg/s0000.mp3").read_bytes()
    frames, info = runpy.run_path(str(APP / "tools/stream_prep.py"))["parse_frames"](data)
    per = 2 * info["frame_samples"]
    n = (join + RATE + per - 1) // per
    if not 0 < n <= len(frames):
        raise ValueError("chapter boundary outside first segment")
    stop = n * per
    with (work / "out.wav.csv").open() as f:
        events = list(csv.DictReader(f))
    gaps = sum(max(0, min(stop, int(row["frame"]) + int(row["frames"])) -
                   max(join - RATE, int(row["frame"]))) for row in events
               if row["event"] in ("gap", "padding"))
    with tempfile.TemporaryDirectory(dir=ROOT / "runs") as tmp:
        tmp = Path(tmp)
        off, length = frames[n-1]
        (tmp / "prefix.mp3").write_bytes(data[:off+length])
        with wave.open(str(work / "out.wav")) as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, 2, 2):
                raise ValueError("unexpected output format")
            pcm = w.readframes(stop)
        with wave.open(str(tmp / "prefix.wav"), "wb") as w:
            w.setparams((2, 2, RATE, 0, "NONE", ""))
            w.writeframes(pcm)
        checker = tmp / "pcm-check"
        subprocess.run(["cc", "-O2", "-ffp-contract=off", "-Ithird_party", "tools/pcm_check.c",
                        "app/minimp3_impl.c", "-o", checker], cwd=APP, check=True, timeout=30)
        proc = subprocess.run([checker, "prefix.wav", "prefix.mp3"], cwd=tmp, timeout=15,
                              capture_output=True, text=True)
    timing = bool(events) and coverage(events, stop)
    result = dict(join_ms=join_ms, join_frame=join, checked_frames=stop, gap_frames=gaps,
                  timeline=timing, pcm=(proc.stdout + proc.stderr).strip(),
                  passed=timing and gaps == 0 and proc.returncode == 0)
    (work / "join.json").write_text(json.dumps(result, indent=2))
    return result
