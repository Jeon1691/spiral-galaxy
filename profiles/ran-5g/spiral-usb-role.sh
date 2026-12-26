#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Fail-safe USB-C dual-role controller and dead-man's-switch watchdog for SpiralGalaxy.
#
# Protects USB gadget recovery SSH (usb0) when switching a dual-role OTG node
# (such as Samsung Galaxy S20 Ultra SM-G988N r14-usb3-otg) into USB 3.0 Host
# mode for SDR attachment (USRP B210 / BladeRF 2.0 / LimeSDR).
#
# Safety invariants:
#   1. Boot default remains peripheral (usb0 recovery SSH active).
#   2. Refuses host/auto switch unless Wi-Fi (wlan0) has link + IP, unless
#      --force-no-wifi is explicitly passed.
#   3. Optional --lease <seconds> + continuous Wi-Fi watchdog automatically
#      reverts to peripheral mode if Wi-Fi drops for >20s or lease expires.
set -eu

USBC_DEV="${SPIRAL_USBC_DEV:-/sys/bus/i2c/devices/0-0025}"
POLICY_FILE="${USBC_DEV}/role_policy"
STATUS_FILE="${USBC_DEV}/usb_status"
WLAN_IFACE="${SPIRAL_WLAN_IFACE:-wlan0}"
WATCHDOG_PIDFILE="${SPIRAL_USB_WATCHDOG_PID:-/run/spiral-usb-role-guard.pid}"
WIFI_GRACE_SEC="${SPIRAL_USB_WIFI_GRACE:-20}"

usage() {
  cat <<'EOF'
Usage: spiral-usb-role <command> [options]

Commands:
  status                                  Show USB-C/PD, role, SuperSpeed, and charger telemetry
  peripheral                              Force peripheral (device) mode immediately and stop watchdog
  host [--lease SEC] [--force-no-wifi]    Switch to USB 3.0 Host mode with fail-safe Wi-Fi watchdog
  auto [--lease SEC] [--force-no-wifi]    Follow hardware CC/PD DataRole (PD Hub Host+Charge) safely
  confirm                                 Cancel an active lease timer while keeping Wi-Fi watchdog

Options:
  --lease SEC        Auto-revert to peripheral after SEC seconds unless confirmed (default: 0 = Wi-Fi guard only)
  --force-no-wifi    Allow host/auto transition even when wlan0 is down (NOT recommended)
EOF
}

wifi_is_healthy() {
  oper="/sys/class/net/${WLAN_IFACE}/operstate"
  [ -r "$oper" ] || return 1
  state=$(cat "$oper" 2>/dev/null || echo down)
  [ "$state" = "up" ] || return 1
  if command -v ip >/dev/null 2>&1; then
    ip -o addr show dev "$WLAN_IFACE" 2>/dev/null | grep -qE 'inet6? ' || return 1
  fi
  return 0
}

stop_watchdog() {
  if [ -r "$WATCHDOG_PIDFILE" ]; then
    oldpid=$(cat "$WATCHDOG_PIDFILE" 2>/dev/null || true)
    if [ -n "$oldpid" ] && kill -0 "$oldpid" 2>/dev/null; then
      kill "$oldpid" 2>/dev/null || true
    fi
    rm -f "$WATCHDOG_PIDFILE"
  fi
}

write_policy() {
  target="$1"
  if [ -w "$POLICY_FILE" ]; then
    printf '%s\n' "$target" > "$POLICY_FILE"
    return 0
  fi
  # Fallback for kernels exposing generic DWC3 debugfs mode without max77705 policy
  dwc_mode=""
  for candidate in /sys/kernel/debug/usb/*.usb/mode; do
    if [ -w "$candidate" ]; then
      dwc_mode="$candidate"
      break
    fi
  done
  if [ -n "$dwc_mode" ]; then
    case "$target" in
      peripheral) printf 'device\n' > "$dwc_mode" ;;
      host)       printf 'host\n' > "$dwc_mode" ;;
      auto)       printf 'otg\n' > "$dwc_mode" ;;
      *)          return 1 ;;
    esac
    return 0
  fi
  echo "ERROR: No writable USB role control found ($POLICY_FILE)" >&2
  return 1
}

show_status() {
  echo "=== MAX77705 USBC / PDIC ==="
  if [ -r "$STATUS_FILE" ]; then
    cat "$STATUS_FILE"
  else
    echo "status_file=absent ($STATUS_FILE)"
  fi

  echo "=== TYPE-C PORT ==="
  for p in /sys/class/typec/port*; do
    [ -d "$p" ] || continue
    echo "port=$(basename "$p") data_role=$(cat "$p/data_role" 2>/dev/null || echo n/a) power_role=$(cat "$p/power_role" 2>/dev/null || echo n/a) orientation=$(cat "$p/orientation" 2>/dev/null || echo n/a)"
  done

  echo "=== DWC3 UDC / USB ROLE ==="
  for u in /sys/class/udc/*; do
    [ -e "$u" ] || continue
    echo "udc=$(basename "$u") state=$(cat "$u/state" 2>/dev/null || echo n/a) current_speed=$(cat "$u/current_speed" 2>/dev/null || echo n/a) max_speed=$(cat "$u/maximum_speed" 2>/dev/null || echo n/a)"
  done
  for r in /sys/class/usb_role/*; do
    [ -e "$r" ] || continue
    if [ -r "$r/role" ]; then
      echo "role_switch=$(basename "$r") role=$(cat "$r/role" 2>/dev/null || echo n/a)"
    else
      echo "role_switch=$(basename "$r") state=bound"
    fi
  done

  echo "=== POWER SUPPLY ==="
  for ps in /sys/class/power_supply/*; do
    [ -d "$ps" ] || continue
    name=$(basename "$ps")
    st=$(cat "$ps/status" 2>/dev/null || echo n/a)
    on=$(cat "$ps/online" 2>/dev/null || echo n/a)
    cur=$(cat "$ps/current_now" 2>/dev/null || echo n/a)
    vol=$(cat "$ps/voltage_now" 2>/dev/null || echo n/a)
    icl=$(cat "$ps/input_current_limit" 2>/dev/null || echo n/a)
    echo "psu=$name status=$st online=$on current_uA=$cur voltage_uV=$vol icl_uA=$icl"
  done

  echo "=== USB HOST TREE (xHCI) ==="
  if command -v lsusb >/dev/null 2>&1; then
    lsusb -t 2>/dev/null || true
  else
    for d in /sys/bus/usb/devices/usb*; do
      [ -d "$d" ] || continue
      echo "roothub=$(basename "$d") speed=$(cat "$d/speed" 2>/dev/null || echo n/a)M product=$(cat "$d/product" 2>/dev/null || echo n/a)"
    done
  fi

  echo "=== RECOVERY GUARD ==="
  if wifi_is_healthy; then
    echo "wifi_${WLAN_IFACE}=healthy"
  else
    echo "wifi_${WLAN_IFACE}=unhealthy"
  fi
  if [ -r "$WATCHDOG_PIDFILE" ] && kill -0 "$(cat "$WATCHDOG_PIDFILE" 2>/dev/null || echo 0)" 2>/dev/null; then
    echo "watchdog=active pid=$(cat "$WATCHDOG_PIDFILE")"
  else
    echo "watchdog=inactive"
  fi
}

start_watchdog() {
  lease="$1"
  stop_watchdog
  (
    elapsed=0
    down_sec=0
    while :; do
      sleep 5
      elapsed=$((elapsed + 5))
      if [ "$lease" -gt 0 ] && [ "$elapsed" -ge "$lease" ]; then
        logger -t spiral-usb-role "Lease expired (${lease}s); reverting USB role to peripheral" 2>/dev/null || true
        write_policy peripheral || true
        rm -f "$WATCHDOG_PIDFILE"
        exit 0
      fi
      if wifi_is_healthy; then
        down_sec=0
      else
        down_sec=$((down_sec + 5))
        if [ "$down_sec" -ge "$WIFI_GRACE_SEC" ]; then
          logger -t spiral-usb-role "Wi-Fi ${WLAN_IFACE} down for ${down_sec}s; fail-safe reverting USB role to peripheral" 2>/dev/null || true
          write_policy peripheral || true
          rm -f "$WATCHDOG_PIDFILE"
          exit 0
        fi
      fi
    done
  ) </dev/null >/dev/null 2>&1 &
  echo "$!" > "$WATCHDOG_PIDFILE"
}

cmd="${1:-status}"
if [ $# -gt 0 ]; then
  shift
fi

lease=0
force_no_wifi=0
while [ $# -gt 0 ]; do
  case "$1" in
    --lease)
      shift
      [ $# -gt 0 ] || { echo "ERROR: --lease requires seconds" >&2; exit 2; }
      case "$1" in
        *[!0-9]*|"") echo "ERROR: --lease must be a non-negative integer" >&2; exit 2 ;;
        *) lease="$1" ;;
      esac
      ;;
    --force-no-wifi)
      force_no_wifi=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

case "$cmd" in
  status)
    show_status
    ;;
  peripheral|device)
    stop_watchdog
    write_policy peripheral
    echo "USB role policy set to peripheral (recovery SSH safe)."
    ;;
  host|auto)
    if [ "$force_no_wifi" -ne 1 ] && ! wifi_is_healthy; then
      echo "REFUSED: ${WLAN_IFACE} is not up with an IP address; keeping peripheral recovery mode." >&2
      echo "Pass --force-no-wifi only if you have alternate console/Odin access." >&2
      exit 1
    fi
    write_policy "$cmd"
    if [ "$force_no_wifi" -ne 1 ]; then
      start_watchdog "$lease"
      echo "USB role policy set to ${cmd} (Wi-Fi guard active; lease=${lease}s)."
    else
      echo "USB role policy set to ${cmd} (Wi-Fi guard bypassed)."
    fi
    ;;
  confirm)
    if [ -r "$POLICY_FILE" ]; then
      cur=$(cat "$POLICY_FILE" 2>/dev/null || echo peripheral)
      if [ "$cur" != "peripheral" ] && wifi_is_healthy; then
        start_watchdog 0
        echo "Lease timer cleared; continuous Wi-Fi fail-safe guard remains active (policy=${cur})."
      else
        stop_watchdog
        echo "Watchdog stopped (policy=${cur})."
      fi
    else
      stop_watchdog
    fi
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
