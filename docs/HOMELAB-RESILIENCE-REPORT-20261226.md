# SpiralGalaxy 3-Phone Homelab Wall-Power, Thermal & Outage-Recovery Verification Report

- **Date**: 2026-12-26
- **Live Physical Fleet**:
  - **Node 1 (`s8plus`, `10.77.0.1`)**: Samsung Galaxy S8+ (`SM-G955N`, Exynos 8895, `6.18.0-spiral-g955n-r31`, Slot B `CONFIRMED`, 6 autostart services + 1 Podman OCI)
  - **Node 2 (`s21`, `10.77.0.2`)**: Samsung Galaxy S21 5G (`SM-G991N`, Exynos 2100, `7.3.0-rc5-spiral-g991n-r3`, 7 autostart services + **13 Podman OCI containers** including full 12-container Open5GS 2.7.2 5G SA Core)
  - **Node 3 (`s20u`, `10.77.0.3`)**: Samsung Galaxy S20 Ultra 5G (`SM-G988N`, Qualcomm Snapdragon 865 `SM8250`, `6.18.0-spiral-g988n-r13-sctp`, 4 autostart services + 1 Podman OCI)
- **Collector Tooling**: [`tools/homelab_telemetry_collector.py`](../tools/homelab_telemetry_collector.py) + enhanced [`profiles/server/spiral-prom-metrics.sh`](../profiles/server/spiral-prom-metrics.sh) (`spiral_wall_power_online`, `spiral_wall_input_current_limit_amps`, `spiral_battery_power_watts`, `spiral_wifi_carrier`)
- **Observed results** — The S20 Ultra regained Wi-Fi carrier within 1 s in the disconnection test. In the separate reboot test the first reported recovery sample came 44 s after the reboot command, 37 s after the first failed probe. Both peers answered all 14 probes. The original collector reported `canary_intact=true` for each phone.

**Measurement limits** — This historical report uses discrete observations. Gaps between probes can hide interruptions. The historical collector skipped missing canaries and compared hashes separately per node. These flags alone cannot establish agreement across phones or rule out loss of other data. The updated collector below has not been rerun against these phones.

---

## 1. Sustained Wall-Power & Thermal Telemetry Baseline (81 Live Samples Across 3 Phones)

Sampled via `tools/homelab_telemetry_collector.py` across baseline (9 samples), live Wi-Fi outage (30 samples), and planned reboot (42 samples):

| Node | SoC / Workload | Wall Power State | Battery Voltage / Current / Pack Power | Battery Temp | Peak SoC Temp (Min / Avg / Max) |
|---|---|---|---|---|---|
| **Galaxy S8+ (`SM-G955N`)** | Exynos 8895 · Monitoring + Caddy + Podman + `wg0` | `online=1`, `MAX77865` buck-bypass (`charging_enabled=0`) | `4.307–4.309 V` · **`0.00 mA`** · **`0.0000 W`** | — | `50.00` / `50.53` / **`51.00 °C`** |
| **Galaxy S21 (`SM-G991N`)** | Exynos 2100 · **12-container Open5GS 5GC** + Caddy + Podman + `wg0` | `online=1`, `MAX77705` `ICL=900 mA` | `4.406–4.408 V` · `0.9–35.6 mA` · `0.004–0.157 W` | **`34.5 °C`** (flat) | `64.00` / `64.80` / **`65.00 °C`** |
| **Galaxy S20 Ultra (`SM-G988N`)** | Snapdragon 865 · 5G RAN/SCTP Node + Caddy + Podman + `wg0` | `online=1`, `MAX77705` `ICL=525 mA` | `4.324–4.338 V` · `12.2–57.2 mA` · `0.053–0.248 W` | **`30.8 °C`** (flat) | `39.50` / `40.36` / **`41.80 °C`** |

### Live Wall-Power Buck-Bypass Hysteresis Check (`SM-G955N` `MAX77865`)
Verified live wall-charger current gating without interrupting USB wall power or any running service:
- **Buck-Bypass (`charging_enabled=0`)**: `online=1`, `I_bat = 0.00 mA`, `V_bat = 4.307 V`
- **Charge Re-Enabled (`charging_enabled=1`)**: `online=1`, `I_bat = +313.75 mA`, `V_bat = 4.349 V`
- **Buck-Bypass Restored (`charging_enabled=0`)**: `online=1`, `I_bat = 0.00 mA`, `V_bat = 4.311 V`

---

## 2. Live Fault-Injection & Autonomous Recovery Matrix

### Test A — Real 802.11 Wi-Fi Outage & Autonomous `wpa_supplicant` Reconnect (`SM-G988N`)
- **Fault Injected**: 6 consecutive `iw dev wlan0 disconnect` deassociations over 12 s (`22:03:47Z` → `22:03:59Z`) with **zero manual reconnect commands**.
- **Measured Recovery**:
  - `WIFI_AUTONOMOUS_CARRIER_RESTORED t=1s` (`wlan0` carrier returned to `1` within 1 s of blackout end via `wpa_supplicant`).
  - Both WireGuard `wg0` peers (`10.77.0.1` S8+, `10.77.0.2` S21) maintained/renewed encrypted handshakes automatically.
  - S8+ `:8089/cluster` returned `HTTP 200` on all 4 mid-outage requests; post-recovery S20 Ultra `:8089/cluster` served 6/6 balanced round-robin (`SM-G988N → SM-G955N → SM-G991N` × 2).
  - Persistent canary file `/var/lib/spiral-resilience/canary.dat` SHA-256 unchanged (`7bc6989d3500d6e4cd383701755184621fbd620872118c4db98175f06d09e4f7`).

### Test B — Planned S20 Ultra reboot and automatic rejoin
- The Galaxy S20 Ultra received `sync; /sbin/reboot` at `22:05:42Z`. This exercises an orderly restart. An abrupt power cut remains a separate test. The original collector polled three phones sequentially and waited 4 s after each round, so each sampling interval included the probe durations.
- **Measured Timeline**:
  - **Pre-Outage (`22:05:39Z`)**: `BOOT_ID=b2cc0bf9-613a-4df4-920b-2821d3e78bb1`, `4/4` services, `1` Podman container, `wg0` UP, `canary=7bc6989d...`.
  - **Outage Window (`22:05:49Z` – `22:06:13Z`)**: `3/14` samples logged `s20u` `UNREACHABLE`. Both `s8plus` and `s21` were reachable in 14/14 samples, with all 13 S21 containers including Open5GS 5GC reported running.
  - **First observed recovery at `22:06:26Z`** (44 s after the command, 37 s after the first failed probe)
    - New kernel `BOOT_ID=2f9921ee-e0f3-4432-86c2-6ca7601f977c` (`distinct_boot_ids=2`, `outage_recoveries=1`).
    - All `4/4` `/etc/spiral/autostart.d/*` services (`30-node-exporter`, `40-caddy`, `50-podman-homelab`, `60-wireguard`) and Podman `spiral-homelab-http` auto-started with zero manual commands.
    - WireGuard `wg0` (`10.77.0.3/24`) automatically re-established handshakes with both `10.77.0.1` and `10.77.0.2`; Caddy `:8089/cluster` resumed 6/6 3-phone round-robin (`SM-G988N → SM-G955N → SM-G991N` × 2).
    - The report recorded matching canaries across the three phones. The historical `canary_intact=true` fields only compared available hashes over time on each phone.

---

## 3. Running the Collector Yourself (Including Physical AC/USB Unplug Tests)

```bash
python3 tools/homelab_telemetry_collector.py \
  --node "s8plus=root@fe80::53:47ff:fe95:5010%en8" \
  --node "s21=root@fe80::53:47ff:fe99:1010%en8" \
  --node "s20u=root@fe80::53:47ff:fe98:8010%en8" \
  --ssh-key /path/to/client_ed25519 \
  --port 2223 \
  --interval 5 \
  --samples 60 \
  --canary /var/lib/spiral-resilience/canary.dat \
  --out ./resilience-evidence
```

Use a fresh output directory for each run. JSONL and TSV append samples as probes finish. The summary covers only the current invocation. The timestamp records the start of each probe. Each node has its own schedule, with up to 32 concurrent workers. If a probe takes longer than the interval, that node starts its next probe after completion. JSONL records `probe_elapsed_s` and `interval_since_previous_s` and the summary reports each node's `max_observed_interval_s`.

### Reading the updated summary

| Field | Meaning |
|---|---|
| `ssh_recoveries` | A successful remote probe after a failed probe and a previous success. |
| `http_recoveries`, `wg_recoveries` | Independently observed up → down → up transitions. Missed SSH samples leave these service states unknown. HTTP requires a local 200 response. WireGuard requires an interface and handshakes within 180 s from all configured peers, according to the node clock. An interface with an unknown peer total has unknown health. |
| `outage_recoveries` | After SSH loss, HTTP and WireGuard must return and the service, container and peer counts must meet or exceed the last complete healthy baseline. A missing service or container count cannot establish or replace the baseline or confirm recovery. Counts alone do not identify individual services. |
| `final_*`, `last_reachable` | Final probe results and the last successful SSH sample are separate. Missing final service readings are null. |
| `canary_intact` | Per-node temporal comparison. True requires matching hashes on at least two readings, both endpoints reachable, and no missing hash on any reachable reading. A mismatch is false. Incomplete evidence is null. |
| `final_canaries_match_across_nodes` | Whether final hashes agree across at least two nodes. Null if any node lacks a final hash. This is independent of each node's history. |
