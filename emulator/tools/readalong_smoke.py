#!/usr/bin/env python3
"""Five consecutive cold boots with a pinned app. Stop on the first failure."""
from pathlib import Path
import hashlib
import shutil
import sys
import tempfile

from readalong import ROOT, main, discard_staging

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT / "runs") as tmp:
        app = Path(tmp) / "ReadAlong.zip"
        shutil.copyfile(sys.argv[1], app)
        print("app sha256", hashlib.sha256(app.read_bytes()).hexdigest(), flush=True)
        args = [str(Path(__file__).with_name("readalong-smoke.json")), "--app", str(app)]
        for n in range(1, 6):
            work = main(args)
            boot = (work / "boot.log").read_text()
            if "QEMU exit: 0" not in boot or "shutdown cause: host-qmp-quit" not in boot:
                raise RuntimeError(f"unexpected shutdown in {work}")
            discard_staging(work)
            print(f"smoke {n}/5", flush=True)
