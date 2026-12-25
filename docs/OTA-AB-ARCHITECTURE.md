# Wi-Fi Remote Signed A/B Root OTA & Automatic Rollback

SpiralGalaxy supports unattended, cable-free rootfs upgrades via an atomic A/B slot state machine (`verifiers/spiral-ota-slot.c`) paired with offline Ed25519 + streaming SHA-256 verification (`SPGROOT1`).

## Partition Layout

Inside audited `USERDATA`:
- **Slot A**: `[0, 768 MiB + 4 KiB)` — Primary sealed read-only Debian rootfs (`SPGROOT1`)
- **Bounded Writable Overlay**: `[1 GiB, 9 GiB)` — Persistent `8 GiB` ext4 overlay state + atomic `ota-slots.conf`
- **Slot B**: `[9 GiB, 9 GiB + 768 MiB + 4 KiB)` — Secondary sealed read-only Debian rootfs (`SPGROOT1`)

## Fail-Closed Upgrade Lifecycle

1. **Stage (`spiral-ota-apply`)**:
   - Cryptographically verifies the candidate image with `spiral-verify-storage-root` **before writing a single byte**.
   - Streams the verified image strictly to the **inactive** slot (`b` if `a` is active, or vice versa) with `conv=notrunc,fsync`.
   - Re-verifies the written inactive slot directly on block storage.
   - Calls `spiral-ota-slot stage <state_file> <target_slot> <generation> 2`, rejecting downgrades (`generation <= current`) and active-slot overwrites.
2. **Trial Boot (`spiral-ota-slot select`)**:
   - On the next cold boot, early init runs `spiral-ota-slot select` BEFORE mounting the lower rootfs.
   - If `PENDING_SLOT` is set and `TRIAL_LEFT > 0`, `spiral-ota-slot` atomically decrements `TRIAL_LEFT` (`tmp` + `fsync` + `rename`) and boots the candidate slot in `MODE=TRIAL`.
3. **Confirm (`spiral-ota-confirm`)**:
   - Once the trial boot achieves `DISK_OVERLAY` and loopback health `SPIRAL_DEBIAN_OK`, `spiral-ota-confirm` promotes `PENDING_SLOT → ACTIVE_SLOT` and clears `TRIAL_LEFT=0`.
4. **Automatic Rollback**:
   - If the trial image fails `SPGROOT1` verification, panics, or loses networking so `spiral-ota-confirm` never runs, `TRIAL_LEFT` reaches `0`. On the following reboot, `spiral-ota-slot select` emits `MODE=ROLLBACK_TO_ACTIVE`, clears `PENDING_SLOT`, and boots the previous known-good slot automatically — **zero USB cable or Download Mode intervention required**.
