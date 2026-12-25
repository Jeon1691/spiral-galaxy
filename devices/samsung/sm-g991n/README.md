# Samsung Galaxy S21 5G (`SM-G991N` / `KR` / `o1s`)

**Status: `hardware-verified` (Physical Boot 0 + B1–B3 battery-only qualified on `7.3.0-rc5-spiral-g991n-r1`/`r2`, live ACPM touch `S6SY792` on `r2`, and live 2-phone physical WireGuard cluster `SM-G955N ↔ SM-G991N`)**

This directory holds the declarative port profile, board-verified Device Tree, kernel patches, unit tests, and server kernel config fragment for the Korean Samsung Galaxy S21 5G (`SM-G991N`, `o1s` / `o1sksx`, `SKC`, `ro.revision=22`, Samsung Exynos 2100).

See [`docs/G991N-QUALIFICATION-20261225.md`](../../../docs/G991N-QUALIFICATION-20261225.md) for the complete physical bring-up, Boot 0 + B1–B3 cold-boot evidence, `r2` ACPM touch bring-up, UFS 3.1 / 8-core SHA-256 benchmarks, and live physical 2-phone cluster report, and [`docs/G991N-PREFLIGHT.md`](../../../docs/G991N-PREFLIGHT.md) for the read-only preflight inventory.

## Hardware Profile Summary

- **SoC & Memory**: Samsung Exynos 2100 (`1× Cortex-X1 + 3× Cortex-A78 + 4× Cortex-A55`), 8 GiB LPDDR5 RAM (`5.86 GiB` available inside Linux with stock hypervisor/multimedia carve-outs preserved in [`kernel/dts/exynos2100-samsung-o1s.dts`](kernel/dts/exynos2100-samsung-o1s.dts)).
- **Storage**: 256 GB UFS 3.1 (`13100000.ufs`, `SAMSUNG KLUEG8UHDC-B0E1`, `G4 L2`, 4 KiB logical sectors, `1.4 GB/s` sequential direct-I/O read).
  - `BOOT`: `/dev/sda13` (`64 MiB`, Android `boot.img` header v3, repacked via `s21stub` + `pack.py` from `t2s-mainline-linux`, with gzipped SpiralGalaxy initramfs embedded inside `Image`).
  - `USERDATA`: `/dev/sda34` (`PARTNAME=userdata`, `start_512b=27082752`, `size_512b=472694784`), read-only by default with kernel write window strictly bounded to `[29179904, 48054272)` (`[1 GiB, 10 GiB)` — `8 GiB` persistent server overlay + `1 GiB` A/B OTA Slot B bay) via [`kernel/patches/guarded-sd-g991n.patch`](kernel/patches/guarded-sd-g991n.patch) and [`kernel/patches/spiral-write-window.h`](kernel/patches/spiral-write-window.h).
  - Sparse flashing format: Standard AOSP `28x12` (`aosp-28x12`), 100% RAW across `[0, 768 MiB + 4 KiB)`.
- **Wireless**: Broadcom `BCM4375B1` on Exynos 2100 PCIe ch0 (`113b0000.pcie`, `14e4:4475`, stock firmware `18.41.117`, `nvram.txt_CS01_semco_b1`, `bcmdhd_clm.blob`).
- **Display, Backlight & Touch (`r2`)**: `simpledrm` `1080×2400` @ `0xfa000000` with `s6e3fab-bl` backlight, `gpio-keys-polled` volume buttons, `t2s-s2mps23-pwrkey` side power button, and Samsung `S6SY792` (`slsi_ts 2-0048`, `nTX:16, nRX:35, 1080×2400`) powered via real ACPM PMIC regulators ([`kernel/patches/o1s-touch-acpm-rails.patch`](kernel/patches/o1s-touch-acpm-rails.patch)):
  - `tsp_io` (`1.8 V`): Master `S2MPS23 LDO27` (`acpm-channel=2`, `pmic-type=1`, `pmic-chan=0`, `ctrl=0x5F`, `0x2C → 0xEC`)
  - `tsp_avdd` (`3.0 V`): Slave `S2MPS24 LDO21` (`acpm-channel=2`, `pmic-type=1`, `pmic-chan=1`, `ctrl=0x54`, `0x28 → 0xF0`)
- **Power / Charging & Thermals**: Maxim `MAX77705` charger (`0x69`) + `max17042` fuel gauge (`0x36`) on `hsi2c_2` (`0x10570000`), `4000 mAh` cell profile, plus 7-channel ACPM TMU thermal zones (`big`, `mid`, `little`, `g3d`, `isp`, `npu`, `cp`) and ACPM RTC (`rtc0`).
- **USB**: Exynos 2100 `dwc3` (`10e00000.usb`, `dr_mode="peripheral"`, ConfigFS ACM + ECM for Gate 1 recovery SSH).

## Proprietary Blobs (Never Committed)

Extract the stock `BCM4375B1` Wi-Fi and `S6SY792` touchscreen firmware directly from your own handset offline before assembling the initramfs (place under `/lib/firmware/`):

- `/lib/firmware/brcm/brcmfmac43752-pcie.bin` & `brcmfmac43752-pcie.samsung,o1s.bin` (from stock `/vendor/etc/wifi/bcmdhd_sta.bin_b1`)
- `/lib/firmware/brcm/brcmfmac43752-pcie.txt` & `brcmfmac43752-pcie.samsung,o1s.txt` (from stock `/vendor/etc/wifi/nvram.txt_CS01_semco_b1`)
- `/lib/firmware/brcm/brcmfmac43752-pcie.clm_blob` & `brcmfmac43752-pcie.samsung,o1s.clm_blob` (from stock `/vendor/etc/wifi/bcmdhd_clm.blob`)
- `/lib/firmware/y792_o1.bin` (from stock `/vendor/firmware/tsp_lsi/y792_o1.bin`)

## Validate, Test & Generate Device Configs

```bash
cargo run --locked -p spiral-cli -- port validate devices/samsung/sm-g991n/port.json
cargo run --locked -p spiral-cli -- port generate-header devices/samsung/sm-g991n/port.json
cargo run --locked -p spiral-cli -- port render-conf devices/samsung/sm-g991n/port.json --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')"
cc -O2 -Wall -Wextra -Werror devices/samsung/sm-g991n/kernel/tests/test-write-window.c -o /tmp/test-g991n-ww && /tmp/test-g991n-ww && rm -f /tmp/test-g991n-ww
```
