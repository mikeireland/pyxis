#!/bin/bash

trap 'flush_cache $1 $2' EXIT

# Local fix 2026-12-07 (evening):
#  - When two camera servers on the same hub are stopped together (the two coarse metrology
#    cameras on Navis), both run this at the same moment, and ykushcmd cannot open one board
#    twice: one of them failed with "cannot claim interface / Unable to open device", its camera
#    was not power-cycled and could not be connected again. The calls now wait for each other.
#  - ykushcmd is tried without sudo first; that is enough where the udev rule 99-ykush.rules is
#    installed (Navis). Only if the board cannot be opened that way is sudo used, as before.
ykush(){
    lock=/tmp/pyxis_ykush_$(id -u).lock
    out=$(flock $lock ykushcmd "$@" 2>&1)
    if echo "$out" | grep -q -e "Unable to open" -e "cannot claim" -e "not found"; then
        cat ~/pyxis/screen_configs/pw | flock $lock sudo -S ykushcmd "$@"
    fi
}

flush_cache(){
    a=$1
    b=${a:1:1}
    if [ "$b" == "3" ]; then
        board=ykush3
    else
        board=ykush
    fi
    ykush $board -s $1 -d $2
    sleep 0.5
    ykush $board -s $1 -u $2
}

# Local fix 2026-12-07 (evening): tell the camera server which hub port its camera is on, so that
# it can power-cycle the camera itself when it stops delivering frames (see runFLIRCam.cpp).
export PYXIS_YKUSH_SERIAL=$1 PYXIS_YKUSH_PORT=$2

$3