# Changelog

All notable changes to **SpiralGalaxy** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and uses semantic versioning.

## [Unreleased]

### Added
- **Full Debian 12 Server Runtime (`runtime/initramfs-common/`, `verifiers/spiral-powerctl.c`)**:
  - `spiral-debian-server` + `spiral-udhcpc.script`: DHCPv4/DNS alongside static IPv6 link-local, `cgroup2` + `/dev/pts` + isolated `/run` `tmpfs` mounts, HTTP `Date:` UTC clock sync for HTTPS `apt`, key-only Debian OpenSSH (`:2223`), fault-isolated `/etc/spiral/autostart.d/*` boot runner, and `spiral-service` CLI.
  - `verifiers/spiral-powerctl.c`: Minimal static `reboot`/`poweroff` utility flushing filesystems before `reboot(2)` for fail-closed initramfs deployments.
  - `spiral-try-persistent-overlay`: Seamless one-time offline `e2fsck -f -p` + `resize2fs` auto-expansion when `port.json`'s bounded `writable_length_bytes` grows above the existing ext4 size (preserving all existing overlay data and read-only sealed baseline).
  - `spiral-health`: Added read-only `server`, `ipv4`, `battery-guard`, `overlay-size`, `services`, `server-log` commands and `charging_enabled` power telemetry.
- **Samsung Galaxy S8+ (`SM-G955N`) `R27` Full Server Qualification ([`docs/G955N-R27-SERVER-QUALIFICATION-20261225.md`](docs/G955N-R27-SERVER-QUALIFICATION-20261225.md))**:
  - [`sm-g955n-r27-server.fragment`](devices/samsung/sm-g955n/kernel/configs/sm-g955n-r27-server.fragment): Enables `syscon-reboot`/`syscon-poweroff`/`syscon-reboot-mode`, `cgroups v2`, Linux namespaces, `Seccomp`, `nftables`, `WireGuard`, `TUN`, `bridge`/`veth`, `BPF`, and `FUSE`.
  - [`g955n-max77865-input.c`](devices/samsung/sm-g955n/kernel/patches/g955n-max77865-input.c): Safe mutex-protected `/sys/class/power_supply/max77865-wired/charging_enabled` control (`0x15 ↔ 0x14`, preserving `BUCK` + `WDTEN` for `0 mA` USB buck passthrough) and shutdown charge-restore, with expanded host C unit tests.
  - Expanded `SM-G955N` bounded writable window from `256 MiB` to **`8 GiB`** (`[1 GiB, 9 GiB)`), verified in QEMU and on physical `SM-G955N` across `BOOT_COUNT 7 → 11` (including autonomous remote SSH `/sbin/reboot`, zero-touch `nginx` HTTP 200 autostart, and 20 `apt`-installed Debian 12 server packages).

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
