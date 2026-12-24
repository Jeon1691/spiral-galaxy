#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Collect and verify autonomous Wi-Fi SSH cold-boot evidence (B1-B3) on SM-G955N.
set -euo pipefail

usage() {
  cat <<'USAGE' >&2
Usage: collect-physical-boot.sh <tag> [interface]
Environment variables:
  SPIRAL_KNOWN_HOSTS   Path to pre-pinned known_hosts (required)
  SPIRAL_SSH_KEY       Path to Ed25519 client private key (required)
  SPIRAL_HOST_ALIAS    HostKeyAlias in known_hosts (default: spiral-g955n-r10)
  SPIRAL_IPV6          Link-local IPv6 address (default: fe80::53:47ff:fe95:5010)
  SPIRAL_KERNEL        Expected uname -r (default: 6.18.0-spiral-g955n-r25)
  SPIRAL_FIXTURE_SHA   Optional expected FIXTURE_SHA256
  SPIRAL_OUT_DIR       Evidence output directory (default: ./evidence)
USAGE
  exit 64
}

[ "$#" -ge 1 ] || usage
TAG="$1"
IFACE="${2:-en0}"
KH="${SPIRAL_KNOWN_HOSTS:?Set SPIRAL_KNOWN_HOSTS}"
KEY="${SPIRAL_SSH_KEY:?Set SPIRAL_SSH_KEY}"
ALIAS="${SPIRAL_HOST_ALIAS:-spiral-g955n-r10}"
ADDR="${SPIRAL_IPV6:-fe80::53:47ff:fe95:5010}"
KERNEL="${SPIRAL_KERNEL:-6.18.0-spiral-g955n-r25}"
OUT_DIR="${SPIRAL_OUT_DIR:-./evidence}"
mkdir -p "$OUT_DIR"
LOG="${OUT_DIR}/physical-${TAG}-wifi.log"

SSH_OPTS=(
  -6 -T -p 2222 -i "$KEY"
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

[ "$CONNECTED" = 1 ] || { echo "FAILED_TO_CONNECT_AUTONOMOUS_WIFI_${TAG}" >&2; exit 1; }

for cmd in boot-info smoke power ufs-info net-info wifi usb-state ramcheck; do
  echo "=== $cmd ===" | tee -a "$LOG"
  ssh "${SSH_OPTS[@]}" "spiral@${ADDR}%${IFACE}" "$cmd" 2>&1 | tee -a "$LOG"
done

grep -qx "SPIRAL_SSH_OK DEBIAN=12 ARCH=aarch64 KERNEL=${KERNEL} UID=10001 DISK_OVERLAY" "$LOG"
grep -qx 'BOOT_MODE=DISK_OVERLAY' "$LOG"
grep -qx 'AUTOSTART=DISK_DEBIAN_PROFILE_AND_BOUNDED_OVERLAY_READY' "$LOG"
grep -qx 'OVERLAY_HEALTH=SPIRAL_DEBIAN_OK' "$LOG"
grep -qx 'SPIRAL_RAM_RW_CLEANUP_OK UID=10001' "$LOG"
if [ -n "${SPIRAL_FIXTURE_SHA:-}" ]; then
  grep -qx "FIXTURE_SHA256=${SPIRAL_FIXTURE_SHA}" "$LOG"
fi
echo "=== PHYSICAL_${TAG}_AUTONOMOUS_WIFI_PASS ===" | tee -a "$LOG"
