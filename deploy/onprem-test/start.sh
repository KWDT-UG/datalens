#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: Python 3 is required. Install python3 on Ubuntu before running this script." >&2
    exit 1
fi
exec python3 -B "$SCRIPT_DIR/start.py" "$@"
