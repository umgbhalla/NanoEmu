#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
exec node accept.cjs "$@"
