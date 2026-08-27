#!/usr/bin/env bash
# One-shot deploy: RTSP (optional) → init → incremental build → ports → start (or reuse healthy session).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "${SCRIPT_DIR}/pipeline_lib.py" deploy "$@"
