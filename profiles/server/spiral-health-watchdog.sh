#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Check free space on the active overlay. Never prune logs on another mount.
set -eu

STATE_MOUNT="${SPIRAL_STATE_MOUNT:-}"
LOG_DIR="${SPIRAL_LOG_DIR:-}"
WARN_PCT="${SPIRAL_OVERLAY_WARN_PCT:-80}"
TRIM_LINES="${SPIRAL_LOG_TRIM_LINES:-200}"
REPORT_FILE="${SPIRAL_WATCHDOG_REPORT:-/run/spiral-watchdog}"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --state-mount) STATE_MOUNT="$2"; shift 2 ;;
    --log-dir)     LOG_DIR="$2"; shift 2 ;;
    --warn-pct)    WARN_PCT="$2"; shift 2 ;;
    --trim-lines)  TRIM_LINES="$2"; shift 2 ;;
    --report)      REPORT_FILE="$2"; shift 2 ;;
    *)             echo "Unknown option: $1" >&2; exit 64 ;;
  esac
done

case "$WARN_PCT" in
  ''|*[!0-9]*) exit 64 ;;
  *) [ "$WARN_PCT" -le 100 ] || exit 64 ;;
esac
case "$TRIM_LINES" in
  ''|*[!0-9]*) exit 64 ;;
  *) [ "$TRIM_LINES" -gt 0 ] || exit 64 ;;
esac

# The server sees persist-root as / and has a private writable /run.
if [ -z "$STATE_MOUNT" ] && grep -qx DISK_OVERLAY /run/spiral-diag/boot-mode 2>/dev/null; then
  if [ -d /run/spiral-private ]; then
    STATE_MOUNT=/run/spiral-private/persist-root
  else
    STATE_MOUNT=/
  fi
fi

# Keep the device and mount point together. Different mounts can both be named "overlay".
usage_on_mount() {
  df_output=$(LC_ALL=C df -P "$1" 2>/dev/null) || return 1
  printf '%s\n' "$df_output" | awk '
    NR==2 && NF>=6 && $5 ~ /^[0-9]+%$/ {
      sub(/%$/, "", $5)
      printf "%s %s", $5, $1
      for (i=6; i<=NF; i++) printf " %s", $i
    }
  '
}

usage=""
if [ -n "$STATE_MOUNT" ] && [ -d "$STATE_MOUNT" ]; then
  usage=$(usage_on_mount "$STATE_MOUNT") || usage=""
fi
trimmed=0
used_pct=UNKNOWN
status=UNKNOWN
if [ -n "$usage" ]; then
  used_pct=${usage%% *}
  status=OK
  if [ "$used_pct" -ge "$WARN_PCT" ]; then
    status=HIGH_USAGE
    prefix=""
    if [ -z "$LOG_DIR" ]; then
      LOG_DIR="${STATE_MOUNT%/}/var/log"
      prefix=spiral-
    fi
    for f in "$LOG_DIR"/"$prefix"*.log; do
      [ -f "$f" ] && [ ! -L "$f" ] && [ -w "$f" ] || continue
      log_usage=$(usage_on_mount "$f") || continue
      [ "${log_usage#* }" = "${usage#* }" ] || continue
      # Keep append writers on the original inode. Require a complete tail
      # inside a bounded snapshot, and skip logs that grew while collecting it.
      bytes=$(wc -c < "$f") || continue
      tmp=$(mktemp -d "${f}.trim.XXXXXX") || continue
      if tail -c 1048576 "$f" > "$tmp/window" &&
         lines=$(wc -l < "$tmp/window") && [ "$lines" -gt "$TRIM_LINES" ] &&
         tail -n "$TRIM_LINES" "$tmp/window" > "$tmp/keep" &&
         [ -f "$f" ] && [ ! -L "$f" ] && [ "$(wc -c < "$f")" = "$bytes" ] &&
         cat "$tmp/keep" > "$f"; then
        trimmed=$((trimmed + 1))
      fi
      rm -f "$tmp/window" "$tmp/keep"
      rmdir "$tmp"
    done
  fi
fi

line="WATCHDOG status=${status} state_used_pct=${used_pct} warn_pct=${WARN_PCT} logs_trimmed=${trimmed}"
if ! mkdir -p "$(dirname "$REPORT_FILE")" || ! printf '%s\n' "$line" > "$REPORT_FILE"; then
  echo "WATCHDOG status=UNKNOWN reason=REPORT_FAILED state_used_pct=$used_pct logs_trimmed=$trimmed"
  exit 1
fi
printf '%s\n' "$line"
[ "$status" != UNKNOWN ]
