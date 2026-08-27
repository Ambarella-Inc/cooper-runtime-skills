#!/usr/bin/env bash
# Initialize pipeline project from built-in recipe + scaffolds.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "${SCRIPT_DIR}/pipeline_lib.py" init "$@"
