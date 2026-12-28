<!-- SPDX-License-Identifier: GPL-2.0-only -->
# ARM64 ZeroMQ UE lab

Run the Rust [newmodem](https://github.com/HeroesLament/newmodem/tree/68d3b533c653906fca58b8353e505f27dad5e092)
CLI and a separate srsUE reference against OCUDU and Open5GS. The lab uses recorded
IQ samples and simulated radio traffic. It requires no handset, antenna, SDR,
USB access, personal SIM or RF transmission. The existing multi-UE lab keeps
its own settings.

## Prerequisites

Run from the repository root on a trusted local Docker installation with ARM64
Linux containers. The live simulation needs kernel SCTP, `/dev/net/tun` and
permission to create a TUN interface inside a disposable network namespace.
The host needs Git, Python 3.10+ and the Rust toolchain with the ARM64 musl
standard library. The runner uses local images with `--pull=never`.

```sh
rustup target add aarch64-unknown-linux-musl
docker build -f profiles/ran-5g/Dockerfile.ran-zmq-uhd-arm64 \
  -t spiral-ran-arm64:ocudu-dd68007 .
docker pull gradiant/open5gs:2.7.2
docker pull mongo:7
```

Skip the Docker build if the RAN image already contains `gnb`, `srsue`,
`python3`, `ip` and `ping`. The recorded IQ check only requires the RAN
image. The build script checks out a fixed upstream commit in a temporary
directory. To use an existing local Git clone set `NRWAVE_SOURCE` to its
directory. Cargo runs with the upstream lockfile and network disabled.
The build produces the unmodified `nr-ue` and `iq-test` first. It then applies
the [mobility patch](mobility/move.patch) to the private checkout, runs the
host library and recorded-cell tests, and builds the separate `nr-move` lab
binary. This step needs a host Rust linker and loopback sockets. The patch
is described in the [integration report](../../docs/NRWAVE-INTEGRATION.md).
See [upstream licensing and third-party notices](https://github.com/HeroesLament/newmodem/blob/68d3b533c653906fca58b8353e505f27dad5e092/THIRD_PARTY.md)
before redistributing those artifacts.

## Run

Use a fresh directory for each output. All commands below use the same shell.

```sh
work=$(mktemp -d)
sh profiles/nrwave-lab/build-ue.sh "$work/bin"
python3 tools/run_nrwave_lab.py --build "$work/bin" --offline
python3 tools/run_nrwave_lab.py --build "$work/bin" --out "$work/smoke"
python3 tools/run_nrwave_lab.py --build "$work/bin" --out "$work/series" --trials 30
cat "$work/series/summary/report.md"
```

The first check executes three upstream tests on recorded OCUDU IQ data.
The next two runs repeat that check and use the following radio profiles in
sequence. To select one use `--ue newmodem` or `--ue srsue`.

| UE | Virtual cell | Sample rate | Transport |
| --- | --- | --- | --- |
| newmodem | n53 TDD, 5 MHz, 15 kHz SCS | 7.68 MS/s | Loopback ZeroMQ TCP |
| srsUE | n3 FDD, 10 MHz, 15 kHz SCS | 11.52 MS/s | ZeroMQ IPC in an ephemeral volume |

The [n53 profile](gnb.yaml) constrains PDCCH candidates to aggregation level
8, uses fallback DCI and PUCCH format 0 for short feedback, disables CSI-RS
and caps the MCS for QPSK. The upstream [support matrix](https://github.com/HeroesLament/newmodem/blob/68d3b533c653906fca58b8353e505f27dad5e092/ARE_WE_5G_YET.md)
explains these limits. A shared 11.52 MS/s radio would violate the Rust
receiver's sample-rate constraint.

## What the runner measures

Each profile gets a fresh loopback-only core and temporary MongoDB. The
[public test subscriber](../ran-5g/topology.example.json) uses PLMN 001-01,
TAC 7, SST 1 and DNN `internet`. There is no published port or external
route. Each trial launches a new gNB and UE. The core stays up between
trials of the same profile. Only TUN setup and the isolated reference UE
need NET_ADMIN. The latter also uses NET_RAW for the ping probe.

The runner checks the AMF registration-success counter before and after each
trial. It records an IPv4 assignment separately from registration. The Rust
UE builds its own ICMP packets. The srsUE container has its own network
namespace and must route the gateway through `tun_srsue`, preventing a
local reply from the shared UPF namespace. Both target `10.45.0.1`.

- Attach time is wall time from UE launch to its IPv4 indication. It excludes
  gNB and core startup. Rust CLI event times count simulated slots.
- CPU is total UE process CPU time divided by measured elapsed wall time.
  A fully used core is 100%. Peak RSS is the Linux child-process high-water
  mark in KiB, including any peak during process launch. Core, gNB and
  separate ping processes are excluded.
- A short smoke run requires five replies on every attempt. At 30 or more
  attempts each profile requires at least 95% registration with IPv4 and at
  most 1% probe loss. Attempts without any probes do not demonstrate
  connectivity. A failed threshold returns a nonzero exit status after the
  report is saved.
- The Rust CLI reports a five-ping budget. An early loss or release before
  completion records no confirmed probe count. Different duplex modes, channel
  widths, transports and probe timing limit cross-profile comparisons.

Results are saved as one JSON file per attempt in `trials/` and grouped into
`summary/report.json` and `summary/report.md`. No SIM contents or raw packet
logs go into the report. Rebuild a summary without Docker with
`python3 tools/nrwave_benchmark.py --from-dir "$work/series/trials" --out "$work/recheck"`.
An incomplete series cannot establish the 30-run target.

## Extended checks

Run all virtual scenarios once with the same build. The script creates a
new results directory and prints its location before starting. It runs both
single-UE smoke checks, four two-UE attenuation settings, a two-gNB handover
and a dashboard with the handover and baseline pair traces. It exits on the
first failure and retains completed results.

```sh
sh profiles/nrwave-lab/verify.sh "$work/bin"
```

For the full 60-trial dashboard, supply `"$work/series/trials"` as the input
to [5G Observatory](../../docs/NRWAVE-OBSERVATORY.md). The
[integration report](../../docs/NRWAVE-INTEGRATION.md) separates the
[benchmark](../../docs/NRWAVE-BENCHMARK.md), [multi-UE](../../docs/NRWAVE-MULTIUE.md),
mobility and [ESP32-S3](../../docs/NRWAVE-ESP32.md) results.
