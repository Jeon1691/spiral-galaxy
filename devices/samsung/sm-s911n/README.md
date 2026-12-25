# Samsung Galaxy S23 (`samsung/KR/SM-S911N` · `dm1q` · Snapdragon 8 Gen 2 `sm8550`)

**Status: `HOLD` (`catalog-only` · `draft` QEMU Preflight Scaffold — Bootloader Locked on One UI 9.0 / BIT 8)**

This directory records the read-only physical preflight findings and offline QEMU ARM64 preflight scaffold for the Korean Samsung Galaxy S23 (`SM-S911N`, `dm1q`/`dm1qksx`, `LUC`, Qualcomm Snapdragon 8 Gen 2 `SM8550` / `kalama`, 8 GiB RAM, 256 GB UFS 4.0).

See [`docs/S911N-PREFLIGHT.md`](../../../docs/S911N-PREFLIGHT.md) for the full read-only hardware inventory and fail-closed decision card.

> **Fail-Closed Hardware Safety Warning (`HOLD`)**:
> The inspected `SM-S911N` handset runs **One UI 9.0** (Android 17, `ro.build.version.oneui=90000`) on **Bootloader BIT 8 (`S911NKSS8GZL2`)** with `ro.boot.flash.locked=1` and `ro.boot.other.locked=1`. Samsung removed official OEM unlocking on One UI 8+/9.0 builds, and the BIT 8 anti-rollback fuse prevents downgrading to One UI 7.
> **`port.qemu-scaffold.json` uses QEMU `virtio-blk` geometry (`status: "draft"`) for offline validation ONLY — NEVER flash it to physical hardware.**

## Running the Offline QEMU Preflight Scaffold

```bash
# Validate SM-S911N draft scaffold against catalog/ports/samsung.json
cargo run --locked -p spiral-cli -- port validate devices/samsung/sm-s911n/port.qemu-scaffold.json

# Run offline GPT + SPGROOT1 dry-run verification
python3 tools/run_qemu_scaffold.py \
  --port devices/samsung/sm-s911n/port.qemu-scaffold.json \
  --mode dry-run
```

## Hardware Preflight Summary (Read-Only ADB)

- **SoC / RAM**: Qualcomm `SM8550` (`kalama`), 8 GiB RAM (`7,242,464 kB` MemTotal).
- **Storage**: 256 GB UFS 4.0 (`soc/1d84000.ufshc`), non-A/B Samsung dynamic layout (`boot=/dev/block/sda25`, `init_boot=/dev/block/sda26`, `vendor_boot=/dev/block/sda28`, `userdata=/dev/block/sda41`, `vbmeta=/dev/block/sde20`).
- **Kernel**: Android GKI `5.15.197-android13-8-34343818-abS911NKSS8GZL2` (`Clang 14.0.7`, `CONFIG_MODVERSIONS=y`, `CONFIG_ANDROID_KABI_RESERVE=y`).
- **Wireless / Display / Power**: Qualcomm `qca6490` (`cnss2.ko`), `1080×2340` OLED (`msm_drm.ko`, `/sys/class/backlight/panel0-backlight`) + `stm_ts_spi.ko` touch, `max77705` charger/fuelgauge/PDIC + `pca9481_charger` + `cps4038_charger`.
