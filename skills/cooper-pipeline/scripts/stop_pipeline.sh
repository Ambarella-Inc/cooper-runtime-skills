#!/usr/bin/env bash
# Stop pipeline nodes (one pipeline, one node, or all in workspace).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

NODE_IDS=()
WORKSPACE_DIR=""
PIPELINE_ID=""
STOP_ALL=0
ORPHANS=0

usage() {
  cat <<EOF
Usage: stop_pipeline.sh [options] [--node-id ID ...]

Options:
  --workspace-dir PATH   Pipeline workspace root
  --pipeline-id ID       Pipeline id (required unless --all or --orphans alone)
  --all                  Stop every pipeline in workspace (requires --workspace-dir)
  --orphans              Stop discovered orphan nodes (device-wide, or scoped with --pipeline-id)
  --node-id ID           Logical node id; may be repeated
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace-dir) WORKSPACE_DIR="$2"; shift 2 ;;
    --pipeline-id) PIPELINE_ID="$2"; shift 2 ;;
    --all) STOP_ALL=1; shift ;;
    --orphans) ORPHANS=1; shift ;;
    --node-id) NODE_IDS+=("$2"); shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ARGS=()
[[ -n "${WORKSPACE_DIR}" ]] && ARGS+=(--workspace-dir "${WORKSPACE_DIR}")
[[ -n "${PIPELINE_ID}" ]] && ARGS+=(--pipeline-id "${PIPELINE_ID}")
[[ "${STOP_ALL}" -eq 1 ]] && ARGS+=(--all)
[[ "${ORPHANS}" -eq 1 ]] && ARGS+=(--orphans)
for id in "${NODE_IDS[@]}"; do
  ARGS+=(--node-id "${id}")
done

exec python3 "${SCRIPT_DIR}/pipeline_lib.py" stop "${ARGS[@]}"
