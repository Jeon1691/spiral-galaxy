# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for SpiralGalaxy homelab wall-power/temperature telemetry collector & outage recovery analysis."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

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
            f"WG_UP=1\nWG_PEERS=2\nSVC_UP=4\nCTR_UP=1\nHTTP_OK=1\nCANARY_SHA256={canary}\n"
        )
        raw_bat = raw_up1.replace("WALL_ONLINE=1", "WALL_ONLINE=0").replace("BAT_UA=25000", "BAT_UA=-650000").replace("SOC_MAX_TEMP_MC=42500", "SOC_MAX_TEMP_MC=46000")
        raw_up2 = raw_up1.replace("BOOT_ID=boot-2", "BOOT_ID=boot-2").replace("BOOT_ID=boot-1", "BOOT_ID=boot-2").replace("SOC_MAX_TEMP_MC=42500", "SOC_MAX_TEMP_MC=44000")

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


if __name__ == "__main__":
    unittest.main()
