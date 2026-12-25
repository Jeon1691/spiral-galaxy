# Wi-Fi Remote Signed A/B Root OTA & Automatic Rollback

SpiralGalaxy supports unattended, cable-free rootfs upgrades via an atomic A/B slot state machine (`verifiers/spiral-ota-slot.c`) paired with offline Ed25519 + streaming SHA-256 verification (`SPGROOT1`).

## Partition Layout

Inside audited `USERDATA`:
- **Slot A**: `[0, 768 MiB + 4 KiB)` — Primary immutable read-only Debian rootfs (`SPGROOT1`), permanently outside the kernel SCSI write window
- **Bounded Writable Overlay**: `[1 GiB, 9 GiB)` — Persistent `8 GiB` ext4 overlay state + atomic `/var/lib/spiral-ota/slot.state` (bind-mounted from `/run/spiral-private/persist-state/ota/slot.state`)
- **Slot B**: `[9 GiB, 9 GiB + 768 MiB + 4 KiB)` — Secondary sealed read-only Debian rootfs (`SPGROOT1`) inside the bounded `[9 GiB, 10 GiB)` OTA bay

## Fail-Closed Upgrade Lifecycle

1. **Stage (`spiral-ota-apply`)**:
   - Cryptographically verifies the candidate image with `spiral-verify-storage-root` (attached read-only via loopback) **before writing a single byte**.
   - Streams the verified image strictly to the **inactive** slot (`b` if `a` is active, or vice versa) with `conv=notrunc,fsync`.
   - Re-verifies the written inactive slot directly on a read-only loopback slice of block storage.
   - Calls `spiral-ota-slot stage <state_file> <target_slot> <generation> <trials>`, rejecting downgrades (`generation <= current`) and active-slot overwrites.
2. **Trial Boot (`spiral-ota-slot select`)**:
   - On the next cold boot, early init (`spiral-autostart-from-userdata`) verifies the persistent state ext4 UUID read-only, replays its JBD2 journal cleanly, and runs `spiral-ota-slot select` **before** mounting the lower rootfs.
   - If `PENDING_SLOT` is set and `TRIAL_LEFT > 0`, `spiral-ota-slot` atomically decrements `TRIAL_LEFT` (`tmp` + `fsync` + `rename`) and boots the candidate slot in `MODE=TRIAL`. If Slot B fails Ed25519/SHA-256 verification or profile validation, early init immediately falls back to immutable Slot A (`MODE=FALLBACK_SLOT_B_ERR_*`).
3. **Confirm (`spiral-ota-confirm`)**:
   - Once the trial boot achieves `DISK_OVERLAY` and loopback health `SPIRAL_DEBIAN_OK` (exposed read-only inside Debian via `/run/spiral-diag` and `/run/spiral-loopback-content`), `spiral-ota-confirm` promotes `PENDING_SLOT → ACTIVE_SLOT` and clears `TRIAL_LEFT=0`.
4. **Automatic Rollback**:
   - If the trial image fails `SPGROOT1` verification, panics, or loses networking so `spiral-ota-confirm` never runs, `TRIAL_LEFT` reaches `0`. On the following reboot, `spiral-ota-slot select` emits `MODE=ROLLBACK_TO_ACTIVE`, clears `PENDING_SLOT`, and boots the previous known-good slot automatically — **zero USB cable or Download Mode intervention required**.

## Live Physical Hardware Verification (`SM-G955N` `r31`, `BOOT_COUNT 16 → 21`)

Verified live over Wi-Fi on physical Samsung Galaxy S8+ (`6.18.0-spiral-g955n-r31`, `USERDATA` `[1 GiB, 10 GiB)` kernel write window):
- **Boot 16 (Slot A `CONFIRMED`, `gen=1`)**: Offline host Ed25519 signing produced a distinct Slot B `SPGROOT1` image (`/etc/spiral/ota-release`: `SPIRAL_OTA_GEN=2`). `spiral-ota-apply` verified pre-write (`3,193 ms`), streamed to `/dev/sda24` offset `9 GiB`, verified on-disk (`3,202 ms`), and staged `SLOT=b GENERATION=2 TRIAL_LEFT=1`.
- **Boot 17 (`SLOT=b MODE=TRIAL TRIAL_LEFT=0 GENERATION=2`)**: Remote Wi-Fi `/sbin/reboot` booted Slot B with `/etc/spiral/ota-release` present; intentionally left unconfirmed.
- **Boot 18 (`SLOT=a MODE=ROLLBACK_TO_ACTIVE TRIAL_LEFT=0 ACTIVE=a GENERATION=1`)**: Unconfirmed reboot automatically rolled back to immutable Slot A without USB intervention.
- **Boot 19 (`SLOT=a MODE=CONFIRMED`)**: Confirmed `/etc/spiral/ota-release` absent on Slot A; re-staged `SLOT=b GENERATION=2 TRIAL_LEFT=2`.
- **Boot 20 (`SLOT=b MODE=TRIAL TRIAL_LEFT=1 GENERATION=2`)**: Remote Wi-Fi reboot brought up Slot B with `SPIRAL_OTA_GEN=2`; `spiral-ota-confirm` returned `OTA_CONFIRMED ACTIVE=b GENERATION=2`.
- **Boot 21 (`SLOT=b MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=b GENERATION=2`)**: Remote Wi-Fi reboot confirmed permanent Slot B boot persistence (`17 s` Wi-Fi return).
