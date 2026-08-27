#!/bin/bash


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

echo -e "\n### test_encode --idle --nopreview --no-vout-reset \n"
test_encode --idle --nopreview --no-vout-reset
check_fg_proc_rval "test_encode --idle --nopreview --no-vout-reset" && sleep 1

killall -15 test_aaa_service 2>/dev/null || true
killall -15 rtsp_server 2>/dev/null || true

exit 0

#end

