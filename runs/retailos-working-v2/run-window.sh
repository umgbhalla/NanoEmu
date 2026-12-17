#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export QEMU="${QEMU:-$PWD/NanoEmu-fixed.app/Contents/MacOS/qemu-system-arm}"
test -x "$QEMU" || { echo 'Build the fixed app with package-fixed.sh.' >&2; exit 1; }
export SCREEN="${SCREEN:-cocoa}" NO_WEB=1 NANO7_LCD_BRIDGE_ONLY=1
case "$SCREEN" in
    *,show-cursor=*) ;;
    cocoa|cocoa,*|sdl|sdl,*) SCREEN="$SCREEN,show-cursor=on" ;;
esac
export ICOUNT="${ICOUNT:-off}"
export HOST_AUDIO="${HOST_AUDIO-1}"
export NANO7_FRAME="${NANO7_FRAME:-1}"
export NANO7_RTC="${NANO7_RTC:-local}"
if [ "${NANO7_FILES+x}" != x ] && [ -d "$PWD/Files" ]; then
    export NANO7_FILES="$PWD/Files"
fi
exec ./reproduce-here.sh
