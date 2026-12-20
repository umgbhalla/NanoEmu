#!/usr/bin/env python3
"""Build an isolated ARM app with the session 2 key ruler."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from readalong import ROOT, TOOLS


def build(repo, sdk):
    work = Path(tempfile.mkdtemp(dir=ROOT / "runs", prefix="ra-keys-"))
    print(work, flush=True)
    app, private = work / "source", work / "sdk-copy"
    # Keep generated SDK objects and all package/build output in this checkout.
    for folder in ("app", "core", "ui", "third_party"):
        shutil.copytree(repo / folder, app / folder, ignore=shutil.ignore_patterns("build", ".git"))
    for folder in ("sdk", "tools", "lvgl"):
        shutil.copytree((sdk / folder).resolve(), private / folder,
                        ignore=shutil.ignore_patterns(".git", "__pycache__"))
    shutil.copy2(sdk / "start", private / "start")
    path = app / "app/readalong.c"
    source = path.read_text()
    marker = "static void on_frame_work(void)\n{"
    eof = "    if (a.ended && s_current_book >= 0"
    edits = ((marker, (TOOLS / "readalong_key_positions.h").read_text() + "\n" + marker),
             (eof, "    if (a.ended) key_positions();\n" + eof))
    for marker, replacement in edits:
        if source.count(marker) != 1:
            raise ValueError(f"unexpected ReadAlong source at {marker}")
        source = source.replace(marker, replacement)
    path.write_text(source)
    # Use the local package writer directly. SDK start otherwise fetches
    # LVGL again when given a copy without its repository metadata.
    script = app / "app/build_nanoapp.sh"
    source, sep, _ = script.read_text().partition('( cd "$NANOAPPS" && python3 ./start package')
    if not sep:
        raise ValueError("unexpected ReadAlong package step")
    script.write_text(source)
    env = dict(os.environ, TMPDIR=str(work))
    subprocess.run(["bash", script, private], cwd=app, check=True, env=env)
    subprocess.run(["python3", "-c",
                    "import sys; sys.path.insert(0, 'tools'); "
                    "from package_app import package_app; "
                    "from pathlib import Path; package_app('readalong', Path(sys.argv[1]))",
                    app / "dist/ReadAlong.zip"], cwd=private, check=True, env=env)
    print(app / "dist/ReadAlong.zip", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["keys"])
    parser.add_argument("repo", type=Path)
    parser.add_argument("sdk", type=Path)
    args = parser.parse_args()
    build(args.repo.resolve(), args.sdk.resolve())
