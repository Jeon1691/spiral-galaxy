# PIXEL-10 (Google Pixel 10 · `frankel`) Hardware Preflight

Date: 2026-12-25
Target: `google/GLOBAL/PIXEL-10` (`frankel` / SKU `GLBW0`, HW rev `MP1.0`, Google Tensor G5 `laguna`)

## 1. Read-Only Pre-Flash Inventory

Observed on the physical handset prior to any partition modification:

- **Identity**: `ro.product.model=Pixel 10`, `ro.product.device=frankel`, `ro.hardware=frankel`, `ro.hardware.sku=GLBW0`, `ro.boot.hardware.revision=MP1.0`, `ro.soc.model=Tensor G5`, `DT_MODEL=FRANKEL MP based on LGA`, `DT_COMPAT=google,lga-frankel\0google,lga\0`.
- **Unlock & Verified Boot State**: Bootloader unlocked (`unlocked=yes`, `secure=yes`, `deepspace-17.4`), stock Android 17 build `CP4A.261205.008.B3`, active slot `a`.
- **Kernel Baseline**: Stock Android GKI `6.12.81-android16-6-ge0dafbce8d5c-ab16588451-4k` (4 KiB page size, `CONFIG_MODVERSIONS=y`, `CONFIG_DEBUG_INFO_BTF=y`, `CONFIG_BLK_DEV_LOOP=y`, `CONFIG_EXT4_FS=y`, `CONFIG_OVERLAY_FS=y`).
- **Memory**: 12 GiB LPDDR5 (`MemTotal: 11239800 kB` usable on custom `6.12.81-spiral-frankel-r2`).
- **Boot Image Layout (Android GKI v4)**:
  - `boot_a`: `64 MiB` (`ANDROID!` v4, LZ4-compressed kernel `Image`)
  - `vendor_kernel_boot_a`: `64 MiB` (`VNDRBOOT` v4, `1,447,877 B` DTB + 213 Tensor G5 platform `.ko` modules — loaded on normal boot)
  - `init_boot_a`: `8 MiB` (`ANDROID!` v4, LZ4-legacy early-userspace initramfs — loaded on normal boot)
  - `vendor_boot_a`: `64 MiB` (`VNDRBOOT` v4, cmdline + bootconfig + recovery-only ramdisk — kept untouched stock)
  - `vbmeta_a`: `16 KiB` (flashed with `--disable-verity --disable-verification` from verified stock backup)
- **UFS Geometry (`3c400000.ufs`, `compatible="google,ufshc"`, 4 KiB logical block size)**:
  - `sda`: `249176064` × 512 B sectors (~127.6 GB)
  - `userdata` (`/dev/sda35`): `PARTNAME=userdata`, `start_512b=36783920`, `size_512b=212392104` (~108.7 GB)
  - Bounded writable state window `[1 GiB, 1.25 GiB)`: `[38881072, 39405360)` 512 B sectors (`256 MiB`)
- **Wi-Fi**: Broadcom `BCM4383` A3 on Google PCIe (`rfkill.ko`, `cfg80211.ko`, `google-pcie.ko`, `bcmdhd4383.ko`), firmware blobs under `/vendor/firmware/` (`fw_bcmdhd.bin_4383_a3`, `bcmdhd.cal_4383_a3`, `bcmdhd_clm.blob_4383_a3`, `bcmdhd_txcap.blob_4383_a3`, `laguna_pcie_phy_fw.bin`).
- **Display & Touch**: VeriSilicon DC9400 (`vs_drm.ko` + `gs-drm-connector.ko` + `gs-panel.ko` + `panel-gs-flea.ko`), `/dev/dri/card0`, DSI `1080×2424 @ 60/120 Hz` (`panel_rev: MP`), `panel0-backlight`, plus FocalTech `FT3683U` SPI touchscreen (`focal_touch.ko` + `focaltech_ts_fw.bin`, `/dev/input/event1` `focal_ts`, `10800×24240` subpixel coords).
- **Power / USB**: Maxim `MAX77779` PMIC/charger/fuel-gauge + `MAX77759` TCPC + `c400000.dwc3` USB peripheral (`usb_phy_fw_2.27.0.bin`).

## 2. Offline Backup Precondition (Completed Locally, Git-Ignored)

Before modifying any partition, exact stock images and SHA-256 digests were archived locally outside Git (`host-only/frankel-backup/`):
- Official Google Android 17 OTA zip matching `CP4A.261205.008.B3` (SHA-256 verified)
- Extracted and SHA-256 verified partitions: `boot.img`, `init_boot.img`, `vendor_boot.img`, `vendor_kernel_boot.img`, `dtbo.img`, `vbmeta.img`, `vbmeta_system.img`, `vbmeta_vendor.img`, `vendor_dlkm.img`, `system_dlkm.img`, `vendor.img`
- Live `/proc/config.gz` and locally extracted `/vendor/firmware/` blobs (never committed to Git).

## 3. Staged Bring-Up Gates

1. **Gate 0 (Recovery & AVB Verification)**: Verify Fastboot (`18d1:4ee0`) detection and confirm extracted stock OTA `init_boot`/`vendor_boot` AVB digests match the live device before flashing.
2. **Gate 1 (RAM-Only Native Linux)**: Flash only `vbmeta_a` (`--disable-verity --disable-verification`) and `init_boot_a` (leaving `userdata` untouched). Verify exact DT identity, USB ECM IPv6 SSH, read-only UFS `sda35` geometry, and full Tensor G5 module probe.
3. **Gate 2 (`guarded-sd` GKI 6.12 Kernel + BCM4383 Wi-Fi)**: Build open-source `android16-6.12.81_r00` with `KBUILD_GENDWARFKSYMS_STABLE=1`, `guarded-sd-frankel.patch`, and `ufs-mcq-cleanup-hook.patch` (`11,287/11,287` KMI CRCs matched). Verify kernel-enforced `USERDATA_AUDIT_OK` and BCM4383 PCIe Wi-Fi IPv6 SSH (`dhd_arp_mode=0 dhd_pkt_filter_init=0 dhd_slpauto=0`).
4. **Gate 3 (Sealed Debian 12 ARM64 + Interactive Touch OLED UI + B1–B3 Qualification)**: Flash signed `SPGROOT1` rootfs + `0xCAC2`-zeroed bounded 256 MiB state overlay into `userdata` (`/dev/sda35`) under `spiral-write-window.h` (`[38881072, 39405360)`), verify native `1080×2424` `panel-gs-flea` DRM/KMS OLED status UI with FocalTech SPI touch scrolling, complete 3 consecutive autonomous Wi-Fi SSH cold boots (including host-USB-unattached battery-only B3), and promote `PIXEL-10` to `hardware-verified`.
