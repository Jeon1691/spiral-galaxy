# SPDX-License-Identifier: GPL-2.0-only
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROM_SCRIPT = ROOT / "profiles/server/spiral-prom-metrics.sh"
GRAFANA_JSON = ROOT / "profiles/cluster/grafana-spiral-dashboard.json"


class PrometheusGrafanaTests(unittest.TestCase):
    def test_prom_collector_syntax_and_exposition_output(self):
        r_sh = subprocess.run(["sh", "-n", str(PROM_SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(r_sh.returncode, 0, r_sh.stderr)

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            diag = tdp / "diag"
            out_dir = tdp / "prom"
            diag.mkdir()
            (diag / "boot-count").write_text("19\n", encoding="utf-8")
            (diag / "boot-mode").write_text("DISK_OVERLAY\n", encoding="utf-8")
            (diag / "ota-slot-live").write_text(
                "ACTIVE_SLOT=b PENDING_SLOT=none TRIAL_LEFT=0 GENERATION=2 PENDING_GENERATION=0\n",
                encoding="utf-8",
            )

            env = {
                **os.environ,
                "SPIRAL_DIAG_DIR": str(diag),
                "SPIRAL_PROM_DIR": str(out_dir),
            }
            r_run = subprocess.run(["sh", str(PROM_SCRIPT)], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(r_run.returncode, 0)

            prom_file = out_dir / "spiral.prom"
            self.assertTrue(prom_file.is_file())
            txt = prom_file.read_text(encoding="utf-8")
            self.assertIn("spiral_node_info{", txt)
            self.assertIn("spiral_boot_count 19\n", txt)
            self.assertIn("spiral_disk_overlay_active 1\n", txt)
            self.assertIn('spiral_ota_active_slot{slot="b"} 1\n', txt)
            self.assertIn("spiral_ota_generation 2\n", txt)
            self.assertIn("spiral_ota_pending 0\n", txt)
            self.assertIn("spiral_wireguard_up ", txt)
            self.assertIn("spiral_pmic_regulators_count ", txt)

    def test_grafana_dashboard_json_valid_and_sanitized(self):
        raw = GRAFANA_JSON.read_text(encoding="utf-8")
        # Hygiene: no personal LAN IPs or macOS local paths
        self.assertNotIn("192.168.", raw)
        self.assertNotIn("/" + "Users/", raw)

        data = json.loads(raw)
        self.assertEqual(data["uid"], "spiral-galaxy-fleet-v1")
        self.assertGreaterEqual(len(data["panels"]), 10)
        exprs = [t["expr"] for p in data["panels"] for t in p.get("targets", [])]
        joined = "\n".join(exprs)
        for metric in (
            "spiral_battery_capacity_percent",
            "spiral_hwmon_temperature_celsius",
            "spiral_ota_active_slot",
            "spiral_boot_count",
            "spiral_autostart_services_running",
            "spiral_podman_containers_running",
            "spiral_wireguard_up",
        ):
            self.assertIn(metric, joined, f"Missing expected Prometheus metric {metric} in Grafana dashboard")


if __name__ == "__main__":
    unittest.main()
