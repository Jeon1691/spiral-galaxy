# Samsung Galaxy S8+ (`SM-G955N`) `R31` Production Server, Wi-Fi A/B OTA, ACPM PMIC & Power/Thermal Benchmark Report

- **Date**: 2026-12-25
- **Target hardware**: Samsung Galaxy S8+ (`SM-G955N`, Exynos 8895, 4× Exynos M2 + 4× Cortex-A53, 4 GiB LPDDR4X, 128 GB UFS 2.1)
- **Kernel**: `6.18.0-spiral-g955n-r31` (mainline Linux 6.18 + pinned `S2MPS17` ACPM PMIC chain + `FTS8CD56` capacitive touch + 9-ch TMU `hwmon` + MAX77865 WDT/`charging_enabled` + `[1 GiB, 10 GiB)` SCSI write guard)
- **Userspace**: Sealed Debian 12 ARM64 (`SPGROOT1`) + 8 GiB bounded ext4 overlay + 1 GiB Slot-B OTA bay + `spiral-drm-ui` v2 (`1440×2960 @ 60 Hz`)
- **Qualification span**: QEMU 5-boot A/B OTA qualification + physical `SM-G955N` `BOOT_COUNT 16 → 21`

---

## 1. Live Wi-Fi Signed A/B Root OTA & Automatic Rollback (`BOOT_COUNT 16 → 21`)

`r31` expands the audited `USERDATA` (`/dev/sda24`) kernel SCSI write window to **`[12053504, 30927872)` (`[1 GiB, 10 GiB)`)**:
- **Slot A**: `[0, 768 MiB + 4 KiB)` — **permanently kernel read-only** (immutable golden rootfs).
- **Bounded Writable Overlay**: `[1 GiB, 9 GiB)` — existing 8 GiB ext4 state (`UUID=5fe785a9-93e2-4a2b-a744-6917c96be9ec`), preserved untouched across OTA upgrades.
- **Slot B**: `[9 GiB, 9 GiB + 768 MiB + 4 KiB)` — writable signed `SPGROOT1` OTA bay.

### QEMU Pre-Flight Qualification (`verify-r31-qemu.sh`)
Before flashing hardware, `SM-G955N-r31-BOOT.unsigned.img` passed:
- `spiral-drm-ui --self-test` (`tabs=5 sticky=1 filter=1 dimmer=1 sparkline=1 oled_sleep=1`)
- Untouched fallback (`RAM_ONLY`) & 1-byte tampered `SPGROOT1` rejection (`rc=77`)
- 5 cold boots proving Slot A → `spiral-ota-apply` Slot B (`388 ms`) → unconfirmed Slot B trial → **automatic rollback to Slot A** → re-stage → `spiral-ota-confirm` → permanent Slot B `CONFIRMED`
- Byte-exact SHA-256 invariance of GPT headers, Slot A + gap `[0, 1 GiB)`, post-10 GiB sentinel, and GPT tail.

### Physical Hardware Live Wi-Fi Execution (`SM-G955N`, Zero USB Intervention)
A distinct Generation 2 rootfs containing `/etc/spiral/ota-release` (`SPIRAL_OTA_GEN=2`, `SLOT_BUILD=r31-wifi-ab-ota`) was sealed offline with the host Ed25519 private key (private key never left the host) and applied live over Wi-Fi:

| Physical Boot | `BOOT_ID` (prefix) | Active/Selected Slot | Mode | `/etc/spiral/ota-release` | Key Observation |
|---|---|---|---|---|---|
| **Boot 16** | `8d6435d1` | Slot A (`gen=1`) | `CONFIRMED` | Absent | `spiral-ota-apply` pre-verified (`3,193 ms`), streamed to Slot B (`offset=9 GiB`), post-verified (`3,202 ms`), staged `b gen=2 trials=1` |
| **Boot 17** | `2d694372` | **Slot B (`gen=2`)** | **`TRIAL` (`TRIAL_LEFT=0`)** | **Present (`SPIRAL_OTA_GEN=2`)** | Remote Wi-Fi `/sbin/reboot` booted Slot B cleanly; intentionally **not confirmed** |
| **Boot 18** | `1ee4a3fc` | **Slot A (`gen=1`)** | **`ROLLBACK_TO_ACTIVE`** | Absent | Unconfirmed reboot automatically rolled back to immutable Slot A with zero USB flashing |
| **Boot 19** | `34e51529` | Slot A (`gen=1`) | `CONFIRMED` | Absent | Confirmed rollback persistence; re-staged `b gen=2 trials=2` |
| **Boot 20** | `f0d52c24` | **Slot B (`gen=2`)** | **`TRIAL` (`TRIAL_LEFT=1`)** | **Present (`SPIRAL_OTA_GEN=2`)** | Remote Wi-Fi reboot (`~17 s`); `spiral-ota-confirm` promoted `ACTIVE=b GENERATION=2` |
| **Boot 21** | `7a3aa2a2` | **Slot B (`gen=2`)** | **`CONFIRMED`** | **Present (`SPIRAL_OTA_GEN=2`)** | Remote Wi-Fi reboot (`~17 s`) verified permanent Slot B promotion |

> **Real-Silicon Finding & Permanent Fix**: During Boot 18, legacy `spiral-ram-supervisor` hit `WIFI_UNAVAILABLE_STAGE_79` when IPv6 DAD on `wlan0` slightly exceeded `sleep 2` before `dropbear` bound the link-local address. `runtime/initramfs-common/usr/bin/spiral-ram-supervisor` was hardened with `ip -6 addr replace`, an explicit 15-second non-`tentative` DAD wait loop, and an 8-attempt `dropbear` retry loop.

---

## 2. Real Exynos 8895 `S2MPS17` ACPM PMIC Regulators & `spiral-drm-ui` v2

Applying the 8 pinned `S2MPS17` ACPM patches (`0082`, `0084`, `0085`, `0088`, `0142`, `0143`, `0145`, `0149` from `UPSTREAM-PATCHES.json`) enabled `CONFIG_EXYNOS8895_ACPM_LAYOUT=y` (`0x16500000` SRAM + `0x16440000` mailbox). Live hardware `/sys/class/regulator/` inspection confirmed **9 active Linux regulators** with `stmfts` (`FTS8CD56` capacitive touchscreen) powered by real kernel PMIC rails:

| Regulator | Name | State | Voltage |
|---|---|---|---|
| `regulator.4` | `s2mps17-ldo32-codec-1v8` | `enabled` | `1.80 V` |
| `regulator.5` | `s2mps17-ldo33-codec-1v2` | `disabled` | `1.20 V` |
| `regulator.6` | `s2mps17-ldo38-mcu-1v8` | `disabled` | `1.80 V` |
| `regulator.7` | `s2mps17-ldo35-tsp-avdd` | `enabled` | `3.30 V` |
| `regulator.8` | `s2mps17-ldo34-tsp-io` | `enabled` | `1.85 V` |

`spiral-drm-ui` v2 (`67 KiB` stripped ARM64) rendered cleanly at `1440×2960 @ 60 Hz` with `gpio-keys` (`/dev/input/event0`) + `stmfts` (`/dev/input/event1`, `x=[0..1439] y=[0..2959]`), adding:
- **`[SVCS]` 5th tab**: live `spiral-service list` (6/6 services), running Podman OCI containers, A/B OTA active/pending slot, and 9-channel Exynos 8895 TMU thermal bars
- **`[POWER]` tab**: 60-sample live Temp/SoC sparkline graphs, PMIC regulator count, and tappable AMOLED software luminance dimmer (`[DIM: 100% / 60% / 30%]`)
- **`[NET]` tab**: DHCP LAN IPv4 + live kernel WireGuard `wg0` status

---

## 3. Production Homelab Stack: Podman OCI + Prometheus Textfile + WireGuard `wg0` Mesh

All six persistent `/etc/spiral/autostart.d/` services ran simultaneously on physical `SM-G955N` (`BOOT_COUNT=21`, Slot B) within **~237 MiB total RAM used** (`3,673 MiB` available of `3,916 MiB`):

| Service Script | Role | Live Status |
|---|---|---|
| `10-nginx.sh` | Static/API web server (`127.0.0.1:8088`) | `running` |
| `20-cron.sh` | Periodic scheduler (runs `spiral-prom-metrics.sh` every minute) | `running` |
| `30-node-exporter.sh` | Prometheus `node_exporter` (`--collector.textfile --collector.textfile.directory=/var/lib/prometheus/node-exporter`) | `running` |
| `40-caddy.sh` | Reverse proxy (`:8089` → `/api`, `/app`, `/metrics`) | `running` |
| `50-podman-homelab.sh` | Read-only ARM64 OCI container (`docker.io/library/busybox:musl`, `127.0.0.1:8090`) | `running` (`spiral-homelab-http`) |
| `60-wireguard.sh` | Kernel WireGuard mesh (`wg0`, `10.77.0.1/24`, UDP `51820`, `MTU 1420`) | `running` |

- **Prometheus Custom Textfile Collector** ([`profiles/server/spiral-prom-metrics.sh`](../profiles/server/spiral-prom-metrics.sh)): Exported **24 `spiral_*` gauges/counters** live on `:8089/metrics` (`spiral_ota_active_slot{slot="b"} 1`, `spiral_ota_generation 2`, `spiral_pmic_regulators_count 9`, `spiral_podman_containers_running 1`, `spiral_wireguard_up 1`, `spiral_charger_cnfg00_raw 20`, `spiral_battery_current_amps 0`, and all 9 `g955n_tmu` channels), paired with ready-to-import [`profiles/cluster/grafana-spiral-dashboard.json`](../profiles/cluster/grafana-spiral-dashboard.json).
- **Encrypted Cross-Node WireGuard `wg0` Mesh**: Verified live Noise_IKpsk2 kernel-to-kernel handshake between physical `SM-G955N` (`10.77.0.1/24`) and an isolated ARM64 Linux peer (`10.77.0.2/24`):
  - **ICMP over `wg0`**: `5 transmitted, 5 received, 0% packet loss`
  - **Encrypted HTTP scrape over `wg0`**: `http://10.77.0.1:8089/app/` (`200 OK`, Podman OCI HTML) and `http://10.77.0.1:8089/metrics` (`200 OK`, live `spiral_*` exposition; `36.87 KiB` encrypted transfer verified via `wg show`).

---

## 4. 9-Channel Exynos 8895 CPU/Thermal Benchmark & MAX77865 Charge-Guard Proof

Sustained multi-core ARMv8 SHA-256 workloads (`dd if=/dev/zero | sha256sum`) were executed live on physical `SM-G955N` with all 6 server services active and USB wall power connected under `spiral-battery-guard` (`SOC_HIGH_PAUSE`, `45–60%` target window):

| Phase | Workers | Total Hashed | Throughput | Speedup | Peak `big_cpu` TMU | `little_cpu` TMU | `gpu` / `isp` TMU | Battery Current | Charger Reg | RAM Avail |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| **Idle steady** | 0 | — | — | — | `48.61 °C` | `48.61 °C` | `46.00 °C` | **`0.00 mA`** | `0x14` | `3,674 MiB` |
| **1-core SHA-256** | 1 | `1,200 MiB` | **`59.22 MiB/s`** | `1.00×` | `49.59 °C` | `50.57 °C` | `46–47 °C` | **`0.00 mA`** | `0x14` | `3,652 MiB` |
| **4-core SHA-256** | 4 | `4,800 MiB` | **`231.98 MiB/s`** | **`3.92×`** | `54.51 °C` | `53.52 °C` | `49.00 °C` | **`0.00 mA`** | `0x14` | `3,604 MiB` |
| **8-core SHA-256** | 8 | `8,000 MiB` | **`430.78 MiB/s`** | **`7.27×`** | **`59.43 °C`** | `58.44 °C` | `51–52 °C` | **`0.00 mA`** | `0x14` | `3,614 MiB` |
| **Cooldown (+15 s)** | 0 | — | — | — | **`50.57 °C`** | `50.57 °C` | `48–49 °C` | **`0.00 mA`** | `0x14` | `3,668 MiB` |

Key findings:
- **True zero-current USB buck passthrough under full 8-core load**: Across `8,000 MiB` of sustained 8-core hashing, `MAX77865` stayed locked in `CHG_CNFG_00 = 0x14` (`BUCK + WDTEN`, `CHG` off) with **`0.00 mA`** battery current and zero voltage sag (`4.319–4.321 V`), while `wdt_kicks` incremented cleanly (`58 → 75`) keeping external USB supply alive.
- **Thermal headroom**: Peak big-core silicon temperature stayed at **`59.43 °C`** (well below `spiral-battery-guard`'s `70 °C` emergency cutoff) and recovered `-8.86 °C` within 15 seconds of passive cooling.

### Live Hardware MAX77865 Register Hysteresis Verification (`0x14 → 0x15 → 0x14`)

| Step | `charging_enabled` | `CHG_CNFG_00` | `CHG_DETAILS` | `BAT_status` | `BAT_voltage` | `BAT_current_now` |
|---|---:|---|---|---|---:|---:|
| **Paused (Steady Guard)** | `0` | **`0x14`** | `0x38` | `Discharging` | `4.320 V` | **`0.00 mA`** |
| **Charge Resumed** | `1` | **`0x15`** | `0x32` | **`Charging`** | `4.349 V` | **`+220.78 mA`** |
| **Re-Paused (Guard)** | `0` | **`0x14`** | `0x38` | `Discharging` | `4.324 V` | **`0.00 mA`** |

---

## 5. Multi-Device Server Artifacts (`SM-G988N` `r12-server` Ready to Flash)

In parallel with `SM-G955N` `r31`, the Qualcomm Snapdragon 865 **Samsung Galaxy S20 Ultra (`SM-G988N`)** server build (`6.18.0-spiral-g988n-r12-server`) was compiled cleanly from `devices/samsung/sm-g988n/kernel/configs/sm-g988n-server.fragment` and the expanded **`8 GiB`** write window (`[26218496, 42995712)`):
- Built `Image` (`35 MiB`), `sm8250-samsung-z3q.dtb` (`114 KiB`), minimal 6-module Wi-Fi `initramfs-r12-server.cpio.gz` (`19 MiB`, embedding `spiral-drm-ui` v2, `spiral-ota-slot`/`apply`/`confirm`, `spiral-debian-server`, `spiral-battery-guard`, `spiral-powerctl`, and hardened DAD-safe `spiral-ram-supervisor`), and `uniLoader-r12-server.bin` (`54 MiB`, `10 MiB` headroom under S20 Ultra's `64 MiB` `BOOT` partition).
