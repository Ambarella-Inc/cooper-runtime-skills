#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LUA_CFG="${SCRIPT_DIR}/start_stream_A_1080p_stream_B_720p.lua"
SENSOR_NAME="${1:-}"
DEFAULT_MODPROBE='echo "ambarella" | sudo -S modprobe max96712 id=0x01 dts_addr=1 use_max20087=0 && echo "ambarella" | sudo -S modprobe os08a10_mipi_brg brg_id=0x1'
USE_DEFAULT_MODPROBE=0
if [ -z "${SENSOR_NAME}" ] || [ "${SENSOR_NAME}" = "os08a10_mipi_brg" ]; then
    USE_DEFAULT_MODPROBE=1
fi

##############################################################################################################
### These functions are saved so that the generated script can run independently

# Must closely follow CMD
check_fg_proc_rval()
{
    if [ "$?" != "0" ]; then
        echo -e "\n\033[31m ERROR: **** FrontGround Process: [$1] return error ! **** \033[0m"
        echo -e "\033[31m ==================================================================== \033[0m"
        exit 1
    fi
}

# Check after sleep
check_bg_proc_rval()
{
    if [ "$(ps | grep "$!" | grep -v grep)" = "" ]; then
        echo -e "\n\033[31m ERROR: **** BackGround Process: [$1] return error ! **** \033[0m"
        echo -e "\033[31m ==================================================================== \033[0m"
        exit 1
    fi
}

##############################################################################################################

UNAME_OUT="$(uname -a)"
echo -e "\n### uname -a \n"
echo "${UNAME_OUT}"

if echo "${UNAME_OUT}" | grep -qE "Lychee|Systech"; then
    if [ "${USE_DEFAULT_MODPROBE}" -eq 1 ]; then
        MODPROBE_CMD="${DEFAULT_MODPROBE}"
    else
        MODPROBE_CMD="echo \"ambarella\" | sudo -S modprobe ${SENSOR_NAME} vinc_id=0"
    fi

    echo -e "\n### ${MODPROBE_CMD} \n"
    if [ "${USE_DEFAULT_MODPROBE}" -eq 1 ]; then
        echo "ambarella" | sudo -S modprobe max96712 id=0x01 dts_addr=1 use_max20087=0 && echo "ambarella" | sudo -S modprobe os08a10_mipi_brg brg_id=0x1
        check_fg_proc_rval "${MODPROBE_CMD}" && sleep 1
    else
        echo "ambarella" | sudo -S modprobe ${SENSOR_NAME} vinc_id=0
        check_fg_proc_rval "${MODPROBE_CMD}" && sleep 1
    fi
else
    echo -e "\n### init.sh --na \n"
    init.sh --na
    check_fg_proc_rval "init.sh --na" && sleep 1
fi

echo -e "\n### test_aaa_service -a > /dev/null & \n"
test_aaa_service -a > /dev/null &
sleep 1 && check_bg_proc_rval "test_aaa_service -a > /dev/null &"

echo -e "\n### test_encode --resource-cfg ${LUA_CFG}  -A -b 0 -h 1920x1080 -e -B -b 2 -h 720x480 -e --enc-mode 0   --app-img-profile 10 --no-vout-reset \n"
test_encode --resource-cfg "${LUA_CFG}" -A -b 0 -h 1920x1080 -e -B -b 2 -h 720x480 -e --enc-mode 0 --app-img-profile 10 --no-vout-reset
check_fg_proc_rval "test_encode --resource-cfg ${LUA_CFG} -A -b 0 -h 1920x1080 -e -B -b 2 -h 720x480 -e --enc-mode 0 --app-img-profile 10 --no-vout-reset" && sleep 1

echo -e "\n### rtsp_server & \n"
rtsp_server &
sleep 1 && check_bg_proc_rval "rtsp_server &"




#end

