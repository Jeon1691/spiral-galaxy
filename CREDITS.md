# Credits & Upstream Attribution

SpiralGalaxy builds directly on the open-source Linux ecosystem and dedicated Exynos and Qualcomm mobile Linux community engineering:

- **TurboCE — [`galaxy-s8plus-ubuntu`](https://github.com/TurboCE/galaxy-s8plus-ubuntu)** (`GPL-2.0-only`, pinned commit `f8f41b82f71be8c7d7ef920f31ea89f9426d35b1`):
  Mainline Linux 6.18 Exynos 8895 / `SM-G955N` bring-up patches for UFS HS-B 2-lane, Hibern8/shutdown/suspend isolation, USB2 peripheral mode, BCM4361 PCIe WLAN, MAX77865 fuel gauge telemetry, `secure-camera@d0000000` reservation, and the upper 2 GiB DRAM bank. See [`devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json`](devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json) for exact per-patch SHA-256 provenance.
- **sitsirK — [`r8q-arch`](https://github.com/sitsirK/r8q-arch)** (`GPL-2.0-only`):
  Samsung Qualcomm `SM8250` QUP0 SE0 I2C FIFO/SE-DMA workaround (`i2c_qcom_geni.r8q_force_fifo`) enabling `MAX77705` PMIC/charger/USBC/fuel-gauge probing when TrustZone owns GPI DMA channels.
- **Bentlybro — [`z3s-mainline-linux`](https://github.com/Bentlybro/z3s-mainline-linux)** (`GPL-2.0-only`):
  Documentation and fix for Broadcom `BCM4375` PCIe IPC shared protocol rev >= 6 `host_cap` capability registration (`sharedram_addr + 84`) required for RX data delivery under mainline `brcmfmac`.
- **jimmycarles9991-glitch — [`t2s-mainline-linux`](https://github.com/jimmycarles9991-glitch/t2s-mainline-linux)** (`GPL-2.0-only`):
  Mainline Linux `7.3.0-rc5` Exynos 2100 bring-up (`s21stub` bootloader packager, UFS 3.1 host driver, PCIe Wi-Fi, ACPM IPC/RTC/TMU/PMIC drivers, `s6e3fab` backlight, and `slsi_ts` driver) adapted and hardened with SpiralGalaxy's bounded SCSI write-window guard and `SM-G991N` (`o1s`) ACPM touch rails (`S2MPS23 LDO27` / `S2MPS24 LDO21`).
- **Ivaylo Ivanov & `uniLoader` contributors**:
  Exynos 8895 / `dreamlte` and Qualcomm `SM8250` early boot Device Tree foundations and the `uniLoader` stage-2 bootloader used for framebuffer and DTB handoff on Samsung bootloaders.
- **Linux Kernel Contributors** (`GPL-2.0-only`):
  Mainline Linux 6.18 ARM64, UFS, DesignWare PCIe, `brcmfmac`, `ext4`, `overlayfs`, and Linux VGA `font_8x16.c` bitmap font data.
- **Android Common Kernel (GKI 6.12) Contributors** (`GPL-2.0-only`):
  Open-source `android16-6.12.81_r00` GKI base, `KBUILD_GENDWARFKSYMS_STABLE` KMI tooling, and the upstream `android_vh_ufs_mcq_cleanup` UFS MCQ vendor hook (`android16-6.12-2026-12`) enabling binary KMI compatibility with Tensor G5 platform modules on Pixel 10 (`frankel`).
- **Samsung Open Source / `Samsung_dreamlte_Kernel` reference** (`GPL-2.0-only`):
  Exynos 8895 hardware register layouts (`max77865_charger.c`, `exynos8895-rmem.dtsi`) referenced for diagnosing the MAX77865 charger watchdog and reserved memory map.
- **Debian Project**:
  Debian 12 (`bookworm`) ARM64 userland packages and tooling.
