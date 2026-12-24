# Contributing to SpiralGalaxy

Contributions are welcome — especially new device catalog entries, hardware bring-up patches, reproducible build tooling, and automated regression tests.

## Ground Rules

1. **Separate VM evidence from physical hardware evidence**: QEMU validation does not qualify physical hardware. Mark unverified models as `catalog-only` or `external-report` until tested on real silicon with documented stock recovery paths.
2. **Never commit secrets or proprietary binaries**: Do not commit private keys, `release-pub.h`, Wi-Fi credentials, device serial numbers/IMEIs, stock `boot.img`, `sboot.bin`, FUS firmware archives, or Broadcom firmware blobs.
3. **License**: All contributions must be compatible with `GPL-2.0-only` and include `SPDX-License-Identifier: GPL-2.0-only` on new source files.
4. **Keep fail-closed guards intact**: Do not relax model/compatible checks, cryptographic verification, or SCSI write-window bounds.

## Local Checks Before Opening a PR

```bash
cargo fmt --all -- --check
cargo test --locked --workspace
for port in devices/*/*/port.json; do
  cargo run --locked -p spiral-cli -- port validate "$port"
done
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
for test_c in devices/*/*/kernel/tests/*.c; do
  bin="/tmp/$(basename "$test_c" .c)"
  cc -O2 -Wall -Wextra -Werror "$test_c" -o "$bin" && "$bin" && rm -f "$bin"
done
```

For adding a new device port without touching shared code, start from [`devices/_template/README.md`](devices/_template/README.md) and [`docs/DEVICE-PORT-STRUCTURE.md`](docs/DEVICE-PORT-STRUCTURE.md).
