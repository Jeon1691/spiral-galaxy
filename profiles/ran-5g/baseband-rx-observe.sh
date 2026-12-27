#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Read-only passive phone baseband RX observation helper (ADB + optional SCAT probe).
# Never transmits RF and never modifies device settings.
set -eu

OUT_DIR="${1:-./baseband-rx-capture}"
SERIAL="${ADB_SERIAL:-}"
RADIO_LINES="${SPIRAL_RADIO_LINES:-800}"
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd)

if ! command -v adb >/dev/null 2>&1; then
  echo "ERROR: adb not found in PATH. Install Android platform-tools first." >&2
  exit 1
fi

adb_run() {
  if [ -n "$SERIAL" ]; then
    adb -s "$SERIAL" "$@"
  else
    adb "$@"
  fi
}

state=$(adb_run get-state 2>/dev/null || true)
if [ "$state" != "device" ]; then
  echo "ERROR: No authorized Android handset detected over ADB (state=${state:-none})." >&2
  echo "Enable USB Debugging on your Android handset and accept the RSA prompt." >&2
  exit 1
fi

mkdir -p "$OUT_DIR"
if [ -n "$SERIAL" ]; then
  python3 "$REPO_ROOT/tools/baseband_rx_analyze.py" \
    --live-adb --serial "$SERIAL" --radio-lines "$RADIO_LINES" --out "$OUT_DIR"
else
  python3 "$REPO_ROOT/tools/baseband_rx_analyze.py" \
    --live-adb --radio-lines "$RADIO_LINES" --out "$OUT_DIR"
fi

# Read-only check for optional modem diagnostic nodes (SCAT OTA RRC/NAS PCAP)
diag_nodes=$(adb_run shell 'ls /dev/umts_dm0 /dev/diag 2>/dev/null || true' | tr '\r' ' ')
if [ -n "$diag_nodes" ]; then
  echo "MODEM_DIAG_NODES_PRESENT: $diag_nodes"
  echo "Tip: On authorized rooted lab DUTs, run SCAT in read-only mode to export GSMTAP PCAP."
else
  echo "MODEM_DIAG_NODES: unprivileged/absent (using non-root ADB telephony + radio logcat mode)"
fi
echo "BASEBAND_RX_CAPTURE_OK out=$OUT_DIR"
