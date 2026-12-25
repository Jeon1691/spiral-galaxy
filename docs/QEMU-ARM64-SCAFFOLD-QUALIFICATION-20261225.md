# QEMU ARM64 Reference & MediaTek Preflight Scaffold Qualification (2026-12-25)

## Scope & Provenance

- **Provenance**: `observed-vm` (`qemu-system-aarch64 -machine virt,accel=hvf -cpu host`, mainline Linux `6.18` ARM64 kernel, zero physical phone hardware attached)
- **Targets Qualified**:
  1. **`qemu/GLOBAL/ARM64-VIRT`** ([`devices/qemu/arm64-virt/port.json`](../devices/qemu/arm64-virt/port.json), `status: "vm-verified"`, `PARTNAME=USERDATA`)
  2. **`lenovo/GLOBAL/TB350FU`** ([`devices/lenovo/tb350fu/port.qemu-scaffold.json`](../devices/lenovo/tb350fu/port.qemu-scaffold.json), MediaTek Helio G99 `mt6789`, `status: "draft"` virtual preflight scaffold, `PARTNAME=userdata`)
- **Tooling**: [`tools/run_qemu_scaffold.py`](../tools/run_qemu_scaffold.py), [`tools/build_release.py`](../tools/build_release.py), [`verifiers/verify-sealed-root.c`](../verifiers/verify-sealed-root.c), [`verifiers/spiral-ota-slot.c`](../verifiers/spiral-ota-slot.c)

> **Fail-Closed Honesty Note**: `qemu/GLOBAL/ARM64-VIRT` is a genuine `vm-verified` QEMU ARM64 reference platform with deterministic virtual geometry (`a003e00.virtio_mmio`, `/dev/vda1`, `start_512b=2048`, `size_512b=25161728`). `lenovo/GLOBAL/TB350FU` remains strictly `catalog-only` (`draft` scaffold) until real physical GPT partition offsets, stock DTB, and stock recovery firmware are captured from hardware.

---

## Verified End-to-End Checks (Both Targets)

Both `qemu/GLOBAL/ARM64-VIRT` and `lenovo/GLOBAL/TB350FU` (`port.qemu-scaffold.json`) passed identical live ARM64 QEMU runs (`QEMU_SCAFFOLD_LIVE_QUALIFICATION_PASSED`):

| Check | `qemu/GLOBAL/ARM64-VIRT` | `lenovo/GLOBAL/TB350FU` (Draft Scaffold) | Observed Evidence |
|---|---|---|---|
| **Offline `spiralctl` Validation** | PASS (`VmVerified`) | PASS (`Draft`) | `write_window_512b=[2099200, 18876416)` (`8 GiB`) |
| **Exact QEMU DT & Bus Identity** | PASS | PASS | `DT_COMPAT=linux,dummy-virt`, `BLOCK_REAL=/sys/devices/platform/a003e00.virtio_mmio/virtio0/block/vda/vda1` |
| **4K-Sector GPT Geometry Audit** | PASS (`USERDATA`) | PASS (`userdata`) | `start_lba=256` (`start_512b=2048`), `end_lba=3145471`, `logical_block_size=4096` |
| **Untouched Fallback (`RAM_ONLY`)** | PASS | PASS | `SCAFFOLD_RAM_ONLY_FALLBACK_OK` |
| **768 MiB `SPGROOT1` Ed25519 + SHA-256** | PASS (`429 ms`) | PASS (`431 ms`) | Sealed by `tools/build_release.py`, verified inside ARM64 QEMU by static `verifiers/verify-sealed-root.c` (`SEALED_ROOT_HASH_AND_SIGNATURE_OK`) |
| **1-Byte Rootfs Tamper Rejection** | PASS (`rc=1`) | PASS (`rc=1`) | `TAMPER_VERIFY_RC=1`, `SCAFFOLD_TAMPER_REJECTED_OK` |
| **8 GiB Bounded Window OOB Rejection** | PASS | PASS | `dd seek=2097152` (first 4K block past 8 GiB) rejected (`SCAFFOLD_OOB_WRITE_REJECTED_OK`) |
| **OverlayFS Kernel Semantics** | PASS | PASS | Lower read-only untouched, upper writable (`SCAFFOLD_OVERLAYFS_OK`) |
| **3× Autonomous Cold Boots** | PASS (`3/3`) | PASS (`3/3`) | `BOOT_COUNT=1 → 2 → 3`, 3 distinct `/proc/sys/kernel/random/boot_id` UUIDs |
| **Live ARM64 A/B Root OTA Rollback** | PASS | PASS | `OTA_STAGED SLOT=b GEN=2 TRIAL_LEFT=1` → `SLOT=b MODE=TRIAL` → unconfirmed crash → `SLOT=a MODE=ROLLBACK_TO_ACTIVE` → re-stage + `OTA_CONFIRMED ACTIVE=b GENERATION=2` + anti-downgrade & active-slot rejection (`SCAFFOLD_AB_OTA_ROLLBACK_AND_CONFIRM_OK`) |
| **Outside-Window Byte-Exact Invariance** | PASS | PASS | Primary GPT, `[0, 1 GiB)` sealed root + gap, post-9 GiB sentinel, and backup GPT SHA-256 100% identical before & after all 3 cold boots |

---

## Reproducing Locally

### Offline Dry-Run (No QEMU or Kernel Required)
```bash
python3 tools/run_qemu_scaffold.py --port devices/qemu/arm64-virt/port.json --mode dry-run
python3 tools/run_qemu_scaffold.py --port devices/lenovo/tb350fu/port.qemu-scaffold.json --mode dry-run
```

### Live `qemu-system-aarch64` Qualification
```bash
# 1. Generate ephemeral offline Ed25519 keys & release-pub.h
python3 tools/build_release.py init-keys --out /tmp/spiral-keys

# 2. Cross-compile static ARM64 verify-sealed-root & spiral-ota-slot against /tmp/spiral-keys/release-pub.h
#    (using docker/Dockerfile.builder or an ARM64 Debian environment)

# 3. Execute live QEMU qualification (auto-selects HVF on Apple Silicon, KVM on ARM64 Linux, or TCG)
python3 tools/run_qemu_scaffold.py \
  --port devices/qemu/arm64-virt/port.json \
  --mode live \
  --kernel /path/to/arm64/Image \
  --stage /path/to/initramfs-stage \
  --verify-root-bin /path/to/arm64/verify-sealed-root \
  --key /tmp/spiral-keys/release_ed25519.pem \
  --ota-slot-bin /path/to/arm64/spiral-ota-slot
```
