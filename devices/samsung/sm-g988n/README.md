# Samsung Galaxy S20 Ultra 5G (`SM-G988N` / `KR` / `z3q`)

**Status: `hardware-verified` (Physical B1–B3 qualified on `6.18.0-spiral-g988n-r11` · Qualcomm Snapdragon 865 `SM8250` / `kona`)**

This directory holds the declarative port profile, Device Tree, kernel patches, and config fragment for the Korean Samsung Galaxy S20 Ultra 5G (`SM-G988N`, `z3q` / `z3qksx`, `LUC`/`KOO`, `ro.revision=15`, Qualcomm `SM8250`) — SpiralGalaxy's first Qualcomm port.

See [`docs/G988N-QUALIFICATION-20261224.md`](../../../docs/G988N-QUALIFICATION-20261224.md) for the complete physical bring-up and B1–B3 qualification report, and [`docs/G988N-PREFLIGHT.md`](../../../docs/G988N-PREFLIGHT.md) for the read-only preflight inventory.

The [opt-in PCIe2 lab](kernel/pcie2/README.md) checks the separate r14c GIC MSI routing and SDX55M board overlay offline. The standard board build keeps PCIe2 disabled. The [SDX55M host profile](kernel/sdx55m/README.md) documents the optional Linux 6.18 MHI patch and offline build.

## Hardware Profile Summary

- **SoC & Memory**: Qualcomm Snapdragon 865 (`SM8250` / `kona`), 12 GiB RAM (`11.8 GiB` usable; exact stock `live-fdt` reserved-memory carveouts preserved in [`kernel/patches/sm8250-samsung-z3q.dts`](kernel/patches/sm8250-samsung-z3q.dts)).
- **Storage**: 256 GB UFS 3.0 (`1d84000.ufshc`, 4 KiB logical sectors).
  - `BOOT`: `/dev/sda23` (`64 MiB`, Android `boot.img` header v2, `page_size=4096`, repacked via `tools/pack_boot.py` + `uniLoader`).
  - `USERDATA`: `/dev/sda37` (`PARTNAME=userdata`, `start_512b=24121344`, `size_512b=475549432`), read-only by default with kernel write window strictly bounded to `[26218496, 42995712)` (`[1 GiB, 9 GiB)` — `8 GiB` persistent server overlay) via [`kernel/patches/guarded-sd-g988n.patch`](kernel/patches/guarded-sd-g988n.patch) and [`kernel/patches/spiral-write-window.h`](kernel/patches/spiral-write-window.h).
  - Sparse flashing format: Standard AOSP `28x12` (`aosp-28x12`), 100% RAW across `[0, 768 MiB + 4 KiB)`.
- **Wireless**: Broadcom `BCM4375B1` on Qualcomm PCIe RC0 (`qcom,pcie@1c00000`, `14e4:4475`, native MSI + Stage-1 `arm-smmu`). [`kernel/patches/brcmfmac-bcm4375-hostcap.patch`](kernel/patches/brcmfmac-bcm4375-hostcap.patch) adds chip/PCIe IDs, IPC v7 `host_cap` (`0x00821407` at `shared+84`), and `samsung,z3q` `lpo_select=2` fallback so unmodified stock vendor firmware (`18.41.117`) and NVRAM (`nvram.txt_CS01_semco_b1`) boot in 0.4 s.
- **Power / Charging**: Maxim `MAX77705` PASS2 on `i2c0` (`0x980000`, PMIC `0x66`, charger `0x69`, USBC `0x25`, `max17042` fuel gauge `0x36`), probed via [`kernel/patches/i2c-qcom-geni-force-fifo.patch`](kernel/patches/i2c-qcom-geni-force-fifo.patch) (`i2c_qcom_geni.r8q_force_fifo=1`).
- **USB 3.2 Gen 2 Dual-Role OTG (`r14c-usb3-otg`)**: Qualcomm `dwc3` (`a600000.usb`, `reg` expanded to `0xe000` so `DWC3_LLUCTL(0)` at `0xd024` is safely mapped) + `usb_1_qmpphy` (`phy@88e8000`, `vreg_l9a_1p2` + `vreg_l18a_0p9` `912 mV`) + [`kernel/patches/max77705-usbc-dualrole-pd.patch`](kernel/patches/max77705-usbc-dualrole-pd.patch) (`role_policy` boot-default `peripheral` for `usb0` recovery SSH at `super-speed-plus` 10 Gbps; runtime-switchable to `host` xHCI `10000M` or `auto` via `profiles/ran-5g/spiral-usb-role.sh` with Wi-Fi dead-man's-switch watchdog and simultaneous VBUS sink charging).

## Proprietary Blobs (Never Committed)

Extract the stock BCM4375B1 firmware and NVRAM directly from your own handset offline before assembling the initramfs (place under `/lib/firmware/brcm/`):

- `brcmfmac4375-pcie.bin` (from stock `/vendor/etc/wifi/bcmdhd_sta.bin_b1`)
- `brcmfmac4375-pcie.txt` (from stock `/vendor/etc/wifi/nvram.txt_CS01_semco_b1`, unmodified)
- `brcmfmac4375-pcie.clm_blob` (from stock `/vendor/etc/wifi/bcmdhd_clm.blob_b1`)

## Validate & Generate Device Configs

```bash
cargo run --locked -p spiral-cli -- port validate devices/samsung/sm-g988n/port.json
cargo run --locked -p spiral-cli -- port generate-header devices/samsung/sm-g988n/port.json
cargo run --locked -p spiral-cli -- port render-conf devices/samsung/sm-g988n/port.json --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')"
```
