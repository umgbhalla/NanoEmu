#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export NANO7_HOLD_STANDBY="${NANO7_HOLD_STANDBY:-1}"
if ! command -v node >/dev/null; then echo 'Install Node.js 22 or later, or launch from a terminal with Node.js on PATH.' >&2; exit 1; fi
first(){ for f in "$@"; do if [ -f "$f" ]; then printf '%s' "$f"; return 0; fi; done; echo "Missing input: $1. See README.md." >&2; return 1; }
q=$(first "${QEMU:-$PWD/NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm}")
c=$(first "${CAPTURE:-$PWD/NanoInspector-39A10023-SDRAM-32MiB.bin}" "$PWD/NI-firmware.bin")
f=$(first "${MSE:-$PWD/Firmware.MSE}")
r=$(first "${ROM:-$PWD/bootrom-vrom.bin}")
exec node boot.cjs "$q" "$c" "$f" "$r"
