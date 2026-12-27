#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Passive Phone Baseband RX Observer & Commercial 5G/LTE Cell Signal Analyzer.

Strictly read-only (zero RF transmission, zero device mutation). Parses Android
`dumpsys telephony.registry` and `logcat -b radio` snapshots captured via ADB
(or offline capture directories) to analyze:
  - Serving and neighbor 5G NR / LTE cells (PCI, TAC, NCI/CI, ARFCN/EARFCN)
  - 3GPP TS 38.104 NR-ARFCN & TS 36.101 E-ARFCN to MHz frequency & band mapping
  - Carrier / PLMN identification (KR SKT/KT/LGU+, ITU-T test PLMNs 001-01/999-xx)
  - 5G SA vs 5G NSA (EN-DC) vs LTE deployment mode detection
  - RSRP / RSRQ / SINR RF link quality grading & Timing Advance distance bound
  - Radio baseband timeline (RRC/NAS/EN-DC/handover/paging/reject causes)
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path

SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

PLMN_DIRECTORY: dict[tuple[str, str], str] = {
    ("001", "01"): "ITU-T Test Network (Lab)",
    ("999", "01"): "ITU-T Private/Test Network",
    ("999", "70"): "ITU-T Private/Test Network",
    ("450", "05"): "SK Telecom (KR)",
    ("450", "06"): "LG U+ (KR)",
    ("450", "08"): "KT (KR)",
    ("450", "11"): "SK Telecom (KR)",
    ("310", "260"): "T-Mobile (US)",
    ("310", "410"): "AT&T (US)",
    ("311", "480"): "Verizon (US)",
    ("440", "10"): "NTT DOCOMO (JP)",
    ("440", "20"): "SoftBank (JP)",
    ("440", "51"): "KDDI au (JP)",
}

# (band_name, dl_earfcn_low, dl_earfcn_high, f_dl_low_mhz) per 3GPP TS 36.101
LTE_DL_BANDS: tuple[tuple[str, int, int, float], ...] = (
    ("B1", 0, 599, 2110.0),
    ("B2", 600, 1199, 1930.0),
    ("B3", 1200, 1949, 1805.0),
    ("B5", 2400, 2649, 869.0),
    ("B7", 2750, 3449, 2620.0),
    ("B8", 3450, 3799, 925.0),
    ("B20", 6150, 6449, 791.0),
    ("B28", 9210, 9659, 758.0),
    ("B38", 37750, 38249, 2570.0),
    ("B40", 38650, 39649, 2300.0),
    ("B41", 39650, 41589, 2496.0),
    ("B66", 66436, 67335, 2110.0),
)

# Approximate DL MHz ranges for common 5G NR bands per 3GPP TS 38.104
NR_DL_BANDS: tuple[tuple[str, float, float], ...] = (
    ("n28", 758.0, 803.0),
    ("n5", 869.0, 894.0),
    ("n8", 925.0, 960.0),
    ("n3", 1805.0, 1880.0),
    ("n1", 2110.0, 2170.0),
    ("n41", 2496.0, 2690.0),
    ("n7", 2620.0, 2690.0),
    ("n78", 3300.0, 3800.0),
    ("n77", 3300.0, 4200.0),
    ("n79", 4400.0, 5000.0),
    ("n258", 24250.0, 27500.0),
    ("n257", 26500.0, 29500.0),
)

UNAVAILABLE_INT = 2147483647


def nr_arfcn_to_mhz(nrarfcn: int) -> float | None:
    """Convert 3GPP TS 38.104 NR-ARFCN to center frequency in MHz."""
    if nrarfcn < 0 or nrarfcn > 3279165:
        return None
    if nrarfcn <= 599999:
        return round(0.005 * nrarfcn, 3)
    if nrarfcn <= 2016666:
        return round(3000.0 + 0.015 * (nrarfcn - 600000), 3)
    return round(24250.08 + 0.060 * (nrarfcn - 2016667), 3)


def infer_nr_band(freq_mhz: float | None, explicit_bands: list[int] | None = None) -> str:
    """Resolve 5G NR band label from explicit Android bands list or frequency."""
    if explicit_bands:
        return f"n{explicit_bands[0]}"
    if freq_mhz is None:
        return "unknown"
    for band, lo, hi in NR_DL_BANDS:
        if lo <= freq_mhz <= hi:
            return band
    return "unknown"


def earfcn_to_band_mhz(earfcn: int) -> tuple[str, float | None]:
    """Convert 3GPP TS 36.101 DL E-ARFCN to (band, frequency_mhz)."""
    if earfcn < 0 or earfcn == UNAVAILABLE_INT:
        return ("unknown", None)
    for band, low, high, f_low in LTE_DL_BANDS:
        if low <= earfcn <= high:
            return (band, round(f_low + 0.1 * (earfcn - low), 2))
    return ("unknown", None)


def lookup_plmn(mcc: str | None, mnc: str | None) -> str:
    """Identify carrier / lab network name from MCC and MNC."""
    if not mcc or not mnc:
        return "unknown"
    return PLMN_DIRECTORY.get((mcc, mnc), f"PLMN {mcc}-{mnc}")


def grade_rf_quality(rsrp: int | None, sinr: int | None = None) -> str:
    """Grade cellular RF link quality from RSRP (dBm) and optional SINR (dB)."""
    if rsrp is None or rsrp == UNAVAILABLE_INT or rsrp > 0:
        return "unknown"
    if rsrp >= -80 and (sinr is None or sinr >= 15):
        return "excellent"
    if rsrp >= -95 and (sinr is None or sinr >= 5):
        return "good"
    if rsrp >= -108:
        return "fair"
    return "cell-edge"


def _extract_int(block: str, key: str) -> int | None:
    m = re.search(rf"\b{re.escape(key)}\s*=\s*(-?\d+)", block)
    if not m:
        return None
    val = int(m.group(1))
    return None if val == UNAVAILABLE_INT else val


def _extract_str(block: str, key: str) -> str | None:
    m = re.search(rf"\b{re.escape(key)}\s*=\s*([A-Za-z0-9_.-]+)", block)
    return m.group(1) if m else None


def _extract_int_list(block: str, key: str) -> list[int]:
    m = re.search(rf"\b{re.escape(key)}\s*=\s*\[([^\]]*)\]", block)
    if not m:
        return []
    return [int(tok) for tok in re.findall(r"\d+", m.group(1))]


def parse_telephony_registry(text: str) -> dict[str, Any]:
    """Parse Android `dumpsys telephony.registry` output into structured RF telemetry."""
    nr_cells: list[dict[str, Any]] = []
    lte_cells: list[dict[str, Any]] = []

    # Match CellInfoNr blocks across Android 11-16 formats
    for m in re.finditer(r"CellInfoNr:\s*\{([^\n]+)\}", text):
        blk = m.group(1)
        registered = "mRegistered=YES" in blk or "mRegistered=true" in blk
        mcc = _extract_str(blk, "mMcc")
        mnc = _extract_str(blk, "mMnc")
        nrarfcn = _extract_int(blk, "mNrarfcn")
        freq_mhz = nr_arfcn_to_mhz(nrarfcn) if nrarfcn is not None else None
        bands = _extract_int_list(blk, "mBands")
        ss_rsrp = _extract_int(blk, "ssRsrp")
        ss_rsrq = _extract_int(blk, "ssRsrq")
        ss_sinr = _extract_int(blk, "ssSinr")
        nr_cells.append(
            {
                "rat": "NR",
                "registered": registered,
                "mcc": mcc,
                "mnc": mnc,
                "operator": lookup_plmn(mcc, mnc),
                "pci": _extract_int(blk, "mPci"),
                "tac": _extract_int(blk, "mTac"),
                "nci": _extract_int(blk, "mNci"),
                "nrarfcn": nrarfcn,
                "freq_mhz": freq_mhz,
                "band": infer_nr_band(freq_mhz, bands),
                "ss_rsrp_dbm": ss_rsrp,
                "ss_rsrq_db": ss_rsrq,
                "ss_sinr_db": ss_sinr,
                "rf_grade": grade_rf_quality(ss_rsrp, ss_sinr),
            }
        )

    for m in re.finditer(r"CellInfoLte:\s*\{([^\n]+)\}", text):
        blk = m.group(1)
        registered = "mRegistered=YES" in blk or "mRegistered=true" in blk
        mcc = _extract_str(blk, "mMcc")
        mnc = _extract_str(blk, "mMnc")
        earfcn = _extract_int(blk, "mEarfcn")
        band, freq_mhz = earfcn_to_band_mhz(earfcn) if earfcn is not None else ("unknown", None)
        rsrp = _extract_int(blk, "rsrp")
        rsrq = _extract_int(blk, "rsrq")
        rssnr = _extract_int(blk, "rssnr")
        ta = _extract_int(blk, "ta")
        dist_m = round(ta * 78.12, 1) if (ta is not None and 0 <= ta <= 1282) else None
        lte_cells.append(
            {
                "rat": "LTE",
                "registered": registered,
                "mcc": mcc,
                "mnc": mnc,
                "operator": lookup_plmn(mcc, mnc),
                "pci": _extract_int(blk, "mPci"),
                "tac": _extract_int(blk, "mTac"),
                "ci": _extract_int(blk, "mCi"),
                "earfcn": earfcn,
                "freq_mhz": freq_mhz,
                "band": band,
                "bandwidth_khz": _extract_int(blk, "mBandwidth"),
                "rsrp_dbm": rsrp,
                "rsrq_db": rsrq,
                "rssnr_db": rssnr,
                "timing_advance": ta,
                "ta_max_distance_m": dist_m,
                "rf_grade": grade_rf_quality(rsrp, rssnr),
            }
        )

    nr_state_m = re.search(r"nrState=([A-Z_]+)", text)
    nr_state = nr_state_m.group(1) if nr_state_m else "NONE"
    endc_m = re.search(r"isEndcAvailable=(true|false)", text)
    endc_avail = (endc_m.group(1) == "true") if endc_m else False
    net_type_m = re.search(r"getRilDataRadioTechnology=\d+\(([^)]+)\)", text)
    data_rat = net_type_m.group(1) if net_type_m else "UNKNOWN"

    reg_nr = [c for c in nr_cells if c["registered"]]
    reg_lte = [c for c in lte_cells if c["registered"]]

    if reg_nr and not reg_lte and data_rat in ("NR_SA", "NR"):
        deployment_mode = "5G-SA"
    elif reg_lte and (nr_state == "CONNECTED" or reg_nr):
        deployment_mode = "5G-NSA (EN-DC)"
    elif reg_nr:
        deployment_mode = "5G-SA"
    elif reg_lte and endc_avail:
        deployment_mode = "LTE (EN-DC Ready)"
    elif reg_lte:
        deployment_mode = "LTE-Only"
    else:
        deployment_mode = "NO-CELL-OR-UNKNOWN"

    return {
        "deployment_mode": deployment_mode,
        "data_rat": data_rat,
        "nr_state": nr_state,
        "endc_available": endc_avail,
        "serving_nr_cells": reg_nr,
        "neighbor_nr_cells": [c for c in nr_cells if not c["registered"]],
        "serving_lte_cells": reg_lte,
        "neighbor_lte_cells": [c for c in lte_cells if not c["registered"]],
        "total_cells_observed": len(nr_cells) + len(lte_cells),
    }


RADIO_EVENT_RE = re.compile(
    r"(?P<ts>\d\d-\d\d\s+\d\d:\d\d:\d\d\.\d+)\s+\d+\s+\d+\s+[VDIWEF]\s+"
    r"(?P<tag>[^:]+):\s*(?P<msg>.*)"
)
SIGNALING_KEYWORDS = (
    "NR_SA",
    "EN-DC",
    "ENDC",
    "RRC",
    "NAS",
    "HANDOVER",
    "PHYSICAL_CHANNEL_CONFIG",
    "DATA_REGISTRATION_STATE",
    "VOICE_REGISTRATION_STATE",
    "CELL_INFO",
    "REJECT",
    "CAUSE",
    "PAGING",
    "SIB",
    "BARRED",
    "SIGNAL_STRENGTH",
)


def parse_radio_logcat(text: str, max_events: int = 80) -> dict[str, Any]:
    """Extract key cellular signaling & state-transition events from `logcat -b radio`."""
    events: list[dict[str, str]] = []
    counts: dict[str, int] = {}

    for line in text.splitlines():
        m = RADIO_EVENT_RE.match(line)
        if not m:
            continue
        upper = line.upper()
        matched_kw = None
        for kw in SIGNALING_KEYWORDS:
            if kw in upper:
                matched_kw = kw
                counts[kw] = counts.get(kw, 0) + 1
                break
        if matched_kw and len(events) < max_events:
            events.append(
                {
                    "timestamp": m.group("ts"),
                    "tag": m.group("tag").strip(),
                    "category": matched_kw,
                    "message": m.group("msg").strip()[:220],
                }
            )

    return {
        "matched_keyword_counts": counts,
        "sample_events": events,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Format a concise human-readable Markdown summary of passive RX cell analysis."""
    tel = report["telephony"]
    lines = [
        "# Passive Phone Baseband RX & Commercial Cell Signal Report",
        "",
        f"- **Device**: `{report.get('device_model', 'unknown')}` (`{report.get('baseband_version', 'unknown')}`)",
        f"- **Detected Mode**: **`{tel['deployment_mode']}`** (`data_rat={tel['data_rat']}`, `nrState={tel['nr_state']}`, `EN-DC={tel['endc_available']}`)",
        f"- **Total Observed Cells**: `{tel['total_cells_observed']}` (Serving NR: `{len(tel['serving_nr_cells'])}`, Serving LTE: `{len(tel['serving_lte_cells'])}`, Neighbors: `{len(tel['neighbor_nr_cells']) + len(tel['neighbor_lte_cells'])}`)",
        "",
    ]

    if tel["serving_nr_cells"] or tel["neighbor_nr_cells"]:
        lines.extend(
            [
                "## 5G NR Cells Observed",
                "| Role | Operator | Band | NR-ARFCN | Freq (MHz) | PCI | TAC | SS-RSRP (dBm) | SS-RSRQ (dB) | SS-SINR (dB) | Grade |",
                "|---|---|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for role, bucket in (("Serving", tel["serving_nr_cells"]), ("Neighbor", tel["neighbor_nr_cells"])):
            for c in bucket:
                lines.append(
                    f"| {role} | {c['operator']} | `{c['band']}` | `{c['nrarfcn']}` | `{c['freq_mhz']}` | `{c['pci']}` | `{c['tac']}` | `{c['ss_rsrp_dbm']}` | `{c['ss_rsrq_db']}` | `{c['ss_sinr_db']}` | `{c['rf_grade']}` |"
                )
        lines.append("")

    if tel["serving_lte_cells"] or tel["neighbor_lte_cells"]:
        lines.extend(
            [
                "## LTE Cells Observed",
                "| Role | Operator | Band | EARFCN | Freq (MHz) | PCI | TAC | RSRP (dBm) | RSRQ (dB) | SINR (dB) | TA Dist (m) | Grade |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for role, bucket in (("Serving", tel["serving_lte_cells"]), ("Neighbor", tel["neighbor_lte_cells"])):
            for c in bucket:
                lines.append(
                    f"| {role} | {c['operator']} | `{c['band']}` | `{c['earfcn']}` | `{c['freq_mhz']}` | `{c['pci']}` | `{c['tac']}` | `{c['rsrp_dbm']}` | `{c['rsrq_db']}` | `{c['rssnr_db']}` | `{c['ta_max_distance_m']}` | `{c['rf_grade']}` |"
                )
        lines.append("")

    radio = report["radio_logcat"]
    lines.append("## Radio Baseband Signaling Events (`logcat -b radio`)")
    if radio["matched_keyword_counts"]:
        summary = ", ".join(f"`{k}`: {v}" for k, v in sorted(radio["matched_keyword_counts"].items()))
        lines.append(f"- Event counters: {summary}")
        lines.append("")
        for ev in radio["sample_events"][:15]:
            lines.append(f"- `{ev['timestamp']}` `[{ev['category']}]` `{ev['tag']}`: {ev['message']}")
    else:
        lines.append("- No radio logcat events captured.")
    lines.append("")
    return "\n".join(lines)


def _adb_cmd(serial: str | None, *args: str) -> list[str]:
    adb_bin = shutil.which("adb")
    if not adb_bin:
        raise RuntimeError("adb binary not found in PATH")
    base = [adb_bin]
    if serial:
        if not SERIAL_RE.fullmatch(serial) or serial.startswith("-"):
            raise ValueError(f"Invalid ADB serial: {serial!r}")
        base.extend(["-s", serial])
    base.extend(args)
    return base


def _run_adb(serial: str | None, *args: str) -> str:
    res = subprocess.run(_adb_cmd(serial, *args), check=True, capture_output=True, text=True)
    return res.stdout


def capture_live_adb(out_dir: Path, serial: str | None, radio_lines: int) -> tuple[str, str, str, str]:
    """Collect read-only telephony registry + radio logcat + modem props over ADB."""
    if not (1 <= radio_lines <= 50000):
        raise ValueError(f"radio_lines must be in [1, 50000], got {radio_lines}")
    safe_out = sanitize_cli_path(out_dir)
    safe_out.mkdir(parents=True, exist_ok=True)
    model = _run_adb(serial, "shell", "getprop", "ro.product.model").strip()
    bb = _run_adb(serial, "shell", "getprop", "gsm.version.baseband").strip()
    tel = _run_adb(serial, "shell", "dumpsys", "telephony.registry")
    radio = _run_adb(serial, "logcat", "-b", "radio", "-d", "-v", "threadtime", "-t", str(radio_lines))
    ensure_child_path(safe_out, "telephony_registry.txt").write_text(tel, encoding="utf-8")
    ensure_child_path(safe_out, "radio_logcat.txt").write_text(radio, encoding="utf-8")
    ensure_child_path(safe_out, "device_props.txt").write_text(
        f"model={model}\nbaseband={bb}\n", encoding="utf-8"
    )
    return model, bb, tel, radio


def analyze_directory(in_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Analyze an offline capture directory containing telephony_registry.txt and radio_logcat.txt."""
    safe_in = sanitize_cli_path(in_dir, must_exist=True)
    safe_out = sanitize_cli_path(out_dir)
    tel_text = ensure_child_path(safe_in, "telephony_registry.txt").read_text(encoding="utf-8")
    radio_path = ensure_child_path(safe_in, "radio_logcat.txt")
    radio_text = radio_path.read_text(encoding="utf-8") if radio_path.is_file() else ""
    props_path = ensure_child_path(safe_in, "device_props.txt")
    model, bb = "unknown", "unknown"
    if props_path.is_file():
        for line in props_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("model="):
                model = line.split("=", 1)[1].strip()
            elif line.startswith("baseband="):
                bb = line.split("=", 1)[1].strip()

    report = {
        "schema_version": 1,
        "mode": "passive-rx-observation",
        "device_model": model,
        "baseband_version": bb,
        "telephony": parse_telephony_registry(tel_text),
        "radio_logcat": parse_radio_logcat(radio_text),
    }
    safe_out.mkdir(parents=True, exist_ok=True)
    ensure_child_path(safe_out, "report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    ensure_child_path(safe_out, "report.md").write_text(
        render_markdown_report(report), encoding="utf-8"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Passive Phone Baseband RX & Commercial Cell Signal Analyzer")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--live-adb", action="store_true", help="Capture read-only telemetry from a connected Android phone via ADB")
    group.add_argument("--from-dir", type=Path, help="Analyze an offline capture directory")
    parser.add_argument("--serial", default=None, help="Optional ADB device serial")
    parser.add_argument("--radio-lines", type=int, default=600, help="Number of recent `logcat -b radio` lines to capture")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for report.json and report.md")
    args = parser.parse_args(argv)

    if args.live_adb:
        capture_live_adb(args.out, args.serial, args.radio_lines)
        report = analyze_directory(args.out, args.out)
    else:
        report = analyze_directory(args.from_dir, args.out)

    print(render_markdown_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
