#!/usr/bin/env python3
"""Report instruction and I/O costs. Compare matched device and guest S3 traces."""
import argparse
import json
import re
from pathlib import Path


def costs(shift, read_us):
    # G8: median dynamic instructions, eight sampled Lantern frames.
    # flush_cb (Thumb -Os): cmp/bge/ldr/add/orr/str/b per pixel.
    ns = 1 << shift
    return {"ns_per_instruction": ns, "fat_us_per_KiB": read_us / 4,
            "lvgl_flush_ns_per_pixel": ns * 7,
            "thumb_decode_us_per_frame": ns * 1977034 / 1000,
            "vfp_decode_us_per_frame": ns * 177904.5 / 1000}


def measurements(path):
    loops, reads, underruns = [], [], []
    for tag, a, b in re.findall(r"^(RAPERF|RASEG|RAUND)\s+(0x\w+)\s+(0x\w+)",
                                path.read_text(), re.M):
        a, b = int(a, 0), int(b, 0)
        if tag == "RAPERF":
            loops.append((a >> 16, a & 65535, (b >> 16) / 10))
        elif tag == "RASEG" and a >> 24 < 4:
            reads.append((a, b & 65535, (b >> 16) / 10))
        elif tag == "RAUND":
            underruns.append(a)
    return loops, reads, underruns


def compare(device, guest):
    reference, trial = measurements(device), measurements(guest)
    if not all(reference[:2]) or not all(trial[:2]):
        return {"status": "unmeasured", "reason": "both traces need RAPERF and RASEG"}
    if (len(reference[0]) != len(trial[0]) or
            [r[0] for r in reference[1]] != [r[0] for r in trial[1]]):
        return {"status": "unmatched", "reason": "different window counts or segment events"}

    def stats(values):
        loops, reads, underruns = values
        return dict(max_loop_ms=max(x[0] for x in loops),
                    avg_loop_ms=sum(x[1] for x in loops) / len(loops),
                    max_tick_ms=max(x[2] for x in loops),
                    segment_total_ms=sum(x[1] for x in reads),
                    max_read_ms=max(x[2] for x in reads),
                    underruns=max(underruns, default=0))

    d, g = stats(reference), stats(trial)
    # An observed zero needs an exact match. Never divide by it.
    error = {k: round((g[k] / d[k] - 1) * 100, 3) if d[k] else None for k in d}
    matched = {k: abs(g[k] - d[k]) <= d[k] * .2 for k in d}
    passed = all(matched[k] for k in ("max_loop_ms", "avg_loop_ms", "underruns"))
    return dict(status="pass" if passed else "fail", device=d, guest=g,
                error_pct=error, within_20_pct=matched)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shift", type=int, default=2, choices=range(6))
    parser.add_argument("--read-us", type=int, default=250)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("DEVICE", "GUEST"))
    args = parser.parse_args()
    data = {"costs": costs(args.shift, args.read_us)}
    if args.compare:
        data.update(compare(*args.compare))
    print(json.dumps(data, indent=2))
    raise SystemExit({"pass": 0, "fail": 1}.get(data.get("status"), 2) if args.compare else 0)
