<!-- SPDX-License-Identifier: GPL-2.0-only -->
# SpiralGalaxy 5G UE lab

The 2026-12-27 runs used recorded IQ data and virtual n53 and n3 cells.
The Galaxy S20 Ultra ran a software UE over a USB link to the Mac. The
other live simulations ran in ARM64 Linux containers on the Mac.
No run used a carrier network, a physical SIM or an RF transmitter.

| Check | Observed result | Scope |
| --- | --- | --- |
| [Recorded IQ and ARM64 build](../profiles/nrwave-lab/README.md) | 3/3 tests on ARM64 Linux and 3/3 on the S20 Ultra | Cell search, master information block and SIB1 |
| [Two UE profiles](NRWAVE-BENCHMARK.md) | 60/60 registrations with IPv4, 299/300 replies | 30 attempts for each implementation, with different radio profiles |
| [5G Observatory](NRWAVE-OBSERVATORY.md) | 60 benchmark rows and 32 separate traces | Interactive offline dashboard and Prometheus snapshot |
| [Concurrent UEs](NRWAVE-MULTIUE.md) | 12/12 pairs on one cell, 24/24 sessions and 120/120 replies | Three trials per attenuation setting at 0, 3, 6 and 12 dB |
| [Inter-gNB handover](#inter-gnb-handover) | 5/5 moves retained the address, 285/285 replies | One UE, two independent simulated n53 gNBs and a fresh Open5GS core per run |
| [S20 Ultra telemetry](#s20-ultra-telemetry) | 3/3 additional sessions, 15/15 replies | Short USB runs, 12 CPU thermal zones and one battery sensor |
| [ESP32-S3](NRWAVE-ESP32.md) | 3/3 host tests, then 10/10 cell searches and 10/10 SIB1 checks on the board | Physical RAM replay on 2026-12-28 with recorded IQ. No RF or flash writes |

## Reproduce the virtual checks

Follow the [lab prerequisites](../profiles/nrwave-lab/README.md) and use a
trusted local Docker host with SCTP and TUN support. The scripts use the
pinned newmodem revision and the same RAN and core images as the original
[benchmark](NRWAVE-BENCHMARK.md#build-and-runtime).

```sh
work=$(mktemp -d)
sh profiles/nrwave-lab/build-ue.sh "$work/bin"
sh profiles/nrwave-lab/verify.sh "$work/bin"
```

The second command runs a smoke suite. It prints the output directory and
stops on failure. The benchmark and repeated measurement series in the table
are separate from this smoke suite. The offline CI job builds the ARM64
programs, tests the host library and recorded cells, then replays the small
block format on the host. The Docker lab and hardware checks are local.

For the dashboard measurement we supplied five handover traces, three
phone traces and 24 paired UE traces. The 420 replies in the timeline are
independent of the 299 benchmark replies. An isolated Prometheus 3.5.0
scraped node_exporter 1.9.1 with the textfile collector on loopback.
The scrape succeeded with zero textfile errors. The PromQL sums for
`spiral_nrwave_attempts` and `spiral_nrwave_replies` were 60 and 299.
The phone's services and collector settings were unchanged.

## Inter-gNB handover

```sh
python3 tools/nrwave_handover.py --build "$work/bin" --out "$work/move"
cat "$work/move/handover.json"
```

The [runner](../tools/nrwave_handover.py) derives two 5 MHz TDD cells from
the measured n53 profile. Both share the isolated core network namespace
and use separate ZeroMQ endpoints. The cells have PCI 1 and 2, gNB IDs 411
and 412, and a 22-bit gNB ID field. The test subscriber uses PLMN 00101 and
TAC 7. The upstream simulator mixes the second downlink at 0.25 amplitude.
After 1,000 online slots it swaps the relative strengths and asks the source
gNB to start an N2 handover over its loopback control socket. This tests a
commanded move. It does not evaluate autonomous measurement triggers.

To pass, the AMF must count one successful registration. The source must
send HandoverRequired and receive HandoverCommand. The target must receive
HandoverRequest, send HandoverRequestAcknowledge and send HandoverNotify.
The UE must report Moving and Moved, finish on PCI 2 with its original IP
and receive replies to probes sent on each side of the move. The CLI fails
on missing replies. The report preserves counts and normalized events in
`handover.json` and `ue.log`. Raw gNB logs stay in temporary containers.

| Run | Trigger slot | Arrival slot | Native samples advanced | First reply to a target probe, slot | Replies |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 1204 | 1218 | 16,372 | 1344 | 57/57 |
| 2 | 1204 | 1215 | 8,688 | 1341 | 57/57 |
| 3 | 1207 | 1219 | 8,692 | 1345 | 57/57 |
| 4 | 1204 | 1215 | 8,688 | 1341 | 57/57 |
| 5 | 1204 | 1217 | 24,052 | 1343 | 57/57 |

Each run had nine replies before the trigger, one reply to a probe in flight
and 47 replies to probes sent on the target. The UE records simulated slot
indices, starting at connection. They exclude time spent inside the call
that reacquires the target and cannot establish real-world handover latency.

During setup the single-gNB two-cell configuration stalled waiting for IQ.
With two independent gNBs an intermittent overlap remained at both 1,000
and 1,050 online slots. In one instrumented failure the target scan covered
samples 15,576,132 through 15,583,811 while a queued source uplink began at
15,582,724. The [lab patch](../profiles/nrwave-lab/mobility/move.patch)
advances the simulated radio through the end of its queued transmissions
before scanning. The sample count includes waiting time. The original
half-duplex overlap checks remain active. Only the mobility binary uses
the patch. The table covers five consecutive runs with this change and
the original 1,000-slot trigger.

## S20 Ultra telemetry

The [sampling wrapper](../profiles/nrwave-lab/sample-phone.sh) ran in a
private tmpfs directory with the unpatched ARM64 UE and a synthetic test
card. It requires the same temporary USB forwarding arrangement as the
[separate phone check](NRWAVE-BENCHMARK.md#separate-galaxy-s20-ultra-check).
The virtual lab runner does not access a phone. The phone's temporary
directory was removed once the three trials finished.

| Run | SSH command, seconds | Hottest CPU zone before / peak / after, °C | Battery, °C | Largest sampled VmHWM, KiB |
| --- | ---: | --- | ---: | ---: |
| 1 | 22.29 | 36.4 / 37.2 / 36.4 | 35.0 | 1,544 |
| 2 | 23.33 | 36.4 / 38.0 / 36.4 | 35.0 | 1,480 |
| 3 | 24.34 | 36.8 / 38.4 / 36.0 | 35.0 | 1,548 |

Each SAMPLE line contains uptime in seconds, the maximum across 12 CPU
zones and the battery temperature in millidegrees Celsius, followed by the
UE process high-water mark in KiB. Zero denotes unavailable memory data.
The wrapper samples about once per second. SSH elapsed time includes
forwarding setup and polling. These short runs cannot establish sustained
thermal behavior, energy use or a comparison with Docker child-process RSS.
