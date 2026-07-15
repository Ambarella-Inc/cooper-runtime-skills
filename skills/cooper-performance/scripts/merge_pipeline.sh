#!/bin/bash
set -euo pipefail

# ============================================
# cooper-performance: merge VP bandwidth delta into process JSON
# ============================================

process_name=""
output_file=""

show_help() {
    cat <<HELP
Usage: $0 <process_name> [-o <file>] [--help]

Compute VP bandwidth delta (loaded − baseline) and merge into the process JSON.

Expects under output/ (override paths with env vars):
  BASELINE_BW   default: output/<process>_baseline_bw.json
  LOADED_BW     default: output/<process>_loaded_bw.json
  PROCESS_JSON  default: output/<process>_loaded_process.json

Writes merged JSON to PROCESS_JSON unless -o is set.
HELP
}

while [ $# -gt 0 ]; do
    case "$1" in
        -o|--output)
            [ $# -lt 2 ] && { echo "Error: $1 requires a file name" >&2; exit 1; }
            output_file="$2"
            shift 2
            ;;
        -h|--help)
            show_help
            exit 0
            ;;
        -*)
            echo "Unknown option: $1" >&2
            show_help >&2
            exit 1
            ;;
        *)
            if [ -n "$process_name" ]; then
                echo "Error: only one process name allowed" >&2
                exit 1
            fi
            process_name="$1"
            shift
            ;;
    esac
done

if [ -z "$process_name" ]; then
    echo "Error: process name required" >&2
    show_help >&2
    exit 1
fi

baseline_file="${BASELINE_BW:-output/${process_name}_baseline_bw.json}"
loaded_bw_file="${LOADED_BW:-output/${process_name}_loaded_bw.json}"
process_file="${PROCESS_JSON:-output/${process_name}_loaded_process.json}"

for f in "$baseline_file" "$loaded_bw_file" "$process_file"; do
    if [ ! -f "$f" ]; then
        echo "Error: missing file: $f" >&2
        exit 1
    fi
done

[ -z "$output_file" ] && output_file="$process_file"

extract_vp_metric() {
    local file="$1" key="$2" val=""

    if command -v jq >/dev/null 2>&1; then
        val=$(jq -r ".bandwidth.vp.${key} // .vp.${key} // empty" "$file" 2>/dev/null || true)
    else
        val=$(awk -v k="\"${key}\"" '
            /"vp"[[:space:]]*:/ { vp=1; next }
            vp && index($0, k) {
                sub(/.*: "/, "")
                sub(/".*/, "")
                print
                exit
            }
            vp && /^[[:space:]]*\}/ { vp=0 }
        ' "$file" 2>/dev/null || true)
    fi

    if [ -z "$val" ] || [ "$val" = "null" ]; then
        echo "N/A"
    else
        echo "$val"
    fi
}

parse_bandwidth_mbs() {
    local raw="$1"

    [ "$raw" = "N/A" ] || [ -z "$raw" ] && return 0
    printf '%s\n' "$raw" | sed -n 's/^[[:space:]]*\([0-9][0-9.]*\)[[:space:]]*MB\/s.*/\1/p'
}

parse_usage_decimal() {
    local raw="$1"

    [ "$raw" = "N/A" ] || [ -z "$raw" ] && return 0
    printf '%s\n' "$raw" | tr -d '%' | sed -n 's/^[[:space:]]*\([0-9][0-9.]*\).*/\1/p'
}

format_delta_bw() {
    local base="$1" loaded="$2" delta

    if [ -z "$base" ] || [ -z "$loaded" ]; then
        echo "N/A"
        return
    fi

    delta=$(awk "BEGIN {printf \"%.3f\", $loaded - $base}")
    echo "${delta} MB/s"
}

format_delta_usage() {
    local base="$1" loaded="$2" delta

    if [ -z "$base" ] || [ -z "$loaded" ]; then
        echo "N/A"
        return
    fi

    # bandwidth.vp.usage is percentage-scale (e.g. 1.194%); stored with a % suffix in run.sh JSON.
    delta=$(awk "BEGIN {printf \"%.4f\", $loaded - $base}")
    echo "${delta}%"
}

base_bw_raw=$(extract_vp_metric "$baseline_file" bandwidth)
load_bw_raw=$(extract_vp_metric "$loaded_bw_file" bandwidth)
base_usage_raw=$(extract_vp_metric "$baseline_file" usage)
load_usage_raw=$(extract_vp_metric "$loaded_bw_file" usage)

bw_used=$(format_delta_bw "$(parse_bandwidth_mbs "$base_bw_raw")" "$(parse_bandwidth_mbs "$load_bw_raw")")
bw_usage=$(format_delta_usage "$(parse_usage_decimal "$base_usage_raw")" "$(parse_usage_decimal "$load_usage_raw")")

merge_json() {
    local used="$1" usage="$2"

    if command -v jq >/dev/null 2>&1; then
        jq --arg used "$used" --arg usage "$usage" \
            '. + {bandwidth: {used: $used, usage: $usage}}' "$process_file"
        return
    fi

    if command -v python3 >/dev/null 2>&1; then
        python3 - "$process_file" "$used" "$usage" <<'PY'
import json, sys
path, used, usage = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path, encoding="utf-8") as f:
    data = json.load(f)
data["bandwidth"] = {"used": used, "usage": usage}
print(json.dumps(data, indent=2))
PY
        return
    fi

    echo "Error: jq or python3 required to merge JSON" >&2
    exit 1
}

result=$(merge_json "$bw_used" "$bw_usage")

echo "$result"

mkdir -p "$(dirname "$output_file")"
echo "$result" > "$output_file"
echo "Output saved to $output_file" >&2
