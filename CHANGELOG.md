# Changelog

All notable changes to **SpiralGalaxy** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and uses semantic versioning.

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
