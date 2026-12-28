#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Runs only in the pinned Open5GS container. Assign a loopback address per NF.
set -euo pipefail

timeout 60 sh -ec 'until test -f /tmp/db-ready; do sleep 0.1; done'
cd /opt/open5gs/etc/open5gs
export DB_URI=mongodb://127.0.0.1/open5gs
start_nf() {
    local nf=$1 ip=$2
    # Preserve the original URI scheme. Resolve both internal services only on loopback.
    sed -e 's/^  path:$/  file:/; s/^    file: /    path: /' \
        -e "s/dev: eth0/address: 127.0.0.$ip/g" \
        -e 's|://nrf:|://127.0.0.10:|g; s|://scp:|://127.0.0.200:|g' \
        -e 's/address: upf/address: 127.0.0.7/g; s/localhost/127.0.0.1/g' \
        -e 's/mcc: 999/mcc: 001/g; s/mnc: 70/mnc: 01/g; s/tac: 1$/tac: 7/' \
        -e '/^    - subnet: 2001:db8:/,+1d; /freeDiameter:/d; s/enabled: auto/enabled: no/' \
        "$nf.yaml" >"/tmp/$nf.yaml"
    "open5gs-${nf}d" -c "/tmp/$nf.yaml" &
}

wait_sbi() {
    local endpoint=$1 deadline=$((SECONDS + 5))
    until ss -ltn | grep -Fq "127.0.0.$endpoint:7777"; do
        (( SECONDS < deadline )) || exit 1
        sleep 0.05
    done
}

start_nf nrf 10
wait_sbi 10
start_nf scp 200
wait_sbi 200
start_nf upf 7
start_nf udr 20
start_nf udm 12
start_nf ausf 11
start_nf nssf 14
start_nf bsf 15
start_nf pcf 13
start_nf smf 4
start_nf amf 5

# Logs are fresh per run. Require every SBI client, SCTP and the user plane.
cd /opt/open5gs/var/log/open5gs
deadline=$((SECONDS + 30))
for nf in scp udr udm ausf nssf bsf pcf smf amf; do
    until grep -Fqs "NF registered [Heartbeat" "$nf.log"; do
        (( SECONDS < deadline )) || exit 1
        sleep 0.1
    done
done
until grep -qs "PFCP associated" smf.log &&
    grep -q "38412.*127.0.0.5" /proc/net/sctp/eps &&
    curl -fsS http://127.0.0.5:9090/metrics >/dev/null; do
    (( SECONDS < deadline )) || exit 1
    sleep 0.2
done
touch /tmp/core-ready
wait -n
exit 1
