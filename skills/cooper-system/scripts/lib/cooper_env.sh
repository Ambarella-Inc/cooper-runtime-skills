#!/bin/bash
# cooper_env.sh library — resolve AMBARELLA_ARCH / SYS_BOARD_BSP on Cooper devices.
# Source from run.sh or other cooper-system scripts; do not execute directly.

_COOPER_ENV_PROFILE="/etc/profile.d/ambarella_cooper_env.sh"
_COOPER_ENV_CONF="/etc/ambarella.conf"

cooper_trim_quotes() {
    local value="$1"
    value="${value#\"}"
    value="${value%\"}"
    value="${value#\'}"
    value="${value%\'}"
    printf '%s' "$value"
}

cooper_parse_export_from_file() {
    local file="$1"
    local var_name="$2"

    if [ ! -r "$file" ]; then
        return 1
    fi

    local line value
    line=$(grep -m1 "^export ${var_name}=" "$file" 2>/dev/null || true)
    [ -z "$line" ] && return 1

    value=$(printf '%s' "$line" | cut -d'=' -f2-)
    value=$(cooper_trim_quotes "$value")
    [ -z "$value" ] && return 1

    printf '%s' "$value"
}

cooper_resolve_var() {
    local var_name="$1"
    local env_value="${!var_name:-}"

    if [ -n "$env_value" ]; then
        printf '%s' "$env_value"
        return 0
    fi

    local value
    value=$(cooper_parse_export_from_file "$_COOPER_ENV_PROFILE" "$var_name") && {
        printf '%s' "$value"
        return 0
    }
    value=$(cooper_parse_export_from_file "$_COOPER_ENV_CONF" "$var_name") && {
        printf '%s' "$value"
        return 0
    }

    return 1
}

cooper_resolve_arch() {
    cooper_resolve_var "AMBARELLA_ARCH"
}

cooper_resolve_bsp() {
    cooper_resolve_var "SYS_BOARD_BSP"
}

cooper_normalize_chipset() {
    local arch="$1"
    printf '%s' "$arch" | tr '_' '-'
}

cooper_is_device() {
    local arch
    arch=$(cooper_resolve_arch 2>/dev/null || true)
    [ -n "$arch" ]
}

# Known ARM cluster counts per AMBARELLA_ARCH (Cooper Pro N1-655 is dual-cluster).
# Unknown arches default to 1 (Linux-visible cores only).
cooper_cluster_count_for_arch() {
    local arch="$1"
    arch=$(printf '%s' "$arch" | tr '[:upper:]' '[:lower:]' | tr '-' '_')
    case "$arch" in
        n1_655) printf '%s' 2 ;;
        *) printf '%s' 1 ;;
    esac
}
