#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build an offline UE dashboard and Prometheus textfile from nrwave lab results."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
    from tools.nrwave_benchmark import MIN_TRIALS, _summarize, validate_trial
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path
    from nrwave_benchmark import MIN_TRIALS, _summarize, validate_trial

TEMPLATE = Path(__file__).resolve().parents[1] / "profiles/nrwave-lab/observatory/dashboard.html"
METRIC_FILE = "nrwave.prom"
# Only known milestones and numeric values may cross the raw trace boundary.
MILESTONES = {
    "Secure": "secure", "Network(Registered)": "registered", "Bearer": "bearer",
    "Released": "released", "Lost": "lost",
}
EVENT_PATTERNS = (
    (r"Network\(Online\(\[\d{1,3}(?:, \d{1,3}){3}\]\)\)", "online"),
    (r"Network\(Refused\(.{1,80}\)\)", "refused"),
    (r"Moving\(\d{1,5}\)", "moving"),
    (r"Moved \{ offset_hz: -?\d+, advance: \d+ \}", "moved"),
)
# Metric suffix, summary key, conversion to base units, description.
GAUGES = (
    ("attempts", "attempts", 1, "Trials in this snapshot"),
    ("registrations", "registered", 1, "Registered trials"),
    ("attachments", "attached", 1, "Registered trials with IPv4"),
    ("attachment_ratio", "attach_pct", 0.01, "Fraction of trials with IPv4"),
    ("probes", "ping_sent", 1, "Confirmed probes sent"),
    ("replies", "ping_received", 1, "Confirmed replies"),
    ("loss_ratio", "ping_loss_pct", 0.01, "Fraction of confirmed probes lost"),
    ("median_attach_seconds", "median_attach_ms", 0.001, "Median wall time to IPv4"),
    ("cpu_cores", "cpu_pct", 0.01, "UE CPU cores weighted by elapsed wall time"),
    ("peak_rss_bytes", "peak_rss_kib", 1024, "Highest observed child process RSS"),
    ("targets_met", "targets_met", 1, "One if the completed series met the lab targets"),
)


def timed_event(ms: int, message: str) -> dict | None:
    match = re.fullmatch(r"ping (\d{1,5}) came back after (\d{1,9}) ms", message)
    if match:
        return {"ms": ms, "event": "reply", "probe": int(match[1]), "rtt_ms": int(match[2])}
    name = MILESTONES.get(message)
    if name is None:
        name = next((key for pattern, key in EVENT_PATTERNS if re.fullmatch(pattern, message)), None)
    return {"ms": ms, "event": name} if name else None


def trace_source(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("Expected a regular trace file")
    source = sanitize_cli_path(path, must_exist=True)
    if not source.is_file() or source.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Expected a regular trace up to 4 MiB")
    return source


def read_trace(path: Path) -> dict:
    """One invocation per file. A relay can print the same observations twice."""
    source = trace_source(path)
    stages = {}
    events = {}
    with source.open(encoding="utf-8") as stream:
        for raw in stream:
            line = raw.strip()
            if match := re.fullmatch(r"(SIB1|connected) after (\d{1,9}) ms", line):
                key, value = match[1].lower() + "_ms", int(match[2])
                if stages.setdefault(key, value) != value:
                    raise ValueError("Expected one UE invocation per trace")
            elif match := re.fullmatch(r"(\d{1,9}) ms +(.{1,160})", line):
                if item := timed_event(int(match[1]), match[2]):
                    # Prefer the final, full replay's ordering for events at the same slot.
                    key = tuple(item.values())
                    events.pop(key, None)
                    events[key] = item
    if not stages and not events:
        raise ValueError("No recognized newmodem events")
    if len(events) > 2048:
        raise ValueError("Too many trace events")
    return {**stages, "events": sorted(events.values(), key=lambda e: e["ms"])}


def collect(source: Path, traces: list[Path]) -> dict:
    root = sanitize_cli_path(source, must_exist=True)
    groups = defaultdict(list)
    # Runner filenames use three-digit padding, with 1000 also permitted.
    for file in sorted(root.glob("*.json"), key=lambda p: (len(p.name), p.name)):
        if file.is_symlink() or not file.is_file():
            raise ValueError("Expected a regular trial file")
        row = json.loads(ensure_child_path(root, file.name).read_text(encoding="utf-8"))
        validate_trial(row)
        groups[row["ue"], row["profile"]].append(row)
    if not groups:
        raise ValueError("No JSON trials found")
    if len({path.resolve() for path in traces}) != len(traces):
        raise ValueError("Duplicate trace path")
    return {
        "groups": [{**_summarize(rows), "trials": rows} for _, rows in sorted(groups.items())],
        "traces": [read_trace(path) for path in traces],
        "min_trials": MIN_TRIALS,
    }


def prometheus(report: dict) -> str:
    lines = []

    def gauge(suffix, description, samples):
        if not samples:
            return
        name = "spiral_nrwave_" + suffix
        lines.extend((f"# HELP {name} {description}.", f"# TYPE {name} gauge"))
        lines.extend(f"{name}{labels} {value:.15g}" for labels, value in samples)

    for suffix, key, scale, description in GAUGES:
        samples = []
        for group in report["groups"]:
            if group[key] is None or (key == "targets_met" and group["attempts"] < MIN_TRIALS):
                continue
            labels = f'{{ue="{group["ue"]}",profile="{group["profile"]}"}}'
            samples.append((labels, group[key] * scale))
        gauge(suffix, description, samples)
    traces = report["traces"]
    gauge("traces", "Separate newmodem input traces", [("", len(traces))])
    counts = Counter()
    for trace in traces:
        counts.update(key[:-3] for key in ("sib1_ms", "connected_ms") if key in trace)
        counts.update(e["event"] for e in trace["events"])
    gauge("trace_events", "Deduplicated observations in separate newmodem traces",
          [(f'{{event="{event}"}}', n) for event, n in sorted(counts.items())])
    gauge("trace_stage_seconds", "Median simulated duration of each pre-session stage",
          [(f'{{stage="{key[:-3]}"}}', median(t[key] for t in traces if key in t) / 1000)
           for key in ("sib1_ms", "connected_ms") if any(key in t for t in traces)])
    offsets = defaultdict(list)
    for trace in traces:
        for item in trace["events"]:
            offsets[item["event"]].append(item["ms"])
    gauge("trace_offset_seconds", "Median simulated event offset since connection",
          [(f'{{event="{key}"}}', median(values) / 1000) for key, values in sorted(offsets.items())])
    return "\n".join(lines) + "\n"


def publish(directory: Path, text: str) -> None:
    """A collector must never see a partially written .prom file."""
    root = sanitize_cli_path(directory, must_exist=True)
    target = root / METRIC_FILE
    if target.is_symlink():
        raise ValueError("Collector destination cannot be a symlink")
    with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(text)
            tmp.close()
            path.chmod(0o644)
            os.replace(path, target)
        finally:
            path.unlink(missing_ok=True)


def dashboard(data: str) -> str:
    """Allow exactly the trusted template code. Trial data never enters the hash allowlist."""
    html = TEMPLATE.read_text(encoding="utf-8")
    for tag in ("script", "style"):
        opening = f"<{tag}>"
        directive = f"{tag}-src 'none'"
        if html.count(opening) != 1 or html.count(directive) != 1:
            raise ValueError("Unexpected dashboard template structure")
        body, closing, _ = html.partition(opening)[2].partition(f"</{tag}>")
        if not body or not closing:
            raise ValueError("Missing dashboard asset")
        digest = hashlib.sha256(body.encode("utf-8")).digest()
        token = base64.b64encode(digest).decode("ascii")
        html = html.replace(directive, f"{tag}-src 'sha256-{token}'")
    return html.replace("/*REPORT*/", data)


def generate(source: Path, output: Path, traces: list[Path], collector: Path | None = None) -> None:
    report = collect(source, traces)
    data = json.dumps(report, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    html = dashboard(data)
    metrics = prometheus(report)
    out = sanitize_cli_path(output)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, content in (("index.html", html), ("report.json", data + "\n"), (METRIC_FILE, metrics)):
        ensure_child_path(out, name).write_text(content, encoding="utf-8")
    if collector is not None:
        publish(collector, metrics)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-dir", required=True, type=Path, help="Directory of trial JSON files")
    parser.add_argument("--out", required=True, type=Path, help="New dashboard directory")
    parser.add_argument("--trace", action="append", type=Path, default=[], help="One newmodem run, repeatable")
    parser.add_argument("--collector-dir", type=Path, help="Also replace nrwave.prom in this existing directory")
    args = parser.parse_args(argv)
    try:
        generate(args.from_dir, args.out, args.trace, args.collector_dir)
    except (ValueError, OSError, OverflowError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
