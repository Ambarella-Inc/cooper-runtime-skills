#!/bin/bash
# Compatibility wrapper: Phase A (load_sensor) then Phase B (start_encode).
# Prefer scripts/start_video_stream.py — it handles needs_manual_modprobe.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

resolve_encode_codec_flag() {
    case "${1,,}" in
        mjpeg|mjpg|m) echo "m" ;;
        h264|h.264|h) echo "h" ;;
        *)
            echo "ERROR: unknown encode codec '${1}' (use mjpeg or h264)" >&2
            exit 1
            ;;
    esac
}

ENCODE_CODEC="${COOPER_ENCODE_CODEC:-mjpeg}"
SENSOR_NAME=""

while [ $# -gt 0 ]; do
    case "$1" in
        --encode-codec)
            [ -n "${2:-}" ] || { echo "ERROR: --encode-codec requires a value (mjpeg or h264)" >&2; exit 1; }
            ENCODE_CODEC="$(resolve_encode_codec_flag "$2")"
            shift 2
            ;;
        --encode-codec=*)
            ENCODE_CODEC="$(resolve_encode_codec_flag "${1#*=}")"
            shift
            ;;
        *)
            SENSOR_NAME="$1"
            shift
            ;;
    esac
done

if [ -n "${SENSOR_NAME}" ]; then
    bash "${SCRIPT_DIR}/load_sensor.sh" "${SENSOR_NAME}"
else
    bash "${SCRIPT_DIR}/load_sensor.sh"
fi
load_rc=$?
if [ "${load_rc}" -ne 0 ]; then
    exit "${load_rc}"
fi

bash "${SCRIPT_DIR}/start_encode.sh" --encode-codec "${ENCODE_CODEC}"
exit $?
