# SpiralGalaxy Kernel Build Guide (`SM-G955N` / Exynos 8895 / Linux 6.18)

This directory documents how to reproduce the `6.18.0-spiral-g955n-r25` (minimal baseline) and `6.18.0-spiral-g955n-r27` (full Debian 12 server) kernels and device tree for the Korean Samsung Galaxy S8+ (`SM-G955N`, `samsung,dream2lteks`, `SKC`, `ro.revision=10`).

## 1. Fetch & Verify Pinned Upstream Patches

All upstream Exynos 8895 / SM-G955N bring-up patches are pinned to commit `f8f41b82f71be8c7d7ef920f31ea89f9426d35b1` of [TurboCE/galaxy-s8plus-ubuntu](https://github.com/TurboCE/galaxy-s8plus-ubuntu) (`GPL-2.0-only`) and verified against exact SHA-256 digests in [`UPSTREAM-PATCHES.json`](UPSTREAM-PATCHES.json):

```bash
python3 tools/fetch_upstream_patches.py --manifest devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json
```

## 2. Apply SpiralGalaxy Patches

Starting from mainline **Linux 6.18**:

1. Apply the verified upstream `linux-6.18/*.patch` set in numeric order (`0001` through `0153`).
2. Install the SpiralGalaxy hardware-safety and charging additions:
   - Replace `drivers/power/supply/g955n-max77865-input.c` with [`patches/g955n-max77865-input.c`](patches/g955n-max77865-input.c) (MAX77865 ~80 s hardware charger watchdog `WDTCLR` keepalive + safe `charging_enabled` USB buck-passthrough control + sysfs telemetry).
   - Copy [`patches/spiral-write-window.h`](patches/spiral-write-window.h) to `drivers/scsi/spiral-write-window.h` and apply [`patches/guarded-sd-v2.patch`](patches/guarded-sd-v2.patch) (default read-only UFS + strict `[1 GiB, 9 GiB)` `8 GiB` writable window guard on audited `sda24`).
   - Apply [`patches/exynos8895-dream2lteks-r25-dts.patch`](patches/exynos8895-dream2lteks-r25-dts.patch) to ensure `ufs_exynos.exynos8895_hs_trial=1`, `secure-camera@d0000000` (`no-map`), `secure-firmware@e0000000` (`no-map`), and the upper 2 GiB DRAM bank (`<8 0x80000000 0x80000000>`) are present.
3. Merge [`configs/sm-g955n-r27-server.fragment`](configs/sm-g955n-r27-server.fragment) (or [`configs/sm-g955n-r25.fragment`](configs/sm-g955n-r25.fragment) for the minimal profile) into your kernel `.config` and verify:
   - `CONFIG_ZONE_DMA32=y` (mandatory whenever the upper 2 GiB DRAM bank is enabled, so 32-bit PCIe DMA for `brcmfmac` stays below 4 GiB)
   - `CONFIG_POWER_RESET_SYSCON=y`, `CONFIG_POWER_RESET_SYSCON_POWEROFF=y`, and `CONFIG_SYSCON_REBOOT_MODE=y` (for autonomous remote software `reboot`/`poweroff`)
   - `CONFIG_SCSI_UFS_EXYNOS=y`
   - `# CONFIG_SCSI_DEBUG is not set`
4. Cross-compile `Image`, `exynos/exynos8895-dream2lteks.dtb`, and modules with `ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-`.

## 3. Host Unit Tests

Run the MAX77865 WDT keepalive policy unit test on any Linux/macOS host:

```bash
cc -O2 -Wall -Wextra -Werror devices/samsung/sm-g955n/kernel/tests/test-wdt-keepalive.c -o /tmp/test-wdt-keepalive && /tmp/test-wdt-keepalive
```
