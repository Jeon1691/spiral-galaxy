<!-- SPDX-License-Identifier: GPL-2.0-only -->
# Two Rust UEs on one n53 cell

The [nrwave lab](../profiles/nrwave-lab/README.md) can run two native
`newmodem` processes concurrently on one OCUDU cell and one Open5GS core.
Both UEs exchange IQ samples with the same scheduler. The whole test runs
inside a disposable Linux network namespace with loopback and the UPF TUN.
It uses the two synthetic subscriber identities in the local test PLMN.

## Run the sweep

Use the lab's ARM64 Docker prerequisites and `build-ue.sh` output. Run from
the repository root with a new output directory per attempt.

```sh
for attempt in 1 2 3; do
  for loss in 0 3 6 12; do
    python3 tools/nrwave_multiue.py --build "$work/bin" \
      --second-loss-db "$loss" --out "$work/pair-$loss-$attempt" || exit 1
  done
done
```

Each command starts a fresh core. It adds a second subscriber with a distinct
identity and the same published lab test vector. Test SIM files exist only
in the UE container's temporary filesystem. Neither UE receives a TUN
device or Linux network capabilities. Each Rust process constructs its own
ICMP probes to the UPF gateway at `10.45.0.1`.

The [IQ bridge](../profiles/nrwave-lab/multiue/pair.py) uses the RAN image's
`libzmq.so.5` via Python's standard library. Plain REQ messages work with
the pinned Rust radio, which replies without a correlation identifier. One
thread distributes downlink samples to both UEs. The other sums matching
complex-float uplink samples. Bursts vary in length, so the bridge keeps
unconsumed samples for the next request. A UE that exits contributes silence.

UE 1 receives the original stream. UE 2 receives silence for the first
100 simulated milliseconds in every run. The bridge scales both directions
of UE 2 by `10 ** (-loss_db / 20)`. This models a fixed amplitude ratio.
There is no added noise, fading, independent clock drift or RF equipment.
Receiver gain control can compensate for attenuation. This test cannot
estimate real coverage or sensitivity.

## Reading the result

A successful `multiue.json` requires all of the following.

- Both UEs report PCI 1, registration and IPv4 assignment without release.
- The AMF initial-registration success counter increases by exactly two.
- The SMF log independently maps each test subscriber to the address its
  UE reported. The two addresses must differ. Assignment order can vary.
- Each UE reports exactly one reply for each probe ID 0 through 4,
  a five-reply summary and a zero exit status.
- The wall-time intervals from IPv4 indication to the last reply overlap.
  The report records the earlier last reply minus the later IPv4 indication
  as `overlap_ms`. Times are measured when the reader receives each line.

Successful CLI execution returns zero. A completed pair which misses a
check preserves its report and exits nonzero. A startup or bridge failure
can stop before the report is created. The test bounds the exchange at 35
seconds and disposes of its containers on normal exit, failure or interrupt.

The filtered `ue-1.log` and `ue-2.log` files contain simulated slot timing.
View these alongside an existing single-UE benchmark in the
[observatory](NRWAVE-OBSERVATORY.md). The separate pair results do not
enter the single-UE benchmark totals.

```sh
python3 tools/nrwave_observatory.py --from-dir "$work/series/trials" \
  --trace "$work/pair-12-1/ue-1.log" --trace "$work/pair-12-1/ue-2.log" \
  --out "$work/pair-dashboard"
```

## ARM64 measurements, 2026-12-27

Three sweeps in the [benchmark container environment](NRWAVE-BENCHMARK.md)
used the same pinned Rust binary and the four path-loss settings in order.
The [12 pair reports](../profiles/nrwave-lab/multiue/measurements-20261227.csv)
record wall times for each UE and the number of distinct replies. The two
synthetic subscriber identities were reused in a fresh core on each run.

| UE 2 attenuation | Pairs passed | Registered with IPv4 | Replies | Observed overlap |
| --- | ---: | ---: | ---: | ---: |
| 0 dB | 3/3 | 6/6 | 30/30 | 466–706 ms |
| 3 dB | 3/3 | 6/6 | 30/30 | 634–740 ms |
| 6 dB | 3/3 | 6/6 | 30/30 | 515–615 ms |
| 12 dB | 3/3 | 6/6 | 30/30 | 564–626 ms |

These are Docker results. Three runs per setting do not establish a
performance trend. Scaling samples in Python also adds work to the bridge.
Development runs are outside this series. Two early attempts timed out
when the prototype treated all OCUDU bursts as exactly one millisecond.
