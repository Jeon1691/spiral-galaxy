# Contributing to SpiralGalaxy

Contributions are welcome — especially new device catalog entries, hardware bring-up patches, reproducible build tooling, and automated regression tests.

## Ground Rules

1. **Separate VM evidence from physical hardware evidence**: QEMU validation does not qualify physical hardware. Mark unverified models as `catalog-only` or `external-report` until tested on real silicon with documented stock recovery paths.
2. **Never commit secrets or proprietary binaries**: Do not commit private keys, `release-pub.h`, Wi-Fi credentials, device serial numbers/IMEIs, panel serials, stock `boot.img`/`sboot.bin`, FUS/OTA archives, or proprietary `.ko`/firmware blobs.
3. **License**: All contributions must be compatible with `GPL-2.0-only` and include `SPDX-License-Identifier: GPL-2.0-only` on new source files.
4. **Keep fail-closed guards intact**: Do not relax model/compatible checks, cryptographic verification, or SCSI write-window bounds.

## Submitting a New Device Port

- Start from [`devices/_template/README.md`](devices/_template/README.md) and [`docs/DEVICE-PORT-STRUCTURE.md`](docs/DEVICE-PORT-STRUCTURE.md).
- Open a [Device Port Request](.github/ISSUE_TEMPLATE/device-port-request.yml) or [Hardware Report](.github/ISSUE_TEMPLATE/hardware-report.yml) to coordinate bring-up and review.

## Local Checks Before Opening a PR

The SM-G988N PCIe2 tests need `dtc`, `fdtget`, `fdtput` and `fdtoverlay`.
Install `device-tree-compiler` on Debian or Ubuntu, or `dtc` with Homebrew.

```bash
# 1. Rust formatting, clippy, workspace tests, and port validation
cargo fmt --all -- --check
cargo clippy --locked --workspace --all-targets -- -D warnings
cargo test --locked --workspace
for port in devices/*/*/port.json; do
  cargo run --locked -p spiral-cli -- port validate "$port"
done

# 2. Python unit tests (catalog, sparse encoders, GKI v4 packer, battery guard, mod-opts)
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v

# 3. Per-device kernel C host unit tests
for test_c in devices/*/*/kernel/tests/*.c; do
  bin="/tmp/$(basename "$test_c" .c)"
  cc -O2 -Wall -Wextra -Werror "$test_c" -o "$bin" && "$bin" && rm -f "$bin"
done

# 4. Native DRM/fbdev status UI compile & headless self-test (on Linux)
cc -O2 -Wall -Wextra -Werror -Iruntime/drm-ui runtime/drm-ui/spiral-drm-ui.c -o /tmp/spiral-drm-ui
/tmp/spiral-drm-ui --self-test && rm -f /tmp/spiral-drm-ui
```
