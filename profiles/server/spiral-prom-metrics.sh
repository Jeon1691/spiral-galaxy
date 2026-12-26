#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# SpiralGalaxy Prometheus node_exporter textfile collector.
# Writes atomic Prometheus exposition metrics to /var/lib/prometheus/node-exporter/spiral.prom
# for scraping by node_exporter --collector.textfile.directory=/var/lib/prometheus/node-exporter
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

OUT_DIR="${SPIRAL_PROM_DIR:-/var/lib/prometheus/node-exporter}"
OUT_FILE="$OUT_DIR/spiral.prom"
TMP_FILE="$OUT_FILE.tmp.$$"
DIAG_DIR="${SPIRAL_DIAG_DIR:-/run/spiral-diag}"

mkdir -p "$OUT_DIR"

model="unknown"
[ -r /etc/spiral-device.conf ] && . /etc/spiral-device.conf
[ -n "${SPIRAL_DEVICE_MODEL:-}" ] && model="$SPIRAL_DEVICE_MODEL"

emit_metrics() {
  echo "# HELP spiral_node_info Static SpiralGalaxy node metadata."
  echo "# TYPE spiral_node_info gauge"
  printf 'spiral_node_info{model="%s",kernel="%s",arch="%s"} 1\n' \
    "$model" "$(uname -r)" "$(uname -m)"

  # Boot count & mode
  boot_count=0
  if [ -r "$DIAG_DIR/boot-count" ]; then
    read -r boot_count < "$DIAG_DIR/boot-count" 2>/dev/null || boot_count=0
  fi
  case "$boot_count" in ''|*[!0-9]*) boot_count=0 ;; *) : ;; esac
  echo "# HELP spiral_boot_count Persistent cold boot counter from bounded state overlay."
  echo "# TYPE spiral_boot_count counter"
  printf 'spiral_boot_count %s\n' "$boot_count"

  overlay_ok=0
  if [ -r "$DIAG_DIR/boot-mode" ] && grep -qx 'DISK_OVERLAY' "$DIAG_DIR/boot-mode" 2>/dev/null; then
    overlay_ok=1
  fi
  echo "# HELP spiral_disk_overlay_active 1 when running on verified DISK_OVERLAY persistence."
  echo "# TYPE spiral_disk_overlay_active gauge"
  printf 'spiral_disk_overlay_active %s\n' "$overlay_ok"

  # Battery, wall-power charger, and estimated battery power telemetry (vendor-agnostic power_supply scan)
  bat_cap=""
  bat_uv=""
  bat_ua=""
  bat_temp=""
  bat_charging=0
  wall_online=0
  wall_icl_ua=""
  for d in /sys/class/power_supply/*; do
    [ -r "$d/type" ] || continue
    read -r ptype < "$d/type" 2>/dev/null || continue
    if [ "$ptype" = "Battery" ] && [ -z "$bat_cap" ]; then
      [ -r "$d/capacity" ] && read -r bat_cap < "$d/capacity" 2>/dev/null || :
      [ -r "$d/voltage_now" ] && read -r bat_uv < "$d/voltage_now" 2>/dev/null || :
      [ -r "$d/current_now" ] && read -r bat_ua < "$d/current_now" 2>/dev/null || :
      [ -r "$d/temp" ] && read -r bat_temp < "$d/temp" 2>/dev/null || :
      if [ -r "$d/status" ]; then
        read -r bst < "$d/status" 2>/dev/null || bst=""
        [ "$bst" = "Charging" ] && bat_charging=1
      fi
    elif [ "$ptype" = "USB" ] || [ "$ptype" = "Mains" ]; then
      if [ -r "$d/online" ]; then
        read -r onv < "$d/online" 2>/dev/null || onv=0
        [ "$onv" = "1" ] && wall_online=1
      fi
      if [ -z "$wall_icl_ua" ] && [ -r "$d/input_current_limit" ]; then
        read -r wall_icl_ua < "$d/input_current_limit" 2>/dev/null || :
      fi
    fi
  done

  echo "# HELP spiral_wall_power_online 1 when external USB/Mains wall power is online, 0 on battery."
  echo "# TYPE spiral_wall_power_online gauge"
  printf 'spiral_wall_power_online %s\n' "$wall_online"
  if [ -n "$wall_icl_ua" ]; then
    echo "# HELP spiral_wall_input_current_limit_amps Configured USB/wall input current limit in amps."
    echo "# TYPE spiral_wall_input_current_limit_amps gauge"
    awk -v v="$wall_icl_ua" 'BEGIN { printf "spiral_wall_input_current_limit_amps %.4f\n", v / 1000000.0 }'
  fi

  if [ -n "$bat_cap" ]; then
    echo "# HELP spiral_battery_capacity_percent Battery state of charge (0-100)."
    echo "# TYPE spiral_battery_capacity_percent gauge"
    printf 'spiral_battery_capacity_percent %s\n' "$bat_cap"
    echo "# HELP spiral_battery_charging 1 if battery status is Charging, 0 otherwise."
    echo "# TYPE spiral_battery_charging gauge"
    printf 'spiral_battery_charging %s\n' "$bat_charging"
  fi
  if [ -n "$bat_uv" ]; then
    echo "# HELP spiral_battery_voltage_volts Battery pack voltage in volts."
    echo "# TYPE spiral_battery_voltage_volts gauge"
    awk -v v="$bat_uv" 'BEGIN { printf "spiral_battery_voltage_volts %.4f\n", v / 1000000.0 }'
  fi
  if [ -n "$bat_ua" ]; then
    echo "# HELP spiral_battery_current_amps Battery current in amps (0 when charge-paused)."
    echo "# TYPE spiral_battery_current_amps gauge"
    awk -v v="$bat_ua" 'BEGIN { printf "spiral_battery_current_amps %.4f\n", v / 1000000.0 }'
  fi
  if [ -n "$bat_uv" ] && [ -n "$bat_ua" ]; then
    echo "# HELP spiral_battery_power_watts Instantaneous battery pack power in watts (V * I)."
    echo "# TYPE spiral_battery_power_watts gauge"
    awk -v v="$bat_uv" -v i="$bat_ua" 'BEGIN { printf "spiral_battery_power_watts %.4f\n", (v / 1000000.0) * (i / 1000000.0) }'
  fi
  if [ -n "$bat_temp" ]; then
    echo "# HELP spiral_battery_temperature_celsius Battery pack temperature in Celsius."
    echo "# TYPE spiral_battery_temperature_celsius gauge"
    awk -v v="$bat_temp" 'BEGIN { printf "spiral_battery_temperature_celsius %.1f\n", v / 10.0 }'
  fi

  # Charger guard register (MAX77865 CHG_CNFG_00 or similar)
  for c in /sys/bus/i2c/devices/*; do
    [ -r "$c/chg_cnfg00_raw" ] || continue
    read -r cnfg_raw < "$c/chg_cnfg00_raw" 2>/dev/null || continue
    cnfg_dec=$(printf '%d' "$cnfg_raw" 2>/dev/null || echo -1)
    if [ "$cnfg_dec" -ge 0 ]; then
      echo "# HELP spiral_charger_cnfg00_raw Raw PMIC charger mode register value (e.g. 0x14=20 buck-only, 0x15=21 charging)."
      echo "# TYPE spiral_charger_cnfg00_raw gauge"
      printf 'spiral_charger_cnfg00_raw %s\n' "$cnfg_dec"
    fi
    break
  done

  # Hardware thermal sensors (hwmon multi-channel TMU + thermal_zone fallback)
  echo "# HELP spiral_hwmon_temperature_celsius Hardware monitor sensor temperatures in Celsius."
  echo "# TYPE spiral_hwmon_temperature_celsius gauge"
  for h in /sys/class/hwmon/hwmon*; do
    [ -d "$h" ] || continue
    hname=$(cat "$h/name" 2>/dev/null | tr -cd 'a-zA-Z0-9_-' || basename "$h")
    for inp in "$h"/temp*_input; do
      [ -r "$inp" ] || continue
      val=$(cat "$inp" 2>/dev/null) || continue
      case "$val" in ''|*[!0-9-]*) continue ;; *) : ;; esac
      lbl_f="${inp%_input}_label"
      lbl=$(cat "$lbl_f" 2>/dev/null | tr -cd 'a-zA-Z0-9_-' || basename "$inp" _input)
      awk -v chip="$hname" -v sensor="$lbl" -v mv="$val" \
        'BEGIN { printf "spiral_hwmon_temperature_celsius{chip=\"%s\",sensor=\"%s\"} %.2f\n", chip, sensor, mv / 1000.0 }'
    done
  done

  echo "# HELP spiral_thermal_zone_celsius Linux thermal_zone temperatures in Celsius."
  echo "# TYPE spiral_thermal_zone_celsius gauge"
  for z in /sys/class/thermal/thermal_zone*; do
    [ -r "$z/temp" ] || continue
    val=$(cat "$z/temp" 2>/dev/null) || continue
    case "$val" in ''|*[!0-9-]*) continue ;; *) : ;; esac
    ztype=$(cat "$z/type" 2>/dev/null | tr -cd 'a-zA-Z0-9_-' || basename "$z")
    awk -v zone="$ztype" -v mv="$val" \
      'BEGIN { printf "spiral_thermal_zone_celsius{zone=\"%s\"} %.2f\n", zone, mv / 1000.0 }'
  done

  # A/B OTA slot state
  ota_line=""
  if [ -r "$DIAG_DIR/ota-slot-live" ]; then
    read -r ota_line < "$DIAG_DIR/ota-slot-live" 2>/dev/null || :
  elif [ -r "$DIAG_DIR/ota-slot" ]; then
    read -r ota_line < "$DIAG_DIR/ota-slot" 2>/dev/null || :
  fi
  if [ -n "$ota_line" ]; then
    slot=$(printf '%s\n' "$ota_line" | awk '{for(i=1;i<=NF;i++){if($i~/^ACTIVE_SLOT=/){sub(/^ACTIVE_SLOT=/,"",$i);print $i;exit}}}')
    [ -n "$slot" ] || slot=$(printf '%s\n' "$ota_line" | awk '{for(i=1;i<=NF;i++){if($i~/^SLOT=/){sub(/^SLOT=/,"",$i);print $i;exit}}}')
    gen=$(printf '%s\n' "$ota_line" | awk '{for(i=1;i<=NF;i++){if($i~/^GENERATION=/){sub(/^GENERATION=/,"",$i);print $i;exit}}}')
    pend=$(printf '%s\n' "$ota_line" | awk '{for(i=1;i<=NF;i++){if($i~/^PENDING_SLOT=/){sub(/^PENDING_SLOT=/,"",$i);print $i;exit}}}')
    slot_num=0
    [ "$slot" = "b" ] && slot_num=1
    pend_num=0
    [ -n "$pend" ] && [ "$pend" != "none" ] && pend_num=1
    echo "# HELP spiral_ota_active_slot Active A/B OTA slot (0=slot A, 1=slot B)."
    echo "# TYPE spiral_ota_active_slot gauge"
    printf 'spiral_ota_active_slot{slot="%s"} %s\n' "${slot:-a}" "$slot_num"
    echo "# HELP spiral_ota_generation Current confirmed/active OTA generation."
    echo "# TYPE spiral_ota_generation gauge"
    printf 'spiral_ota_generation %s\n' "${gen:-1}"
    echo "# HELP spiral_ota_pending 1 when an unconfirmed A/B OTA trial is pending."
    echo "# TYPE spiral_ota_pending gauge"
    printf 'spiral_ota_pending %s\n' "$pend_num"
  fi

  # Autostart services & Podman containers
  svc_total=0
  svc_running=0
  if [ -x /usr/local/bin/spiral-service ]; then
    svc_out=$(/usr/local/bin/spiral-service list 2>/dev/null || true)
    svc_total=$(printf '%s\n' "$svc_out" | awk '/enabled|disabled/ {c++} END {print c+0}')
    svc_running=$(printf '%s\n' "$svc_out" | awk '/running|active|up/ {c++} END {print c+0}')
  fi
  echo "# HELP spiral_autostart_services_total Total configured services in /etc/spiral/autostart.d."
  echo "# TYPE spiral_autostart_services_total gauge"
  printf 'spiral_autostart_services_total %s\n' "$svc_total"
  echo "# HELP spiral_autostart_services_running Currently running autostart services."
  echo "# TYPE spiral_autostart_services_running gauge"
  printf 'spiral_autostart_services_running %s\n' "$svc_running"

  pod_running=0
  if command -v podman >/dev/null 2>&1; then
    pod_running=$(podman ps -q 2>/dev/null | wc -l | tr -d ' ')
  fi
  echo "# HELP spiral_podman_containers_running Running OCI containers managed by Podman."
  echo "# TYPE spiral_podman_containers_running gauge"
  printf 'spiral_podman_containers_running %s\n' "${pod_running:-0}"

  # Wi-Fi carrier & WireGuard wg0 status
  wifi_up=0
  if [ -r /sys/class/net/wlan0/carrier ]; then
    read -r wc < /sys/class/net/wlan0/carrier 2>/dev/null || wc=0
    [ "$wc" = "1" ] && wifi_up=1
  fi
  echo "# HELP spiral_wifi_carrier 1 when wlan0 carrier is active."
  echo "# TYPE spiral_wifi_carrier gauge"
  printf 'spiral_wifi_carrier %s\n' "$wifi_up"

  wg_up=0
  if [ -d /sys/class/net/wg0 ]; then
    wg_up=1
  fi
  echo "# HELP spiral_wireguard_up 1 if kernel WireGuard wg0 mesh interface is present."
  echo "# TYPE spiral_wireguard_up gauge"
  printf 'spiral_wireguard_up %s\n' "$wg_up"

  # Active kernel PMIC regulators count
  reg_count=$(ls -d /sys/class/regulator/regulator.* 2>/dev/null | wc -l | tr -d ' ')
  echo "# HELP spiral_pmic_regulators_count Number of active Linux regulator framework entries."
  echo "# TYPE spiral_pmic_regulators_count gauge"
  printf 'spiral_pmic_regulators_count %s\n' "${reg_count:-0}"
}

emit_metrics > "$TMP_FILE"
chmod 644 "$TMP_FILE"
mv -f "$TMP_FILE" "$OUT_FILE"
