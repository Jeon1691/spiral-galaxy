#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# One USB-relayed n53 trial. Keep this script, nr-ue and test.sim in private tmpfs.
set -eu
cd -- "$(dirname -- "$0")"
shopt -s nullglob
zones=()
battery=
for zone in /sys/class/thermal/thermal_zone*; do
    case "$(<"$zone/type")" in
        cpu*-thermal) zones+=("$zone/temp") ;;
        max170xx_battery) battery="$zone/temp" ;;
        *) continue ;;
    esac
done
if (( ${#zones[@]} == 0 )) || [[ ! -r "$battery" ]]; then
    echo "Missing CPU or battery temperature sensor" >&2
    exit 1
fi
sample() {
    local now _ sensor temp peak=-100000 hwm=0 tracked_pid=${1:-}
    read -r now _ </proc/uptime
    for sensor in "${zones[@]}"; do
        temp=$(<"$sensor")
        if (( temp > peak )); then peak=$temp; fi
    done
    if [[ -n "$tracked_pid" && -r /proc/$tracked_pid/status ]]; then
        while read -r key value _; do
            if [[ "$key" == VmHWM: ]]; then hwm=$value; break; fi
        done <"/proc/$tracked_pid/status" || :
    fi
    printf 'SAMPLE %s %d %d %d\n' "$now" "$peak" "$(<"$battery")" "$hwm"
}
printf 'SENSORS %d\n' "${#zones[@]}"
sample
./nr-ue ping --gnb 127.0.0.1:4556 --listen 127.0.0.1:4557 \
    --arfcn 497800 --ssb-arfcn 497770 --zmq-hz 7680000 --sim ./test.sim --to 10.45.0.1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || :' TERM INT EXIT
while kill -0 "$pid" 2>/dev/null; do
    sample "$pid"
    sleep 1
done
rc=0
wait "$pid" || rc=$?
trap - TERM INT EXIT
sample
exit "$rc"
