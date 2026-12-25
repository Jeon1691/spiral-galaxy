#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# SpiralGalaxy Bounded Overlay Headroom & Health Watchdog.
#
# Monitors usage of SpiralGalaxy's bounded writable state mount (256 MiB) and
# rotates/prunes oversized diagnostic logs before disk exhaustion can impact
# 24/7 headless services.
set -eu

STATE_MOUNT="${SPIRAL_STATE_MOUNT:-/run/spiral-state}"
LOG_DIR="${SPIRAL_LOG_DIR:-/run/spiral-diag}"
WARN_PCT="${SPIRAL_OVERLAY_WARN_PCT:-80}"
TRIM_LINES="${SPIRAL_LOG_TRIM_LINES:-200}"
REPORT_FILE="${SPIRAL_WATCHDOG_REPORT:-/run/spiral-diag/watchdog}"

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

used_pct=0
if [ -d "$STATE_MOUNT" ]; then
  used_pct=$(df -P "$STATE_MOUNT" 2>/dev/null | awk 'NR==2 { gsub(/%/, "", $5); print $5 }')
  case "$used_pct" in
    ''|*[!0-9]*) used_pct=0 ;;
  esac
fi

trimmed=0
if [ "$used_pct" -ge "$WARN_PCT" ] && [ -d "$LOG_DIR" ]; then
  for f in "$LOG_DIR"/*.log; do
    [ -f "$f" ] && [ -w "$f" ] || continue
    lines=$(wc -l < "$f" 2>/dev/null | tr -d ' ')
    if [ "${lines:-0}" -gt "$TRIM_LINES" ]; then
      tmp="${f}.trim.$$"
      tail -n "$TRIM_LINES" "$f" > "$tmp" 2>/dev/null && mv "$tmp" "$f" && trimmed=$((trimmed + 1)) || rm -f "$tmp"
    fi
  done
fi

status="OK"
[ "$used_pct" -ge "$WARN_PCT" ] && status="HIGH_USAGE"

report_dir=$(dirname "$REPORT_FILE")
[ -d "$report_dir" ] || mkdir -p "$report_dir" 2>/dev/null || :
line="WATCHDOG status=${status} state_used_pct=${used_pct} warn_pct=${WARN_PCT} logs_trimmed=${trimmed}"
printf '%s\n' "$line" > "$REPORT_FILE" 2>/dev/null || :
printf '%s\n' "$line"
