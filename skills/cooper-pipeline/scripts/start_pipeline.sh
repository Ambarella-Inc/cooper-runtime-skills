#!/usr/bin/env bash
# Start distributed pipeline from pipeline.state.json + deploy.env.
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

WORKSPACE_DIR=""
PIPELINE_ID=""
STATE=""
DEPLOY_ENV=""
HOST="127.0.0.1"
MANIFEST=""

usage() {
  cat <<EOF
Usage: start_pipeline.sh (--state PATH | --pipeline-id ID [--workspace-dir PATH]) [options]

Reads pipeline.state.json and deploy.env JSON.
Starts nodes in dependency order; records pids in per-pipeline .session.json.

Options:
  --workspace-dir PATH   Pipeline workspace root (else cooper-pipeline/.workspace_dir)
  --pipeline-id ID       Pipeline id under workspace
  --state PATH         Path to pipeline.state.json
  --deploy-env PATH    deploy.env (default: next to state file)
  --host HOST          Bind host for URLs (default 127.0.0.1)

Legacy --manifest is no longer supported; use deploy_pipeline.sh instead.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace-dir) WORKSPACE_DIR="$2"; shift 2 ;;
    --pipeline-id) PIPELINE_ID="$2"; shift 2 ;;
    --state) STATE="$2"; shift 2 ;;
    --deploy-env) DEPLOY_ENV="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --manifest) MANIFEST="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ -n "${MANIFEST}" ]]; then
  echo "Manifest-based start removed. Use deploy_pipeline.sh or --state pipeline.state.json" >&2
  exit 1
fi

if [[ -z "${STATE}" && -z "${PIPELINE_ID}" ]]; then
  echo "--state or --pipeline-id is required" >&2
  usage >&2
  exit 1
fi

ARGS=(--host "${HOST}")
[[ -n "${WORKSPACE_DIR}" ]] && ARGS+=(--workspace-dir "${WORKSPACE_DIR}")
[[ -n "${PIPELINE_ID}" ]] && ARGS+=(--pipeline-id "${PIPELINE_ID}")
[[ -n "${STATE}" ]] && ARGS+=(--state "${STATE}")
[[ -n "${DEPLOY_ENV}" ]] && ARGS+=(--deploy-env "${DEPLOY_ENV}")

exec python3 "${SCRIPT_DIR}/pipeline_lib.py" start "${ARGS[@]}"
