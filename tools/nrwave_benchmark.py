#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Summarize isolated ZeroMQ UE trials, keeping each UE and radio profile separate."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path

FIELDS = {
    "ue", "profile", "registered", "ip_assigned", "ping_sent", "ping_received",
    "elapsed_ms", "cpu_ms", "peak_rss_kib", "attach_ms", "error",
}
ERRORS = (
    None, "setup", "gnb", "radio", "sib1", "connect", "registration",
    "ip", "ping", "timeout", "exit", "unsupported", "other",
)
MIN_TRIALS = 30
MIN_ATTACH_PCT = 95
MAX_LOSS_PCT = 1


def _check_measurements(row: dict) -> None:
    for field in ("elapsed_ms", "cpu_ms", "attach_ms"):
        value = row[field]
        if value is None and field != "elapsed_ms":
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid {field}")
    if row["elapsed_ms"] == 0:
        raise ValueError("Elapsed time must be positive")
    rss = row["peak_rss_kib"]
    if rss is not None and (type(rss) is not int or rss < 0):
        raise ValueError("Invalid peak RSS")


def validate_trial(row: dict) -> None:
    if not isinstance(row, dict) or row.keys() != FIELDS:
        raise ValueError("Expected one trial object with the documented fields")
    if row["ue"] not in ("newmodem", "srsue") or row["profile"] not in ("n53-tdd", "n3-fdd"):
        raise ValueError("Unknown UE or profile")
    if row["error"] not in ERRORS:
        raise ValueError("Unknown trial error code")
    if not all(isinstance(row[k], bool) for k in ("registered", "ip_assigned")):
        raise ValueError("Expected Boolean registration and IP flags")
    if row["ip_assigned"] and not row["registered"]:
        raise ValueError("IP assignment requires registration")
    sent, received = row["ping_sent"], row["ping_received"]
    if type(sent) is not int or type(received) is not int or not 0 <= received <= sent:
        raise ValueError("Invalid ping counts")
    if sent and not row["ip_assigned"]:
        raise ValueError("Ping requires an assigned IP")
    _check_measurements(row)


def _summarize(trials: list[dict]) -> dict:
    count = len(trials)
    registered = sum(r["registered"] for r in trials)
    attached = [r for r in trials if r["ip_assigned"]]
    times = [r["attach_ms"] for r in attached if r["attach_ms"] is not None]
    cpu = [r for r in trials if r["cpu_ms"] is not None]
    rss = [r["peak_rss_kib"] for r in trials if r["peak_rss_kib"] is not None]
    sent = sum(r["ping_sent"] for r in trials)
    received = sum(r["ping_received"] for r in trials)
    probed = sum(r["ping_sent"] > 0 for r in trials)
    # Compare integer counts before rounding. Missing probes cannot satisfy a loss target.
    targets_met = (
        count >= MIN_TRIALS
        and 100 * len(attached) >= MIN_ATTACH_PCT * count
        and probed == len(attached)
        and 100 * (sent - received) <= MAX_LOSS_PCT * sent
    )
    return {
        "ue": trials[0]["ue"], "profile": trials[0]["profile"], "attempts": count,
        "registered": registered, "registration_pct": 100 * registered / count,
        "attached": len(attached), "attach_pct": 100 * len(attached) / count,
        "ping_sent": sent, "ping_received": received, "probed_attempts": probed,
        "ping_loss_pct": 100 * (sent - received) / sent if sent else None,
        "median_attach_ms": median(times) if times else None, "attach_samples": len(times),
        "cpu_pct": 100 * sum(r["cpu_ms"] for r in cpu) / sum(r["elapsed_ms"] for r in cpu) if cpu else None,
        "cpu_samples": len(cpu), "peak_rss_kib": max(rss, default=None), "rss_samples": len(rss),
        "errors": dict(Counter(r["error"] for r in trials if r["error"])),
        "targets_met": targets_met,
    }


def _display(value: float | None) -> str:
    return "unknown" if value is None else f"{value:.2f}"


def _markdown(groups: list[dict]) -> str:
    lines = [
        "# ZeroMQ UE benchmark", "",
        "Compare runs within the same radio profile. CPU uses 100% per core, weighted by elapsed time.",
        f"Targets require at least {MIN_TRIALS} trials, {MIN_ATTACH_PCT}% registered with IP, "
        f"and at most {MAX_LOSS_PCT}% loss with probes on every attached trial.", "",
        "| UE | Profile | Trials | Registered % | With IP % | Replies/sent | Loss % | "
        "Median attach ms | CPU % | Peak RSS KiB | Targets met |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for g in groups:
        lines.append(
            f"| {g['ue']} | {g['profile']} | {g['attempts']} | {g['registration_pct']:.2f} "
            f"| {g['attach_pct']:.2f} | {g['ping_received']}/{g['ping_sent']} | {_display(g['ping_loss_pct'])} "
            f"| {_display(g['median_attach_ms'])} | {_display(g['cpu_pct'])} "
            f"| {_display(g['peak_rss_kib'])} | {g['targets_met']} |"
        )
    return "\n".join(lines) + "\n"


def analyze_directory(from_dir: Path, out: Path) -> dict:
    source = sanitize_cli_path(from_dir, must_exist=True)
    output = sanitize_cli_path(out)
    groups = defaultdict(list)
    for path in sorted(source.glob("*.json")):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular trial file")
        row = json.loads(ensure_child_path(source, path.name).read_text(encoding="utf-8"))
        validate_trial(row)
        groups[row["ue"], row["profile"]].append(row)
    if not groups:
        raise ValueError("No JSON trials found")
    summaries = [_summarize(groups[k]) for k in sorted(groups)]
    report = {"groups": summaries}
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    ensure_child_path(output, "report.json").write_text(payload, encoding="utf-8")
    ensure_child_path(output, "report.md").write_text(_markdown(summaries), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-dir", type=Path, required=True, help="One JSON file per attempt")
    parser.add_argument("--out", type=Path, required=True, help="New directory for report.json and report.md")
    args = parser.parse_args(argv)
    try:
        report = analyze_directory(args.from_dir, args.out)
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(_markdown(report["groups"]), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
