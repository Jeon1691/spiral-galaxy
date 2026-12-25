# Lenovo Tab P11 (2nd Gen) (`lenovo/GLOBAL/TB350FU` · MediaTek Helio G99 `mt6789`)

**Status: `catalog-only` (`draft` QEMU Preflight Scaffold — 4th SoC Vendor Bring-Up Target)**

This directory tracks SpiralGalaxy's fourth SoC vendor onboarding target (**MediaTek `mt6789` / Helio G99**), demonstrating zero-code manufacturer discovery in `crates/spiral-catalog` and providing a runnable **QEMU ARM64 preflight scaffold** (`port.qemu-scaffold.json`) so the entire Debian 12 verification, 8 GiB overlay, and A/B OTA pipeline can be validated offline before touching physical MediaTek hardware.

> **Fail-Closed Safety Note**: `port.qemu-scaffold.json` intentionally uses a separate filename and `"status": "draft"` with QEMU virtual `virtio-blk` geometry (`start_512b = 2048`). It is **NOT** an audited physical `port.json` and must never be flashed to a real tablet. Real `port.json` and `spiral-write-window.h` will only be created after physical GPT/DT preflight capture.

## Why Tablets + MediaTek?

Retired Android tablets offer larger thermal envelopes, 7,000+ mAh batteries (built-in UPS), and 11-inch panels ideal for `spiral-drm-ui` wall-mounted status dashboards. Adding MediaTek alongside Samsung Exynos (`SM-G955N`), Qualcomm Snapdragon (`SM-G988N`), and Google Tensor (`PIXEL-10`) extends SpiralGalaxy's vendor-agnostic architecture across all four major ARM64 mobile SoC families.

## Running the QEMU Preflight Scaffold

```bash
# Validate the MediaTek draft scaffold against catalog/ports/lenovo.json
cargo run --locked -p spiral-cli -- port validate devices/lenovo/tb350fu/port.qemu-scaffold.json

# Run offline GPT + SPGROOT1 scaffold check
python3 tools/run_qemu_scaffold.py \
  --port devices/lenovo/tb350fu/port.qemu-scaffold.json \
  --mode dry-run

# Run live QEMU ARM64 boot & rollback qualification
python3 tools/run_qemu_scaffold.py \
  --port devices/lenovo/tb350fu/port.qemu-scaffold.json \
  --mode live \
  --kernel /path/to/arm64/Image \
  --stage /path/to/initramfs-stage
```

## Required Physical Preflight Evidence Before Creating `port.json`

1. **Exact Device Tree identity**: `/sys/firmware/devicetree/base/model` and `/sys/firmware/devicetree/base/compatible`.
2. **Exact audited `userdata` partition geometry**: block device (`/dev/sdaXX` or `/dev/mmcblk0pXX`), UFS/eMMC controller bus path, `start_512b`, `size_512b`, and `logical_block_size`.
3. **Offline stock recovery backup**: verified SP Flash Tool / Fastboot stock firmware (`boot`, `init_boot`, `vendor_boot`, `vbmeta`) and documented unbrick procedure.
4. **Kernel path selection**: Open-source Android GKI 6.12 (`pack_gki_v4.py` + `KBUILD_GENDWARFKSYMS_STABLE=1` + `kernel/configs/mt6789-server-gki-6.12.fragment`) or mainline MediaTek `mt6789` bring-up + `guarded-sd` / `guarded-mmc` write-window patch.
5. **Physical promotion**: Replace `port.qemu-scaffold.json` offsets with audited hardware geometry in `port.json`, re-run QEMU qualification, and complete physical B1–B3 autonomous cold-boot qualification.
