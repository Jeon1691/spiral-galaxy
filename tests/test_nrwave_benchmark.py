# SPDX-License-Identifier: GPL-2.0-only

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.nrwave_benchmark import analyze_directory


class NrwaveBenchmarkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "trials"
        self.source.mkdir()
        self.out = Path(temp.name) / "out"

    def write_trial(self, number, **changes):
        row = dict(
            ue="newmodem", profile="n53-tdd", registered=True, ip_assigned=True,
            ping_sent=5, ping_received=5, elapsed_ms=100, cpu_ms=200,
            peak_rss_kib=300, attach_ms=50, error=None,
        )
        row.update(changes)
        (self.source / f"{number}.json").write_text(json.dumps(row), encoding="utf-8")

    def test_aggregate_counts_failures_missing_samples_and_weighted_cpu(self):
        self.write_trial(1)
        self.write_trial(2, elapsed_ms=300, cpu_ms=300, peak_rss_kib=800,
                         attach_ms=80, ping_sent=15, ping_received=14, error="ping")
        self.write_trial(3, ip_assigned=False, ping_sent=0, ping_received=0,
                         cpu_ms=None, peak_rss_kib=None, attach_ms=None, error="ip")
        self.write_trial(4, registered=False, ip_assigned=False, ping_sent=0, ping_received=0,
                         cpu_ms=None, peak_rss_kib=None, attach_ms=None, error="timeout")
        (g,) = analyze_directory(self.source, self.out)["groups"]
        self.assertEqual((g["attempts"], g["registration_pct"], g["attach_pct"]), (4, 75, 50))
        self.assertEqual((g["ping_loss_pct"], g["probed_attempts"]), (5, 2))
        self.assertEqual((g["median_attach_ms"], g["attach_samples"]), (65, 2))
        self.assertEqual((g["cpu_pct"], g["cpu_samples"]), (125, 2))
        self.assertEqual((g["peak_rss_kib"], g["rss_samples"]), (800, 2))
        self.assertEqual(g["errors"], {"timeout": 1, "ping": 1, "ip": 1})
        self.assertFalse(g["targets_met"])

    def test_targets_require_enough_trials_and_probes_on_each_attachment(self):
        for n in range(29):
            self.write_trial(n)
        short = analyze_directory(self.source, self.out / "short")
        self.assertFalse(short["groups"][0]["targets_met"])
        self.write_trial(29, ping_sent=0, ping_received=0)
        missing = analyze_directory(self.source, self.out / "missing")
        self.assertFalse(missing["groups"][0]["targets_met"])
        self.write_trial(29, ping_sent=55, ping_received=53)
        exact = analyze_directory(self.source, self.out / "exact")
        self.assertTrue(exact["groups"][0]["targets_met"])
        self.write_trial(29, ping_sent=55, ping_received=52)
        loss = analyze_directory(self.source, self.out / "loss")
        self.assertFalse(loss["groups"][0]["targets_met"])
        for n in (28, 29):
            self.write_trial(n, registered=False, ip_assigned=False, ping_sent=0,
                             ping_received=0, attach_ms=None, error="registration")
        low_attach = analyze_directory(self.source, self.out / "low_attach")
        self.assertEqual(low_attach["groups"][0]["attached"], 28)
        self.assertFalse(low_attach["groups"][0]["targets_met"])

    def test_cli_groups_profiles_and_reports_unknown_values(self):
        self.write_trial(1, cpu_ms=None, peak_rss_kib=None, ping_sent=0, ping_received=0, attach_ms=None)
        self.write_trial(2, ue="srsue", profile="n3-fdd")
        self.write_trial(3, ue="srsue", profile="n53-tdd")
        script = Path(__file__).resolve().parents[1] / "tools/nrwave_benchmark.py"
        proc = subprocess.run([sys.executable, str(script), "--from-dir", str(self.source), "--out", str(self.out)],
                              cwd=self.source, capture_output=True, text=True, check=True)
        first, second, third = json.loads((self.out / "report.json").read_text())["groups"]
        self.assertEqual((first["ue"], second["profile"], third["profile"]), ("newmodem", "n3-fdd", "n53-tdd"))
        for field in ("ping_loss_pct", "median_attach_ms", "cpu_pct", "peak_rss_kib"):
            self.assertIsNone(first[field])
        self.assertEqual(proc.stdout, (self.out / "report.md").read_text())
        self.assertIn("unknown", proc.stdout)
        with self.assertRaises(FileExistsError):
            analyze_directory(self.source, self.out)

    def test_empty_or_invalid_input_never_writes_a_report(self):
        with self.assertRaises(ValueError):
            analyze_directory(self.source, self.out)
        for change in (dict(elapsed_ms=0), dict(registered=1), dict(registered=False),
                       dict(ping_received=6), dict(ping_sent=True), dict(cpu_ms=float("nan")),
                       dict(peak_rss_kib=-1), dict(error="raw log"), dict(extra="private")):
            with self.subTest(change=change):
                self.write_trial(1, **change)
                with self.assertRaises(ValueError):
                    analyze_directory(self.source, self.out)
                self.assertFalse(self.out.exists())
        (self.source / "alias.json").symlink_to(self.source / "1.json")
        self.write_trial(1)
        with self.assertRaises(ValueError):
            analyze_directory(self.source, self.out)


if __name__ == "__main__":
    unittest.main()
