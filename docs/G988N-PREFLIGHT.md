# SM-G988N (Galaxy S20 Ultra 5G Korea) Hardware Preflight

Date: 2026-12-24
Target: `samsung/KR/SM-G988N` (`z3q` / `z3qksx`, Qualcomm Snapdragon 865 `SM8250` / `kona`, `ro.revision=15`)

## 1. Read-Only Pre-Flash Inventory

Observed on the physical handset prior to any partition modification:

- **Identity**: `ro.product.model=SM-G988N`, `ro.product.device=z3q`, `ro.product.name=z3qksx`, `ro.board.platform=kona`, `ro.soc.model=SM8250`, `ro.csc.sales_code=LUC`, `ro.boot.carrierid=KOO`, `ro.revision=15`, `ro.bootloader=G988NKSS8IYC2` (Android 13, security patch `2025-03-01`).
- **Unlock & Verified Boot State**: `sys.oem_unlock_allowed=1`, `ro.boot.flash.locked=0`, `ro.boot.verifiedbootstate=orange`, `ro.boot.vbmeta.device_state=unlocked`, `ro.boot.warranty_bit=1`.
- **Memory**: 12 GiB DRAM (`0x80000000..0xb9900000`, `0xc0000000..0x200000000`, `0x200000000..0x380000000`). Stock `live-fdt` reserves `hyp_mem`, `xbl_aop_mem` (`0x80603000+0x25d000`), `cmd_db`, `smem`, `removed_mem` (`0x80b00000+0x6300000`), PIL carveouts (`0x89200000..0x90a00000`), `cont_splash_mem` (`0x9c000000+0x2300000`), `sec_debug`/`ss_plog`/`ramoops`/`hdm`/`kaslr` (`0x9f000000..0xa0002000`), and `tima`/`rkp`/`uh_heap` (`0xb0100000..0xb2400000`).
- **UFS Geometry (`1d84000.ufshc`, 4 KiB logical block size)**:
  - `sda`: `499671040` × 512 B sectors (~255.8 GB)
  - `boot` (`/dev/sda23`): `start_512b=1237144`, `size_512b=131072` (64 MiB), Android `boot.img` header v2 (`page_size=4096`, `kernel_addr=0x00008000`, `ramdisk_addr=0x02000000`, `dtb_addr=0x01f00000`)
  - `recovery` (`/dev/sda24`): `start_512b=1368216`, `size_512b=161512` (~78.9 MiB)
  - `dtbo` (`/dev/sda22`): `10 MiB` (`dtbo_idx=2`, `qcom,board-id = <0x08 0x0f>`)
  - `vbmeta` (`/dev/sdd25`): `64 KiB`, `vbmeta_samsung` (`/dev/sda27`): `64 KiB`
  - `USERDATA` (`/dev/sda37`): `start_512b=24121344`, `size_512b=475549432` (~243.5 GB)
- **Wi-Fi**: Broadcom `BCM4375B1` on Qualcomm PCIe RC0 (`0000:01:00.0`, `14e4:4475`, subsys `14e4:4375`), `perst-gpio=tlmm 79`, `wlan-en-gpio=tlmm 90`, `host-wake-gpio=tlmm 150`. Active firmware: `18.41.117 (B1 Network/rsdb)`, active NVRAM profile: `SEMCO SWB-E43 R03` (`nvram.txt_CS01_semco_b1`).
- **Power / Battery**: `MAX77705` on `i2c0` (`0x980000`, addresses `0x66`/`0x69`/`0x25`/`0x36`, IRQ `pm8150l_gpios 11` active-low, `5 mOhm` sense resistor). Battery at preflight: `100%`, `4299 mV`, `34.0°C`, healthy.

## 2. Offline Backup Precondition (Completed Locally, Git-Ignored)

Before modifying any partition, raw images and SHA-256 digests were archived locally outside Git (`host-only/g988n-backup/`):
- `boot.img`, `dtbo.img`, `recovery.img`, `vbmeta.img`, `vbmeta_samsung.img`, `efs.img`, `sec_efs.img`, `persist.img`, `param.img`
- `sda-gpt-head.bin`, `sdd-gpt-head.bin`
- Live merged FDT (`/sys/firmware/fdt`) and board Wi-Fi firmware/NVRAM files (never committed to Git).

## 3. Staged Bring-Up Gates

1. **Gate 0 (Recovery Check)**: Verify Download Mode detection (`04e8:685d`) and PIT readback before flashing `BOOT`.
2. **Gate 1 (RAM-Only Mainline Linux 6.18)**: Flash only `BOOT` (`/dev/sda23`, leaving `DTBO`, `VBMETA`, `CACHE`, `RECOVERY`, `USERDATA` untouched). Verify `uniLoader` → mainline Linux 6.18 boot, exact DT identity (`samsung,z3q`), USB gadget SSH, read-only `sda37` GPT audit, full DRAM stability, UFS throughput, and `max77705` battery/charging telemetry.
3. **Gate 2 (BCM4375 PCIe Wi-Fi)**: Bring up `pcie0` + `brcmfmac` (`14e4:4475` + `host_cap` fix) with locally extracted firmware/NVRAM; verify WPA2/3 association and link-local IPv6 SSH.
4. **Gate 3 (Sealed Debian 12 ARM64 + B1–B3 Qualification)**: Flash signed `SPGROOT1` rootfs + bounded 256 MiB state overlay into `USERDATA` (`/dev/sda37`) under `spiral-write-window.h` (`[26218496, 26742784)`), complete 3 consecutive autonomous Wi-Fi SSH cold boots (including USB-unplugged B3), and promote `SM-G988N` to `hardware-verified`.
