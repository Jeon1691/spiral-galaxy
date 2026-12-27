<!-- SPDX-License-Identifier: GPL-2.0-only -->
# ARM64 ZeroMQ UE measurements, 2026-12-27

Both profiles registered with Open5GS and acquired an IPv4 address on all
30 attempts. The Rust UE used less CPU and memory in its profile. The srsUE
reference reached IPv4 assignment sooner. These results cover simulated
cells on a single ARM64 Linux Docker host on macOS.

| Observation | newmodem | srsUE |
| --- | ---: | ---: |
| Virtual radio | n53 TDD, 5 MHz | n3 FDD, 10 MHz |
| Registration with IPv4 | 30/30 | 30/30 |
| Replies / probes | 150/150 | 149/150 |
| Packet loss | 0% | 0.67% |
| Median wall time to IPv4 | 3,147.58 ms | 1,153.16 ms |
| Observed wall time range | 2,634.26–3,263.15 ms | 1,016.60–1,563.18 ms |
| UE CPU, elapsed-time weighted | 3.62% | 7.40% |
| Median CPU time per attempt | 128.71 ms | 160.52 ms |
| Maximum process RSS | 11,748 KiB | 807,852 KiB |

The only missing reply occurred on srsUE attempt 20. Both profiles met
the stated thresholds of 30 trials, at least 95% attachment with IPv4 and
at most 1% probe loss. All 60 rows are included in the
[per-attempt CSV](NRWAVE-TRIALS-20261227.csv). Initial setup attempts,
including a PUCCH configuration that failed before registration, and
subsequent smoke tests are outside this series.

## Method and limits

The [lab instructions](../profiles/nrwave-lab/README.md) describe the run
and the two profiles. Newmodem ran first, then srsUE. Each used a fresh
isolated core with one test subscriber. The runner checked the AMF
success-counter increment against the UE on each trial. The CSV contains
the resulting verdicts. It omits raw core logs and subscriber data.

One CPU core equals 100%. Peak RSS includes the child launch and exec
transition. It cannot establish the embedded library's working set. The
Rust CLI counts simulated slots while the report measures elapsed wall time.
Duplex, bandwidth, transport, scheduling and ping cadence differ. A comparison
of implementation efficiency would require matched profiles. No hardware
radio, phone battery, phone thermals or RF performance was measured here.

## Separate Galaxy S20 Ultra check

On the SM-G988N, SpiralGalaxy booted Debian 12 on ARM64 with kernel
`6.18.0-spiral-g988n-r14c-usb3-otg` and a disk-backed overlay. The phone
ran the same static Rust binaries from a temporary directory in `/run`.
All three recorded IQ tests passed, covering cell detection, the master
information block and SIB1.

For the live check, only the UE ran on the phone. A temporary SSH bridge
carried the two ZeroMQ sample streams over USB between loopback endpoints
on the phone and an isolated OCUDU n53 cell on the Mac. Each run started
a fresh virtual cell and Open5GS core with the lab subscriber. The UE sent
five ICMP probes to the UPF gateway at `10.45.0.1`.

| Run | AMF registration counter | UE IPv4 | Replies |
| --- | --- | --- | ---: |
| 1 | 0 → 1 | `10.45.0.2` | 5/5 |
| 2 | 0 → 1 | `10.45.0.2` | 5/5 |
| 3 | 0 → 1 | `10.45.0.2` | 5/5 |

During setup, two attempts failed to open an SSH forward. A third reached
registration but timed out while collecting the UE output. After closing
the bridge's duplicate sockets, all three consecutive runs above completed
with exit code zero. The phone's temporary files were removed and Debian
still answered over USB SSH.

These checks are separate from the 60 Docker trials and the CSV. They
verify the software UE on the phone. They do not exercise the built-in
cellular modem, a physical SIM, over-the-air transmission or a carrier
network. The standard lab runner uses Docker and does not set up the USB
bridge.

## Build and runtime

- SpiralGalaxy base `9ee610a`, Rust 1.100.0, static `aarch64-unknown-linux-musl` binaries.
- [HeroesLament/newmodem](https://github.com/HeroesLament/newmodem/tree/68d3b533c653906fca58b8353e505f27dad5e092) at `68d3b533c653906fca58b8353e505f27dad5e092`. All three recorded-cell tests passed in ARM64 Linux.
- Linux `7.2.12-orbstack-00394-gbecdd6130068` on AArch64, OCUDU `dd68007f3`, srsUE 26.10.0, Open5GS 2.7.2 and MongoDB 7.
- The run used existing local images. The RAN Dockerfile now explicitly installs Python 3 for future builds. The image IDs below identify the measured environment.

| Local image | SHA-256 image ID |
| --- | --- |
| spiral-ran-arm64:ocudu-dd68007 | `1c06e9a2c8d7d585da24c98f7779823f090e40e9e5aae142381afd710a5a985b` |
| gradiant/open5gs:2.7.2 | `f8a3aa0115c5cf97a7a757e35a7ee78f5f8dae0d842e0f09c14d4d7597ad6ff3` |
| mongo:7 | `2e7d41a1f44c2298ee549ab9be485f1e09fc80864b39d55b2a738d7bd8651208` |
