#!/bin/bash
set -euo pipefail

# ============================================
# cooper-device-performance: per-process metrics
# ============================================

process_name=""
output_file=""

show_help() {
    cat <<HELP
Usage: $0 <process_name> [-o <file>] [--help]

Measure CPU, memory, and NVP (Cavalry) usage for a process and print JSON.

Arguments:
  process_name       Match /proc/<pid>/comm or executable basename exactly (never executed)

Options:
  -o, --output FILE  Also write output to FILE (default: output/process.json)
  -h, --help         Show this help

Examples:
  $0 eazyai_live_infer
  $0 orchardservice -o /tmp/process.json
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

process_matches_name() {
    local name="$1" pid="$2" comm exe_base

    [ -n "$pid" ] || return 1
    kill -0 "$pid" 2>/dev/null || return 1

    comm=$(tr -d '\0' < "/proc/$pid/comm" 2>/dev/null || true)
    [ "$comm" = "$name" ] && return 0

    exe_base=$(basename "$(readlink -f "/proc/$pid/exe" 2>/dev/null)" 2>/dev/null || true)
    [ "$exe_base" = "$name" ] && return 0

    return 1
}

find_pid() {
    local name="$1" pid="" candidate

    if command -v pgrep >/dev/null 2>&1; then
        while IFS= read -r candidate; do
            [ -z "$candidate" ] && continue
            if process_matches_name "$name" "$candidate"; then
                echo "$candidate"
                return 0
            fi
        done < <(pgrep -x -- "$name" 2>/dev/null || true)
    fi

    pid=$(ps -eo pid,comm --no-headers 2>/dev/null | awk -v n="$name" '$2 == n { print $1; exit }' || true)
    if process_matches_name "$name" "$pid"; then
        echo "$pid"
        return 0
    fi

    if command -v pgrep >/dev/null 2>&1; then
        while IFS= read -r candidate; do
            [ -z "$candidate" ] && continue
            if process_matches_name "$name" "$candidate"; then
                echo "$candidate"
                return 0
            fi
        done < <(pgrep -f -- "$name" 2>/dev/null || true)
    fi

    return 1
}

pid=$(find_pid "$process_name" || true)

if [ -z "$pid" ]; then
    echo "Error: process not found: $process_name" >&2
    exit 1
fi

cpu_usage="N/A"
mem_used="N/A"
mem_usage="N/A"

read -r cpu_raw rss_kb <<< "$(ps -p "$pid" -o %cpu=,rss= 2>/dev/null | tr -s ' ' || echo 'N/A N/A')"
if [ "$cpu_raw" != "N/A" ] && [ -n "$cpu_raw" ]; then
    cpu_usage="${cpu_raw}%"
fi
if [ "$rss_kb" != "N/A" ] && [ -n "$rss_kb" ]; then
    mem_used=$(awk "BEGIN {printf \"%.0fMB\", $rss_kb / 1024}")
    mem_total_kb=$(grep -m1 MemTotal /proc/meminfo 2>/dev/null | awk '{print $2}' || echo 0)
    if [ "$mem_total_kb" -gt 0 ] 2>/dev/null; then
        mem_usage=$(awk "BEGIN {printf \"%.4f\", $rss_kb / $mem_total_kb}")
    fi
fi

nvp_usage="N/A"
if command -v cavalry_top >/dev/null 2>&1; then
    nvp_usage=$(cavalry_top -bn1 2>/dev/null \
        | grep -v -e '^---' -e 'PID' \
        | grep -F -- "$process_name" \
        | awk '{ print $3; exit }' || true)
    [ -z "$nvp_usage" ] && nvp_usage="N/A"
fi

result=$(cat <<JSONEOF
{
  "process": "${process_name}",
  "pid": "${pid}",
  "cpu": {
    "usage": "${cpu_usage}"
  },
  "memory": {
    "used": "${mem_used}",
    "usage": "${mem_usage}"
  },
  "nvp": {
    "usage": "${nvp_usage}%"
  }
}
JSONEOF
)

echo "$result"

if [ -z "$output_file" ]; then
    output_file="output/process.json"
fi

mkdir -p "$(dirname "$output_file")"
echo "$result" > "$output_file"
echo "Output saved to $output_file" >&2
