# QEMU ARM64 `virt` Reference Scaffold (`qemu/GLOBAL/ARM64-VIRT`)

**Status: `vm-verified` (Zero-Hardware Reference Development & Onboarding Target)**

Use this port to check a virtual GPT disk, a shared read-only USERDATA audit, a bounded loop device, and temporary OverlayFS under QEMU. The component boots use a test init. The optional recovery probe also executes the repository's unmodified `/init` as PID 1. A raw counter persists across three guest boots. The full shared init, persistent ext4 overlay, service startup, physical write guard, and booting another root slot remain outside this test.

## Verified Geometry

- **Device Tree**: `model = "linux,dummy-virt"`, `compatible = ["linux,dummy-virt"]`
- **Storage Bus**: `a003e00.virtio_mmio` (`virtio-blk-device`, `logical_block_size = 4096`)
- **Partition Layout (12 GiB virtual GPT disk)**:
  - `PARTNAME=USERDATA` on `/dev/vda1` (`start_512b = 2048`, `size_512b = 25161728`)
  - Sealed Read-Only Baseline (`SPGROOT1`): `[0, 768 MiB + 4 KiB)`
  - Bounded Writable Overlay (`8 GiB`): `[1 GiB, 9 GiB)` → 512B sectors `[2099200, 18876416)`
  - Post-window region: `[9 GiB, ~12 GiB)`. The current live harness compares the complete disk outside the writable range. The dry run samples a 4 KiB post-window sentinel.

## Offline & Live QEMU Usage

```bash
# 1. Validate profile and verify generated C write-window header
cargo run --locked -p spiral-cli -- port validate devices/qemu/arm64-virt/port.json
cargo run --locked -p spiral-cli -- port generate-header devices/qemu/arm64-virt/port.json

# 2. Offline GPT + SPGROOT1 dry-run (no QEMU required)
python3 tools/run_qemu_scaffold.py \
  --port devices/qemu/arm64-virt/port.json \
  --mode dry-run

# 3. Basic virtual component checks (reports PARTIAL with optional checks skipped)
python3 tools/run_qemu_scaffold.py \
  --port devices/qemu/arm64-virt/port.json \
  --mode live \
  --kernel /path/to/arm64/Image \
  --stage /path/to/initramfs-stage
```

The live runner renders the port via `spiralctl` using the offline Cargo workspace or the `SPIRALCTL` executable. It copies the shared scripts into a temporary copy of the supplied stage. The stage must contain BusyBox, a shell, mount and util-linux `losetup` at `/usr/sbin/losetup` or `/sbin/losetup`, including required dynamic libraries.

Supply `--verify-root-bin` and `--key` together to check a one-byte change through the shared activation path and the original seal on each cold boot. Add `--ota-slot-bin` to exercise the slot state machine in guest memory. See the [component test command](../../../docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md#live-qemu-system-aarch64-qualification).

For this reference port, add `--common-init-probe` with the verifier and key to require recovery through the shared boot sequence. The stage also needs `/etc/os-release`, `uname`, `cmp` and `dropbearkey`. The probe boots a tampered read-only disk. A temporary observer at the USB diagnostics endpoint checks the public sysfs mount, RAM host key, absence of disk readiness and the supervisor's signed-bundle waiting state. This records `checks.common_init_fallback`. It does not qualify USB, a positive rootfs boot or the phone-specific write guard.

The JSON report distinguishes `QEMU_SCAFFOLD_COMPONENTS_PARTIAL`, `QEMU_SCAFFOLD_COMPONENTS_PASSED` and `QEMU_SCAFFOLD_COMPONENTS_FAILED`. A component pass requires the verifier, key and OTA tool. The additional common-init probe is opt-in. See `checks` for per-test results. Missing inputs yield `skipped` and null verification fields. `full_common_init` stays skipped. Automation requiring all components should check the status field since a successful partial run also exits zero.

Use `--out-dir` to keep logs and `qualification-summary.json` in a chosen directory. The runner chooses a fresh child directory if the destination is nonempty. With no destination, live evidence stays in a separate temporary directory shown on stderr.
