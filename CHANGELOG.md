# Changelog

All notable changes to **SpiralGalaxy** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and uses semantic versioning.

## [Unreleased]

### Added
- **Open5GS 5G SA Core, SDR gNB (`srsRAN Project`), Native Kernel SCTP/GTP & Phone Baseband Test Lab ([`profiles/ran-5g/`](profiles/ran-5g/), [`docs/OPEN5GS-SDR-BASEBAND-LAB.md`](docs/OPEN5GS-SDR-BASEBAND-LAB.md))**:
  - Enabled native Linux kernel **SCTP & GTP-U** (`CONFIG_IP_SCTP=y`, `CONFIG_INET_SCTP_DIAG=y`, `CONFIG_SCTP_DEFAULT_COOKIE_HMAC_SHA256=y`, `CONFIG_NF_CT_PROTO_SCTP=y`, `CONFIG_GTP=y`, `CONFIG_IP_ADVANCED_ROUTER=y`, `CONFIG_IP_MULTIPLE_TABLES=y`) across mainline server fragments (`SM-G991N` `r3`, `SM-G955N`, `SM-G988N`, `ARM64-VIRT`) plus a dedicated reusable [`profiles/ran-5g/kernel-5g-sctp-sdr.fragment`](profiles/ran-5g/kernel-5g-sctp-sdr.fragment) with USB SDR/baseband-diag host drivers.
  - Added fail-closed 5G SA lab generator [`tools/gen_5g_lab.py`](tools/gen_5g_lab.py) (enforcing ITU-T test PLMNs `001-01`/`999-xx` and RF shield safety acknowledgment by default), [`profiles/ran-5g/topology.example.json`](profiles/ran-5g/topology.example.json), non-root ARM64 Dockerfiles (`Dockerfile.open5gs-arm64`, `Dockerfile.srsran-gnb-arm64`), `ogstun-setup.sh`, `verify-sctp-kernel.sh`, `capture-baseband-test.sh` (NGAP/GTP-U/ADB baseband capture), and unit tests (`tests/test_5g_lab.py`).
- **Security Hardening (SonarCloud Reliability A / Security A / Maintainability A)**:
  - Fixed all 5 C memory-leak paths and tightened `/run/spiral-diag/drm-ui.log` permissions (`0644 → 0640`) in `runtime/drm-ui/spiral-drm-ui.c`, replaced obsolete `usleep()` with POSIX `nanosleep()`, hardened `docker/Dockerfile.builder` (multi-stage official `rust:1.85-bookworm` + non-root `USER builder`), pinned all GitHub Actions dependencies to full 40-char commit SHAs with job-scoped permissions, and added shared CLI path/URL traversal guards (`tools/_path_guard.py`, `tests/test_path_guard.py`).
- **Samsung Galaxy S21 5G (`samsung/KR/SM-G991N` / `o1s` / `Exynos 2100`) Hardware-Verified Port & Live Physical 2-Phone Hardware Cluster ([`docs/G991N-QUALIFICATION-20261225.md`](docs/G991N-QUALIFICATION-20261225.md), [`docs/G991N-PREFLIGHT.md`](docs/G991N-PREFLIGHT.md))**:
  - Promoted `samsung/KR/SM-G991N` to `hardware-verified` in `catalog/ports/samsung.json` and `devices/samsung/sm-g991n/port.json` (`7.3.0-rc5-spiral-g991n-r1`/`r2`, `9 GiB` bounded UFS 3.1 write window `[29179904, 48054272)` with live `/dev/sda1` sector `8192` kernel write-guard rejection proof, `BCM4375B1` PCIe Wi-Fi, `MAX77705` charger/fuel gauge, 7-ch ACPM TMU, and Boot 0 + B1–B3 battery-only autonomous cold boots).
  - Enabled native `S6SY792` (`slsi_ts 2-0048`, `1080×2400`) touchscreen on `r2` via [`o1s-touch-acpm-rails.patch`](devices/samsung/sm-g991n/kernel/patches/o1s-touch-acpm-rails.patch) powering `o1s`'s real ACPM PMIC rails (master `S2MPS23 LDO27` `0x5F` `1.80 V` + slave `S2MPS24 LDO21` `0x54` `3.00 V`) and fixing `-EPROBE_DEFER` propagation in `sec_common_fn.c` / `slsi_core.c`.
  - Measured `1.4 GB/s` UFS 3.1 direct-I/O sequential read and `4,394.3 MB/s` (`4.39 GB/s`, `9.8×` 8-core scaling, `66 °C` peak) OpenSSL SHA-256 on physical Exynos 2100 silicon.
  - Formed and verified a live **physical 2-phone hardware cluster (`SM-G955N` `10.77.0.1` ↔ `SM-G991N` `10.77.0.2`)** over direct encrypted kernel WireGuard `wg0` (`3.85–4.90 ms` RTT, `0%` loss), bidirectional Prometheus metrics federation, symmetric Caddy `:8089/cluster` round-robin load balancing across Podman OCI containers on both phones, live HA failover during reboot, and zero-touch cluster auto-heal across B1, B2, battery-only B3, and `r2`.
- **Samsung Galaxy S23 (`samsung/KR/SM-S911N` / `dm1q` / `SM8550`) Read-Only Preflight, Fail-Closed `HOLD` Decision Card & Live-Verified QEMU Scaffold**:
  - Added `SM-S911N` (`catalog-only`) to `catalog/ports/samsung.json`, [`docs/S911N-PREFLIGHT.md`](docs/S911N-PREFLIGHT.md) documenting the Samsung One UI 9.0 / BIT 8 (`S911NKSS8GZL2`, `ro.boot.other.locked=1`) official bootloader lock gate and full read-only hardware inventory, `devices/samsung/sm-s911n/port.qemu-scaffold.json` (`status: "draft"`, live-verified via `tools/run_qemu_scaffold.py` across 3 ARM64 cold boots + A/B OTA rollback), and `sm-s911n-gki-5.15.fragment`.

## [0.3.0] - 2026-12-25

Production release adding **live Wi-Fi signed A/B root OTA with automatic rollback**, real **Exynos 8895 `S2MPS17` ACPM PMIC regulators**, **`spiral-drm-ui` v2**, **Prometheus textfile + Grafana fleet observability**, **live cross-node WireGuard `wg0` mesh**, **physical 9-channel CPU/thermal & MAX77865 benchmarks**, **GitHub Pages documentation site (`https://spiral-galaxy.develicit.dev`)**, and **multi-arch GHCR builder containers (`ghcr.io/jeon1691/spiral-galaxy-builder`)**.

### Added
- **Project Landing & Documentation Site (`site/`, `.github/workflows/pages.yml`)**:
  - Deployed to **[`https://spiral-galaxy.develicit.dev`](https://spiral-galaxy.develicit.dev)** via GitHub Pages + Cloudflare DNS with responsive container-query device/benchmark tables, accessible keyboard-navigable evidence tabs, native popover responsive navigation, automatic light/dark `color-scheme`, and zero external CDN dependencies.
- **Automated Multi-Arch GHCR Builder Container (`.github/workflows/ghcr-builder.yml`, `docker/README.md`)**:
  - Native `ubuntu-latest` (`linux/amd64`) + `ubuntu-24.04-arm` (`linux/arm64`) multi-arch build publishing `ghcr.io/jeon1691/spiral-galaxy-builder:latest` and semver release tags.
- **Live Physical Wi-Fi Signed A/B Root OTA & Automatic Rollback (`SM-G955N` `r31`, [`docs/G955N-POWER-THERMAL-BENCHMARK-20261225.md`](docs/G955N-POWER-THERMAL-BENCHMARK-20261225.md))**:
  - Upgraded `runtime/initramfs-common/usr/bin/spiral-autostart-from-userdata`, `spiral-ota-apply`, `spiral-ota-confirm`, and `spiral-debian-server` with JBD2-safe early-boot A/B slot selection, automatic fail-closed fallback to immutable Slot A, partition-offset read-only loopback `SPGROOT1` verification, and read-only `/run/spiral-diag` + `/var/lib/spiral-ota` bind mounts inside Debian.
  - Expanded `devices/samsung/sm-g955n/port.json` and `spiral-write-window.h` to `9 GiB` (`[1 GiB, 10 GiB)`: `8 GiB` ext4 overlay + `1 GiB` Slot-B OTA bay while keeping Slot A permanently kernel read-only).
  - Verified live across QEMU (5 cold boots + byte-exact outside-window invariance) and physical Galaxy S8+ (`BOOT_COUNT 16 → 21`): offline Ed25519 signing → Wi-Fi `spiral-ota-apply` → Slot B `TRIAL` → unconfirmed reboot **automatic rollback to Slot A (`MODE=ROLLBACK_TO_ACTIVE`)** → re-stage → `spiral-ota-confirm` → permanent Slot B `CONFIRMED`.
- **`spiral-drm-ui` v2 (`runtime/drm-ui/spiral-drm-ui.c`)**:
  - Added 5th **`[SVCS]`** tab (autostart services, Podman OCI containers, A/B OTA active/pending slot, and 12-channel `hwmon` thermal bars), **`[NET]`** LAN IPv4 + WireGuard `wg0` status, and **`[POWER]`** 60-sample live Temp/SoC sparklines, PMIC regulator count, and tappable AMOLED software luminance dimmer (`[DIM: 100%/60%/30%]`).
- **Real Exynos 8895 `S2MPS17` ACPM PMIC Regulators (`UPSTREAM-PATCHES.json`)**:
  - Pinned 8 upstream `S2MPS17` ACPM patches (`0082`, `0084`, `0085`, `0088`, `0142`, `0143`, `0145`, `0149`) and verified live `s2mps17-ldo32/33/34/35/38` regulators powering `FTS8CD56` touch (`1.85 V` / `3.30 V`) on physical `SM-G955N` `r31`.
- **Homelab Observability & Podman Workload Templates (`profiles/server/`, `profiles/cluster/`, `tests/test_prom_grafana.py`)**:
  - Added [`profiles/server/spiral-prom-metrics.sh`](profiles/server/spiral-prom-metrics.sh) Prometheus `node_exporter` textfile collector (`24` live `spiral_*` metrics verified on physical `SM-G955N`), [`profiles/cluster/grafana-spiral-dashboard.json`](profiles/cluster/grafana-spiral-dashboard.json) fleet dashboard, and [`profiles/server/spiral-podman-homelab.sh.example`](profiles/server/spiral-podman-homelab.sh.example).
- **Physical Benchmarks & Live WireGuard `wg0` Mesh**:
  - Verified live cross-node encrypted kernel WireGuard `wg0` mesh (`10.77.0.1 ↔ 10.77.0.2`, 0% packet loss, Prometheus + Podman scraping over `wg0`), 9-channel Exynos 8895 CPU/thermal scaling (`59.22 → 231.98 → 430.78 MiB/s`, `7.27×`, `46–59.43 °C`, `0.00 mA` USB buck passthrough), and live `MAX77865` `0x14 ↔ 0x15` charge-guard transitions (`0.00 mA ↔ +220.78 mA ↔ 0.00 mA`).

### Fixed
- **Wi-Fi IPv6 DAD Race on Fast Reboots (`runtime/initramfs-common/usr/bin/spiral-ram-supervisor`)**: Hardened `setup_wifi()` with `ip -6 addr replace`, 15-second non-`tentative` DAD polling, and 8-attempt `dropbear` retry loop after isolating `WIFI_UNAVAILABLE_STAGE_79` during physical multi-reboot OTA testing.

## [0.2.0] - 2026-12-25

Major feature release transforming SpiralGalaxy into a complete **24/7 native Debian 12 ARM64 micro-server, container host, and multi-device platform**, verified live on physical **Samsung Galaxy S8+ (`SM-G955N` `r27`/`r28`/`r29`)** and offline across **QEMU ARM64 `virt` (`vm-verified`)** and **MediaTek `mt6789` (`draft`)**.

### Added
- **Release Visuals & English GitHub Wiki (`docs/assets/`, `wiki`)**:
  - Added 10-page English GitHub Wiki covering architecture, supported devices, 24/7 server operations, native DRM/touch UI, CLI tooling, porting, and stock Android recovery.
  - Added sanitized live telemetry card (`docs/assets/s8plus-r29-telemetry.png`), 3-panel UI showcase (`docs/assets/spiral-drm-ui-showcase.png`), and animated `spiral-drm-ui` walkthrough (`docs/assets/spiral-drm-ui-demo.gif`).
- **Full Debian 12 Server Runtime (`runtime/initramfs-common/`, `verifiers/spiral-powerctl.c`)**:
  - `spiral-debian-server` + `spiral-udhcpc.script`: DHCPv4/DNS alongside static IPv6 link-local, `cgroup2` + `/dev/pts` + isolated `/run` `tmpfs` mounts, HTTP `Date:` UTC clock sync for HTTPS `apt`, key-only Debian OpenSSH (`:2223`), fault-isolated `/etc/spiral/autostart.d/*` boot runner, and `spiral-service` CLI.
  - `verifiers/spiral-powerctl.c`: Minimal static `reboot`/`poweroff` utility flushing filesystems before `reboot(2)` for fail-closed initramfs deployments.
  - `spiral-try-persistent-overlay`: Seamless one-time offline `e2fsck -f -p` + `resize2fs` auto-expansion when `port.json`'s bounded `writable_length_bytes` grows above the existing ext4 size (preserving all existing overlay data and read-only sealed baseline).
  - `spiral-health`: Added read-only `server`, `ipv4`, `battery-guard`, `overlay-size`, `services`, `server-log` commands and `charging_enabled` power telemetry.
- **Samsung Galaxy S8+ (`SM-G955N`) `R27` Full Server Qualification ([`docs/G955N-R27-SERVER-QUALIFICATION-20261225.md`](docs/G955N-R27-SERVER-QUALIFICATION-20261225.md))**:
  - [`sm-g955n-r27-server.fragment`](devices/samsung/sm-g955n/kernel/configs/sm-g955n-r27-server.fragment): Enables `syscon-reboot`/`syscon-poweroff`/`syscon-reboot-mode`, `cgroups v2`, Linux namespaces, `Seccomp`, `nftables`, `WireGuard`, `TUN`, `bridge`/`veth`, `BPF`, and `FUSE`.
  - [`g955n-max77865-input.c`](devices/samsung/sm-g955n/kernel/patches/g955n-max77865-input.c): Safe mutex-protected `/sys/class/power_supply/max77865-wired/charging_enabled` control (`0x15 ↔ 0x14`, preserving `BUCK` + `WDTEN` for `0 mA` USB buck passthrough) and shutdown charge-restore, with expanded host C unit tests.
  - Expanded `SM-G955N` bounded writable window from `256 MiB` to **`8 GiB`** (`[1 GiB, 9 GiB)`), verified in QEMU and on physical `SM-G955N` across `BOOT_COUNT 7 → 11` (including autonomous remote SSH `/sbin/reboot`, zero-touch `nginx` HTTP 200 autostart, and 20 `apt`-installed Debian 12 server packages).
- **Galaxy S8+ `R28` / `R29` OCI Containers, 9-Channel TMU Thermal Telemetry & Native `1440×2960` Touch `spiral-drm-ui`**:
  - [`sm-g955n-r28-server.fragment`](devices/samsung/sm-g955n/kernel/configs/sm-g955n-r28-server.fragment) + [`g955n-tmu-hwmon.c`](devices/samsung/sm-g955n/kernel/patches/g955n-tmu-hwmon.c) + pinned `0061-mainline-sm-g955n-fts8cd56.patch`: Verified unmodified `podman run docker.io/library/alpine:3.20` (`SYSVIPC`, `IPC_NS`, `POSIX_MQUEUE`, `CGROUP_BPF`, `fuse-overlayfs`, `/dev/shm`), `caddy 2.6.2` + `prometheus-node-exporter 1.5.0` exporting live 9-channel Exynos 8895 TMU temps (`46–48.6 °C`), `spiral-battery-guard` SoC `thermal_zone` emergency cutoff (`70 °C`), and native `1440×2960 @ 60 Hz` `spiral-drm-ui` with live `FTS8CD56` capacitive multi-touch (`chip_id=0x3670`, `/dev/input/event0`) + `gpio-keys`.
- **Multi-Device Server Backport & WireGuard Cluster (`SM-G988N`, `PIXEL-10`, `profiles/cluster/`, `tools/gen_cluster_mesh.py`)**:
  - Expanded `SM-G988N` and `PIXEL-10` `port.json` + `spiral-write-window.h` to **`8 GiB`** bounded overlays and added full server kernel fragments (`sm-g988n-server.fragment`, `frankel-server-gki-6.12.fragment`) and host C write-window tests.
  - Added multi-node WireGuard mesh & Prometheus scrape federation generator (`tools/gen_cluster_mesh.py`) and 4th SoC vendor (`lenovo` / MediaTek `mt6789`) catalog target (`catalog/ports/lenovo.json`).
- **QEMU ARM64 Reference Port & Generic Qualification Scaffold (`qemu/GLOBAL/ARM64-VIRT`, `devices/lenovo/tb350fu/port.qemu-scaffold.json`, `tools/run_qemu_scaffold.py`, [`docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md`](docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md))**:
  - Added `vm-verified` zero-hardware QEMU ARM64 `virt` reference port (`catalog/ports/qemu.json`, `devices/qemu/arm64-virt/port.json`, `spiral-write-window.h`, host C write-window test, server kernel fragment) and MediaTek `mt6789` (`TB350FU`) QEMU preflight scaffold (`port.qemu-scaffold.json` + `mt6789-server-gki-6.12.fragment`).
  - Added `tools/run_qemu_scaffold.py` (`--mode dry-run` for offline CI + `--mode live` for `qemu-system-aarch64` HVF/KVM/TCG qualification), live-verified on both targets across 3 cold boots, 768 MiB Ed25519 `SPGROOT1` verification (`verifiers/verify-sealed-root.c` wire-matched with `tools/build_release.py`), 1-byte tamper rejection, 8 GiB OOB rejection, ARM64 A/B OTA rollback (`spiral-ota-slot`), and outside-window SHA-256 byte invariance.
- **Wi-Fi Remote Signed A/B Root OTA & Automatic Rollback (`verifiers/spiral-ota-slot.c`, `spiral-ota-apply`, `spiral-ota-confirm`, [`docs/OTA-AB-ARCHITECTURE.md`](docs/OTA-AB-ARCHITECTURE.md))**:
  - Atomic A/B slot state machine with anti-downgrade generation enforcement, pre/post-write `SPGROOT1` verification, trial boot counter, and automatic rollback to known-good slot on unconfirmed boots (`tests/test_ota_ab.py`).
- **One-Click Reproducible Build & Provisioning Pipeline (`tools/build_release.py`, `docker/Dockerfile.builder`, `tests/test_build_pipeline.py`)**:
  - Single CLI for offline Ed25519 keygen (`init-keys`), declarative build planning (`plan`), and `SPGROOT1` rootfs sealing/verification (`seal-rootfs` / `verify-seal`), plus a Debian 12 reproducible builder Dockerfile.

## [0.1.0] - 2026-12-25

First public open-source release of **SpiralGalaxy**, demonstrating a vendor- and SoC-agnostic fail-closed native Debian 12 ARM64 micro-server platform verified across **three distinct mobile SoC vendors** (Samsung Exynos, Qualcomm Snapdragon, and Google Tensor).

### Hardware-Verified Device Ports
- **Samsung Galaxy S8+ (`samsung/KR/SM-G955N`, Exynos 8895)**: Mainline Linux `6.18.18`, `uniLoader` + Android boot v0 DTBH, MAX77865 charger watchdog keepalive, UFS `guarded-sd` write window, Broadcom `BCM4361` Wi-Fi, Samsung `32×16` `sboot` sparse flashing, Boot 0 + B1–B3 autonomous cold-boot qualified.
- **Samsung Galaxy S20 Ultra (`samsung/KR/SM-G988N`, Qualcomm SM8250 / Snapdragon 865)**: Mainline Linux `6.18.18`, `uniLoader` + Android boot v2 DTB, UFS `guarded-sd` write window, `BCM4375` Wi-Fi, Boot 0 + B1–B3 autonomous cold-boot qualified.
- **Google Pixel 10 (`google/GLOBAL/PIXEL-10` / `frankel`, Google Tensor G5 `laguna`)**: Open-source Android Common Kernel GKI `6.12.81` (`KBUILD_GENDWARFKSYMS_STABLE=1`, `11,287 / 11,287` KMI CRC parity, `guarded-sd-frankel.patch`, `ufs-mcq-cleanup-hook.patch`), `BCM4383` PCIe Wi-Fi, true `1080×2424` `panel-gs-flea` OLED + FocalTech `FT3683U` SPI touchscreen, Boot 0 + B1–B3 qualified (including host-USB-unattached battery-only B3).

### Core Platform & Tooling
- **Rust Catalog & CLI (`crates/spiral-catalog`, `crates/spiral-cli`, `crates/spiral-arm64-smoke`)**: Declarative `devices/<manufacturer>/<model>/port.json` schema validation, deterministic `spiral-write-window.h` C header generation, `/etc/spiral-device.conf` rendering, and generic ARM64 identity smoke probe.
- **Hardened Early Userspace (`runtime/initramfs-common/`)**: Profile-driven fail-closed init, DeviceTree identity gate, GPT partition audit, streaming Ed25519/SHA-256 verification (`verifiers/`), bounded overlay activation, non-root key-only forced-command SSH supervisor, generic `/proc/cmdline` + `/proc/bootconfig` module-parameter forwarder (`spiral-load-mod-opts`), and 24/7 battery longevity guard (`spiral-battery-guard`).
- **Universal Boot & Sparse Tooling (`tools/`)**:
  - `pack_boot.py` (Android boot v0 Samsung DTBH & v2 DTB)
  - `pack_gki_v4.py` (Android GKI v4 `boot`, `init_boot`, `vendor_kernel_boot` with byte-exact DTB preservation)
  - `sboot_sparse.py` (Samsung Exynos `32×16` sparse encoder/validator)
  - `aosp_sparse.py` (Standard AOSP `28×12` sparse encoder/validator with RAW sealed prefix and `0xCAC2` FILL=0 state scrubbing)
  - `fetch_upstream_patches.py`, `collect-physical-boot.sh`, `model_gate.py`
- **Native Interactive Status & Console UI (`runtime/drm-ui/`)**: Zero-external-dependency C DRM/KMS + `/dev/fb0` fallback dashboard with safe-area clipping, 60 FPS `evdev` touch & inertia scrolling, pinned sticky summary header (tap-to-top), bottom navigation tabs (`STATUS`, `LOGS`, `NET`, `POWER`), error-only kernel log filter, OLED burn-in idle sleep + touch/power-key wake, and headless `--self-test` CI mode.
- **24/7 Micro-Server Profiles (`profiles/server/`)**: Hardened systemd templates for `spiral-battery-guard`, loopback-only non-root Prometheus `node_exporter`, sanitized WireGuard mesh config, and bounded overlay headroom watchdog.
