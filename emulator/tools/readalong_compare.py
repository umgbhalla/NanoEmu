#!/usr/bin/env python3
"""Compare common launch markers and RAPOS cadence. No inferred wall time."""
import argparse
import json
from pathlib import Path
from statistics import median


def positions(path):
    result = []
    block = None
    for line in path.read_text().splitlines():
        fields = line.split()
        if fields[:1] == ["RAHWPOS"]:
            block = int(fields[2], 0)
        if fields[:1] == ["RAPOS"] and int(fields[2], 0):
            result.append(int(fields[1], 0))
    if not block or len(result) < 3:
        raise ValueError(f"{path}: missing RAHWPOS or insufficient playing samples")
    return block, result


def metrics(pos):
    delta = [b - a for a, b in zip(pos, pos[1:])]
    return dict(samples=len(pos), span_ms=pos[-1] - pos[0],
                median_step_ms=median(delta), max_step_ms=max(delta),
                nonadvancing=sum(d <= 0 for d in delta))


def compare(device, guest):
    db, reference = positions(device)
    gb, trial = positions(guest)
    n = min(len(reference), len(trial))
    dm, gm = metrics(reference[:n]), metrics(trial[:n])
    if dm["span_ms"] <= 0:
        raise ValueError("device reference does not advance")
    return dict(device_block=db, guest_block=gb, device=dm, guest=gm,
                span_error_pct=round(100 * (gm["span_ms"] / dm["span_ms"] - 1), 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device", type=Path)
    parser.add_argument("guest", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.device, args.guest), indent=2))
