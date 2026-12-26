# QEMU ARM64 Reference & MediaTek Preflight Scaffold Qualification (2026-12-25)

## Scope & Provenance

- **Provenance**: `observed-vm` (`qemu-system-aarch64 -machine virt,accel=hvf -cpu host`, mainline Linux `6.18` ARM64 kernel, zero physical phone hardware attached)
- **Targets Qualified**:
  1. **`qemu/GLOBAL/ARM64-VIRT`** ([`devices/qemu/arm64-virt/port.json`](../devices/qemu/arm64-virt/port.json), `status: "vm-verified"`, `PARTNAME=USERDATA`)
  2. **`lenovo/GLOBAL/TB350FU`** ([`devices/lenovo/tb350fu/port.qemu-scaffold.json`](../devices/lenovo/tb350fu/port.qemu-scaffold.json), MediaTek Helio G99 `mt6789`, `status: "draft"` virtual preflight scaffold, `PARTNAME=userdata`)
- **Tooling**: [`tools/run_qemu_scaffold.py`](../tools/run_qemu_scaffold.py), [`tools/build_release.py`](../tools/build_release.py), [`verifiers/verify-sealed-root.c`](../verifiers/verify-sealed-root.c), [`verifiers/spiral-ota-slot.c`](../verifiers/spiral-ota-slot.c)

> **Fail-Closed Honesty Note**: `qemu/GLOBAL/ARM64-VIRT` is a genuine `vm-verified` QEMU ARM64 reference platform with deterministic virtual geometry (`a003e00.virtio_mmio`, `/dev/vda1`, `start_512b=2048`, `size_512b=25161728`). `lenovo/GLOBAL/TB350FU` remains strictly `catalog-only` (`draft` scaffold) until real physical GPT partition offsets, stock DTB, and stock recovery firmware are captured from hardware.

---

## Historical component results (both targets)

The table retains the original observations. The 2026-12-25 harness supplied its own init, wrote the RAM_ONLY marker itself, and simulated OTA selections in a temporary file during a single boot. It used a raw persistent counter and a temporary OverlayFS. The post-window comparison sampled only the first MiB after the window. The results do not establish whole-disk invariance, persistent overlay or service startup, or an actual reboot into a new root. The command below provides the verifier and key. Earlier runs without those inputs could emit success markers for skipped checks.

The current runner separately exercises the shared USERDATA audit on a read-only virtio partition. With a verifier and key it requires the shared activation helper to reject a changed copy with stage 77 and leave both storage readiness files absent. It then restores the original byte on the scratch disk and checks the positive verifier output during all three writable boots. The live SHA-256 comparison now covers the complete before-window and after-window ranges, recorded as absolute half-open byte ranges in the JSON report. Results from the earlier harness should be interpreted within its original scope.

### Follow-up on 2026-12-27

An ARM64 HVF run with Linux 6.18, a synthetic 768 MiB payload, ephemeral signing keys and the current static verifiers passed the reference component checks. A separate read-only boot using `--common-init-probe` ran the repository's `/init`, rejected the changed image at activation stage 77 and reached the RAM supervisor waiting for a signed bundle. The probe replaced the final USB diagnostic command with an observer. Three writable test boots returned distinct boot IDs and increasing counters. The whole-disk comparison outside the write window covered bytes [0, 1074790400) and [9664724992, 12884901888). A separate Lenovo virtual run without a verifier, key or OTA tool correctly reported a partial result. Neither run exercised a physical device or persistent ext4 root activation.

### Original results

Both `qemu/GLOBAL/ARM64-VIRT` and `lenovo/GLOBAL/TB350FU` (`port.qemu-scaffold.json`) passed identical live ARM64 QEMU runs (`QEMU_SCAFFOLD_LIVE_QUALIFICATION_PASSED`):

| Check | `qemu/GLOBAL/ARM64-VIRT` | `lenovo/GLOBAL/TB350FU` (Draft Scaffold) | Observed Evidence |
|---|---|---|---|
| **Offline `spiralctl` Validation** | PASS (`VmVerified`) | PASS (`Draft`) | `write_window_512b=[2099200, 18876416)` (`8 GiB`) |
| **Exact QEMU DT & Bus Identity** | PASS | PASS | `DT_COMPAT=linux,dummy-virt`, `BLOCK_REAL=/sys/devices/platform/a003e00.virtio_mmio/virtio0/block/vda/vda1` |
| **4K-Sector GPT Geometry Audit** | PASS (`USERDATA`) | PASS (`userdata`) | `start_lba=256` (`start_512b=2048`), `end_lba=3145471`, `logical_block_size=4096` |
| **Historical marker round-trip (`RAM_ONLY`)** | Marker only | Marker only | `SCAFFOLD_RAM_ONLY_FALLBACK_OK` |
| **768 MiB `SPGROOT1` Ed25519 + SHA-256** | PASS (`429 ms`) | PASS (`431 ms`) | Sealed by `tools/build_release.py`, verified inside ARM64 QEMU by static `verifiers/verify-sealed-root.c` (`SEALED_ROOT_HASH_AND_SIGNATURE_OK`) |
| **1-Byte Rootfs Tamper Rejection** | PASS (`rc=1`) | PASS (`rc=1`) | `TAMPER_VERIFY_RC=1`, `SCAFFOLD_TAMPER_REJECTED_OK` |
| **8 GiB Bounded Window OOB Rejection** | PASS | PASS | `dd seek=2097152` (first 4K block past 8 GiB) rejected (`SCAFFOLD_OOB_WRITE_REJECTED_OK`) |
| **OverlayFS Kernel Semantics** | PASS | PASS | Lower read-only untouched, upper writable (`SCAFFOLD_OVERLAYFS_OK`) |
| **3× Autonomous Cold Boots** | PASS (`3/3`) | PASS (`3/3`) | `BOOT_COUNT=1 → 2 → 3`, 3 distinct `/proc/sys/kernel/random/boot_id` UUIDs |
| **In-guest A/B slot state simulation** | PASS | PASS | `OTA_STAGED SLOT=b GEN=2 TRIAL_LEFT=1` → `SLOT=b MODE=TRIAL` → simulated unconfirmed selection → `SLOT=a MODE=ROLLBACK_TO_ACTIVE` → re-stage + `OTA_CONFIRMED ACTIVE=b GENERATION=2` + anti-downgrade & active-slot rejection (`SCAFFOLD_AB_OTA_ROLLBACK_AND_CONFIRM_OK`) |
| **Outside-window sampled regions** | PASS | PASS | Primary GPT, `[0, 1 GiB)` sealed root + gap, post-9 GiB sentinel, and backup GPT SHA-256 100% identical before & after all 3 cold boots |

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

# 3. Execute the QEMU component suite (auto-selects HVF on Apple Silicon, KVM on ARM64 Linux, or TCG)
python3 tools/run_qemu_scaffold.py \
  --port devices/qemu/arm64-virt/port.json \
  --mode live \
  --kernel /path/to/arm64/Image \
  --stage /path/to/initramfs-stage \
  --verify-root-bin /path/to/arm64/verify-sealed-root \
  --key /tmp/spiral-keys/release_ed25519.pem \
  --ota-slot-bin /path/to/arm64/spiral-ota-slot \
  --out-dir ./qemu-evidence
```

On native ARM64 Linux with a matching `release-pub.h`, build the verifiers with `make -C verifiers CROSS_COMPILE=`. For a static OpenSSL build that also needs zlib and zstd, pass `STATIC_CRYPTO_LIBS='-lcrypto -lz -lzstd'`. Use the resulting `spiral-verify-storage-root` for `--verify-root-bin`. Add `--common-init-probe` on the reference port to reproduce the shared recovery check. See [stage requirements](../devices/qemu/arm64-virt/README.md).

Check `qualification-summary.json` for `QEMU_SCAFFOLD_COMPONENTS_PASSED`. Omitting the OTA tool or the verifier/key pair produces `QEMU_SCAFFOLD_COMPONENTS_PARTIAL` when all requested checks succeed. Supplying only half of the pair is an error. A supplied raw `--rootfs` must match `sealed_root_bytes` exactly. Without one, the signed payload is synthetic. The slot test uses the current `spiral-ota-slot` command and passes its observed trial selection into confirmation. Full common-init boot and end-to-end A/B rollback remain unverified by this suite.
