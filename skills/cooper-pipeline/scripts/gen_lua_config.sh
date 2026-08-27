#!/usr/bin/env bash
# Patch a lua template: copy unchanged, or apply --set key=value overrides.
set -euo pipefail

TEMPLATE=""
OUT_PATH=""
SETS=()

usage() {
  cat <<'EOF'
Usage: gen_lua_config.sh --template PATH --output PATH [--set KEY=VALUE ...]

Required:
  --template PATH   Source lua (e.g. assets/lua/yolox.lua)
  --output PATH     Destination lua file

Optional:
  --set KEY=VALUE   Override a scalar key in the template (repeatable)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --template) TEMPLATE="$2"; shift 2 ;;
    --output) OUT_PATH="$2"; shift 2 ;;
    --set) SETS+=("$2"); shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ -z "${TEMPLATE}" || -z "${OUT_PATH}" ]]; then
  echo "--template and --output are required" >&2
  usage >&2
  exit 1
fi

if [[ ! -f "${TEMPLATE}" ]]; then
  echo "Template not found: ${TEMPLATE}" >&2
  exit 1
fi

mkdir -p "$(dirname "${OUT_PATH}")"

if [[ ${#SETS[@]} -eq 0 ]]; then
  cp "${TEMPLATE}" "${OUT_PATH}"
  echo "${OUT_PATH}"
  exit 0
fi

export TEMPLATE OUT_PATH
export SET_ARGS=""
for s in "${SETS[@]}"; do
  SET_ARGS+="${s}"$'\n'
done

python3 <<'PY'
import os
import re
from pathlib import Path

template = Path(os.environ["TEMPLATE"]).read_text()
out = Path(os.environ["OUT_PATH"])
sets = [s for s in os.environ.get("SET_ARGS", "").split("\n") if s.strip()]


def patch_key(key: str, val: str, text: str) -> str:
    if re.match(r"^-?\d+\.?\d*$", val):
        pat = rf"({re.escape(key)}\s*=\s*)[0-9.]+"
        rep = rf"\g<1>{val}"
    else:
        pat = rf'({re.escape(key)}\s*=\s*)"[^"]*"'
        rep = rf'\g<1>"{val}"'
    new, n = re.subn(pat, rep, text, count=1)
    if n == 0:
        raise SystemExit(f"Key not found in template: {key}")
    return new


text = template
for item in sets:
    if "=" not in item:
        raise SystemExit(f"Invalid --set (need KEY=VALUE): {item}")
    k, v = item.split("=", 1)
    text = patch_key(k.strip(), v.strip(), text)

out.write_text(text)
PY

echo "${OUT_PATH}"
