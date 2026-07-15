#!/bin/bash
set -euo pipefail

# ============================================
# cooper-device-performance: runtime metrics tool
# ============================================

# ---------- helper functions (unchanged) ----------
get_cpu() {

    local usage="N/A"
    local stat1 stat2
    stat1=$(cat /proc/stat | head -1)
    sleep 0.5
    stat2=$(cat /proc/stat | head -1)
    if [ -n "$stat1" ] && [ -n "$stat2" ]; then
        set -- $stat1
        user1=$2
        nice1=$3
        sys1=$4
        idle1=$5

        set -- $stat2
        user2=$2
        nice2=$3
        sys2=$4
        idle2=$5

        local total1=$((user1 + nice1 + sys1 + idle1))
        local total2=$((user2 + nice2 + sys2 + idle2))
        local total_diff=$((total2 - total1))
        local idle_diff=$((idle2 - idle1))
        if [ "$total_diff" -gt 0 ]; then
            usage=$(awk "BEGIN {printf \"%.1f%%\", (1 - $idle_diff / $total_diff) * 100}")
        fi
    fi

    local load1 load5 load15
    read -r load1 load5 load15 _ </proc/loadavg

    echo "${usage}|${load1}|${load5}|${load15}"

}

get_memory() {
    local total free buff cache swap_t swap_f used usage

    local meminfo
    meminfo=$(free -m | tail -n +2)
    total=$(echo "$meminfo" | awk '/^Mem:/ {print $2}')
    used=$(echo "$meminfo" | awk '/^Mem:/ {print $3}')
    free=$(echo "$meminfo" | awk '/^Mem:/ {print $4}')
    buff=$(echo "$meminfo" | awk '/^Mem:/ {print $6}')
    cache=$(echo "$meminfo" | awk '/^Mem:/ {print $7}')
    swap_t=$(echo "$meminfo" | awk '/^Swap:/ {print $2}')
    swap_f=$(echo "$meminfo" | awk '/^Swap:/ {print $4}')
    [ -z "$total" ] && total="N/A"
    [ -z "$used" ] && used="N/A"
    [ -z "$free" ] && free="N/A"
    [ -z "$buff" ] && buff="N/A"
    [ -z "$cache" ] && cache="N/A"
    [ -z "$swap_t" ] && swap_t="N/A"
    [ -z "$swap_f" ] && swap_f="N/A"

    usage=$(awk "BEGIN {printf \"%.4f\", $used/$total}")
    echo "${total} MB|${used} MB|${buff} MB|${cache} MB|${swap_t} MB|${swap_f} MB|${usage}"
}


get_bandwidth() {
    local dram_info theory_bw
    local all all_usage cortex cortex_usage dsp dsp_usage gdma gdma_usage vp vp_usage
    echo "duration=1000 interval=100 verbose=0" > /proc/ambarella/dram_statistics 2>/dev/null

    theory_bw=$(awk '/Theory BW/{ for(i=1;i<=NF;i++) if($i=="BW:") { gsub(/[^0-9]/,"",$(i+1)); print $(i+1); } }' /proc/ambarella/dram_statistics)
    all=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep All | awk '{print $2}')
    all_usage=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep All | awk '{print $3}')

    cortex=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep Cortex | awk '{print $2}')
    cortex_usage=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep Cortex | awk '{print $3}')

    dsp=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep DSP | awk '{print $2}')
    dsp_usage=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep DSP | awk '{print $3}')

    vp=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep VP | awk '{print $2}')
    vp_usage=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep VP | awk '{print $3}')

    gdma=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep GDMA | awk '{print $2}')
    gdma_usage=$(grep -A15 "\[Average BW\]" /proc/ambarella/dram_statistics | grep -E "Cortex|DSP|VP|GDMA|All" | grep GDMA | awk '{print $3}')

    echo "${theory_bw} MB/s|${all} MB/s|${all_usage}|${cortex} MB/s|${cortex_usage}|${dsp} MB/s|${dsp_usage}|${vp} MB/s|${vp_usage}|${gdma} MB/s|${gdma_usage}"
}

get_cavalry_mem() {
    local total used usage
    total="N/A"; used="N/A"; status="N/A"
    if [ -r /proc/ambarella/cavalry_cma ]; then
        total=$(grep 'Cavalry memory total size:' /proc/ambarella/cavalry_cma | awk '{gsub(/[(),]/, "", $7); print $7}')
        used=$(grep 'used size:' /proc/ambarella/cavalry_cma | awk '{gsub(/[(),]/, "", $12); print $12}')
        status=$(awk -F': ' '/Cavalry Status:/ {split($2,a,","); print a[1]}' /proc/ambarella/cavalry_cma)
        [ -z "$total" ] && total="N/A"
        [ -z "$used" ] && used="N/A"
        [ -z "$status" ] && status="N/A"
    fi
    local total_value used_value
    total_value=$(echo $total|sed 's/MB$//')
    used_value=$(echo $used|sed 's/MB$//')
    usage=$(awk "BEGIN {printf \"%.4f\", $used_value/$total_value}")

    echo "$total|$used|$usage"

}

# ---------- JSON builders ----------
# ---------- assemble full JSON ----------
build_json() {
    local cpu_info dram_info disk net_json vp_info os_info sdk user
    local cpu_usage load1 load5 load15
    local total_mem used_mem buf_mem cache_mem swap_t_mem swap_f_mem mem_usage
    local vp_total vp_used vp_usage
    local kernel build_date
    local hardware bsp hardware_info
    local theory_bw all all_usage cortex  cortex_usage dsp dsp_usage vp vp_bw_usage gdma gdma_usage
    cpu_info=$(get_cpu)
    IFS='|' read -r cpu_usage load1 load5 load15 <<EOF
$cpu_info
EOF

    dram_info=$(get_memory)
    IFS='|' read -r total_mem used_mem buf_mem cache_mem swap_t_mem swap_f_mem mem_usage <<EOF
$dram_info
EOF

    vp_info=$(get_bandwidth)
    IFS='|' read -r theory_bw all all_usage cortex  cortex_usage dsp dsp_usage vp vp_bw_usage gdma gdma_usage <<EOF
$vp_info
EOF

    os_info=$(get_cavalry_mem)
    IFS='|' read -r vp_total vp_used vp_usage <<EOF
$os_info
EOF

    cat <<JSONEOF
{
  "cpu": {
    "usage": "${cpu_usage}",
    "load1m": "${load1}",
    "load5m": "${load5}",
    "load15m": "${load15}"
  },
  "dram": {
    "total": "${total_mem}",
    "used": "${used_mem}",
    "buffers": "${buf_mem}",
    "cache": "${cache_mem}",
    "swap_total": "${swap_t_mem}",
    "swap_free": "${swap_f_mem}",
    "usage": "${mem_usage}"
  },
  "bandwidth": {
    "theory_bw": "${theory_bw}",
    "all": {
      "bandwidth": "${all}",
      "usage": "${all_usage}%"
    },
    "cortex": {
      "bandwidth": "${cortex}",
      "usage": "${cortex_usage}%"
    },
    "dsp": {
      "bandwidth": "${dsp}",
      "usage": "${dsp_usage}%"
    },
    "vp": {
      "bandwidth": "${vp}",
      "usage": "${vp_bw_usage}%"
    },
    "gdma": {
      "bandwidth": "${gdma}",
      "usage": "${gdma_usage}%"
    }
  },
  "cavalry_mem": {
        "total": "${vp_total}",
        "used": "${vp_used}",
        "usage": "${vp_usage}"
  }
}
JSONEOF
}

get_raw_field_value() {
    local field="$1" json block body

    json=$(build_json)

    if command -v jq >/dev/null 2>&1; then
        echo "$json" | jq ".${field}"
        return
    fi

    block=$(echo "$json" | sed -n '/^  "'"$field"'": {/,/^  }/p')
    if [ -n "$block" ]; then
        body=$(echo "$block" | sed '1d;$d' | sed 's/^    //')
        printf '{\n'
        if [ -n "$body" ]; then
            echo "$body" | sed 's/^/  /'
        fi
        echo '}'
    else
        local line value
        line=$(echo "$json" | grep -E '^  "'"$field"'": ')
        if [ -z "$line" ]; then
            echo "Error: unknown field '$field'" >&2
            exit 1
        fi
        value=$(echo "$line" | sed 's/^  "'"$field"'": //' | sed 's/,$//')
        echo "$value"
    fi
}

extract_field() {
    local field="$1" raw first_char first_line rest

    case "$field" in
        *.*)
            echo "Error: nested fields not supported. Use top-level keys only." >&2
            exit 1
            ;;
    esac

    raw=$(get_raw_field_value "$field")
    first_char=$(printf '%s' "$raw" | head -c1)

    case "$first_char" in
        '{'|'[')
            first_line=$(echo "$raw" | head -n1)
            rest=$(echo "$raw" | tail -n +2)
            echo "{"
            printf '  "%s": %s\n' "$field" "$first_line"
            if [ -n "$rest" ]; then
                echo "$rest" | sed 's/^/  /'
            fi
            echo "}"
            ;;
        *)
            echo "{"
            printf '  "%s": %s\n' "$field" "$raw"
            echo "}"
            ;;
    esac
}

output_file=""
field=""
show_help=false

modprobe ambdram_statis

while [ $# -gt 0 ]; do
    case "$1" in
        --get)
            [ $# -lt 2 ] && { echo "Error: --get requires a field name" >&2; exit 1; }
            field="$2"
            shift 2
            ;;
        -o|--output)
            [ $# -lt 2 ] && { echo "Error: $1 requires a file name" >&2; exit 1; }
            output_file="$2"
            shift 2
            ;;
        --help|-h)
            show_help=true
            shift
            ;;
        *)
            echo "Unknown option: $1" >&2
            echo "Usage: $0 [--get <field>] [-o <file>] [--help]" >&2
            exit 1
            ;;
    esac
done

if $show_help; then
    cat <<HELP
Usage: $0 [--get <field>] [-o <file>] [--help]

Without arguments: print full performance JSON to stdout.
--get <field>      output formatted JSON for a TOP-LEVEL key (wrapped as {"key": value}).
-o, --output FILE  write output to FILE as well as stdout
--help             show this help message

Supported top-level keys:
  cpu, dram, bandwidth, cavalry_mem, performance
  (performance = full report, same as omitting --get)
HELP
    exit 0
fi

if [ -n "$field" ]; then
    if [ "$field" = "performance" ] || [ "$field" = "system" ]; then
        result=$(build_json)
    else
        result=$(extract_field "$field")
    fi
else
    result=$(build_json)
fi

echo "$result"

if [ -n "$output_file" ]; then
    echo "$result" > "$output_file"
    echo "Output saved to $output_file" >&2
fi