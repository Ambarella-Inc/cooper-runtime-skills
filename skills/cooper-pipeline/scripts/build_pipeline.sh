#!/usr/bin/env bash
# Build Python deps and C++ inference nodes for a pipeline project.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "${SCRIPT_DIR}/pipeline_lib.py" build "$@"
