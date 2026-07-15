#!/usr/bin/env bash
# List pipeline nodes from session(s) with pid/health status.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

JSON=0
PRUNE=0
ALL=0
ORPHANS=0
WORKSPACE_DIR=""
PIPELINE_ID=""
STATE=""

usage() {
  cat <<EOF
Usage: status_pipeline.sh [options]

Options:
  --workspace-dir PATH   Pipeline workspace root
  --pipeline-id ID       One pipeline under workspace (required with --workspace-dir)
  --state PATH           Direct path to pipeline.state.json
  --all                  All pipelines in workspace (requires --workspace-dir)
  --orphans              List discovered orphan nodes (device-wide, or filter with --pipeline-id)
  --json                 Machine-readable JSON
  --prune                Remove stopped nodes from session file(s)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace-dir) WORKSPACE_DIR="$2"; shift 2 ;;
    --pipeline-id) PIPELINE_ID="$2"; shift 2 ;;
    --state) STATE="$2"; shift 2 ;;
    --all) ALL=1; shift ;;
    --orphans) ORPHANS=1; shift ;;
    --json) JSON=1; shift ;;
    --prune) PRUNE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ARGS=()
[[ -n "${WORKSPACE_DIR}" ]] && ARGS+=(--workspace-dir "${WORKSPACE_DIR}")
[[ -n "${PIPELINE_ID}" ]] && ARGS+=(--pipeline-id "${PIPELINE_ID}")
[[ -n "${STATE}" ]] && ARGS+=(--state "${STATE}")
[[ "${ALL}" -eq 1 ]] && ARGS+=(--all)
[[ "${ORPHANS}" -eq 1 ]] && ARGS+=(--orphans)
[[ "${JSON}" -eq 1 ]] && ARGS+=(--json)
[[ "${PRUNE}" -eq 1 ]] && ARGS+=(--prune)

exec python3 "${SCRIPT_DIR}/pipeline_lib.py" status "${ARGS[@]}"
