#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Collect and verify autonomous Wi-Fi SSH cold-boot evidence (B1-B3) for any SpiralGalaxy device port.
set -euo pipefail

usage() {
  cat <<'USAGE' >&2
Usage: collect-physical-boot.sh [--profile <port.json>] <tag> [interface]
Environment variables:
  SPIRAL_KNOWN_HOSTS   Path to pre-pinned known_hosts (required)
  SPIRAL_SSH_KEY       Path to Ed25519 client private key (required)
  SPIRAL_HOST_ALIAS    HostKeyAlias (default: from --profile or spiral-g955n-r10)
  SPIRAL_IPV6          Link-local IPv6 (default: from --profile or fe80::53:47ff:fe95:5010)
  SPIRAL_SSH_PORT      SSH port (default: from --profile or 2222)
  SPIRAL_KERNEL        Expected uname -r (optional exact check)
  SPIRAL_FIXTURE_SHA   Optional expected FIXTURE_SHA256
  SPIRAL_OUT_DIR       Evidence output directory (default: ./evidence)
USAGE
  exit 64
}

PROFILE=""
if [[ "${1:-}" == "--profile" ]]; then
  [[ "$#" -ge 3 ]] || usage
  PROFILE="$2"
  shift 2
fi

[[ "$#" -ge 1 ]] || usage
TAG="$1"
IFACE="${2:-en0}"
KH="${SPIRAL_KNOWN_HOSTS:?Set SPIRAL_KNOWN_HOSTS}"
KEY="${SPIRAL_SSH_KEY:?Set SPIRAL_SSH_KEY}"
OUT_DIR="${SPIRAL_OUT_DIR:-./evidence}"

PROF_ALIAS="spiral-g955n-r10"
PROF_ADDR="fe80::53:47ff:fe95:5010"
PROF_PORT="2222"
if [[ -n "$PROFILE" ]]; then
  IFS=$'\t' read -r PROF_ALIAS PROF_ADDR PROF_PORT <<EOF
$(python3 -c 'import json,sys; n=json.load(open(sys.argv[1]))["network"]; print(f"{n[\"host_alias\"]}\t{n[\"wifi_link_local_ipv6\"]}\t{n[\"ssh_port\"]}")' "$PROFILE")
EOF
fi

ALIAS="${SPIRAL_HOST_ALIAS:-$PROF_ALIAS}"
ADDR="${SPIRAL_IPV6:-$PROF_ADDR}"
PORT="${SPIRAL_SSH_PORT:-$PROF_PORT}"
KERNEL="${SPIRAL_KERNEL:-}"

mkdir -p "$OUT_DIR"
LOG="${OUT_DIR}/physical-${TAG}-wifi.log"

SSH_OPTS=(
  -6 -T -p "$PORT" -i "$KEY"
  -o IdentitiesOnly=yes -o IdentityAgent=none -o BatchMode=yes
  -o ClearAllForwardings=yes -o StrictHostKeyChecking=yes
  -o "HostKeyAlias=${ALIAS}" -o "UserKnownHostsFile=${KH}"
  -o ConnectTimeout=4
)

CONNECTED=0
for i in $(seq 1 20); do
  if out=$(ssh "${SSH_OPTS[@]}" "spiral@${ADDR}%${IFACE}" status 2>/tmp/spiral-boot-poll.err); then
    echo "=== PHYSICAL ${TAG} AUTONOMOUS WIFI SSH (${IFACE}) POLL=${i} TIME=$(date '+%Y-%m-%d %H:%M:%S %Z') ===" | tee "$LOG"
    echo "=== status ===" | tee -a "$LOG"
    echo "$out" | tee -a "$LOG"
    CONNECTED=1
    break
  fi
  sleep 3
done

[[ "$CONNECTED" == 1 ]] || { echo "FAILED_TO_CONNECT_AUTONOMOUS_WIFI_${TAG}" >&2; exit 1; }

for cmd in boot-info smoke power ufs-info net-info wifi usb-state ramcheck; do
  echo "=== $cmd ===" | tee -a "$LOG"
  ssh "${SSH_OPTS[@]}" "spiral@${ADDR}%${IFACE}" "$cmd" 2>&1 | tee -a "$LOG"
done

if [[ -n "$KERNEL" ]]; then
  grep -qE "^SPIRAL_SSH_OK (DEBIAN=12|OS=[A-Za-z0-9._:-]+) ARCH=aarch64 KERNEL=${KERNEL} UID=10001 DISK_OVERLAY$" "$LOG"
else
  grep -qE '^SPIRAL_SSH_OK (DEBIAN=12|OS=[A-Za-z0-9._:-]+) ARCH=aarch64 KERNEL=[A-Za-z0-9._+-]+ UID=10001 DISK_OVERLAY$' "$LOG"
fi
grep -qx 'BOOT_MODE=DISK_OVERLAY' "$LOG"
grep -qx 'AUTOSTART=DISK_DEBIAN_PROFILE_AND_BOUNDED_OVERLAY_READY' "$LOG"
grep -qE '^OVERLAY_HEALTH=(SPIRAL_DEBIAN_OK|SPIRAL_ROOTFS_OK)$' "$LOG"
grep -qx 'SPIRAL_RAM_RW_CLEANUP_OK UID=10001' "$LOG"
if [[ -n "${SPIRAL_FIXTURE_SHA:-}" ]]; then
  grep -qx "FIXTURE_SHA256=${SPIRAL_FIXTURE_SHA}" "$LOG"
fi
echo "=== PHYSICAL_${TAG}_AUTONOMOUS_WIFI_PASS ===" | tee -a "$LOG"
