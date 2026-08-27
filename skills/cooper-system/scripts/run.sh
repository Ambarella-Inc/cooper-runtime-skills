#!/bin/bash
set -euo pipefail

# ============================================
# cooper-system: hardware & system info tool
# ============================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/cooper_env.sh
source "${SCRIPT_DIR}/lib/cooper_env.sh"

# ---------- helper functions (unchanged) ----------
get_cpu_cluster_count() {
    # Priority: /proc/ambarella/cluster siblings → arch lookup → 1 (OS-visible only).
    local sibling_count=0 arch
    if [ -d /proc/ambarella/cluster ]; then
        sibling_count=$(find /proc/ambarella/cluster -maxdepth 1 -type f 2>/dev/null | wc -l)
        if [ "$sibling_count" -gt 0 ]; then
            echo $((sibling_count + 1))
            return
        fi
    fi

    arch=$(cooper_resolve_arch 2>/dev/null || true)
    if [ -n "$arch" ]; then
        cooper_cluster_count_for_arch "$arch"
        return
    fi

    echo 1
}

get_cpu_info() {
    local model cores clusters cores_total freq freq_ghz
    model=$(lscpu 2>/dev/null | awk -F: '/Model name/{print $2}' | sed 's/^ *//;q')
    [ -z "$model" ] && model=$(grep -m1 "model name" /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//')
    [ -z "$model" ] && model="unknown"
    cores=$(nproc 2>/dev/null || grep -c ^processor /proc/cpuinfo 2>/dev/null || echo 0)
    clusters=$(get_cpu_cluster_count)
    cores_total=$((cores * clusters))
    freq=$(grep gclk_cortex /proc/ambarella/clock | awk '{print $2}')
    freq_ghz=$(awk "BEGIN {printf \"%.1fMHz\", $freq/1000000}")
    echo "${model}|${cores}|${clusters}|${cores_total}|${freq_ghz}"
}

format_gb_from_mb() {
    awk "BEGIN {printf \"%.1fGB\", $1/1024}"
}

get_dsp_cma_total_mb() {
    local total_mb=0 region_mb
    if [ ! -r /proc/ambarella/cma ]; then
        echo 0
        return
    fi
    while read -r region_mb; do
        [ -n "$region_mb" ] && total_mb=$((total_mb + region_mb))
    done < <(grep 'Total mmb size:' /proc/ambarella/cma 2>/dev/null | awk '{print $NF}' | sed 's/MB//')
    echo "$total_mb"
}

get_cavalry_cma_total_mb() {
    local total_mb=0
    if [ -r /proc/ambarella/cavalry_cma ]; then
        total_mb=$(grep 'Cavalry memory total size:' /proc/ambarella/cavalry_cma 2>/dev/null \
            | awk '{gsub(/[(),]/, "", $7); gsub(/MB/, "", $7); print $7}')
    fi
    echo "${total_mb:-0}"
}

get_dram_info() {
    echo "duration=1000 interval=100 verbose=0" > /proc/ambarella/dram_statistics 2>/dev/null

    local os_mb dsp_mb cavalry_mb total_mb
    local size_gb os_gb dsp_gb cavalry_gb bandwidth dram_freq_hz freq

    os_mb=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null)
    [ -z "$os_mb" ] && os_mb=0
    dsp_mb=$(get_dsp_cma_total_mb)
    cavalry_mb=$(get_cavalry_cma_total_mb)
    total_mb=$((os_mb + dsp_mb + cavalry_mb))

    os_gb=$(format_gb_from_mb "$os_mb")
    dsp_gb=$(format_gb_from_mb "$dsp_mb")
    cavalry_gb=$(format_gb_from_mb "$cavalry_mb")
    size_gb=$(format_gb_from_mb "$total_mb")

    bandwidth=$(awk '/Theory BW/{ for(i=1;i<=NF;i++) if($i=="BW:") { gsub(/[^0-9]/,"",$(i+1)); print $(i+1); } }' /proc/ambarella/dram_statistics)

    freq=$(grep ddr0 /proc/ambarella/clock | awk '{print $2}')
    dram_freq_hz=$(awk "BEGIN {printf \"%.1fMHz\", $freq/1000000}")
    echo "${size_gb}|${os_gb}|${dsp_gb}|${cavalry_gb}|${bandwidth} MB/s|${dram_freq_hz}"
}

get_disk_space() {
    local dev mount_point file_system size used avail usage
    echo "["
    local first=true
    mount | grep -E 'ext|btrfs' | awk '{print($1,$3,$5)}' | while read -r dev mount_point file_system; do
        size=$(df -h ${dev} | sed -n '2p' | awk '{print $2}')
        used=$(df -h ${dev} | sed -n '2p' | awk '{print $3}')
        avail=$(df -h ${dev} | sed -n '2p' | awk '{print $4}')
        usage=$(df -h ${dev} | sed -n '2p' | awk '{print $5}')
        if $first; then
            first=false
        else
            echo ","
        fi
        printf "      {\"device\": \"%s\", \"mount\": \"%s\", \"type\": \"%s\", \"size\": \"%s\", \"used\": \"%s\", \"avail\": \"%s\", \"usage\": \"%s\"}" "$dev" "$mount_point" "$file_system" "$size" "$used" "$avail" "$usage"

    done
    echo ""
    echo "    ]"
}

get_vp_info() {
    echo "["
    local first=true

    cavalry_top -bn1 | grep -E '^[0-9]+:' | while read -r num name status percent; do
        if $first; then
            first=false
        else
            echo ","
        fi
        printf "      {\"index\": \"%s\", \"name\": \"%s\", \"status\": \"%s\", \"percent\": \"%s\"}" "${num%:}" "$name" "$status" "$percent"
    done
    echo ""
    echo "    ]"
}

# ---------- helper: format link speed from Mbps (int or float) ----------
# Ethernet uses GbE suffix; WiFi uses Gbps/Mbps.
format_link_speed() {
    local mbps="$1" style="${2:-eth}"
    awk -v v="$mbps" -v style="$style" 'BEGIN {
        if (v+0 <= 0) exit 1
        if (style == "wifi") {
            if (v >= 1000) printf "%.1fGbps", v/1000
            else if (v == int(v)) printf "%dMbps", v
            else printf "%.1fMbps", v
        } else {
            if (v >= 1000) printf "%.1fGbE", v/1000
            else printf "%dMbps", int(v)
        }
    }'
}

# WiFi: sysfs .../speed is often EINVAL; use iw / iwconfig tx bitrate.
get_wifi_speed_mbps() {
    local iface="$1" rate=""
    if command -v iw >/dev/null 2>&1; then
        rate=$(iw dev "$iface" link 2>/dev/null | awk '/tx bitrate:/{print $3; exit}')
    fi
    if [ -z "$rate" ] && command -v iwconfig >/dev/null 2>&1; then
        rate=$(iwconfig "$iface" 2>/dev/null | sed -n 's/.*Bit Rate[=:]\([0-9.]*\).*/\1/p' | head -n1)
    fi
    echo "$rate"
}

# Ethernet: read sysfs speed (Mbps). May fail on some NICs even when the file exists.
get_eth_speed_mbps() {
    local iface="$1" rate=""
    if [ -e "/sys/class/net/${iface}/speed" ]; then
        rate=$(cat "/sys/class/net/${iface}/speed" 2>/dev/null || true)
    fi
    # Valid positive integer only (-1 / empty / garbage → unknown)
    case "$rate" in
        ''|*[!0-9]*) echo "" ;;
        0) echo "" ;;
        *) echo "$rate" ;;
    esac
}

# ---------- helper: get network interfaces (JSON array) ----------
get_networks_json() {
    local ifaces iface link_type speed_str speed_val ip speed_mbps
    ifaces=$(ip -o link show up 2>/dev/null | grep "state UP" | awk -F': ' '$2!="lo"{print $2}')
    if [ -z "$ifaces" ]; then
        echo "[]"
        return
    fi

    echo "["
    local first=true
    for iface in $ifaces; do
        # Determine type
        if [ -d "/sys/class/net/${iface}/wireless" ] || iwconfig "$iface" 2>/dev/null | grep -q "ESSID"; then
            link_type="WiFi"
        else
            link_type="Ethernet"
        fi

        # Get speed (WiFi cannot rely on sysfs .../speed)
        speed_val="N/A"
        speed_str=""
        if [ "$link_type" = "WiFi" ]; then
            speed_mbps=$(get_wifi_speed_mbps "$iface")
            if [ -n "$speed_mbps" ]; then
                speed_str=$(format_link_speed "$speed_mbps" wifi) || speed_str=""
            fi
        else
            speed_mbps=$(get_eth_speed_mbps "$iface")
            if [ -n "$speed_mbps" ]; then
                speed_str=$(format_link_speed "$speed_mbps" eth) || speed_str=""
            fi
        fi
        [ -n "$speed_str" ] && speed_val=$speed_str

        ip=$(ip addr show "$iface" | grep -w inet | awk '{print $2}'|cut -d/ -f1)
        [ -z "$ip" ] && ip="no ip"

        # JSON comma handling
        if $first; then
            first=false
        else
            echo ","
        fi

        printf "    {\"interface\": \"%s\", \"type\": \"%s\", \"speed\": \"%s\", \"ip\": \"%s\"}" "$iface" "$link_type" "$speed_val" "$ip"
    done
    echo ""
    echo "  ]"
}


get_os_info() {
    local kernel="N/A" build_date="N/A"

    [ -r /proc/version ] && kernel=$(awk '{print $3}' /proc/version)
    [ -r /proc/version ] && build_date=$(grep -o '[A-Z][a-z][a-z] [A-Z][a-z][a-z] [0-9]\{1,2\} [0-9:]\{8\} [A-Z]\{3,4\} [0-9]\{4\}' /proc/version)

    echo "$kernel|$build_date"
}

get_sdk_version() {
    local os_full="N/A"
    if command -v test_encode >/dev/null 2>&1; then
        os_full=$(test_encode --show-driver 2>/dev/null | awk '/IAV Driver Version :/{sub(/^.*IAV Driver Version *: */, ""); gsub(/^[ \t]+|[ \t]+$/, ""); print; exit}')
    fi
    [ -z "$os_full" ] && os_full="N/A"
    echo "$os_full"
}

get_hardware() {
    local arch bsp
    arch="unknown"
    bsp="unknown"
    arch=$(cooper_resolve_arch 2>/dev/null || true)
    bsp=$(cooper_resolve_bsp 2>/dev/null || true)
    [ -z "$arch" ] && arch="unknown"
    [ -z "$bsp" ] && bsp="unknown"

    echo "$arch|$bsp"
}

get_cavalry_cma() {

    local total used status freq vp_freq_hz cores
    total="N/A"; used="N/A"; status="N/A"
    if [ -r /proc/ambarella/cavalry_cma ]; then
        total=$(grep 'Cavalry memory total size:' /proc/ambarella/cavalry_cma | awk '{gsub(/[(),]/, "", $7); print $7}')
        used=$(grep 'used size:' /proc/ambarella/cavalry_cma | awk '{gsub(/[(),]/, "", $12); print $12}')
        status=$(awk -F': ' '/Cavalry Status:/ {split($2,a,","); print a[1]}' /proc/ambarella/cavalry_cma)
        [ -z "$total" ] && total="N/A"
        [ -z "$used" ] && used="N/A"
        [ -z "$status" ] && status="N/A"
    fi
    cores=$(cavalry_top -bn1 | grep -E '^[0-9]+:' | wc -l)
    freq=$(grep nvp /proc/ambarella/clock | awk '{print $2}')
    vp_freq_hz=$(awk "BEGIN {printf \"%.1fMHz\", $freq/1000000}")

    echo "$total|$used|$status|$cores|$vp_freq_hz"
}


get_username() {
    echo "${USER:-$(whoami)}"
}

# ---------- JSON builders ----------
# ---------- assemble full JSON ----------
build_json() {
    local cpu_info dram_info disk net_json vp_info os_info sdk user
    local cpu_model cpu_cores cpu_clusters cpu_cores_total cpu_freq
    local dram_size dram_os dram_dsp dram_cavalry dram_bw dram_freq
    local vp_total vp_used vp_status vp_core vp_freq_hz vp_info vp_device
    local kernel build_date
    local hardware bsp hardware_info

    cpu_info=$(get_cpu_info)
    IFS='|' read -r cpu_model cpu_cores cpu_clusters cpu_cores_total cpu_freq <<EOF
$cpu_info
EOF

    dram_info=$(get_dram_info)
    IFS='|' read -r dram_size dram_os dram_dsp dram_cavalry dram_bw dram_freq <<EOF
$dram_info
EOF

    disk=$(get_disk_space)

    vp_device=$(get_vp_info)
    vp_info=$(get_cavalry_cma)
    IFS='|' read -r vp_total vp_used vp_status vp_core vp_freq_hz <<EOF
$vp_info
EOF

    net_json=$(get_networks_json)

    os_info=$(get_os_info)
    IFS='|' read -r kernel build_date <<EOF
$os_info
EOF

    hardware_info=$(get_hardware)
    IFS='|' read -r hardware bsp <<EOF
$hardware_info
EOF

    sdk=$(get_sdk_version)
    user=$(get_username)

    cat <<JSONEOF
{
  "cpu": {
    "arch": "${cpu_model}",
    "cores": ${cpu_cores},
    "clusters": ${cpu_clusters},
    "cores_total": ${cpu_cores_total},
    "frequency": "${cpu_freq}"
  },
  "dram": {
    "size": "${dram_size}",
    "os": "${dram_os}",
    "dsp": "${dram_dsp}",
    "cavalry": "${dram_cavalry}",
    "bandwidth": "${dram_bw}",
    "fequency": "${dram_freq}"
  },
  "disk": ${disk},
  "vp": {
    "total": "${vp_total}",
    "used": "${vp_used}",
    "status": "${vp_status}",
    "core": "${vp_core}",
    "freq": "${vp_freq_hz}",
    "device": ${vp_device}
  },
  "network": ${net_json},
  "os": {
    "kernel": "${kernel}",
    "build_date": "${build_date}"
  },
  "sdk_version": "${sdk}",
  "username": "${user}",
  "hardware": {
        "chip": "${hardware}",
        "evk": "${bsp}"
  }
}
JSONEOF
}

get_raw_field_value() {
    local field="$1" json block body

    if [ "$field" = "network" ]; then
        get_networks_json
        return
    fi

    if [ "$field" = "disk" ]; then
        get_disk_space
        return
    fi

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

Without arguments: print full system JSON to stdout.
--get <field>      output formatted JSON value for a TOP-LEVEL key.
                   The result is always wrapped as {"key": value}.
-o, --output FILE  write output to FILE as well as stdout
--help             show this help message

Supported top-level keys:
  cpu, dram, disk, vp, network, os, sdk_version, username, hardware, system
  (system = full report, same as omitting --get)
HELP
    exit 0
fi

if [ -n "$field" ]; then
    if [ "$field" = "system" ]; then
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