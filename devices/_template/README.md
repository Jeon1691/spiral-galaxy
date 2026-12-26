# Porting a New Device to SpiralGalaxy

SpiralGalaxy separates **shared, manufacturer-agnostic runtime & verification code** (`crates/`, `runtime/initramfs-common/`, `verifiers/`, `tools/`) from **per-device declarative profiles and kernel patches** (`devices/<manufacturer>/<model-slug>/`).

Adding a new device requires **zero changes** to `spiral-catalog`, `spiralctl`, `spiral-arm64-smoke`, `verifiers/`, or `runtime/initramfs-common/`.

## Step-by-Step Checklist

1. **Register the device in the catalog**:
   - Add an entry to `catalog/ports/<manufacturer>.json` (create the file if adding a new manufacturer; filename must match `"manufacturer"`).
   - Start at `"level": "catalog-only"` (empty `native_debian.sources`) or `"external-report"` (with public HTTPS links to third-party native Debian reports). Keep device identification URLs in `identity_sources`.
2. **Create `devices/<manufacturer>/<model-slug>/`**:
   - Copy [`port.example.json`](port.example.json) to `devices/<manufacturer>/<model-slug>/port.json` with `"status": "draft"`.
   - Fill in exact Device Tree `model` / `compatible`, audited target partition geometry (`start_512b`, `size_512b`, `logical_block_size`, `bus_device`), boot/sparse format, WLAN kernel modules, and recovery mode details.
   - Set `storage.state_length_bytes` to the ext4 extent within the kernel write window. If the device reserves a second sealed image, declare `storage.ota_slot_b_offset_bytes` after the state slice. All state and slot offsets use bytes relative to the partition, aligned to 4096 bytes. See [storage layout and migration](../../runtime/README.md#storage-layout-and-migration).
3. **Validate & generate device artifacts**:
   ```bash
   cargo run -p spiral-cli -- port validate devices/<manufacturer>/<model-slug>/port.json
   cargo run -p spiral-cli -- port generate-header devices/<manufacturer>/<model-slug>/port.json > devices/<manufacturer>/<model-slug>/kernel/patches/spiral-write-window.h
   ```
4. **Add kernel patches & config fragment**:
   - Place pinned upstream patch SHA-256 metadata in `devices/<manufacturer>/<model-slug>/kernel/UPSTREAM-PATCHES.json` and any board-specific patches in `kernel/patches/`.
5. **Qualify offline before touching hardware**:
   - Run `cargo test --workspace` and `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`.
   - Verify 3 cold boots + 1-byte rootfs tamper rejection in QEMU (`vm-verified`) before any physical hardware test.
