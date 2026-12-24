# Samsung Galaxy S8+ (`SM-G955N` / `KR` / `dream2lteks`)

**Status: `hardware-verified` (R25 · Linux `6.18.0-spiral-g955n-r25` · Debian 12 ARM64)**

This directory contains the complete, hardware-qualified device port definition and kernel artifacts for the Korean Samsung Galaxy S8+ (`SM-G955N`, `SKC`, Exynos 8895, `ro.revision=10`).

## Contents

- [`port.json`](port.json): Declarative device profile validated against [`catalog/ports/samsung.json`](../../../catalog/ports/samsung.json) via `spiralctl port validate`.
- [`kernel/`](kernel/): Pinned upstream patch manifest (`UPSTREAM-PATCHES.json`), R25 config fragment, MAX77865 WDT keepalive driver + unit tests, SCSI write-window guard, and DTS patch.

## Validate & Generate Device Configs

```bash
# Validate port profile against catalog/ports/samsung.json
cargo run -p spiral-cli -- port validate devices/samsung/sm-g955n/port.json

# Generate kernel SCSI write-window header deterministically from port.json
cargo run -p spiral-cli -- port generate-header devices/samsung/sm-g955n/port.json

# Render /etc/spiral-device.conf for runtime/initramfs-common
cargo run -p spiral-cli -- port render-conf devices/samsung/sm-g955n/port.json --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')"

# Fetch and SHA-256-verify pinned upstream kernel patches
python3 tools/fetch_upstream_patches.py --manifest devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json
```

See [`docs/G955N-R25-QUALIFICATION-20261224.md`](../../../docs/G955N-R25-QUALIFICATION-20261224.md) for full physical B1–B3 qualification results.
