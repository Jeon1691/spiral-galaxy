#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""SpiralGalaxy Homelab Telemetry Collector & Outage-Recovery Verifier.

Periodically scrapes one or more live SpiralGalaxy nodes (over SSH or local
Prometheus textfile / mock snapshots) to record:
  - Wall-power state (`wall_online`, `wall_icl_ma`, charger mode/status)
  - Battery voltage, current, instantaneous pack power (W), and SoC (%)
  - Peak SoC & battery temperatures (°C)
  - Wi-Fi carrier, WireGuard `wg0`, autostart services, Podman containers, HTTP cluster probe
  - Persistent canary file SHA-256 integrity across power/Wi-Fi outages

Outputs machine-readable JSONL + TSV time series and an outage-recovery summary report.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path

NODE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
TARGET_RE = re.compile(r"^[A-Za-z0-9_.:@%-]{3,128}$")
CANARY_PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]{1,128}$")

REMOTE_PROBE_SH = r"""
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ -x /usr/local/bin/spiral-prom-metrics.sh ] && /usr/local/bin/spiral-prom-metrics.sh >/dev/null 2>&1 || true

model="unknown"
[ -r /etc/spiral-device.conf ] && . /etc/spiral-device.conf
[ -n "${SPIRAL_DEVICE_MODEL:-}" ] && model="$SPIRAL_DEVICE_MODEL"

boot_id=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo "unknown")
uptime_s=$(awk '{print int($1)}' /proc/uptime 2>/dev/null || echo "0")

wall_online=0
wall_status="unknown"
wall_icl_ua=0
bat_soc=-1
bat_uv=0
bat_ua=0
bat_temp_mc=""
for d in /sys/class/power_supply/*; do
  [ -r "$d/type" ] || continue
  pt=$(cat "$d/type" 2>/dev/null || continue)
  if [ "$pt" = "USB" ] || [ "$pt" = "Mains" ]; then
    on=$(cat "$d/online" 2>/dev/null || echo 0)
    [ "$on" = "1" ] && wall_online=1
    st=$(cat "$d/status" 2>/dev/null || echo "")
    [ -n "$st" ] && wall_status="$st"
    icl=$(cat "$d/input_current_limit" 2>/dev/null || echo 0)
    case "$icl" in ''|*[!0-9]*) icl=0 ;; esac
    [ "$icl" -gt "$wall_icl_ua" ] && wall_icl_ua="$icl"
  elif [ "$pt" = "Battery" ] && [ "$bat_soc" = "-1" ]; then
    bat_soc=$(cat "$d/capacity" 2>/dev/null || echo -1)
    bat_uv=$(cat "$d/voltage_now" 2>/dev/null || echo 0)
    bat_ua=$(cat "$d/current_now" 2>/dev/null || echo 0)
    bt=$(cat "$d/temp" 2>/dev/null || echo "")
    if [ -n "$bt" ]; then bat_temp_mc=$((bt * 100)); fi
  fi
done

max_soc_mc=0
for z in /sys/class/thermal/thermal_zone*; do
  [ -r "$z/temp" ] || continue
  tv=$(cat "$z/temp" 2>/dev/null || continue)
  case "$tv" in ''|*[!0-9]*) continue ;; esac
  [ "$tv" -gt "$max_soc_mc" ] && [ "$tv" -lt 130000 ] && max_soc_mc="$tv"
done
for h in /sys/class/hwmon/hwmon*/temp*_input; do
  [ -r "$h" ] || continue
  tv=$(cat "$h" 2>/dev/null || continue)
  case "$tv" in ''|*[!0-9]*) continue ;; esac
  [ "$tv" -gt "$max_soc_mc" ] && [ "$tv" -lt 130000 ] && max_soc_mc="$tv"
done

wifi_carrier=$(cat /sys/class/net/wlan0/carrier 2>/dev/null || echo 0)
wg_up=0
[ -d /sys/class/net/wg0 ] && wg_up=1
wg_peers=$(wg show wg0 latest-handshakes 2>/dev/null | awk '$2>0{c++} END{print c+0}')
svc_up=0
if [ -x /usr/local/bin/spiral-service ]; then
  svc_up=$(/usr/local/bin/spiral-service list 2>/dev/null | awk '/running|active|up/{c++} END{print c+0}')
fi
ctr_up=0
if command -v podman >/dev/null 2>&1; then
  ctr_up=$(podman ps -q 2>/dev/null | wc -l | tr -d ' ')
fi
http_ok=0
if curl -fsS --max-time 2 http://127.0.0.1:8089/cluster >/dev/null 2>&1; then
  http_ok=1
fi
canary_sha="NONE"
if [ -n "${SPIRAL_CANARY_PATH:-}" ] && [ -r "$SPIRAL_CANARY_PATH" ]; then
  canary_sha=$(sha256sum "$SPIRAL_CANARY_PATH" | awk '{print $1}')
fi

printf 'MODEL=%s\nKERNEL=%s\nBOOT_ID=%s\nUPTIME_S=%s\nWALL_ONLINE=%s\nWALL_STATUS=%s\nWALL_ICL_UA=%s\nBAT_SOC=%s\nBAT_UV=%s\nBAT_UA=%s\nBAT_TEMP_MC=%s\nSOC_MAX_TEMP_MC=%s\nWIFI_CARRIER=%s\nWG_UP=%s\nWG_PEERS=%s\nSVC_UP=%s\nCTR_UP=%s\nHTTP_OK=%s\nCANARY_SHA256=%s\n' \
  "$model" "$(uname -r)" "$boot_id" "$uptime_s" "$wall_online" "$wall_status" "$wall_icl_ua" \
  "$bat_soc" "$bat_uv" "$bat_ua" "${bat_temp_mc:-}" "$max_soc_mc" \
  "$wifi_carrier" "$wg_up" "$wg_peers" "$svc_up" "$ctr_up" "$http_ok" "$canary_sha"
"""


def parse_probe_kv(raw: str, *, node_name: str, timestamp: str) -> dict[str, Any]:
    kv: dict[str, str] = {}
    for line in raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()

    def _int(key: str, default: int = 0) -> int:
        try:
            return int(kv.get(key, str(default)))
        except ValueError:
            return default

    bat_uv = _int("BAT_UV", 0)
    bat_ua = _int("BAT_UA", 0)
    bat_v = round(bat_uv / 1_000_000.0, 4)
    bat_ma = round(bat_ua / 1_000.0, 2)
    bat_w = round((bat_uv / 1_000_000.0) * (bat_ua / 1_000_000.0), 4)
    bat_temp_raw = kv.get("BAT_TEMP_MC", "")
    bat_temp_c = round(int(bat_temp_raw) / 1000.0, 2) if bat_temp_raw.lstrip("-").isdigit() else None
    soc_temp_c = round(_int("SOC_MAX_TEMP_MC", 0) / 1000.0, 2)
    wall_icl_ma = round(_int("WALL_ICL_UA", 0) / 1000.0, 1)

    return {
        "timestamp": timestamp,
        "node": node_name,
        "reachable": True,
        "model": kv.get("MODEL", "unknown"),
        "kernel": kv.get("KERNEL", "unknown"),
        "boot_id": kv.get("BOOT_ID", "unknown"),
        "uptime_s": _int("UPTIME_S", 0),
        "wall_online": _int("WALL_ONLINE", 0),
        "wall_status": kv.get("WALL_STATUS", "unknown"),
        "wall_icl_ma": wall_icl_ma,
        "bat_soc_pct": _int("BAT_SOC", -1),
        "bat_volts": bat_v,
        "bat_ma": bat_ma,
        "bat_watts": bat_w,
        "bat_temp_c": bat_temp_c,
        "soc_max_temp_c": soc_temp_c,
        "wifi_carrier": _int("WIFI_CARRIER", 0),
        "wg_up": _int("WG_UP", 0),
        "wg_peers": _int("WG_PEERS", 0),
        "services_up": _int("SVC_UP", 0),
        "containers_up": _int("CTR_UP", 0),
        "http_cluster_ok": _int("HTTP_OK", 0),
        "canary_sha256": kv.get("CANARY_SHA256", "NONE"),
    }


def make_unreachable_sample(node_name: str, timestamp: str, error: str) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "node": node_name,
        "reachable": False,
        "error": error[:160],
        "model": "unknown",
        "kernel": "unknown",
        "boot_id": "UNREACHABLE",
        "uptime_s": 0,
        "wall_online": -1,
        "wall_status": "unreachable",
        "wall_icl_ma": 0.0,
        "bat_soc_pct": -1,
        "bat_volts": 0.0,
        "bat_ma": 0.0,
        "bat_watts": 0.0,
        "bat_temp_c": None,
        "soc_max_temp_c": 0.0,
        "wifi_carrier": 0,
        "wg_up": 0,
        "wg_peers": 0,
        "services_up": 0,
        "containers_up": 0,
        "http_cluster_ok": 0,
        "canary_sha256": "UNREACHABLE",
    }


def collect_node_ssh(
    node_name: str,
    ssh_target: str,
    *,
    ssh_key: Path,
    port: int = 2223,
    canary_path: str | None = None,
    timeout_s: int = 5,
) -> dict[str, Any]:
    if not NODE_NAME_RE.fullmatch(node_name):
        raise ValueError(f"Invalid node name: {node_name!r}")
    if not TARGET_RE.fullmatch(ssh_target):
        raise ValueError(f"Invalid ssh_target: {ssh_target!r}")
    if canary_path is not None and not CANARY_PATH_RE.fullmatch(canary_path):
        raise ValueError(f"Invalid canary_path: {canary_path!r}")
    safe_key = sanitize_cli_path(ssh_key, must_exist=True)
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    env_prefix = f"SPIRAL_CANARY_PATH={canary_path} " if canary_path else ""
    cmd = [
        "ssh",
        "-i",
        str(safe_key),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        f"ConnectTimeout={int(timeout_s)}",
        "-p",
        str(int(port)),
        ssh_target,
        f"{env_prefix}sh -s",
    ]
    try:
        res = subprocess.run(
            cmd,
            input=REMOTE_PROBE_SH,
            capture_output=True,
            text=True,
            timeout=timeout_s + 4,
            check=False,
        )
        if res.returncode != 0 or "MODEL=" not in res.stdout:
            err = (res.stderr or res.stdout or f"rc={res.returncode}").strip()
            return make_unreachable_sample(node_name, ts, err)
        return parse_probe_kv(res.stdout, node_name=node_name, timestamp=ts)
    except subprocess.TimeoutExpired:
        return make_unreachable_sample(node_name, ts, "ssh_timeout")


def summarize_telemetry(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize wall-power, temperatures, outages, boot changes, and canary data integrity per node."""
    by_node: dict[str, list[dict[str, Any]]] = {}
    for s in samples:
        by_node.setdefault(str(s["node"]), []).append(s)

    summary: dict[str, Any] = {"total_samples": len(samples), "nodes": {}}
    for node, rows in sorted(by_node.items()):
        ok_rows = [r for r in rows if r.get("reachable")]
        soc_temps = [float(r["soc_max_temp_c"]) for r in ok_rows if float(r.get("soc_max_temp_c", 0)) > 0]
        bat_temps = [float(r["bat_temp_c"]) for r in ok_rows if r.get("bat_temp_c") is not None]
        wall_states = [int(r["wall_online"]) for r in ok_rows if int(r.get("wall_online", -1)) in (0, 1)]
        boot_ids: list[str] = []
        for r in ok_rows:
            bid = str(r.get("boot_id", ""))
            if bid and (not boot_ids or boot_ids[-1] != bid):
                boot_ids.append(bid)

        # Count outage -> recovery transitions
        outage_recoveries = 0
        was_down = False
        saw_up = False
        for r in rows:
            if r.get("reachable"):
                if was_down and saw_up:
                    outage_recoveries += 1
                saw_up = True
                was_down = False
            else:
                was_down = True

        # Wall-power drop -> restore transitions
        wall_recoveries = 0
        was_wall_off = False
        saw_wall_on = False
        for w in wall_states:
            if w == 1:
                if was_wall_off and saw_wall_on:
                    wall_recoveries += 1
                saw_wall_on = True
                was_wall_off = False
            else:
                was_wall_off = True

        canary_hashes = [
            str(r["canary_sha256"])
            for r in ok_rows
            if r.get("canary_sha256") not in (None, "", "NONE", "UNREACHABLE")
        ]
        canary_intact = (len(set(canary_hashes)) == 1) if canary_hashes else None

        last_ok = ok_rows[-1] if ok_rows else None
        summary["nodes"][node] = {
            "model": last_ok["model"] if last_ok else "unknown",
            "samples_total": len(rows),
            "samples_reachable": len(ok_rows),
            "samples_unreachable": len(rows) - len(ok_rows),
            "outage_recoveries": outage_recoveries,
            "distinct_boot_ids": len(set(boot_ids)),
            "boot_id_sequence": boot_ids,
            "wall_power_online_samples": sum(1 for w in wall_states if w == 1),
            "wall_power_battery_samples": sum(1 for w in wall_states if w == 0),
            "wall_power_recoveries": wall_recoveries,
            "soc_temp_min_c": round(min(soc_temps), 2) if soc_temps else None,
            "soc_temp_avg_c": round(sum(soc_temps) / len(soc_temps), 2) if soc_temps else None,
            "soc_temp_max_c": round(max(soc_temps), 2) if soc_temps else None,
            "bat_temp_min_c": round(min(bat_temps), 2) if bat_temps else None,
            "bat_temp_max_c": round(max(bat_temps), 2) if bat_temps else None,
            "final_services_up": last_ok["services_up"] if last_ok else 0,
            "final_containers_up": last_ok["containers_up"] if last_ok else 0,
            "final_wg_up": last_ok["wg_up"] if last_ok else 0,
            "final_http_cluster_ok": last_ok["http_cluster_ok"] if last_ok else 0,
            "canary_intact": canary_intact,
            "canary_sha256": canary_hashes[-1] if canary_hashes else None,
        }
    return summary


TSV_HEADER = (
    "timestamp\tnode\treachable\tmodel\tboot_id\twall_online\twall_icl_ma\t"
    "bat_soc_pct\tbat_volts\tbat_ma\tbat_watts\tbat_temp_c\tsoc_max_temp_c\t"
    "wifi_carrier\twg_up\tservices_up\tcontainers_up\thttp_cluster_ok\tcanary_sha256\n"
)


def format_tsv_row(s: dict[str, Any]) -> str:
    bt = "" if s["bat_temp_c"] is None else f"{s['bat_temp_c']:.2f}"
    return (
        f"{s['timestamp']}\t{s['node']}\t{int(bool(s['reachable']))}\t{s['model']}\t"
        f"{s['boot_id']}\t{s['wall_online']}\t{s['wall_icl_ma']:.1f}\t"
        f"{s['bat_soc_pct']}\t{s['bat_volts']:.4f}\t{s['bat_ma']:.2f}\t{s['bat_watts']:.4f}\t"
        f"{bt}\t{s['soc_max_temp_c']:.2f}\t{s['wifi_carrier']}\t{s['wg_up']}\t"
        f"{s['services_up']}\t{s['containers_up']}\t{s['http_cluster_ok']}\t{s['canary_sha256']}\n"
    )


def run_collector(
    nodes: list[tuple[str, str]],
    out_dir: Path,
    *,
    ssh_key: Path,
    port: int = 2223,
    interval_s: float = 5.0,
    samples: int = 6,
    canary_path: str | None = None,
) -> dict[str, Any]:
    safe_out = sanitize_cli_path(out_dir)
    safe_out.mkdir(parents=True, exist_ok=True)
    jsonl_p = ensure_child_path(safe_out, "telemetry.jsonl")
    tsv_p = ensure_child_path(safe_out, "telemetry.tsv")
    sum_p = ensure_child_path(safe_out, "summary.json")

    if not tsv_p.exists():
        tsv_p.write_text(TSV_HEADER, encoding="utf-8")

    all_rows: list[dict[str, Any]] = []
    for idx in range(samples):
        for name, target in nodes:
            row = collect_node_ssh(
                name,
                target,
                ssh_key=ssh_key,
                port=port,
                canary_path=canary_path,
            )
            all_rows.append(row)
            with jsonl_p.open("a", encoding="utf-8") as jf:
                jf.write(json.dumps(row) + "\n")
            with tsv_p.open("a", encoding="utf-8") as tf:
                tf.write(format_tsv_row(row))
        if idx + 1 < samples:
            time.sleep(interval_s)

    summary = summarize_telemetry(all_rows)
    sum_p.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SpiralGalaxy Homelab Telemetry Collector & Outage-Recovery Verifier")
    ap.add_argument("--node", action="append", required=True, help="Node spec as NAME=user@host (repeatable)")
    ap.add_argument("--ssh-key", type=Path, required=True, help="Ed25519 SSH private key path")
    ap.add_argument("--port", type=int, default=2223, help="SSH port (default: 2223)")
    ap.add_argument("--interval", type=float, default=5.0, help="Seconds between scrape rounds")
    ap.add_argument("--samples", type=int, default=6, help="Number of scrape rounds")
    ap.add_argument("--canary", default=None, help="Remote persistent canary file path to SHA-256 verify")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for telemetry.tsv, telemetry.jsonl, summary.json")
    args = ap.parse_args(argv)

    parsed_nodes: list[tuple[str, str]] = []
    for item in args.node:
        if "=" not in item:
            raise ValueError(f"Expected --node NAME=user@host, got {item!r}")
        name, target = item.split("=", 1)
        parsed_nodes.append((name.strip(), target.strip()))

    summary = run_collector(
        parsed_nodes,
        args.out,
        ssh_key=args.ssh_key,
        port=args.port,
        interval_s=args.interval,
        samples=args.samples,
        canary_path=args.canary,
    )
    print(f"HOMELAB_TELEMETRY_OK samples={summary['total_samples']} nodes={len(summary['nodes'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
