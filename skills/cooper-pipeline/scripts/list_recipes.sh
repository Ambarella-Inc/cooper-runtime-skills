#!/usr/bin/env bash
# List built-in pipeline recipes (catalog under assets/recipes/).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

JSON=0

usage() {
  cat <<EOF
Usage: list_recipes.sh [--json]

Lists deployable recipe ids, node chains, and descriptions from assets/recipes/*.yaml.
Does not require --workspace-dir (catalog only, not deployed instances).

For pipelines already initialized under a workspace, use list_pipelines.sh instead.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) JSON=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ARGS=(list-recipes)
[[ "${JSON}" -eq 1 ]] && ARGS+=(--json)

exec python3 "${SCRIPT_DIR}/pipeline_lib.py" "${ARGS[@]}"
