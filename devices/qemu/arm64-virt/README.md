# QEMU ARM64 `virt` Reference Scaffold (`qemu/GLOBAL/ARM64-VIRT`)

**Status: `vm-verified` (Zero-Hardware Reference Development & Onboarding Target)**

This port provides a 100% deterministic, hardware-free ARM64 reference platform running on `qemu-system-aarch64 -machine virt`. Contributors can validate the full SpiralGalaxy boot, cryptographic rootfs sealing (`SPGROOT1`), 8 GiB bounded writable overlay, out-of-bounds write rejection, `/etc/spiral/autostart.d/` boot services, and signed A/B root OTA automatic rollback **without owning a physical smartphone**.

## Verified Geometry

- **Device Tree**: `model = "linux,dummy-virt"`, `compatible = ["linux,dummy-virt"]`
- **Storage Bus**: `a003e00.virtio_mmio` (`virtio-blk-device`, `logical_block_size = 4096`)
- **Partition Layout (12 GiB virtual GPT disk)**:
  - `PARTNAME=USERDATA` on `/dev/vda1` (`start_512b = 2048`, `size_512b = 25161728`)
  - Sealed Read-Only Baseline (`SPGROOT1`): `[0, 768 MiB + 4 KiB)`
  - Bounded Writable Overlay (`8 GiB`): `[1 GiB, 9 GiB)` → 512B sectors `[2099200, 18876416)`
  - Post-Window Canary Region: `[9 GiB, ~12 GiB)` (verified byte-exact untouched across cold boots)

## Offline & Live QEMU Usage

```bash
# 1. Validate profile and verify generated C write-window header
cargo run --locked -p spiral-cli -- port validate devices/qemu/arm64-virt/port.json
cargo run --locked -p spiral-cli -- port generate-header devices/qemu/arm64-virt/port.json

# 2. Offline GPT + SPGROOT1 dry-run (no QEMU required)
python3 tools/run_qemu_scaffold.py \
  --port devices/qemu/arm64-virt/port.json \
  --mode dry-run

# 3. Full live QEMU ARM64 qualification (3 cold boots + tamper rejection + 8 GiB OOB + A/B OTA rollback)
python3 tools/run_qemu_scaffold.py \
  --port devices/qemu/arm64-virt/port.json \
  --mode live \
  --kernel /path/to/arm64/Image \
  --stage /path/to/initramfs-stage
```

See [docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md](../../../docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md) for full observed QEMU test results.
