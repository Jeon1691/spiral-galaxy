# Shared Initramfs Runtime (`runtime/initramfs-common/`)

All early-userspace init, partition auditing, sealed-rootfs activation, bounded persistent overlay (with seamless one-time `e2fsck`/`resize2fs` auto-expansion), Wi-Fi/USB supervision, Debian server bootstrap, battery longevity guard, and forced-command SSH health scripts live here and are shared unchanged across every SpiralGalaxy device port.

Device-specific constants (Device Tree `model`/`compatible`, storage partition geometry, UFS/eMMC bus ID, writable overlay bounds, WLAN modules, link-local IPv6 addresses, SSH port, and deployment state UUID) are injected at image-build time via `/etc/spiral-device.conf`:

```bash
cargo run -p spiral-cli -- port render-conf devices/<manufacturer>/<model>/port.json \
  --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')" > stage/etc/spiral-device.conf
```

If `/etc/spiral-device.conf` is absent or does not match the running hardware's Device Tree, `/init` fails closed with zero storage writes.

## Key Runtime Helpers

- `spiral-try-persistent-overlay`: Validates sealed `persistence.plan` (`OFFSET`, `UUID`, `plan_len <= SPIRAL_STATE_LENGTH`), unlocks the kernel-enforced write window via `spiral-data-toggle`, automatically runs a one-time offline `e2fsck -f -p` + `resize2fs` (using the verified read-only baseline's `e2fsprogs`) whenever `SPIRAL_STATE_LENGTH` grows above the existing ext4 filesystem size, and mounts `overlayfs`.
- `spiral-debian-server` + `spiral-udhcpc.script`: Obtains LAN IPv4/DNS without disturbing static IPv6 link-local, mounts `/proc`, `/sys`, `cgroup2`, `/dev`, `/dev/pts`, and an isolated `/run` `tmpfs`, syncs UTC wall-clock via HTTP `Date:` header for HTTPS `apt`, provisions `spiral-powerctl` (`/sbin/reboot`, `/sbin/poweroff`) and `spiral-service`, launches key-only Debian `sshd` (`:2223`), and runs executable regular scripts in `/etc/spiral/autostart.d/*`.
- `spiral-battery-guard`: Enforces configurable SoC hysteresis (`45–60%`) and thermal limits (`42 °C`) via vendor-agnostic `power_supply` sysfs knobs (`input_suspend`, `charging_enabled`, `charge_stop_level`/`charge_start_level`) with automatic monitor-only fallback.
- `spiral-health`: Non-root (`UID=10001`) read-only forced-command SSH telemetry (`status`, `boot-info`, `power`, `battery-guard`, `overlay-size`, `services`, `server`, `ipv4`, `net-info`, `ufs-info`, `userdata-audit`).
