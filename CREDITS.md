# Credits & Upstream Attribution

SpiralGalaxy builds directly on the open-source Linux ecosystem and dedicated Exynos 8895 community engineering:

- **TurboCE — [`galaxy-s8plus-ubuntu`](https://github.com/TurboCE/galaxy-s8plus-ubuntu)** (`GPL-2.0-only`, pinned commit `f8f41b82f71be8c7d7ef920f31ea89f9426d35b1`):
  Mainline Linux 6.18 Exynos 8895 / `SM-G955N` bring-up patches for UFS HS-B 2-lane, Hibern8/shutdown/suspend isolation, USB2 peripheral mode, BCM4361 PCIe WLAN, MAX77865 fuel gauge telemetry, `secure-camera@d0000000` reservation, and the upper 2 GiB DRAM bank. See [`devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json`](devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json) for exact per-patch SHA-256 provenance.
- **Ivaylo Ivanov & `uniLoader` contributors**:
  Exynos 8895 / `dreamlte` early boot Device Tree foundation and the `uniLoader` stage-2 bootloader used for framebuffer handoff on Samsung `sboot`.
- **Linux Kernel Contributors** (`GPL-2.0-only`):
  Mainline Linux 6.18 ARM64, UFS, DesignWare PCIe, `brcmfmac`, `ext4`, and `overlayfs` subsystems.
- **Samsung Open Source / `Samsung_dreamlte_Kernel` reference** (`GPL-2.0-only`):
  Exynos 8895 hardware register layouts (`max77865_charger.c`, `exynos8895-rmem.dtsi`) referenced for diagnosing the MAX77865 charger watchdog and reserved memory map.
- **Debian Project**:
  Debian 12 (`bookworm`) ARM64 userland packages and tooling.
