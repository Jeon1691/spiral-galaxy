<!-- SPDX-License-Identifier: GPL-2.0-only -->
# 5G Observatory

Inspect an [nrwave lab](../profiles/nrwave-lab/README.md) series in a local
browser and export a snapshot for Prometheus. The tool needs Python 3.10+
and the standard library. It reads existing results without starting a radio,
container, server or device connection.

## Build the report

Run from the repository root. Use the lab's work directory and choose a new
output directory each time.

```sh
python3 tools/nrwave_observatory.py \
  --from-dir "$work/series/trials" --out "$work/observatory"
```

Open `$work/observatory/index.html` locally. The chart uses embedded data and
has no external dependencies. Switch UE profiles, then select a trial by mouse
or keyboard for registration, IPv4, ICMP and resource details. When present,
the first error or missed probe is selected automatically. `report.json`
contains the same series and event data. Trial numbers are positions within
each profile using the runner's numbered filenames. Keep each series in one
directory.

Each group uses the [benchmark](../tools/nrwave_benchmark.py) calculation.
Wall times run from UE launch to IPv4 assignment. The chart rescales when
switching profiles. Radio and scheduling differences matter when interpreting
the [ARM64 results](NRWAVE-BENCHMARK.md).

## Add optional CLI traces

The benchmark JSON lacks per-event timestamps. To inspect protocol progress,
add a separate standard-output capture from the pinned newmodem CLI for each
invocation. Use one file per run, in the desired display order. Do not combine
multiple runs in one file.

```sh
python3 tools/nrwave_observatory.py \
  --from-dir "$work/series/trials" --out "$work/with-traces" \
  --trace "$work/ue-1.log" --trace "$work/ue-2.log"
```

The trace selector is independent of the benchmark profile. Traces never
change the benchmark counts or its pass criteria. The parser accepts only
known events and numeric measurements. It omits input paths, addresses,
subscriber values, unknown lines and packet contents. Keep raw logs private.
Each trace is limited to 4 MiB and 2,048 distinct timed observations.

- The first duration runs from cell search through SIB1. The connection
  duration starts after camping. Neither duration isolates MIB decoding.
- Timed markers count simulated 1 ms slots from the start of the connected
  session. Equal offsets share a slot. The sequence can include security
  activation, registration, a bearer, IPv4, replies, handover and release.
  Reply round trips use that same simulated clock.
- Identical observations repeated by a relay are counted once per capture.
  A printed five-probe budget alone contributes zero reply events. Missing
  data stays unavailable. These markers alone cannot confirm an AMF counter
  increment or prove uninterrupted service through a handover.

## Collect the snapshot with Prometheus

The report includes `nrwave.prom` in Prometheus text exposition format.
For collection by [node exporter](../profiles/server/README.md), verify
that its effective arguments include `--collector.textfile` and
`--collector.textfile.directory=/var/lib/prometheus/node-exporter`.
An exporter with `--collector.disable-defaults` requires explicit activation.
Use the configured directory, grant the exporting user write access, and
allow that exact directory through the CLI path guard for this command.

```sh
SPIRAL_ALLOWED_ROOTS=/var/lib/prometheus/node-exporter \
python3 tools/nrwave_observatory.py \
  --from-dir "$work/series/trials" --out "$work/for-collector" \
  --collector-dir /var/lib/prometheus/node-exporter
```

The collector option replaces only `nrwave.prom` via an atomic rename. The
directory must already exist. The file is readable by the exporter and
contains aggregate gauges with fixed labels. A scrape returns the last
published snapshot until a subsequent run replaces it. Check freshness with
`node_textfile_mtime_seconds` when available. The command leaves existing
exporter traffic, credentials and configuration untouched.

| PromQL | Interpretation |
| --- | --- |
| `100 * spiral_nrwave_attachment_ratio` | Percentage of trials registered with IPv4, by UE and profile |
| `100 * spiral_nrwave_loss_ratio` | Percentage of confirmed probes without replies |
| `spiral_nrwave_median_attach_seconds` | Median wall time to IPv4 |
| `spiral_nrwave_cpu_cores` | Weighted UE CPU, one fully occupied core equals 1 |
| `spiral_nrwave_peak_rss_bytes / 1048576` | Peak child process RSS in MiB |
| `spiral_nrwave_targets_met` | 1 for pass or 0 for fail, absent below 30 trials |
| `spiral_nrwave_trace_events{event="reply"}` | Distinct reply observations across supplied traces |
| `spiral_nrwave_trace_stage_seconds{stage="sib1"}` | Median simulated camping duration |
| `spiral_nrwave_trace_offset_seconds{event="registered"}` | Median simulated registration offset since connection |

Trace measurements aggregate only the optional captures. All measurements
with no samples are omitted from the textfile. The gauges reflect the
selected batch and should be queried directly without a rate function.
