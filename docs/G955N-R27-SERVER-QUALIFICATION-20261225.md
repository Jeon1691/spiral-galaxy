# Samsung Galaxy S8+ (`SM-G955N`) R27 Full Debian 12 Server Qualification

- **Date**: 2026-12-25
- **Hardware**: Physical Samsung Galaxy S8+ (`SM-G955N`, `KR`/`SKC`, Exynos 8895, `dream2lteks`, 4 GiB RAM, 128 GB UFS 2.1)
- **Kernel**: Mainline Linux `6.18.0-spiral-g955n-r27` ([`sm-g955n-r27-server.fragment`](../devices/samsung/sm-g955n/kernel/configs/sm-g955n-r27-server.fragment))
- **Userspace**: Sealed Debian 12 Bookworm ARM64 baseline (`768 MiB` Ed25519 + SHA-256 verified read-only) + bounded **`8 GiB` persistent ext4 overlay** (`[USERDATA + 1 GiB, USERDATA + 9 GiB)`)
- **Prior Baseline**: [`docs/G955N-R25-QUALIFICATION-20261224.md`](G955N-R25-QUALIFICATION-20261224.md) (16.5 h continuous uptime, 11,577 WDT kicks, 0 Wi-Fi errors)
- **Result**: **PASS** — Full Debian 12 package manager (`apt`/`dpkg`), production Linux server primitives, autonomous remote SSH `reboot`, zero-touch boot service autostart, live MAX77865 `0 mA` hardware charge-pause, and seamless 32× (`256 MiB → 8 GiB`) zero-data-loss overlay expansion all verified on physical hardware (`BOOT_COUNT 7 → 11`).

---

## 1. Server Feature Verification (`R26 → R27`, Physical Hardware)

All tests ran directly on the physical `SM-G955N` over Wi-Fi (`USERDATA` untouched across `BOOT`-only upgrades):

| Capability | Verification Performed on Physical `SM-G955N` | Observed Result |
|---|---|---|
| **Package Manager (`apt` / `dpkg`)** | `apt-get update` over HTTPS (`15.7 MB` in `5 s`, `2.94 MB/s`) + `apt-get install -y --no-install-recommends jq sqlite3 nginx-light wireguard-tools nftables python3-minimal cron` | **PASS** — 20 real Debian 12 ARM64 packages installed cleanly (`143 → 163` total packages); `dpkg --audit` clean; `apt-get check` clean |
| **Networking, DNS, TLS & Clock Sync** | BusyBox `udhcpc` DHCPv4 + DNS alongside static IPv6 link-local; UTC clock synced from HTTP `Date:` header prior to TLS validation; `curl -I https://deb.debian.org/debian/dists/bookworm/Release` | **PASS** — `HTTP/2 200` with verified TLS certificates |
| **Remote Administration (Dual SSH)** | Port `2222`: non-root (`UID=10001`) key-only forced-command Dropbear telemetry SSH; Port `2223`: Debian 12 `openssh-server` (Ed25519 key-only, `PasswordAuthentication no`) | **PASS** — Both listeners start autonomously on every boot |
| **Web Server (`nginx-light`)** | 8 worker processes bound to `0.0.0.0:8088` and `[::]:8088` serving JSON API endpoint | **PASS** — External LAN host `curl` verified **HTTP 200** over both IPv4 (`<LAN_IPV4>:8088`) and IPv6 link-local (`[<WIFI_LINK_LOCAL>]:8088`) |
| **Database & Scripting** | `sqlite3` database create/insert/query (`/var/lib/spiral-test/server.db`), `jq`, `python3-minimal` (`3.11.2`) | **PASS** — Queries and scripts succeeded before and after multiple cold reboots |
| **Firewall (`nftables`)** | Created `inet spiral_test_fw` table, `input` hook filter chain, TCP counter rule, listed ruleset, and deleted cleanly | **PASS** — Kernel `nf_tables` + conntrack + NAT operational |
| **VPN (`WireGuard` + `/dev/net/tun`)** | Created live kernel `wg-test` interface, generated keypair, configured UDP `51820` via `wg set`, verified via `wg show`, confirmed `/dev/net/tun` | **PASS** — Native kernel WireGuard and TUN device operational |
| **Container & Isolation Primitives** | `cgroup2` controllers (`cpu io memory pids`), `unshare --pid --fork --uts --mount-proc`, `Seccomp`/`Seccomp_filters` in `/proc/self/status`, `cron` daemon | **PASS** — Isolated PID 1 UTS/PID namespaces, Seccomp filtering, and `cron` all verified |

---

## 2. Four Production Server Hardening Upgrades Verified in `R27`

Testing `R26` on physical hardware surfaced four real-world operational gaps. All four were resolved in `R27`, validated offline in QEMU (`3×` cold boot + negative tests), and then verified live on physical `SM-G955N` (`BOOT`-only flash, `USERDATA` preserved):

### 2.1 Autonomous Remote Software `reboot` / `poweroff`
- **Root cause in `R26`**: `board.dtb` already declared `syscon-reboot`, `syscon-poweroff`, and `syscon-reboot-mode` under `system-controller@16480000`, but `CONFIG_POWER_RESET_SYSCON`, `CONFIG_POWER_RESET_SYSCON_POWEROFF`, and `CONFIG_SYSCON_REBOOT_MODE` were disabled in the kernel config, causing `reboot(RB_AUTOBOOT)` to sync and halt instead of resetting the SoC.
- **Fix**: Enabled all four `POWER_RESET_SYSCON*` / `REBOOT_MODE` options in [`sm-g955n-r27-server.fragment`](../devices/samsung/sm-g955n/kernel/configs/sm-g955n-r27-server.fragment) and added static [`verifiers/spiral-powerctl.c`](../verifiers/spiral-powerctl.c) symlinked at `/sbin/reboot` and `/sbin/poweroff`.
- **Physical verification**: All three platform drivers bound cleanly (`16480000.system-controller:syscon-reboot`, `syscon-poweroff`, `reboot-mode-power`, `reboot-mode-reason`). Executing `/sbin/reboot` remotely over SSH (with **zero physical button presses**) cleanly reset the device and returned to Wi-Fi SSH autonomously in **~18 seconds** (`BOOT_COUNT 9 → 10`, distinct `BOOT_ID`).

### 2.2 Zero-Touch Boot Service Autostart (`/etc/spiral/autostart.d/` + `spiral-service`)
- **Fix**: Extended [`runtime/initramfs-common/usr/bin/spiral-debian-server`](../runtime/initramfs-common/usr/bin/spiral-debian-server) to provision `/usr/local/bin/spiral-service` and execute regular executable scripts in `/etc/spiral/autostart.d/*` with fault isolation and status reporting via port-2222 telemetry (`services`).
- **Physical verification**: Configured `10-nginx.sh` and `20-cron.sh` in `/etc/spiral/autostart.d/`. Immediately following the autonomous remote `/sbin/reboot` (`BOOT_COUNT=10`) and post-fix boot (`BOOT_COUNT=11`), telemetry reported `AUTOSTART_DONE 10-nginx.sh:OK 20-cron.sh:OK`, and an external LAN host received **HTTP 200** from `nginx` on both IPv4 and IPv6 **without touching SSH port 2223**.

### 2.3 Live Hardware Battery Charge-Pause (`MAX77865` USB Buck Passthrough)
- **Fix**: Updated [`devices/samsung/sm-g955n/kernel/patches/g955n-max77865-input.c`](../devices/samsung/sm-g955n/kernel/patches/g955n-max77865-input.c) to expose a mutex-protected writable `charging_enabled` sysfs attribute on `/sys/class/power_supply/max77865-wired/charging_enabled` (discovered automatically by [`spiral-battery-guard`](../runtime/initramfs-common/usr/bin/spiral-battery-guard)).
  - Disabling charging clears only `MAX77865_MODE_CHG` (`BIT(0)`) in `CNFG_00` (`0xB7`) while **always keeping `MAX77865_MODE_BUCK` (`BIT(2)`) and `WDTEN` (`BIT(4)`) enabled** (`0x15 → 0x14`), allowing USB power to run the phone directly with zero battery float-charge stress and zero brownout risk.
  - A `.shutdown` callback restores `CHG=1` (`0x15`) so offline charging behaves normally when powered off.
- **Physical verification**:
  - Bidirectional toggle verified live: `0 → chg_cnfg00_raw=0x14 (Discharging)` ↔ `1 → chg_cnfg00_raw=0x15 (Charging)` ↔ `0 → chg_cnfg00_raw=0x14`.
  - Steady-state under `spiral-battery-guard` (`45–60%` window):
    - `BATTERY_GUARD cap=99% temp_c10=0 status=Discharging paused=1 reason=SOC_HIGH_PAUSE action=CHARGING_ENABLED=0 window=45-60%`
    - `POWER_wired_online=1`, `POWER_wired_charging_enabled=0`, `POWER_chg_cnfg00_raw=0x14`, **`POWER_current_now=0`**, `POWER_wdt_kicks=4`.
- **Real-silicon hardware note (MAX77865 FG `0x08` thermistor)**: Testing `MAX77865_FG_TEMP` (`0x08`) on physical `SM-G955N` revealed a frozen constant (`432` = `43.2 °C`) across reboots and idle windows because Samsung wires `SM-G955N`'s battery thermistor to the SoC/PMIC ADC rather than the MAX77865 fuel gauge pin. Because a frozen `43.2 °C` reading exceeds the `42.0 °C` thermal cutoff and would trap `spiral-battery-guard` in `THERMAL_PAUSE`, register `0x08` exposure was intentionally omitted from `max77865_battery.c` until Exynos ADC thermistor support is brought up.

### 2.4 Seamless 32× Bounded Overlay Expansion (`256 MiB → 8 GiB`, Zero Data Loss)
- **Fix**:
  - Expanded [`devices/samsung/sm-g955n/port.json`](../devices/samsung/sm-g955n/port.json) `storage.writable_length_bytes` from `268435456` (`256 MiB`) to **`8589934592`** (`8 GiB`) and regenerated [`spiral-write-window.h`](../devices/samsung/sm-g955n/kernel/patches/spiral-write-window.h) (`SPIRAL_DATA_FIRST=12053504`, `SPIRAL_DATA_LIMIT=28830720`, `[USERDATA + 1 GiB, USERDATA + 9 GiB)`).
  - Updated [`runtime/initramfs-common/usr/bin/spiral-try-persistent-overlay`](../runtime/initramfs-common/usr/bin/spiral-try-persistent-overlay) to perform a one-time offline `e2fsck -f -p` (with `broken_system_clock = true`) + `resize2fs` using the SHA-256-verified read-only baseline's `e2fsprogs` whenever the bounded write window grows beyond the existing ext4 block count.
- **QEMU Pre-Flash Qualification (`verify-r27-qemu.sh`)**:
  - Untouched fallback (`RAM_ONLY`) and 1-byte tamper rejection (`rc=77`) passed.
  - Boot 1 expanded `65536 → 2097152` 4 KiB blocks (`256 MiB → 8192 MiB`); Boots 2 & 3 skipped resize cleanly.
  - Out-of-bound write at exact `8 GiB` boundary (`seek=2097152`, 4 KiB) rejected (`OUT_OF_BOUND_WRITE_8G_REJECTED_OK`).
  - Post-run SHA-256 audit confirmed **bit-exact immutability** of GPT head, `0..1 GiB` sealed baseline + gap, a `1 MiB` sentinel planted immediately after `USERDATA + 9 GiB`, and GPT tail (`OUTSIDE_8G_WRITABLE_WINDOW_BYTE_EXACT_OK`).
- **Physical verification**:
  - `BOOT_COUNT=9` (`R27` first boot): `OVERLAY_EXPANDED 65536->2097152 (8192 MiB)` — `df -h /` reported **`7.5G Size, 32M Used, 7.5G Avail (1%)`**.
  - `BOOT_COUNT=10` & `11`: `OVERLAY_SIZE 2097152x4K (8192 MiB)`.
  - All 163 Debian packages, `/var/lib/spiral-test/server.db`, `/etc/nginx/`, `/etc/spiral/autostart.d/`, and `FIXTURE_SHA256` survived intact across every boot with **zero `USERDATA` reflashing**.

---

## 3. Physical Boot Progression Summary (`BOOT_COUNT 7 → 11`)

| `BOOT_COUNT` | Kernel | Trigger | Overlay Size | Battery Guard Action | Autostart Services | Result |
|---:|---|---|---|---|---|---|
| `7` | `6.18.0-spiral-g955n-r26` | Initial server flash (`BOOT`-only) | `224 MiB` (`191 MiB` free) | `MONITOR_ONLY` | Manual `nginx` + `cron` | **PASS** (20 `apt` pkgs + all server primitives) |
| `8` | `6.18.0-spiral-g955n-r26` | Hardware cold reboot | `224 MiB` (`191 MiB` free) | `MONITOR_ONLY` | Manual `nginx` + `cron` | **PASS** (cold-reboot persistence confirmed) |
| `9` | `6.18.0-spiral-g955n-r27` | `BOOT`-only `R27` upgrade | **`7.5 GiB`** (`65536→2097152`) | `CHARGING_ENABLED=0` (`0x14`, `0 mA`) | `10-nginx.sh:OK 20-cron.sh:OK` | **PASS** (zero-touch HTTP 200; caught frozen `0x08` temp) |
| `10` | `6.18.0-spiral-g955n-r27` | **Remote SSH `/sbin/reboot`** | **`7.5 GiB`** (`2097152x4K`) | `CHARGING_ENABLED=0` (`0x14`, `0 mA`) | `10-nginx.sh:OK 20-cron.sh:OK` | **PASS** (autonomous ~18 s return, zero-touch HTTP 200) |
| `11` | `6.18.0-spiral-g955n-r27` | `BOOT`-only `R27` temp-fix | **`7.5 GiB`** (`2097152x4K`) | `SOC_HIGH_PAUSE` → `CHARGING_ENABLED=0` (`0x14`, `0 mA`) | `10-nginx.sh:OK 20-cron.sh:OK` | **PASS** (production-ready 24/7 server state) |
| `13` | `6.18.0-spiral-g955n-r28` | `BOOT`-only `R28` upgrade | **`7.5 GiB`** (`216 MiB` used, `3%`) | `SOC_HIGH_PAUSE` (`soc_c10=486`) → `CHARGING_ENABLED=0` (`0x14`, `0 mA`) | `10-nginx.sh:OK 20-cron.sh:OK 30-node-exporter.sh:OK 40-caddy.sh:OK` | **PASS** (Podman OCI + Caddy + Prometheus TMU + `spiral-drm-ui`) |
| `14` | `6.18.0-spiral-g955n-r29` | `BOOT`-only `R29` touch fix | **`7.5 GiB`** (`216 MiB` used, `3%`) | `SOC_HIGH_PAUSE` (`soc_c10=486`) → `CHARGING_ENABLED=0` (`0x14`, `0 mA`) | `10-nginx.sh:OK 20-cron.sh:OK 30-node-exporter.sh:OK 40-caddy.sh:OK` | **PASS** (**`FTS8CD56` `0x3670` capacitive multi-touch live on `1440×2960` `spiral-drm-ui`**) |

---

## 4. `R28` Production Workloads, Exynos 8895 TMU Thermal Sensor & Native `spiral-drm-ui` (Physical Hardware)

Following a clean **2.5-hour continuous burn-in** on `R27` (`uptime 2:33`, `load 0.00`, `POWER_wired_online=1`, `POWER_chg_cnfg00_raw=0x14`, `POWER_current_now=0`, `POWER_current_avg=0.15 mA`, `wdt_kicks=1804`, `0` Wi-Fi errors), `SM-G955N` was upgraded (`BOOT`-only, `USERDATA` untouched) to **`6.18.0-spiral-g955n-r28`** ([`sm-g955n-r28-server.fragment`](../devices/samsung/sm-g955n/kernel/configs/sm-g955n-r28-server.fragment)) and verified live:

- **Unmodified Podman OCI Containers (`podman 4.3.1` + `crun` + `fuse-overlayfs`)**:
  - Enabled `CONFIG_SYSVIPC=y`, `CONFIG_IPC_NS=y`, `CONFIG_POSIX_MQUEUE=y`, `CONFIG_CGROUP_BPF=y`, `CONFIG_BPF_JIT=y`, and automatic `/dev/shm` `tmpfs` + `/dev/fuse` setup in `spiral-debian-server`.
  - Pulled and executed `docker.io/library/alpine:3.20` unmodified on physical `SM-G955N`:
    `PODMAN_FULL_OCI_CONTAINER_OK arch=aarch64 kernel=6.18.0-spiral-g955n-r28 os=PRETTY_NAME="Alpine Linux v3.20"`.
- **Caddy Reverse Proxy & Prometheus `node_exporter`**:
  - Deployed `prometheus-node-exporter 1.5.0` (loopback `:9100`) and `caddy 2.6.2` (`:8089` proxying `/api` → `nginx :8088` and `/metrics` → `node_exporter :9100`) via `/etc/spiral/autostart.d/` (`30-node-exporter.sh`, `40-caddy.sh`).
  - All 4 autostart services came up zero-touch after cold boot (`AUTOSTART_DONE 10-nginx.sh:OK 20-cron.sh:OK 30-node-exporter.sh:OK 40-caddy.sh:OK`), consuming only `216 MiB / 7.5 GiB` (`3%`, `7.3 GiB` free).
- **Calibrated 9-Channel Exynos 8895 Hardware TMU Thermal Telemetry**:
  - Integrated pinned `GPL-2.0-only` [`g955n-tmu-hwmon.c`](../devices/samsung/sm-g955n/kernel/patches/g955n-tmu-hwmon.c) (`0x10080000` / `0x10084000`, read-only factory two-point trim).
  - Live physical readings exported through both `spiral-health power` and Prometheus `node_exporter`: `big_cpu_0=48.606 °C`, `little_cpu=48.606 °C`, `big_cpu_5=48.0 °C`, `gpu=46.0 °C`, `isp_1=47.0 °C`, `isp_2=46.0 °C` (`thermal_zone0/1` = `48.606 °C`).
  - `spiral-battery-guard` monitors `soc_c10=486` alongside SoC hysteresis (`70.0 °C` SoC thermal emergency cutoff / `60.0 °C` resume).
- **Native `1440×2960 @ 60 Hz` `spiral-drm-ui` + `FTS8CD56` Capacitive Multi-Touch & Physical Keys (`R28` → `R29`)**:
  - `spiral-drm-ui` (66 KB stripped ARM64) rendered at native `1440×2960 @ 60 Hz` over `simpledrm` `/dev/dri/card0` with zero-flicker double-buffered page flips (`SETCRTC_DONE rc=0`, `PAGE_FLIP_OK fb=43 event=COMPLETE`).
  - Root-caused `R28`'s `stmfts 0-0049` `-110` timeout: `/proc/interrupts` confirmed `LDO34`/`LDO35` SPEEDY power and I2C communication on `108e0000.i2c` were working, while `SM-G955N`'s **STMicroelectronics `FTS8CD56`** requires Samsung's `0xb6` reset/ID/counted-FIFO protocol instead of mainline `0xa0`.
  - Applied pinned `0061-mainline-sm-g955n-fts8cd56.patch` (`compatible = "st,fts8cd56"`) in **`6.18.0-spiral-g955n-r29`** (`BOOT`-only upgrade, `BOOT_COUNT=14`) and verified live on physical `SM-G955N`:
    - `input: stmfts as .../108e0000.i2c/i2c-0/0-0049/input/input0` (`chip_id=0x3670`, `stmfts_irq` active on `gpa1 0`)
    - `spiral-drm-ui`: `INPUT_ATTACH /dev/input/event0 name='stmfts' touch=1 mt=1 keys=0 x=[0..1439] y=[0..2959]` + `INPUT_ATTACH /dev/input/event1 name='gpio-keys' touch=0 mt=0 keys=1` (full 60 FPS touch scrolling, tab switching, sticky-header tap-to-top, and power-key OLED sleep/wake).

