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

## Physical RAM replay on 2026-12-28

The ESP32-S3 (QFN56, revision 0.2) ran both programs at a measured 240 MHz.
The chip reported a 40 MHz crystal and 8 MB embedded PSRAM. The benches
used internal RAM. The [20 recorded rounds](../profiles/nrwave-lab/esp32-s3/recorded-iq-20261228.csv)
are separate from the build report, which retains its original `not_run`
fields for board and radio.

| Bench | ELF SHA-256 | Result |
| --- | --- | --- |
| search | `7a87fa3cc18f49943fadc7bbea2d7f30d00b13f8e77042e411649d61894158e0` | 10/10 found PCI 1, frame 19 and SSB 0 with 15 kHz common spacing |
| test | `c2bcb809b0c3d9be6ed8be5964c259c16643d4da8538d8a006c7f1b2db5be078` | 10/10 decoded the 92-byte SIB1 transport block with a valid checksum, PLMN 999-70, TAC 1 and gNB 411 |

All ten uplink comparisons matched the PC reference checksums
`3fc5`, `510f` and `a8e9`. The assembly and compiled vector checks reported
zero differences against plain Rust in all 20 rounds. Each round replays
the same inputs. The two benches use different recordings. The SIB1 bench
starts with a predefined cell configuration.

| Operation | Median cycles | Time shown by the board (ms) |
| --- | ---: | ---: |
| Cell search over 2.5 ms of IQ | 16,762,449 | 69.843 |
| 512-point assembly FFT | 10,681 | 0.044 |
| Control channel with a message | 103,203 | 0.430 |
| Data channel including LDPC | 154,224 | 0.642 |
| Generate a 253-byte uplink block in memory | 325,981 | 1.358 |

The timing helper warms up each operation and measures the second call.
It truncates elapsed time to whole microseconds. The data-channel timing
covers one stage of SIB1 decoding. The cell search took longer than the
recording duration. This experiment establishes offline processing only.
It did not exercise live RF, registration or an over-the-air uplink.

### Capture method

We checked the ELFs against the build report and used esptool 5.7.0
`elf2image` for ESP32-S3. Both images contained only the ELF's DRAM and IRAM
segments. The ROM loader identified the chip and executed each image with
`load-ram` without a stub or flash write. Opening a separate serial monitor
after the first load reset the board. Keeping one USB-Serial/JTAG connection
open for both loading and reading solved this. A short preliminary capture
ended during round 10. Both setup attempts are excluded from the table.
The final captures each contain rounds 1 through 10 and their closing
vector comparisons. After reset, the ROM reported `SPI_FAST_FLASH_BOOT`
and an application entry point.
