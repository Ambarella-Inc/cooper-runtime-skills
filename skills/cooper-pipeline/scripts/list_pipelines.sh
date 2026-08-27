#!/usr/bin/env bash
# List pipelines registered under a workspace directory.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

WORKSPACE_DIR=""
JSON=0

usage() {
  cat <<EOF
Usage: list_pipelines.sh [--workspace-dir PATH] [--json]

Lists pipeline ids, recipes, and running state under a workspace.
When --workspace-dir is omitted, reads cooper-pipeline/.workspace_dir if present.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace-dir) WORKSPACE_DIR="$2"; shift 2 ;;
    --json) JSON=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ARGS=()
[[ -n "${WORKSPACE_DIR}" ]] && ARGS+=(--workspace-dir "${WORKSPACE_DIR}")
[[ "${JSON}" -eq 1 ]] && ARGS+=(--json)

exec python3 "${SCRIPT_DIR}/pipeline_lib.py" list "${ARGS[@]}"
