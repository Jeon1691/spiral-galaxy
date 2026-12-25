# PIXEL-10 (Google Pixel 10 · `frankel`) · Production Debian 12 ARM64 Bring-Up & Physical B1–B3 Qualification (R1 → R8, 2026-12-25 KST)

**Status: QUALIFIED ON PHYSICAL GOOGLE PIXEL 10 (`google,lga-frankel`, Google Tensor G5 `laguna`, SKU `GLBW0`, HW rev `MP1.0`) — SpiralGalaxy's first Google Tensor / 3rd SoC-vendor port. Autonomous cold-boot native Debian 12 ARM64 server over Wi-Fi IPv6 SSH + native `1344×2992 @ 120 Hz` MIPI-DSI OLED DRM/KMS console/status UI verified across 4 consecutive physical `6.12.81-spiral-frankel-r2` `DISK_OVERLAY` cold boots (Boot 0 + B1–B3), including a host-USB-unattached battery-only B3 cold boot.**

## 1. Hardware Root Causes Resolved (R1 → R8)

| Milestone | Hardware Symptom Observed on Pixel 10 | Verified Root Cause | Surgical Fix |
|---|---|---|---|
| **R1–R3 (GKI Ramdisk Split & USB PHY)** | Placing initramfs userspace in `vendor_boot` stayed on the Google logo with no USB enumeration | On Pixel 10 (`deepspace-17.4`), `vendor_boot` ramdisk entry 0 (`type=1`, 25.4 MiB) is recovery-only and ignored on normal boot; Linux loads only **`vendor_kernel_boot` (64 MiB)** + **`init_boot` (8 MiB)** into the shared rootfs (`/`). Under `fw_devlink=rpm`, `c450000.usb3` also requires `/vendor/firmware/usb_phy_fw_2.27.0.bin` and full `vendor_kernel_boot` supplier modules | Restored untouched stock `vendor_boot`, built self-contained LZ4-legacy `init_boot` (`<= 8 MiB`), and loaded all non-test Tensor G5 platform modules in topological dependency order (`c400000.dwc3` ECM+ACM USB IPv6 SSH up on first try) |
| **R4 (Open-Source GKI 6.12 KMI Parity & `init_boot` Fit)** | Initial `android16-6.12.81_r00` Clang build had ~50% KMI symbol CRC mismatches against stock Tensor G5 `.ko` modules; static OpenSSL verifiers duplicated `libcrypto.a` 4× (17.9 MiB > 8 MiB `init_boot`) | Android GKI 6.12 requires `KBUILD_GENDWARFKSYMS_STABLE=1` to freeze DWARF kABI hashes. Dynamically linking the 4 Ed25519 verifiers against one shared Debian 12 `libcrypto.so.3` (placed with 28 `.so` libs, 4 Wi-Fi/PCIe `.ko`s, and `/vendor/firmware/` in `vendor_kernel_boot`) keeps `init_boot` at `3.8 MiB` LZ4-legacy | Rebuilt `6.12.81-spiral-frankel-r1` with `KBUILD_GENDWARFKSYMS_STABLE=1` (`11,095/11,095` matched CRCs) + dynamically-linked verifiers (`66 KB` each) and verified the exact merged `vendor_kernel_boot + init_boot` tree via `chroot` before flashing |
| **R5 (UFS KMI Vendor Hook & BCM4383 IPv6)** | `ufs.ko` rejected with 1 missing Android 17 vendor hook (`__tracepoint_android_vh_ufs_mcq_cleanup`); adding `#include <trace/hooks/ufshcd.h>` to `ufs-mcq.c` altered 3 `ufshcd_mcq_*` CRCs; `bcmdhd4383` associated on 5 GHz but enabled firmware ARP/ND offload (`dhd_arp_mode=25`) and IPv6 DAD grep missed leading zeros in `:0010` | Stock Android 17 GKI (`android16-6.12-2026-12`) adds `android_vh_ufs_mcq_cleanup` guarded by `ANDROID_KABI_DECLONLY(trace_eval_map)` to preserve `ufshcd_mcq_*` DWARF CRCs. Broadcom `bcmdhd4383` requires `dhd_arp_mode=0 dhd_pkt_filter_init=0 dhd_slpauto=0` via `/etc/modprobe.d/` and canonical no-leading-zero IPv6 (`fe80::53:47ff:fe10:1010`) | Added exact upstream `ufs-mcq-cleanup-hook.patch` (`11,287/11,287` KMI CRCs matched, **0 mismatches**, `ufs.ko` + `guarded-sd-frankel.patch` enforcing `USERDATA_AUDIT_OK DEVICE=sda35 UFS_READ_ONLY NO_MOUNT`) and verified BCM4383 PCIe Wi-Fi IPv6 SSH with 0% packet loss |
| **R6 (Sealed Debian 12 `USERDATA` & `dash` `/bin/sh`)** | `losetup --read-only --find --show --sector-size 4096 --sizelimit ...` returned `ROOT_LOOP_NOT_AVAILABLE`, and `busybox mdev -s` reset `/dev/null` from `0666` to `0660` breaking `power` | Debian 12 `busybox-static` is built with `CONFIG_FEATURE_SH_STANDALONE=y`, so using `busybox` as `/bin/sh` hijacked bare `losetup` with the BusyBox applet instead of `util-linux` `/usr/sbin/losetup`; `mdev -s` is unnecessary on `devtmpfs` | Switched `/bin/sh` to Debian 12 `/usr/bin/dash` (matching `SM-G955N` / `SM-G988N`), mounted clean `devtmpfs` without `mdev -s` (`chmod 666 /dev/null`), and encoded `state-4k.ext4` zero blocks with AOSP sparse `0xCAC2` (FILL=0) to scrub stale Android FBE ciphertext; Boot 0 passed on the first try (`768 MiB` verified in `1.47 s`, `522 MiB/s`, `uptime_seconds=17`) |
| **R7 → R8 (Native 1344×2992@120Hz OLED DRM/KMS UI)** | Headless boot left the bootloader Google logo on screen; initial `r7` UI called `SETCRTC` + `DIRTYFB` every 2 s before services/handoff settled, tripping `vs_drm` and falling back to A/B slot `b` | Disassembly of Pixel 10's stock recovery `MinuiBackendDrm` confirmed VeriSilicon `vs_drm.ko` expects `DRM_IOCTL_MODE_SETCRTC` **once** after panel handoff, followed by double-buffered `DRM_IOCTL_MODE_PAGE_FLIP` + `poll` on `/dev/dri/card0` (no `DIRTYFB`), plus `/sys/class/backlight/panel0-backlight` | Updated `runtime/drm-ui/spiral-drm-ui.c` (`66 KB` pure C, `libc`-only) to match `MinuiBackendDrm` (`SETCRTC` once → 2 s `PAGE_FLIP` loop) and launched it after `DISK_OVERLAY` + Wi-Fi/USB services start; switched active slot back to `a` and verified crisp live `1344×2992@120Hz` OLED dashboard (`SETCRTC_DONE rc=0`) across B2 and battery-only B3 |

## 2. Final Deployed Artifacts (Deterministic & Verified)

- **Partition `boot_a`**: `boot-r2.img` (unsigned Android `boot.img` v4 repacked from verified stock `boot.img`)
  - Kernel: `6.12.81-spiral-frankel-r2` (`android16-6.12.81_r00` + `guarded-sd-frankel.patch` + `spiral-write-window.h` + `ufs-mcq-cleanup-hook.patch`, built with `KBUILD_GENDWARFKSYMS_STABLE=1`, `CONFIG_DEVTMPFS=y`)
  - KMI verification: **11,287 / 11,287** `vmlinux` symbol CRC references matched across all 216 loaded Tensor G5 & Wi-Fi modules (**0 mismatches**)
  - Size / SHA-256: `19,546,112 B` (`47,562,752 B` headroom under 64 MiB) / `0356c372929e428377890d0795f8461bcbc00676e04e1152280c79922e4b962f`
- **Partition `vendor_kernel_boot_a`**: `vendor_kernel_boot-r2.img` (Android `VNDRBOOT` v4 preserving stock `1,447,877 B` DTB byte-for-byte, stock Tensor G5 `.ko` + 4 Wi-Fi/PCIe `.ko`s + `/vendor/firmware/` + 28 Debian 12 shared libs, LZ4-legacy)
  - Size / SHA-256: `21,305,344 B` (`45,803,520 B` headroom under 64 MiB) / `3baad9d4012a87f37532a2c37833f6ab84f4e531810a348ecb3425732378110f`
- **Partition `init_boot_a`**: `init_boot-r8.img` (Android `boot.img` v4, LZ4-legacy SpiralGalaxy Debian 12 early userspace + `dash` + 4 dynamic Ed25519 verifiers + `spiral-data-toggle` + `spiral-arm64-smoke` + `spiral-drm-ui`)
  - Size / SHA-256: `3,964,928 B` (`4,423,680 B` headroom under 8 MiB) / `de3282061f0eb4fe1d0fd5c4461bfa3bd410b7a2dd90a5ae8836024326515d32`
- **Partition `userdata` (`/dev/sda35`)**: `PIXEL-10-USERDATA.simg`
  - Layout: `768 MiB` sealed 4 KiB ext4 Debian 12 ARM64 rootfs + `4 KiB` `SPGROOT1` Ed25519 seal + zero gap + `256 MiB` bounded writable 4 KiB ext4 state filesystem (`[1 GiB, 1.25 GiB)`)
  - Sparse format: Standard AOSP `28x12` (`fhs=28, chs=12`), 100% RAW across `[0, 768 MiB + 4 KiB)` + `0xCAC2` FILL=0 across zero blocks of `state-4k.ext4`, `simg2img` round-trip verified byte-exact
  - Sparse size / SHA-256: `805,515,600 B` / `edec0d4062f5e4361d23a4714658f1ae0ceaf308ca105d45c6cbef419abe3bf4`
  - Expanded 1.25 GiB raw SHA-256: `033366c86cb77d5c7c594c1a7ed3f8fe2c882ca4101cfcf73444064dfdef99dd`
  - State UUID: `661e8558-1dfd-48ed-a902-4962d95a774a` (write window `[38881072, 39405360)` 512 B sectors)
  - Fixture SHA-256: `1ea3fbb323b8cfac2b9268101220b98cbe2c3a2eace6aae05bd5669d13faa3bf`
  - Dedicated device SSH host public key: pinned locally in `production_known_hosts` (redacted from public docs)

## 3. Physical Boot 0 + B1–B3 Cold-Boot Verification Summary (`PIXEL-10`)

All 4 cold boots authenticated autonomously over Wi-Fi IPv6 SSH (`fe80::53:47ff:fe10:1010:2222`, `UID=10001`) using **only** pre-pinned `production_known_hosts` (`StrictHostKeyChecking=yes`) with **zero USB credential injection**:

| Boot | Kernel / `init_boot` | Transport / USB State | `uptime_seconds` | `BOOT_COUNT` | Distinct `BOOT_ID` | Power / Battery | Overlay / Display / `ramcheck` |
|---|---|---|---|---|---|---|---|
| **Boot 0** | `6.12.81-spiral-frankel-r2` / `r6` | **Autonomous Wi-Fi** (`USB_LINK=configured`) | **17 s** | **`1`** | `3d44c9e3-330e-4b9a-af24-67f667a73472` | `100%`, `4.431 V`, `32.2 °C`, `Charging` (`max77759tcpc online=1`) | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, `768 MiB` verified in `1.47 s`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B1** | `6.12.81-spiral-frankel-r2` / `r6` | **Autonomous Wi-Fi** (`USB_LINK=configured`) | **87 s** *(already up)* | **`2`** | `d2209887-d03b-4bf2-9bc3-c661f9feded5` | `100%`, `4.433 V`, `32.3 °C`, `Charging` (`max77759tcpc online=1`) | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B2** | `6.12.81-spiral-frankel-r2` / `r8` | **Autonomous Wi-Fi** (`USB_LINK=configured`) | **23 s** | **`4`** *(includes `r7` increment)* | `3b2b8d55-798c-4b52-aaa0-6c95013cf965` | `100%`, `4.410 V`, `32.6 °C`, `Charging` (`max77759tcpc online=1`) | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, `768 MiB` verified in `1.40 s`, **`1344×2992@120` OLED UI `SETCRTC_DONE rc=0`**, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B3** | `6.12.81-spiral-frankel-r2` / `r8` | **Autonomous Wi-Fi, ZERO HOST USB** (`USB_LINK=not attached`) | **30 s** | **`5`** | `a765796a-ed96-4b05-8b5a-7a8ecbe999b6` | `100%`, `4.396 V`, `33.1 °C`, `Discharging` (`usb_online=0`, `tcpc_online=0`) | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, `768 MiB` verified in `1.50 s`, **`1344×2992@120` OLED UI `SETCRTC_DONE rc=0`**, fixture exact, `RAM_RW_CLEANUP_OK` |

### Common Hardware Telemetry Verified Across Boot 0 and B1–B3
- `DT_MODEL=FRANKEL MP based on LGA`, `compatible="google,lga-frankel\0google,lga\0"`
- `google,ufshc@3c400000` → `sda` (128 GB UFS 4.0, 4 KiB logical blocks, `sda35` `PARTNAME=userdata`, `start_512b=36783920`, `size_512b=212392104`)
- `google_usb_phy c410000.usb_phy: combo_phy_bringup_locked: fw ver:2.27.0` + `dwc3 c400000.dwc3`
- `google-pcie` + `bcmdhd4383` (`WLAN_operstate=up`, `WLAN_carrier=1`, `WLAN_rx_errors=0`, `WLAN_tx_errors=0`)
- `vs_drm` + `gs-panel` + `panel0-backlight` (`/dev/dri/card0`, `DRM_CONN id=499 type=16 crtc=32 mode=1344x2992@120`, `XRGB8888`, `SETCRTC_DONE rc=0`)
- `max77779-fg` / `max77779-charger` / `tcpci_max77759` battery & USB-C telemetry
- `MemTotal: 11239800 kB` (`Node 0, zone Normal: present 3050402`)
- `spiral-arm64-smoke`: `mode="hardware"`, `model="PIXEL-10"`, `arch="aarch64"`, `kernel="6.12.81-spiral-frankel-r2"`
- Local raw evidence logs archived offline outside Git (`host-only/frankel-build/evidence/{boot0,b1,b2,b3}.txt`).
