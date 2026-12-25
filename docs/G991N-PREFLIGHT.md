# Samsung Galaxy S21 5G (`SM-G991N` / `KR` / `o1s`) Read-Only Preflight Inventory

- **Date**: 2026-12-25
- **Target Identity**: `samsung/KR/SM-G991N` (Family: `galaxy-s21`, Codename: `o1s` / `o1sksx`, Sales Code: `SKC`, Hardware Revision: `ro.revision=22`)
- **SoC / Memory / Storage**: Samsung Exynos 2100 (`1× Cortex-X1 + 3× Cortex-A78 + 4× Cortex-A55`), 8 GiB LPDDR5 RAM, 256 GB UFS 3.1 (`SAMSUNG KLUEG8UHDC-B0E1`, FW `0010`, 4 KiB logical sectors)
- **Stock Firmware Observed**: Android 15 / One UI 7.0 (`G991NKSSCHZA9`, bootloader unlocked: `ro.boot.flash.locked=0`, `verifiedbootstate=orange`, `warranty_bit=1`)
- **Decision**: **`GO` (proceed to Gate 0–3 physical bring-up after offline stock backup)**

---

## 1. Bootloader & Recovery Preconditions

| Gate Check | Observed Value | Verdict |
|---|---|---|
| Exact Model & Market | `SM-G991N` (`KR`, `SKC`, `o1s`) | PASS |
| Bootloader Unlock State | `ro.boot.flash.locked=0`, `verifiedbootstate=orange` | PASS (unlocked) |
| Recovery Entry | Samsung Download Mode (`04e8:685d`, `samloader detect` / `dump-pit`) | PASS |
| Offline Stock Backup | 13 critical partitions (`boot`, `vendor_boot`, `dtbo`, `recovery`, `vbmeta`, `vbmeta_system`, `efs`, `sec_efs`, `cpefs`, `param`, `up_param`, `persistent`, `steady`) + `sda`/`sdd` GPT heads + PIT + live FDT (`live-fdt.dtb`) + stock Wi-Fi/touch firmware verified with SHA-256 offline | PASS |
| Mainline Linux Base | Pinned mainline Linux `7.3.0-rc5` (`e767a4ea70a3992c37ed604157d32f0dfbf9b1e3`) + `jimmycarles9991-glitch/t2s-mainline-linux` (`GPL-2.0`) + board-verified `exynos2100-samsung-o1s.dts` | PASS |

---

## 2. UFS 3.1 Partition Geometry (`13100000.ufs`)

Verified directly from stock `/dev/block/sda` GPT and Download Mode PIT (`sm-g991n.pit`):

| Partition | Device Node | `start_512b` | `size_512b` | Size | SpiralGalaxy Policy |
|---|---|---|---|---|---|
| `boot` | `/dev/sda13` | — | `131072` | `64 MiB` | Flashed with `s21stub`-packed mainline `Image` + `o1s` DTB (`BOOT`-only) |
| `userdata` | `/dev/sda34` | `27082752` | `472694784` | `~225.4 GiB` | Sealed `768 MiB` `SPGROOT1` baseline at `[0, 768 MiB + 4 KiB)`; kernel write window strictly bounded to `[1 GiB, 10 GiB)` (`[29179904, 48054272)` 512-byte sectors) |
| Protected partitions (`efs`, `sec_efs`, `cpefs`, `modem`, `bootloader`, `param`, `up_param`, `recovery`, `vbmeta`, `super`, etc.) | `/dev/sda1..33`, `/dev/sdb..sde` | — | — | — | **Never flashed**; permanently kernel read-only via `guarded-sd-g991n.patch` |

---

## 3. Verified Hardware Deltas vs Galaxy S21+ (`t2s`)

Diffing `SM-G991N` (`o1s`) stock `live-fdt.dts` and `/proc/iomem` against `t2s-mainline-linux` revealed exact board differences incorporated into [`devices/samsung/sm-g991n/kernel/dts/exynos2100-samsung-o1s.dts`](../devices/samsung/sm-g991n/kernel/dts/exynos2100-samsung-o1s.dts):

1. **Identity & Reserved Memory**:
   - `model = "Samsung Galaxy S21 5G (SM-G991N)"`; `compatible = "samsung,o1s", "samsung,exynos2100"`.
   - `ramoops@8f000000` (`4 MiB`), `sec_debug_next@91200000` (`16 MiB`, `no-map`), simple framebuffer at `0xfa000000` (`1080×2400`, `stride=4320`, `a8r8g8b8`).
2. **Battery & Charging (`hsi2c_2 @ 0x10570000`)**:
   - `MAX77705` PMIC (`0x66`), charger (`0x69`), `max17042` fuel gauge (`0x36`), `charge-full-design-microamp-hours = <4000000>` (4000 mAh vs 4800 mAh on `t2s`).
3. **Touchscreen Power Topology (`hsi2c_8 @ 0x105d0000`, `slsi_ts @ 0x48`)**:
   - Unlike `t2s` (which powers touch from an external `S2DOS05` I2C PMIC on `hsi2c_1`), **`o1s` disables `hsi2c_1`** and routes touch supplies through two ACPM PMICs:
     - `tsp_io` (`1.8 V`): Master `S2MPS23 LDO27` (`acpm-ipc-channel=2`, `acpm-speedy-channel=0`, `S2MPS23_PMIC_REG_L27CTRL = 0x5F`)
     - `tsp_avdd` (`3.0 V`): Slave `S2MPS24 LDO21` (`acpm-ipc-channel=2`, `acpm-speedy-channel=1`, `S2MPS24_REG_LDO21S_CTRL = 0x54`)
   - Firmware: `y792_o1.bin`, `sec,project_name = "o1s", "m1s"`, `irq_gpio = <&gpa1 0 0>`.
4. **Wi-Fi (`113b0000.pcie`, `BCM4375B1`)**:
   - PCIe device `14e4:4475`, stock firmware `bcmdhd_sta.bin_b1` (`18.41.117`), `nvram.txt_CS01_semco_b1`, `bcmdhd_clm.blob`.
5. **USB & Server Hardening**:
   - `usb@10e00000` forced to `dr_mode = "peripheral"` (ConfigFS ECM + ACM for Gate 1 recovery).
   - Non-server peripherals (ABOX audio, GPU, DisplayPort, NFC, Bluetooth, haptics, torch, sensorhub) disabled in DTS/Kconfig for minimal attack surface and thermal headroom.
