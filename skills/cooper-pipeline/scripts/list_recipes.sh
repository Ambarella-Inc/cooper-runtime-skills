#!/usr/bin/env bash
# List built-in pipeline recipes (catalog under assets/recipes/).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

JSON=0
RESOLVE=""
WS=""

usage() {
  cat <<EOF
Usage: list_recipes.sh [--json] [--resolve ID[,ID...]|all] [--workspace-dir DIR]

Lists deployable recipe ids, node chains, and descriptions from assets/recipes/*.yaml.
Also prints coverage: which longer recipes cover shorter ones (NodeKey reuse fold),
and the recommended deploy set for "start all pipelines".

With --resolve, fold a user-listed set into Deploy vs Covered.
Pass --workspace-dir so resolve also treats already-running recipes as covering
parents (multi-turn / start in multiple steps). Use --resolve all for the full catalog.

Does not require --workspace-dir for plain catalog listing.

For pipelines already initialized under a workspace, use list_pipelines.sh instead.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) JSON=1; shift ;;
    --workspace-dir)
      shift
      WS="${1:-}"
      if [[ -z "${WS}" ]]; then
        echo "--workspace-dir requires a value" >&2
        usage >&2
        exit 1
      fi
      shift
      ;;
    --resolve)
      shift
      RESOLVE="${1:-}"
      if [[ -z "${RESOLVE}" ]]; then
        echo "--resolve requires a value" >&2
        usage >&2
        exit 1
      fi
      shift
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ARGS=(list-recipes)
[[ "${JSON}" -eq 1 ]] && ARGS+=(--json)
[[ -n "${WS}" ]] && ARGS+=(--workspace-dir "${WS}")
[[ -n "${RESOLVE}" ]] && ARGS+=(--resolve "${RESOLVE}")

exec python3 "${SCRIPT_DIR}/pipeline_lib.py" "${ARGS[@]}"
