# Lenovo Tab P11 (2nd Gen) (`lenovo/GLOBAL/TB350FU` · MediaTek Helio G99 `mt6789`)

**Status: `catalog-only` (4th SoC Vendor Bring-Up Target — MediaTek ARM64 Tablet)**

This directory tracks SpiralGalaxy's fourth SoC vendor onboarding target (**MediaTek `mt6789` / Helio G99**), demonstrating zero-code manufacturer discovery in `crates/spiral-catalog` and documenting the exact preflight checklist required before authoring a `port.json` or flashing hardware.

## Why Tablets + MediaTek?

Retired Android tablets offer larger thermal envelopes, 7,000+ mAh batteries (built-in UPS), and 11-inch panels ideal for `spiral-drm-ui` wall-mounted status dashboards. Adding MediaTek alongside Samsung Exynos (`SM-G955N`), Qualcomm Snapdragon (`SM-G988N`), and Google Tensor (`PIXEL-10`) extends SpiralGalaxy's vendor-agnostic architecture across all four major ARM64 mobile SoC families.

## Required Preflight Evidence Before Creating `port.json`

Per SpiralGalaxy's fail-closed hardware safety rules, no `port.json` or `spiral-write-window.h` is committed until physical preflight captures:

1. **Exact Device Tree identity**: `/sys/firmware/devicetree/base/model` and `/sys/firmware/devicetree/base/compatible`.
2. **Exact audited `userdata` partition geometry**: block device (`/dev/sdaXX` or `/dev/mmcblk0pXX`), UFS/eMMC controller bus path, `start_512b`, `size_512b`, and `logical_block_size`.
3. **Offline stock recovery backup**: verified SP Flash Tool / Fastboot stock firmware (`boot`, `init_boot`, `vendor_boot`, `vbmeta`) and documented unbrick procedure.
4. **Kernel path selection**: Open-source Android GKI 6.x (`pack_gki_v4.py` + `KBUILD_GENDWARFKSYMS_STABLE=1`) or mainline MediaTek `mt6789` bring-up + `guarded-sd` / `guarded-mmc` write-window patch.
5. **Offline QEMU qualification**: 3× cold boots + 1-byte `SPGROOT1` tamper rejection before touching hardware.
