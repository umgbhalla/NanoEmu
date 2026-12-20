#!/usr/bin/env python3
"""Compare a fixed replay to reviewed, versioned 240x432 PNGs."""
import argparse
import json
from pathlib import Path
from PIL import Image, ImageChops
from readalong import TOOLS, main, discard_staging


def compare(golden, guest, name, regions):
    expected = Image.open(golden / name).convert("RGB")
    actual = Image.open(guest / name).convert("RGB")
    if expected.size != (240, 432) or actual.size != expected.size:
        raise ValueError(f"invalid panel size for {name}")
    delta = ImageChops.difference(expected, actual)
    r, g, b = delta.split()
    peak = ImageChops.lighter(r, ImageChops.lighter(g, b))
    mask = Image.new("L", expected.size)
    result = {}
    for key, box, threshold, budget in regions:
        x, y, right, bottom = box
        if not (0 <= x < right <= 240 and 0 <= y < bottom <= 432 and
                0 <= threshold < 255 and budget >= 0 and key not in result):
            raise ValueError(f"invalid region {key}")
        mask.paste(255, box)
        hist = peak.crop(box).histogram()
        count = sum(hist[threshold + 1:])
        result[key] = dict(changed=count, limit=budget, passed=count <= budget)
    if mask.getextrema()[0] == 0:
        raise ValueError("ungraded pixels")
    if not all(v["passed"] for v in result.values()):
        delta.point(lambda p: min(255, p * 4)).save(guest / ("diff-" + name))
    return result


def grade(golden, work):
    guest = next(work.glob("nano7-run-*"))
    steps = json.loads((golden / "steps.json").read_text())
    regions = json.loads((golden / "regions.json").read_text())
    names = [s[1] for s in steps if s[0] == "shot"]
    if not names or len(set(names)) != len(names):
        raise ValueError("missing or duplicate screenshots")
    pairs = sum(s[0] == "pinch" for s in steps)
    if pairs:
        log = (guest / "boot.err").read_text()
        if any(log.count(f"pair fetched state={state}") != pairs for state in (3, 5)):
            raise ValueError("incomplete paired input")
    result = {n: compare(golden, guest, n, regions.get(n.replace("-dark.", "."), regions["default"])) for n in names}
    (work / "pixels.json").write_text(json.dumps(result, indent=2))
    failures = [(n, key) for n, checks in result.items()
                for key, row in checks.items() if not row["passed"]]
    print(len(names), "screens,", sum(map(len, result.values())), "regions, failures", failures)
    return not failures


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--golden", type=Path, default=TOOLS / "goldens/lantern")
    p.add_argument("--work", type=Path, help="regrade an existing run offline")
    p.add_argument("--app")
    p.add_argument("--repo")
    p.add_argument("--package")
    args = p.parse_args()
    opts = [a for key in ("app", "repo", "package") if getattr(args, key)
            for a in ("--" + key, getattr(args, key))]
    work = args.work or main([str(args.golden / "steps.json"), "--fixed", *opts])
    if not args.work:
        discard_staging(work)
    raise SystemExit(not grade(args.golden, work))
