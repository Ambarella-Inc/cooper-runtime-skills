#!/bin/bash
# Phase B: start AAA, encode, and RTSP (assumes sensor/init already loaded).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LUA_CFG="${SCRIPT_DIR}/start_stream_A_1080p_stream_B_720p.lua"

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
ENCODE_CODEC="$(resolve_encode_codec_flag "${ENCODE_CODEC}")"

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
            echo "ERROR: unknown argument '$1' (start_encode.sh accepts --encode-codec only)" >&2
            exit 1
            ;;
    esac
done

##############################################################################################################

check_fg_proc_rval()
{
    if [ "$?" != "0" ]; then
        echo -e "\n\033[31m ERROR: **** FrontGround Process: [$1] return error ! **** \033[0m"
        echo -e "\033[31m ==================================================================== \033[0m"
        exit 1
    fi
}

check_bg_proc_rval()
{
    if [ "$(ps | grep "$!" | grep -v grep)" = "" ]; then
        echo -e "\n\033[31m ERROR: **** BackGround Process: [$1] return error ! **** \033[0m"
        echo -e "\033[31m ==================================================================== \033[0m"
        exit 1
    fi
}

##############################################################################################################

echo -e "\n### test_aaa_service -a > /dev/null & \n"
test_aaa_service -a > /dev/null &
sleep 1 && check_bg_proc_rval "test_aaa_service -a > /dev/null &"

echo -e "\n### test_encode --resource-cfg ${LUA_CFG}  -A -b 0 -${ENCODE_CODEC} 1920x1080 -e -B -b 2 -${ENCODE_CODEC} 720x480 -e --enc-mode 0   --app-img-profile 10 --no-vout-reset \n"
test_encode --resource-cfg "${LUA_CFG}" -A -b 0 -"${ENCODE_CODEC}" 1920x1080 -e -B -b 2 -"${ENCODE_CODEC}" 720x480 -e --enc-mode 0 --app-img-profile 10 --no-vout-reset
check_fg_proc_rval "test_encode --resource-cfg ${LUA_CFG} -A -b 0 -${ENCODE_CODEC} 1920x1080 -e -B -b 2 -${ENCODE_CODEC} 720x480 -e --enc-mode 0 --app-img-profile 10 --no-vout-reset" && sleep 1

echo -e "\n### rtsp_server & \n"
rtsp_server &
sleep 1 && check_bg_proc_rval "rtsp_server &"

#end
