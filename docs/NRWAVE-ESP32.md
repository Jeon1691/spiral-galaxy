<!-- SPDX-License-Identifier: GPL-2.0-only -->
# ESP32-S3 recorded-signal checks

The [bench builder](../profiles/nrwave-lab/esp32-s3/build.py) separates a
host replay, two Xtensa cross-builds and physical board execution. It uses
the [upstream RAM bench at 68d3b53](https://github.com/HeroesLament/newmodem/tree/68d3b533c653906fca58b8353e505f27dad5e092/bench/esp32s3).
The builder has no serial, flashing or transmission step.

## Reproduce

Use a trusted local environment with Git, Python 3.10+ and Rust via rustup.
Run at the repository root. By default the builder clones the upstream
repository and checks out the full pinned commit. To use an existing clone
set `NRWAVE_SOURCE` to its local path. The builder creates a fresh checkout
in temporary storage, so local source edits do not affect the results.

```sh
work=$(mktemp -d)
python3 -IB profiles/nrwave-lab/esp32-s3/build.py --host-only --out "$work/host"
```

The host replays the two IQ recordings with the `small-blocks` feature
used by the upstream device firmware. It checks all three named tests in
[`live_cell.rs`](https://github.com/HeroesLament/newmodem/blob/68d3b533c653906fca58b8353e505f27dad5e092/tests/live_cell.rs).
The report leaves `cross_build` null in this mode.

For a full build, make the [ESP Rust toolchain](https://github.com/esp-rs/rust-build/releases/tag/v1.99.0.0)
and its matching Rust sources available as the rustup toolchain `esp`.
Put [Xtensa GCC and binutils](https://github.com/espressif/crosstool-NG/releases/tag/esp-16.2.0_20261109)
on PATH. Cargo may need to download dependencies for the core library on
the first build. The upstream pin still uses `abi_unadjusted`. ESP Rust
1.100.0.0 rejected it with E0557 and E0703 during validation.

```sh
python3 -IB profiles/nrwave-lab/esp32-s3/build.py --out "$work/board-build"
cat "$work/board-build/report.json"
```

The full command repeats the host test and compiles the upstream `search`
and `test` features separately. Each uses the bench's own `esp32s3`
dependency configuration. The two artifacts share a Cargo output filename,
so each ELF is saved before the next build. Use a new output directory on
each run. Only a successful run writes `report.json`. It records toolchain
versions, ELF hashes and static section sizes. Two fresh builds produced
the same section sizes but different hashes. Use each digest to identify
its own artifact. Consult the upstream
[licenses and notices](https://github.com/HeroesLament/newmodem/blob/68d3b533c653906fca58b8353e505f27dad5e092/THIRD_PARTY.md)
before redistributing binaries or recordings.

## Validation on 2026-12-27

All three host replay tests passed on Apple Silicon with Rust 1.100.0.
ESP Rust 1.99.0.0 and Xtensa GCC 16.2.0 produced two statically linked
32-bit Xtensa ELFs for `xtensa-esp32s3-none-elf`.

| RAM bench | Text (bytes) | Data (bytes) | BSS (bytes) | Reserved stack (bytes) |
| --- | ---: | ---: | ---: | ---: |
| Cell search from recorded IQ | 46,500 | 114,960 | 0 | 175,840 |
| SIB1 and in-memory signal processing | 77,392 | 81,056 | 104,320 | 105,424 |

The [linker script](https://github.com/HeroesLament/newmodem/blob/68d3b533c653906fca58b8353e505f27dad5e092/bench/esp32s3/ram.ld)
reserves the remaining data region for the stack and requires at least
64 KiB. Actual peak stack usage is unknown. In a separate cross-compile
with the firmware's `esp32s3,small-blocks` features, the compiler reported
143,424 bytes for `nrwave::phone::Memory`. This is a single Rust type.
The value excludes code, the rest of the firmware and runtime stack usage.

## Hardware gate

The report always marks board execution and radio as `not_run`. A hardware
result requires separate evidence from the identified ESP32-S3 board. For an
offline validation record both ELF hashes, the board model, clock frequency
and cycle measurements from the same runs. Check that the search finds PCI 1,
frame 19 and SSB 0. The second bench should decode the fixture's SIB1 and
report matching uplink checksums. Record any vector mismatches and failures.
Keep USB serial numbers out of shared records. A radio test would require
a separate shielded facility and dedicated test equipment.
