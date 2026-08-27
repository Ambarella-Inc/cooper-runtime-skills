#!/bin/bash
# Phase A: load camera/sensor kernel modules (or board init on non-Lychee).
# Uses non-interactive sudo (-n) only — never prompts for or embeds a password.
#
# Exit codes:
#   0  — sensor/init ready
#  10  — permission required (caller should show manual_commands to the user)
#   1  — other failure

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SENSOR_NAME="${1:-}"
USE_DEFAULT_MODPROBE=0
if [ -z "${SENSOR_NAME}" ] || [ "${SENSOR_NAME}" = "os08a10_mipi_brg" ]; then
    USE_DEFAULT_MODPROBE=1
fi

PERMISSION_EXIT=10

emit_result() {
    # Machine-readable markers for start_video_stream.py
    echo "COOPER_LOAD_SENSOR_RESULT=$1"
    shift
    for cmd in "$@"; do
        [ -n "${cmd}" ] && echo "COOPER_MANUAL_COMMAND=${cmd}"
    done
}

is_permission_failure() {
    local output="$1"
    local rc="$2"
    if echo "${output}" | grep -qiE \
        'password is required|a terminal is required|sudo:[[:space:]]*a password|is not in the sudoers|permission denied|Operation not permitted|authentication is required|sorry, user .+ is not allowed'; then
        return 0
    fi
    # sudo -n typically exits 1 when a password would be required
    if [ "${rc}" -eq 1 ] && echo "${output}" | grep -qiE 'sudo:'; then
        return 0
    fi
    return 1
}

# True when the kernel module is already present (after a prior manual sudo modprobe).
module_is_loaded() {
    local mod="$1"
    [ -n "${mod}" ] && [ -d "/sys/module/${mod}" ]
}

run_sudo_modprobe() {
    # Args after optional --manual-bundle: modprobe argv.
    # Usage: run_sudo_modprobe --manual-bundle "cmd1" "cmd2" -- module args...
    local manual_cmds=()
    if [ "${1:-}" = "--manual-bundle" ]; then
        shift
        while [ $# -gt 0 ] && [ "$1" != "--" ]; do
            manual_cmds+=("$1")
            shift
        done
        [ "${1:-}" = "--" ] && shift
    fi
    local module="$1"
    local cmd_display="sudo modprobe $*"
    local out rc

    # After the user loads the driver manually, re-running start must not require sudo again.
    if module_is_loaded "${module}"; then
        echo -e "\n### module ${module} already loaded (/sys/module/${module}) — skip modprobe \n"
        return 0
    fi

    # Unprivileged modprobe succeeds when the module is already loaded on some images.
    echo -e "\n### modprobe $* \n"
    out="$(modprobe "$@" 2>&1)"
    rc=$?
    [ -n "${out}" ] && echo "${out}"
    if [ "${rc}" -eq 0 ] || module_is_loaded "${module}"; then
        return 0
    fi

    echo -e "\n### sudo -n modprobe $* \n"
    out="$(sudo -n modprobe "$@" 2>&1)"
    rc=$?
    [ -n "${out}" ] && echo "${out}"
    if [ "${rc}" -eq 0 ] || module_is_loaded "${module}"; then
        return 0
    fi
    if is_permission_failure "${out}" "${rc}"; then
        echo -e "\n\033[31m ERROR: **** Permission required for modprobe **** \033[0m"
        if [ "${#manual_cmds[@]}" -eq 0 ]; then
            manual_cmds=("${cmd_display}")
        fi
        emit_result "permission_required" "${manual_cmds[@]}"
        exit "${PERMISSION_EXIT}"
    fi
    echo -e "\n\033[31m ERROR: **** FrontGround Process: [${cmd_display}] return error ! **** \033[0m"
    emit_result "failed"
    exit 1
}

##############################################################################################################

UNAME_OUT="$(uname -a)"
echo -e "\n### uname -a \n"
echo "${UNAME_OUT}"

if echo "${UNAME_OUT}" | grep -qE "Lychee|Systech"; then
    if [ "${USE_DEFAULT_MODPROBE}" -eq 1 ]; then
        DEFAULT_MANUAL_1="sudo modprobe max96712 id=0x01 dts_addr=1 use_max20087=0"
        DEFAULT_MANUAL_2="sudo modprobe os08a10_mipi_brg brg_id=0x1"
        run_sudo_modprobe --manual-bundle "${DEFAULT_MANUAL_1}" "${DEFAULT_MANUAL_2}" -- \
            max96712 id=0x01 dts_addr=1 use_max20087=0
        run_sudo_modprobe --manual-bundle "${DEFAULT_MANUAL_1}" "${DEFAULT_MANUAL_2}" -- \
            os08a10_mipi_brg brg_id=0x1
    else
        CUSTOM_MANUAL="sudo modprobe ${SENSOR_NAME} vinc_id=0"
        run_sudo_modprobe --manual-bundle "${CUSTOM_MANUAL}" -- \
            "${SENSOR_NAME}" vinc_id=0
    fi
    sleep 1
else
    MANUAL_INIT="sudo init.sh --na"
    echo -e "\n### sudo -n init.sh --na \n"
    out="$(sudo -n init.sh --na 2>&1)"
    rc=$?
    [ -n "${out}" ] && echo "${out}"
    if [ "${rc}" -ne 0 ]; then
        # Fall back: init.sh may already be runnable without sudo on some images
        if ! is_permission_failure "${out}" "${rc}"; then
            echo -e "\n### init.sh --na (no sudo) \n"
            out2="$(init.sh --na 2>&1)"
            rc2=$?
            [ -n "${out2}" ] && echo "${out2}"
            if [ "${rc2}" -eq 0 ]; then
                emit_result "ok"
                exit 0
            fi
            if is_permission_failure "${out2}" "${rc2}"; then
                echo -e "\n\033[31m ERROR: **** Permission required for: [${MANUAL_INIT}] **** \033[0m"
                emit_result "permission_required" "${MANUAL_INIT}"
                exit "${PERMISSION_EXIT}"
            fi
            echo -e "\n\033[31m ERROR: **** FrontGround Process: [init.sh --na] return error ! **** \033[0m"
            emit_result "failed"
            exit 1
        fi
        echo -e "\n\033[31m ERROR: **** Permission required for: [${MANUAL_INIT}] **** \033[0m"
        emit_result "permission_required" "${MANUAL_INIT}"
        exit "${PERMISSION_EXIT}"
    fi
    sleep 1
fi

emit_result "ok"
exit 0
