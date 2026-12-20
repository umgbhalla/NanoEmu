#!/usr/bin/env python3
"""Compare a fixed replay to reviewed, versioned 240x432 PNGs."""
import argparse
import json
import runpy
import shutil
import tempfile
from pathlib import Path
from PIL import Image, ImageChops
from readalong import APP, ROOT, TOOLS, main, discard_staging


def font_fixture(repo, dest, sample):
    """Use the packer's own normalized IDs for a temporary text-only override."""
    package = repo / "fixture/dist/the-lantern-keeper"
    shutil.copytree(package, dest)
    manifest = json.loads((dest / "manifest.json").read_text())
    chapter = manifest["chapters"][0]
    path, cues = (dest / chapter[k] for k in ("text", "cues"))
    text = path.read_text().splitlines()
    make_id = runpy.run_path(str(repo / "host/readalong_pack.py"))["make_text_id"]
    old = make_id(chapter["id"], text[0])
    new = make_id(chapter["id"], sample)
    timing = cues.read_text()
    if timing.count(old) != 1:
        raise ValueError("expected one cue for the first sentence")
    text[0] = sample
    path.write_text("\n".join(text) + "\n")
    cues.write_text(timing.replace(old, new))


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


def grade(golden, work, steps=None):
    guest = next(work.glob("nano7-run-*"))
    if steps is None:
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
    with tempfile.TemporaryDirectory(dir=ROOT / "runs") as tmp:
        sample = args.golden / "sample.txt"
        if not args.work and sample.is_file():
            if args.package:
                p.error("font sample requires the Lantern fixture")
            fixture = Path(tmp) / "sample"
            font_fixture(Path(args.repo or APP), fixture, sample.read_text().strip())
            opts.extend(["--package", str(fixture)])
        work = args.work or main([str(args.golden / "steps.json"), "--fixed", *opts])
    if not args.work:
        discard_staging(work)
    raise SystemExit(not grade(args.golden, work))
