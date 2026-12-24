# Shared Initramfs Runtime (`runtime/initramfs-common/`)

All early-userspace init, partition auditing, sealed-rootfs activation, bounded persistent overlay, Wi-Fi/USB supervision, and forced-command SSH health scripts live here and are shared unchanged across every SpiralGalaxy device port.

Device-specific constants (Device Tree `model`/`compatible`, storage partition geometry, UFS/eMMC bus ID, writable overlay bounds, WLAN modules, link-local IPv6 addresses, SSH port, and deployment state UUID) are injected at image-build time via `/etc/spiral-device.conf`:

```bash
cargo run -p spiral-cli -- port render-conf devices/<manufacturer>/<model>/port.json \
  --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')" > stage/etc/spiral-device.conf
```

If `/etc/spiral-device.conf` is absent or does not match the running hardware's Device Tree, `/init` fails closed with zero storage writes.
