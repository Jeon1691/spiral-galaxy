# Wi-Fi Remote Signed A/B Root OTA & Automatic Rollback

On ports that reserve Slot B, SpiralGalaxy can install a signed rootfs from Slot A into B and revert an unconfirmed trial on a subsequent boot. Slot A remains the immutable recovery root. An installation that has confirmed B **cannot perform another in-place rootfs upgrade** with this layout. A further generation requires a separately qualified recovery or migration procedure. Keep the kernel write window unchanged.

## Partition layout

| Region inside USERDATA | Offset | Extent |
|---|---|---|
| Slot A | 0 | 768 MiB + 4 KiB, permanently read-only |
| Persistent ext4 overlay | 1 GiB | 8 GiB, ends before Slot B |
| Slot B | 9 GiB | 768 MiB + 4 KiB image inside a reserved 1 GiB bay |

The early runtime stores OTA metadata at `/run/spiral-private/persist-state/ota/slot.state`. The server sees the same directory under `/var/lib/spiral-ota`. The apply and confirm helpers, state tool and early runtime should be updated together.

## Upgrade lifecycle

1. **Preflight and stage.** `spiral-ota-apply` locks the state directory for the whole operation. `spiral-ota-slot check-stage` verifies that A is active, no trial is pending, the generation increases and the trial budget is 1–3. The image must match the configured slot size exactly. The apply helper checks the signed image, writes only to B and rechecks the on-disk image through a read-only loop device. Only then does `stage` repeat the state checks and commit the pending generation. A generation 3 request after confirming B at generation 2 exits before any image write. An interrupted transfer before staging leaves A selected.
2. **Trial boot.** After checking the ext4 state UUID and replaying its journal, early init runs `spiral-ota-slot select`. This records `TRIAL_SELECTED=1` and decrements the budget before attempting B. A failure to activate B causes immediate fallback to A. Init records the actual boot outcome in `/run/spiral-diag/ota-slot`.
3. **Confirm.** Run `spiral-ota-confirm` on the trial boot. It requires `DISK_OVERLAY` and a loopback health token of `SPIRAL_ROOTFS_OK` or `SPIRAL_DEBIAN_OK`. The state tool compares the exact boot record against the selected trial's slot, mode, remaining attempts, active slot and generation. A missing record, stale attempt, or A fallback leaves the state unchanged. The last trial can still succeed with `TRIAL_LEFT=0`. The periodic `ota-slot-live` status cannot establish which root booted.
4. **Rollback.** If the last trial goes unconfirmed, the next `select` clears the pending state and picks A. This requires another boot. A fresh B candidate can be staged after rollback. Legacy five-field state files remain readable, but confirmation requires a selection recorded by the updated tool.

## Offline validation

`python3 -m unittest discover -s tests -p test_ota_ab.py -v` compiles the C state tool locally and exercises the helpers with temporary files. It covers late and mismatched confirmations, fallback, locking, invalid sizes and budgets, and refusal of another update after B becomes active. The historical hardware results below predate these checks.

## Live Physical Hardware Verification (`SM-G955N` `r31`, `BOOT_COUNT 16 → 21`)

Verified live over Wi-Fi on physical Samsung Galaxy S8+ (`6.18.0-spiral-g955n-r31`, `USERDATA` `[1 GiB, 10 GiB)` kernel write window):
- **Boot 16 (Slot A `CONFIRMED`, `gen=1`)**: Offline host Ed25519 signing produced a distinct Slot B `SPGROOT1` image (`/etc/spiral/ota-release`: `SPIRAL_OTA_GEN=2`). `spiral-ota-apply` verified pre-write (`3,193 ms`), streamed to `/dev/sda24` offset `9 GiB`, verified on-disk (`3,202 ms`), and staged `SLOT=b GENERATION=2 TRIAL_LEFT=1`.
- **Boot 17 (`SLOT=b MODE=TRIAL TRIAL_LEFT=0 GENERATION=2`)**: Remote Wi-Fi `/sbin/reboot` booted Slot B with `/etc/spiral/ota-release` present; intentionally left unconfirmed.
- **Boot 18 (`SLOT=a MODE=ROLLBACK_TO_ACTIVE TRIAL_LEFT=0 ACTIVE=a GENERATION=1`)**: Unconfirmed reboot automatically rolled back to immutable Slot A without USB intervention.
- **Boot 19 (`SLOT=a MODE=CONFIRMED`)**: Confirmed `/etc/spiral/ota-release` absent on Slot A; re-staged `SLOT=b GENERATION=2 TRIAL_LEFT=2`.
- **Boot 20 (`SLOT=b MODE=TRIAL TRIAL_LEFT=1 GENERATION=2`)**: Remote Wi-Fi reboot brought up Slot B with `SPIRAL_OTA_GEN=2`; `spiral-ota-confirm` returned `OTA_CONFIRMED ACTIVE=b GENERATION=2`.
- **Boot 21 (`SLOT=b MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=b GENERATION=2`)**: Remote Wi-Fi reboot confirmed permanent Slot B boot persistence (`17 s` Wi-Fi return).
