# Shared Initramfs Runtime (`runtime/initramfs-common/`)

All early-userspace init, partition auditing, sealed-rootfs activation, bounded persistent overlay (with seamless one-time `e2fsck`/`resize2fs` auto-expansion), Wi-Fi/USB supervision, Debian server bootstrap, battery longevity guard, and forced-command SSH health scripts live here and are shared unchanged across every SpiralGalaxy device port.

Device-specific constants (Device Tree `model`/`compatible`, storage partition geometry, UFS/eMMC bus ID, writable overlay bounds, WLAN modules, link-local IPv6 addresses, SSH port, and deployment state UUID) are injected at image-build time via `/etc/spiral-device.conf`:

```bash
cargo run -p spiral-cli -- port render-conf devices/<manufacturer>/<model>/port.json \
  --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')" > stage/etc/spiral-device.conf
```

If `/etc/spiral-device.conf` is absent or does not match the running hardware's Device Tree, `/init` fails closed with zero storage writes.

## Storage layout and migration

Treat the start and end of the kernel write window separately from the ext4 size. The port defines the kernel window with `storage.writable_offset_bytes` and `storage.writable_length_bytes`. The ext4 slice begins at that offset and uses the required `storage.state_length_bytes`. Ports with an OTA bay also set `storage.ota_slot_b_offset_bytes`. The renderer checks that the state and sealed B image fit inside the window without overlap. Provide a nonzero UUID in 8-4-4-4-12 format. Use the same UUID for the actual state filesystem, boot configuration and signed image plan.

On SM-G955N and SM-G991N, the window covers [1, 10) GiB relative to USERDATA. The state slice occupies [1, 9) GiB and the last GiB is reserved for B. Before updating a previously provisioned device, inspect the ext4 block count and block size on a read-only copy. The maximum supported state size is 2,097,152 blocks of 4096 bytes. If the filesystem extends into B, **stop deployment and back up the existing state**. Migration to a separately prepared 8 GiB state filesystem requires an explicit recovery plan. This release never shrinks an existing filesystem.

A failed initial read-only probe can report `READ_ONLY_OTA_STATE_UNAVAILABLE` before the overlay size check runs. That message can also mean a UUID or marker mismatch. If the overlay helper observes an oversized filesystem, it reports `OVERLAY_MIGRATION_REQUIRED`. A metadata error or lock conflict produces `READ_ONLY_OTA_SELECT_FAILED_<code>`. Recovery uses the verified A image without mounting the persistent overlay. A failed relock halts disk activation. Confirmed B cannot be upgraded in place under this [OTA policy](../docs/OTA-AB-ARCHITECTURE.md).

Use util-linux `losetup` in `/usr/sbin` or `/sbin`. The BusyBox applet lacks the required loop options. OTA ports also require a working `dumpe2fs` from the initramfs or verified root. See the [provisioning instructions](../docs/MULTI-OS-ROOTFS.md) for the signed profile pair and persistence plan.

## Key Runtime Helpers

- `spiral-try-persistent-overlay`: Validates sealed `persistence.plan` (`OFFSET`, `UUID`, `plan_len <= SPIRAL_STATE_LENGTH`), unlocks the kernel-enforced write window via `spiral-data-toggle`, automatically runs a one-time offline `e2fsck -f -p` + `resize2fs` (using the verified read-only baseline's `e2fsprogs`) whenever `SPIRAL_STATE_LENGTH` grows above the existing ext4 filesystem size, and mounts `overlayfs`.
- `spiral-ram-supervisor` starts local services once the overlay is ready. Disk Wi-Fi retries retain a single supplicant and back off to 30 seconds. A RAM profile can preempt a pending connection. Once the selected network associates, DHCP proceeds independently of the SSH listener. A late lease refreshes DNS and triggers another attempt for failed services.
- `spiral-debian-server` + `spiral-udhcpc.script`: Obtains LAN IPv4/DNS without disturbing static IPv6 link-local, mounts `/proc`, `/sys`, `cgroup2`, `/dev`, `/dev/pts`, and an isolated `/run` `tmpfs`, syncs UTC wall-clock via HTTP `Date:` header for HTTPS `apt`, provisions `spiral-powerctl` (`/sbin/reboot`, `/sbin/poweroff`) and `spiral-service`, launches key-only Debian `sshd` (`:2223`), and runs executable regular scripts in `/etc/spiral/autostart.d/*`.
- `spiral-battery-guard`: Enforces configurable SoC hysteresis (`45–60%`) and thermal limits (`42 °C`) via vendor-agnostic `power_supply` sysfs knobs (`input_suspend`, `charging_enabled`, `charge_stop_level`/`charge_start_level`) with automatic monitor-only fallback.
- `spiral-health`: Non-root (`UID=10001`) read-only forced-command SSH telemetry (`status`, `boot-info`, `power`, `battery-guard`, `overlay-size`, `services`, `server`, `ipv4`, `net-info`, `ufs-info`, `userdata-audit`).
