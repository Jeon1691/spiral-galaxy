# Google Pixel 10 (`PIXEL-10` / `frankel` / Tensor G5 `laguna`)

**Status: `hardware-verified` (SpiralGalaxy's first Google Tensor / 3rd SoC-vendor port · Open-source Android GKI 6.12 · B1–B3 qualified)**

This directory holds the declarative port profile, kernel storage write-guard patches, UFS KMI hook patch, config fragment, and C unit test for the Google Pixel 10 (`frankel` / SKU `GLBW0`, HW rev `MP1.0`, Google Tensor G5 `laguna`).

See [`docs/PIXEL10-PREFLIGHT.md`](../../../docs/PIXEL10-PREFLIGHT.md) and [`docs/PIXEL10-QUALIFICATION-20261225.md`](../../../docs/PIXEL10-QUALIFICATION-20261225.md) for the complete preflight inventory and physical Boot 0 + B1–B3 cold-boot qualification evidence (including host-USB-unattached battery-only B3 and live `1080×2424 @ 60 Hz` touch-scrollable OLED DRM/KMS console UI).

## Hardware Profile Summary

- **SoC & Memory**: Google Tensor G5 (`laguna`, ARMv9), 12 GiB LPDDR5 (`11.2 GiB` usable).
- **Kernel**: Open-source Android Common Kernel GKI `6.12.81` (`android16-6.12.81_r00`) built with `KBUILD_GENDWARFKSYMS_STABLE=1`, [`guarded-sd-frankel.patch`](kernel/patches/guarded-sd-frankel.patch), [`spiral-write-window.h`](kernel/patches/spiral-write-window.h), [`ufs-mcq-cleanup-hook.patch`](kernel/patches/ufs-mcq-cleanup-hook.patch), and [`frankel-gki-6.12.fragment`](kernel/configs/frankel-gki-6.12.fragment) — preserving **11,287 / 11,287 (100%)** KMI symbol CRCs against stock Tensor G5 `vendor_kernel_boot` and `vendor_dlkm` `.ko` modules.
- **Boot Partitions (Android GKI v4, active slot `a`)**:
  - `boot_a` (`64 MiB`): `6.12.81-spiral-frankel-r2` LZ4 kernel `Image` (`19 MiB`).
  - `vendor_kernel_boot_a` (`64 MiB`): untouched stock Tensor G5 DTB (`1.45 MiB`) + stock platform `.ko`s + locally extracted Wi-Fi/PCIe `.ko`s (`rfkill`, `cfg80211`, `google-pcie`, `bcmdhd4383`) + locally extracted `/vendor/firmware/` blobs + shared Debian 12 `.so` libraries (`20 MiB` LZ4-legacy).
  - `init_boot_a` (`8 MiB`): SpiralGalaxy Debian 12 ARM64 early-userspace initramfs (`dash`, `busybox`, `/proc/cmdline` + `/proc/bootconfig` module-parameter forwarder, `dropbear`, `wpa_supplicant`, `util-linux` `losetup`/`blkid`/`mount`, 4 dynamically-linked Ed25519 verifiers, `spiral-data-toggle`, `spiral-arm64-smoke`, locally extracted `focal_touch.ko` + touch firmware, and touch-scrollable [`runtime/drm-ui/spiral-drm-ui`](../../../runtime/drm-ui/README.md) — `4.5 MiB` LZ4-legacy).
  - `vendor_boot_a` (`64 MiB`): kept untouched stock (recovery-only ramdisk + normal-boot cmdline/bootconfig).
- **Storage**: 128 GB UFS 4.0 (`3c400000.ufs`, `compatible="google,ufshc"`, 4 KiB logical sectors).
  - `userdata` (`/dev/sda35`, `start_512b=36783920`, `size_512b=212392104`): read-only by default in `drivers/scsi/sd.c`; kernel write window strictly bounded to `[38881072, 55658288)` (`[1 GiB, 9 GiB)` — `8 GiB` persistent server overlay).
- **Wireless**: Broadcom `BCM4383` A3 on Google PCIe (`google-pcie.ko` + `bcmdhd4383.ko` + `cfg80211.ko` + `rfkill.ko`), configured via `/etc/modprobe.d/bcmdhd4383.conf` (`options bcmdhd4383 dhd_arp_mode=0 dhd_pkt_filter_init=0 dhd_slpauto=0`) for pure Linux IPv6 link-local SSH (`fe80::53:47ff:fe10:1010:2222`).
- **Display & Touch**: VeriSilicon DC9400 (`vs_drm.ko` + `gs-drm-connector.ko` with forwarded `panel0_name` + `panel-gs-flea.ko` + `panel0-backlight`), `1080×2424 @ 60/120 Hz` MIPI-DSI OLED + FocalTech `FT3683U` SPI touchscreen (`focal_touch.ko` + `focaltech_ts_fw.bin`, `/dev/input/event1` `focal_ts`) driven cleanly from early userspace by `spiral-drm-ui` with safe-area clipping, 60 FPS inertia scrolling, and a pinned sticky summary header.
- **Power / USB**: Maxim `MAX77779` PMIC/charger/fuel-gauge + `MAX77759` TCPC + `c400000.dwc3` USB ECM/ACM peripheral (`fe80::53:47ff:fe10:1002:2222`).

## Rebuilding the Kernel (Open-Source GKI 6.12)

1. Check out AOSP `kernel/common` tag `android16-6.12.81_r00` on a case-sensitive filesystem (Linux or Linux container volume).
2. Copy `kernel/patches/spiral-write-window.h` into `drivers/scsi/spiral-write-window.h` and apply `kernel/patches/guarded-sd-frankel.patch` and `kernel/patches/ufs-mcq-cleanup-hook.patch`.
3. Start from the device's stock `/proc/config.gz`, merge `kernel/configs/frankel-gki-6.12.fragment`, touch `.scmversion` (suppresses dirty `+` suffix), and build with Clang 19 + `KBUILD_GENDWARFKSYMS_STABLE=1`:

```bash
make ARCH=arm64 LLVM=1 LLVM_IAS=1 KBUILD_GENDWARFKSYMS_STABLE=1 LOCALVERSION="" Image.lz4
```

4. Locally extract proprietary firmware (`usb_phy_fw_2.27.0.bin`, `laguna_pcie_phy_fw.bin`, `fw_bcmdhd.bin_4383_a3`, `bcmdhd.cal_4383_a3`, `bcmdhd_clm.blob_4383_a3`, `bcmdhd_txcap.blob_4383_a3`, `focaltech_ts_fw.bin`, `focaltech_ts_fw_b.bin`) and stock Wi-Fi/touch `.ko`s (`bcmdhd4383`, `google-pcie`, `focal_touch`) from your own Pixel 10 stock OTA backup (never committed to Git).

## Android A/B Slot Note & Stock Restoration

- Pixel 10 uses Android A/B slots (`boot_a`/`boot_b`). If testing custom `init_boot` changes triggers a boot failure before Android's `bootctrl` marks slot `a` successful, re-select slot `a` in Fastboot (`fastboot set_active a`).
- To restore stock Android completely from your offline backup:

```bash
fastboot set_active a
fastboot flash vbmeta_a vbmeta.img
fastboot flash boot_a boot.img
fastboot flash vendor_kernel_boot_a vendor_kernel_boot.img
fastboot flash init_boot_a init_boot.img
fastboot -w
fastboot reboot
```
