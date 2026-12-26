# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for SpiralGalaxy homelab wall-power/temperature telemetry collector & outage recovery analysis."""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import homelab_telemetry_collector as collector
from tools.homelab_telemetry_collector import (
    format_tsv_row,
    make_unreachable_sample,
    parse_probe_kv,
    summarize_telemetry,
)

ROOT = Path(__file__).resolve().parents[1]
PROM_SCRIPT = ROOT / "profiles/server/spiral-prom-metrics.sh"


class HomelabResilienceTests(unittest.TestCase):
    def test_prom_collector_has_wall_power_and_wifi_metrics_and_valid_sh(self):
        txt = PROM_SCRIPT.read_text(encoding="utf-8")
        for metric in (
            "spiral_wall_power_online",
            "spiral_wall_input_current_limit_amps",
            "spiral_battery_power_watts",
            "spiral_wifi_carrier",
        ):
            self.assertIn(metric, txt)
        chk = subprocess.run(["sh", "-n", str(PROM_SCRIPT)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

    def test_parse_probe_kv_and_summarize_outage_and_wall_power_recovery(self):
        canary = "a" * 64
        raw_up1 = (
            "MODEL=SM-G988N\nKERNEL=6.18.0-spiral-g988n-r13-sctp\n"
            "BOOT_ID=boot-1\nUPTIME_S=120\nWALL_ONLINE=1\nWALL_STATUS=Charging\n"
            "WALL_ICL_UA=525000\nBAT_SOC=100\nBAT_UV=4328000\nBAT_UA=25000\n"
            "BAT_TEMP_MC=31200\nSOC_MAX_TEMP_MC=42500\nWIFI_CARRIER=1\n"
            f"WG_UP=1\nWG_PEERS=2\nWG_TOTAL=2\nSVC_UP=4\nCTR_UP=1\nHTTP_OK=1\nCANARY_SHA256={canary}\n"
        )
        raw_bat = raw_up1.replace("WALL_ONLINE=1", "WALL_ONLINE=0").replace("BAT_UA=25000", "BAT_UA=-650000").replace("SOC_MAX_TEMP_MC=42500", "SOC_MAX_TEMP_MC=46000")
        raw_up2 = raw_up1.replace("BOOT_ID=boot-1", "BOOT_ID=boot-2").replace("SOC_MAX_TEMP_MC=42500", "SOC_MAX_TEMP_MC=44000")

        s1 = parse_probe_kv(raw_up1, node_name="s20u", timestamp="2026-12-26T00:00:00Z")
        s2 = parse_probe_kv(raw_bat, node_name="s20u", timestamp="2026-12-26T00:00:05Z")
        s3 = make_unreachable_sample("s20u", "2026-12-26T00:00:10Z", "ssh_timeout")
        s4 = parse_probe_kv(raw_up2, node_name="s20u", timestamp="2026-12-26T00:00:40Z")

        self.assertEqual(s1["wall_icl_ma"], 525.0)
        self.assertAlmostEqual(s1["bat_volts"], 4.328, places=3)
        self.assertAlmostEqual(s2["bat_watts"], -2.8132, places=3)
        self.assertIn("SM-G988N", format_tsv_row(s1))

        summary = summarize_telemetry([s1, s2, s3, s4])
        n = summary["nodes"]["s20u"]
        self.assertEqual(n["samples_total"], 4)
        self.assertEqual(n["samples_reachable"], 3)
        self.assertEqual(n["samples_unreachable"], 1)
        self.assertEqual(n["outage_recoveries"], 1)
        self.assertEqual(n["wall_power_recoveries"], 1)
        self.assertEqual(n["distinct_boot_ids"], 2)
        self.assertEqual(n["soc_temp_min_c"], 42.5)
        self.assertEqual(n["soc_temp_max_c"], 46.0)
        self.assertTrue(n["canary_intact"])
        self.assertEqual(n["canary_sha256"], canary)

    def test_detects_canary_corruption(self):
        s1 = parse_probe_kv("MODEL=SM-G955N\nCANARY_SHA256=" + "1" * 64 + "\n", node_name="s8", timestamp="t1")
        s2 = parse_probe_kv("MODEL=SM-G955N\nCANARY_SHA256=" + "2" * 64 + "\n", node_name="s8", timestamp="t2")
        summary = summarize_telemetry([s1, s2])
        self.assertFalse(summary["nodes"]["s8"]["canary_intact"])

    def test_canary_requires_valid_before_and_after_samples(self):
        start = parse_probe_kv("MODEL=M\nCANARY_SHA256=" + "a" * 64, node_name="phone", timestamp="t1")
        down = make_unreachable_sample("phone", "t2", "timeout")
        end = dict(start, timestamp="t3")
        for rows in ([start], [start, down], [down, start, end], [start, down, dict(end, canary_sha256="NONE")],
                     [start, dict(end, canary_sha256="invalid"), end]):
            with self.subTest(rows=rows):
                node = summarize_telemetry(rows)["nodes"]["phone"]
                self.assertIsNone(node["canary_intact"])
        node = summarize_telemetry([start, down, end])["nodes"]["phone"]
        self.assertTrue(node["canary_intact"])
        node = summarize_telemetry([start, down, dict(end, canary_sha256="b" * 64)])["nodes"]["phone"]
        self.assertFalse(node["canary_intact"])

    def test_temporal_integrity_does_not_assume_cross_node_equality(self):
        a = parse_probe_kv("MODEL=A\nCANARY_SHA256=" + "a" * 64, node_name="a", timestamp="t1")
        b = dict(a, node="b", canary_sha256="b" * 64)
        rows = [a, b, dict(a, timestamp="t2")]
        summary = summarize_telemetry(rows + [dict(b, timestamp="t2")])
        self.assertTrue(all(s["canary_intact"] for s in summary["nodes"].values()))
        self.assertFalse(summary["final_canaries_match_across_nodes"])
        matching = summarize_telemetry(rows + [dict(a, timestamp="t2", node="b")])
        self.assertTrue(matching["final_canaries_match_across_nodes"])
        self.assertFalse(matching["nodes"]["b"]["canary_intact"])
        missing = summarize_telemetry(rows + [make_unreachable_sample("b", "t2", "timeout")])
        self.assertIsNone(missing["final_canaries_match_across_nodes"])

    def test_recovery_requires_http_wireguard_and_workload_counts(self):
        ready = parse_probe_kv(
            "MODEL=M\nWG_UP=1\nWG_PEERS=2\nWG_TOTAL=2\nHTTP_OK=1\nSVC_UP=4\nCTR_UP=1",
            node_name="phone", timestamp="t1",
        )
        rows = [ready, make_unreachable_sample("phone", "t2", "timeout")]
        n = summarize_telemetry(rows)["nodes"]["phone"]
        self.assertFalse(n["final_reachable"])
        self.assertIsNone(n["final_http_cluster_ok"])
        self.assertIsNone(n["final_services_up"])
        self.assertEqual(n["last_reachable"]["http_cluster_ok"], 1)
        self.assertEqual(n["last_reachable"]["timestamp"], "t1")
        rows.append(dict(ready, timestamp="t3", http_cluster_ok=0, wg_peers=0, services_up=0))
        n = summarize_telemetry(rows)["nodes"]["phone"]
        self.assertEqual(n["ssh_recoveries"], 1)
        self.assertEqual(n["outage_recoveries"], 0)
        self.assertFalse(n["final_wg_ok"])
        rows.append(dict(ready, timestamp="t4", wg_peers=1))
        n = summarize_telemetry(rows)["nodes"]["phone"]
        self.assertEqual(n["http_recoveries"], 1)
        self.assertEqual(n["wg_recoveries"], 0)
        self.assertEqual(n["outage_recoveries"], 0)
        rows.append(dict(ready, timestamp="t5", containers_up=0))
        n = summarize_telemetry(rows)["nodes"]["phone"]
        self.assertEqual(n["wg_recoveries"], 1)
        self.assertEqual(n["outage_recoveries"], 0)
        rows.append(dict(ready, timestamp="t6"))
        self.assertEqual(summarize_telemetry(rows)["nodes"]["phone"]["outage_recoveries"], 1)

    def test_partial_workload_probes_cannot_erase_or_establish_a_baseline(self):
        ready = parse_probe_kv(
            "MODEL=M\nWG_UP=1\nWG_PEERS=2\nWG_TOTAL=2\nHTTP_OK=1\nSVC_UP=4\nCTR_UP=9",
            node_name="phone", timestamp="t1",
        )
        down = make_unreachable_sample("phone", "t3", "timeout")
        restored = dict(ready, timestamp="t5")
        for fields in (("services_up",), ("containers_up",), ("services_up", "containers_up")):
            with self.subTest(fields=fields):
                partial = dict(ready, timestamp="t2", **dict.fromkeys(fields))
                reduced = dict(ready, timestamp="t4", **dict.fromkeys(fields, 0))
                rows = [ready, partial, down, reduced]
                self.assertEqual(summarize_telemetry(rows)["nodes"]["phone"]["outage_recoveries"], 0)
                self.assertEqual(summarize_telemetry(rows + [restored])["nodes"]["phone"]["outage_recoveries"], 1)
                for samples in ([partial, down, restored], [ready, down, dict(partial, timestamp="t4")]):
                    node = summarize_telemetry(samples)["nodes"]["phone"]
                    self.assertEqual(node["ssh_recoveries"], 1)
                    self.assertEqual(node["outage_recoveries"], 0)

    def test_wireguard_requires_a_known_configured_peer_count(self):
        raw = "MODEL=M\nWG_UP=1\nWG_PEERS=2\nHTTP_OK=1\nSVC_UP=4\nCTR_UP=9"
        ready = parse_probe_kv(raw + "\nWG_TOTAL=2", node_name="phone", timestamp="t1")
        down = make_unreachable_sample("phone", "t2", "timeout")
        legacy = parse_probe_kv(raw, node_name="phone", timestamp="t3")
        rows = [ready, down, dict(ready, timestamp="t2a", wg_up=0), legacy]
        node = summarize_telemetry(rows)["nodes"]["phone"]
        self.assertIsNone(node["final_wg_ok"])
        self.assertEqual(node["wg_recoveries"], 0)
        self.assertEqual(node["outage_recoveries"], 0)
        restored = dict(ready, timestamp="t4")
        node = summarize_telemetry(rows + [restored])["nodes"]["phone"]
        self.assertEqual(node["wg_recoveries"], 1)
        self.assertEqual(node["outage_recoveries"], 1)
        rows = [dict(legacy, timestamp="t1"), down, restored]
        self.assertEqual(summarize_telemetry(rows)["nodes"]["phone"]["outage_recoveries"], 0)

    def test_missing_service_probe_does_not_invent_an_outage(self):
        up = parse_probe_kv("MODEL=M\nWG_UP=1\nWG_PEERS=1\nWG_TOTAL=1\nHTTP_OK=1", node_name="phone", timestamp="t1")
        missing = parse_probe_kv("MODEL=M", node_name="phone", timestamp="t2")
        n = summarize_telemetry([up, missing, dict(up, timestamp="t3")])["nodes"]["phone"]
        self.assertEqual(n["http_recoveries"], 0)
        self.assertEqual(n["wg_recoveries"], 0)
        self.assertEqual(n["distinct_boot_ids"], 0)
        self.assertIsNone(missing["services_up"])
        self.assertNotIn("None", format_tsv_row(missing))
        subprocess.run(["sh", "-n"], input=collector.REMOTE_PROBE_SH, text=True, check=True)

    def test_concurrent_probes_use_independent_start_times(self):
        barrier = threading.Barrier(2, timeout=5)
        clock = threading.local()
        starts = {"slow": [], "fast": []}

        def fake_probe(name, target, **kwargs):
            if not starts[name]:
                barrier.wait()
            starts[name].append(now())
            clock.t = now() + (9 if name == "slow" else 1)
            return parse_probe_kv("MODEL=M", node_name=name, timestamp=str(now()))

        def now():
            return getattr(clock, "t", 0)

        def sleep(seconds):
            clock.t = now() + seconds

        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "collect_node_ssh", fake_probe), \
             patch.object(collector, "time") as mock_time:
            mock_time.monotonic.side_effect = now
            mock_time.sleep.side_effect = sleep
            summary = collector.run_collector(
                [("slow", "abc"), ("fast", "def")], Path(tmp), ssh_key=Path("unused"), interval_s=4, samples=3,
            )
            self.assertEqual(starts["fast"], [0, 4, 8])
            self.assertEqual(starts["slow"], [0, 9, 18])
            self.assertEqual(summary["nodes"]["slow"]["max_observed_interval_s"], 9)
            rows = [json.loads(line) for line in (Path(tmp) / "telemetry.jsonl").read_text().splitlines()]
            self.assertEqual(len(rows), 6)
            self.assertEqual(len((Path(tmp) / "telemetry.tsv").read_text().splitlines()), 7)


if __name__ == "__main__":
    unittest.main()
