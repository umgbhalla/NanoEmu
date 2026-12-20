"""Run serialized emulator jobs on the ReadAlong bus."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

from readalong import ROOT


def bus(*args):
    cmd = ["trochia", "--root", "/Users/zeus/hub/ipod-readalong", "--json", *args]
    return json.loads(subprocess.check_output(cmd, text=True))


def submit(name, request, timeout=295):
    active = [r for r in bus("runs")["runs"] if r["code"] is None]
    if active:
        print("Active runs", [(r["id"], r["label"]) for r in active])
    if any("emulator/tools/readalong_" in r["cmd"] for r in active):
        raise SystemExit("ReadAlong job already running")
    if any(Path(c).name == "qemu-system-arm" for c in
           subprocess.check_output(["ps", "-axo", "comm"], text=True).splitlines()):
        raise SystemExit("QEMU slot occupied")
    out = Path(tempfile.mkdtemp(dir=ROOT / "runs", prefix=f"ra-{name}-"))
    (out / "request.json").write_text(json.dumps(request))
    job = bus("run", "--background", "--cwd", str(ROOT), "--label", f"readalong-{name}",
              "--", "nice", "-n", "10", "python3", "-u", f"emulator/tools/readalong_{name}.py",
              str(out.relative_to(ROOT)))["run"]
    print(job["id"], out, flush=True)
    start = time.monotonic()
    with open(job["log"]) as log:
        try:
            while time.monotonic() - start < timeout:
                print(log.read(), end="", flush=True)
                row = next(r for r in bus("runs")["runs"] if r["id"] == job["id"])
                if row["code"] is not None:
                    print(log.read(), end="", flush=True)
                    return row["code"]
                time.sleep(1)
        except KeyboardInterrupt:
            bus("kill", job["id"])
            raise
    bus("kill", job["id"])
    raise SystemExit(f"{name} exceeded {timeout} seconds")
