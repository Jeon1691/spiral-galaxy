#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Isolated PLMN 00101. The only network interfaces are lo and ogstun.
set -eu

[ "$#" -eq 2 ] || { echo "usage: $0 NAME TEMP_DIR" >&2; exit 2; }
name=$1
case "$name" in
    ''|[!a-zA-Z0-9]*|*[!a-zA-Z0-9_.-]*) echo "Invalid Docker name" >&2; exit 2 ;;
    *) ;;
esac
dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
out=$(CDPATH='' cd -- "$2" && pwd -P)
image=gradiant/open5gs:2.7.2
label="org.spiralgalaxy.nrwave=$name"
gateway=$(cat "$dir/ue-gateway.cidr")
umask 077

# Only the disposable TUN setup process gets NET_ADMIN. Network functions run
# as the unprivileged image user. No published ports, forwarding or NAT.
anchor=$(docker run --pull=never -d --network none --name "$name" --label "$label" \
    --cap-drop ALL --device /dev/net/tun --entrypoint /bin/bash \
    --mount "type=bind,src=$dir/services.sh,dst=/services.sh,readonly" "$image" /services.sh)
stage="SCTP and TUN setup"
mongo=''
cleanup() {
    echo "Isolated 5G core failed during $stage" >&2
    if [ -n "${mongo:-}" ]; then docker rm -fv "$mongo" >/dev/null || :; fi
    docker rm -fv "$anchor" >/dev/null || :
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

docker run --pull=never --rm --network "container:$anchor" --user 0 \
    --cap-drop ALL --cap-add NET_ADMIN --device /dev/net/tun \
    --env UE_GATEWAY="$gateway" --entrypoint /bin/sh "$image" -ec '
        test -r /proc/net/sctp/eps || { echo "Linux SCTP required" >&2; exit 1; }
        ip tuntap add dev ogstun mode tun user open5gs
        ip addr add "$UE_GATEWAY" dev ogstun
        ip link set ogstun up
    '

stage="ephemeral MongoDB setup"
mongo=$(docker run --pull=never -d --network "container:$anchor" --name "$name-db" \
    --label "$label" --cap-drop ALL --user mongodb --entrypoint mongod \
    --tmpfs /data/db:mode=0700,uid=999,gid=999 --tmpfs /data/configdb:mode=0700,uid=999,gid=999 \
    --mount "type=bind,src=$dir/subscriber.js,dst=/subscriber.js,readonly" \
    mongo:7 --bind_ip 127.0.0.1 --wiredTigerCacheSizeGB 0.25)
stage="test subscriber provisioning"
docker exec "$mongo" timeout 30 bash -ec '
    until (: >/dev/tcp/127.0.0.1/27017) 2>/dev/null; do sleep 0.1; done
    mongosh --norc --quiet mongodb://127.0.0.1/open5gs --file /subscriber.js >/dev/null 2>&1
'
stage="Open5GS registration and UPF association"
docker exec "$anchor" timeout 45 sh -ec '
    touch /tmp/db-ready
    until test -f /tmp/core-ready; do sleep 0.2; done
'
# Retain only a readiness receipt. Raw Docker logs stay in the disposable lab.
stage="receipt creation"
receipt=$(mktemp "$out/core-ready.XXXXXXXX")
echo "NRWAVE_CORE_READY amf=127.0.0.5 upf=127.0.0.7 gateway=${gateway%/*}" >"$receipt"
cat "$receipt"
trap - EXIT HUP INT TERM
