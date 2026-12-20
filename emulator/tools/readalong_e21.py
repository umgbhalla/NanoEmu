"""Measure ReadAlong playback and the F2 or edge redraw exercise."""
from pathlib import Path
import re

from PIL import Image, ImageChops


def measure(text, exercise):
    def rows(tag):
        return [(int(a, 16), int(b, 16)) for a, b in re.findall(
            rf"^{tag} +(0x[0-9a-f]+) +(0x[0-9a-f]+)", text, re.M)]

    windows = rows("RAPERF")
    if not windows:
        raise ValueError("no RAPERF windows to measure playback")
    losses = rows("RAUND")
    result = dict(windows=len(windows), min_lead_ms=min(b & 65535 for a, b in windows),
                  underruns=max((a for a, b in losses), default=0),
                  starves=max((b >> 16 for a, b in losses), default=0))
    result["passed"] = (not result["underruns"] and not result["starves"]
                        and result["min_lead_ms"] > 0 and
                        not re.search(r"^(RAERR|RAHWERR|RADEC|RACHERR) ", text, re.M))
    if exercise == "figures":
        zoom = [b & 65535 for a, b in rows("RAFIGT") if a == 2]
        result["zoom_q8"] = zoom
        result["passed"] &= (len(zoom) == 2 and zoom[0] > 256 and 256 <= zoom[1] < zoom[0]
                             and [a >> 24 for a, b in rows("RAFIG")] == [1, 2, 6, 3, 5])
    elif exercise == "dent":
        samples = rows("RADENT")
        times = [b for a, b in samples]
        result.update(redraw_us=times, total_us=sum(times), peak_us=max(times, default=0))
        # High half identifies the step. Low half counts exact 6 x 80 areas.
        result["passed"] &= ([a for a, b in samples] == [(i << 16) | 1 for i in range(1, 7)]
                             and min(times) > 0 and max(times) < result["min_lead_ms"] * 1000)
    else:
        raise ValueError("unknown exercise")
    return result


def grade(work: Path, exercise):
    result = measure((work / "trace.txt").read_text(), exercise)
    if exercise == "figures":
        guest = next(work.glob("nano7-run-*"))

        def image(name):
            with Image.open(guest / name) as im:
                return im.convert("RGB").crop((0, 36, 240, 388))

        delta = ImageChops.difference(image("viewer_pinch.png"), image("viewer_pan.png"))
        result["panned"] = delta.getbbox() is not None
        result["passed"] &= result["panned"]
    return result
