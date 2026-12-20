"""Compile a fixed input timeline and check the observations after execution."""
import json
import re

from readalong_trace import decode

BUTTONS = ["home", "power", "play-pause", "volume-up", "volume-down"]


def schedule(steps):
    rows = []
    us = 0

    def emit(op, *args):
        rows.append((us, op, *args, *([0] * (5 - len(args)))))

    for index, (op, *a) in enumerate(steps):
        if op == "wait":
            us += a[0] * 1000
        elif op == "battery":
            emit("battery", a[0])
        elif op == "key":
            name = a[0]
            hold = a[1] if len(a) == 2 else 200
            button = BUTTONS.index("power" if name in ("sleep", "wake") else name)
            emit("key", button, 1)
            us += hold * 1000
            emit("key", button, 0)
            us += 500000 if name in ("sleep", "wake") else 50000
        elif op in ("tap", "swipe", "pinch"):
            pair = op == "pinch"
            if op == "tap":
                start = end = a[:2]
                duration = a[2] if len(a) == 3 else 200
            elif pair:
                start, end = [p[0] + p[1] for p in a[:2]]
                duration = a[2] if len(a) == 3 else 400
            else:
                start, end = a[:2], a[2:4]
                duration = a[4] if len(a) == 5 else 400
            kind = "pair" if pair else "touch"
            emit(kind, *start, 1)
            begin = us
            if op != "tap":
                n = max(2, round(duration / 25))
                for i in range(1, n + 1):
                    us = begin + duration * 1000 * i // n
                    emit(kind, *(round(x + (y - x) * i / n) for x, y in zip(start, end)), 2)
            us = begin + duration * 1000
            emit(kind, *end, 0)
        elif op == "shot":
            if not re.fullmatch(r"[\w-]+\.(png|ppm)", a[0]):
                raise ValueError("expected shot basename")
            emit("frame", index)
        elif op == "assert-trace":
            re.compile(a[0])
            emit("trace", index)
        else:
            raise ValueError(op)
    emit("trace", len(steps))
    emit("finish")
    return rows


def prepare(work, steps, env):
    rows = schedule(steps)
    file = work / "schedule.txt"
    file.write_text("".join(" ".join(map(str, row)) + "\n" for row in rows))
    env["NANO7_REPLAY"] = str(file.resolve())
    env["ICOUNT"] = env["ICOUNT"].replace("sleep=on", "sleep=off")


def collect(run, steps):
    log = (run / "boot.err").read_text()
    events = [s.split()[1:] for s in log.splitlines() if s.startswith("[nano7-replay] ")]
    expected = schedule(steps)
    if len(events) != len(expected):
        raise RuntimeError(f"incomplete guest replay ({len(events)}/{len(expected)})")
    for event, row in zip(events, expected):
        if [event[0], *event[2:]] != list(map(str, row)) or event[0] != event[1]:
            raise RuntimeError(f"replay deadline mismatch {event} vs {row}")
    ring = (run / f"ring-{len(steps)}.bin").read_bytes()
    decode(ring)
    (run / "trace-ring.bin").write_bytes(ring)
    for i, (op, *args) in enumerate(steps):
        if op == "assert-trace":
            lines = decode((run / f"ring-{i}.bin").read_bytes())[2]
            if not re.search(args[0], lines, re.M):
                raise ValueError(f"step {i}: trace mismatch {args[0]}")
        if op == "shot":
            from PIL import Image
            raw = run / f"frame-{i}.bgrx"
            image = Image.frombytes("RGB", (240, 432), raw.read_bytes(), "raw", "BGRX")
            image.save(run / args[0])
            raw.unlink()
    (run.parent / "replay.json").write_text(json.dumps(events, indent=2))
