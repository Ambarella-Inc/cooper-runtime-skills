#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/cooper_env.sh
source "${SCRIPT_DIR}/lib/cooper_env.sh"

show_help() {
    cat <<'HELP'
Usage: cooper_env.sh [--arch | --chipset | --bsp | --is-device | --export | --hardware-json | --help]

Resolve Cooper device environment from (in order):
  1. Shell environment ($AMBARELLA_ARCH / $SYS_BOARD_BSP)
  2. /etc/profile.d/ambarella_cooper_env.sh
  3. /etc/ambarella.conf

Options:
  --arch            Print AMBARELLA_ARCH (e.g. n1_655). Exit 1 if not found.
  --chipset         Print normalized chipset (underscores → hyphens, e.g. n1-655).
  --bsp             Print SYS_BOARD_BSP (e.g. n1_655_cooper_pro). Exit 1 if not found.
  --is-device       Print on-device or not-on-device. Exit 0 when arch is resolvable.
  --export          Print export lines for eval (arch and bsp when available).
  --hardware-json   Print JSON with arch, chip, chipset, evk, on_device.
  --help            Show this help.

Other Cooper skills should call this script instead of duplicating grep logic.
HELP
}

cmd_arch() {
    local arch
    arch=$(cooper_resolve_arch) || {
        echo "AMBARELLA_ARCH not found in env or system config" >&2
        return 1
    }
    printf '%s\n' "$arch"
}

cmd_chipset() {
    local arch chipset
    arch=$(cooper_resolve_arch) || {
        echo "AMBARELLA_ARCH not found in env or system config" >&2
        return 1
    }
    chipset=$(cooper_normalize_chipset "$arch")
    printf '%s\n' "$chipset"
}

cmd_bsp() {
    local bsp
    bsp=$(cooper_resolve_bsp) || {
        echo "SYS_BOARD_BSP not found in env or system config" >&2
        return 1
    }
    printf '%s\n' "$bsp"
}

cmd_is_device() {
    if cooper_is_device; then
        echo "on-device"
        return 0
    fi
    echo "not-on-device"
    return 1
}

cmd_export() {
    local arch bsp
    arch=$(cooper_resolve_arch) || {
        echo "AMBARELLA_ARCH not found in env or system config" >&2
        return 1
    }
    printf 'export AMBARELLA_ARCH=%q\n' "$arch"
    if bsp=$(cooper_resolve_bsp 2>/dev/null); then
        printf 'export SYS_BOARD_BSP=%q\n' "$bsp"
    fi
}

cmd_hardware_json() {
    local arch bsp chipset on_device="false"
    arch=$(cooper_resolve_arch 2>/dev/null || true)
    bsp=$(cooper_resolve_bsp 2>/dev/null || true)

    if [ -n "$arch" ]; then
        on_device="true"
        chipset=$(cooper_normalize_chipset "$arch")
    else
        arch="unknown"
        chipset="unknown"
    fi
    [ -z "$bsp" ] && bsp="unknown"

    cat <<JSON
{"arch":"${arch}","chip":"${arch}","chipset":"${chipset}","evk":"${bsp}","on_device":${on_device}}
JSON

    [ "$on_device" = "true" ]
}

if [ $# -eq 0 ]; then
    show_help
    exit 0
fi

case "$1" in
    --arch) cmd_arch ;;
    --chipset) cmd_chipset ;;
    --bsp) cmd_bsp ;;
    --is-device) cmd_is_device ;;
    --export) cmd_export ;;
    --hardware-json) cmd_hardware_json ;;
    --help|-h) show_help ;;
    *)
        echo "Unknown option: $1" >&2
        show_help >&2
        exit 1
        ;;
esac
