# SPDX-License-Identifier: GPL-2.0-only
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import nrwave_observatory as obs


class ObservatoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "trials"
        self.source.mkdir()
        self.trace = self.root / "private-source.log"
        self.out = self.root / "out"
        self.row = dict(
            ue="newmodem", profile="n53-tdd", registered=True, ip_assigned=True,
            ping_sent=5, ping_received=5, elapsed_ms=4000, cpu_ms=200,
            peak_rss_kib=300, attach_ms=2500, error=None,
        )

    def trial(self, number=1, **overrides):
        data = json.dumps({**self.row, **overrides})
        (self.source / f"{number}.json").write_text(data, encoding="utf-8")

    def test_cli_redacts_and_deduplicates_trace_without_changing_wall_time(self):
        self.trial()
        self.trace.write_text(
            "SIB1 after 702 ms\n180 ms  Network(Registered)\n224 ms  Network(Online([10, 45, 1, 2]))\n"
            "288 ms  ping 0 came back after 24 ms\nUE exit 0 wall seconds 23.01\n"
            "SIB1 after 702 ms\nconnected after 56 ms\n  100 ms  Secure\n180 ms  Network(Registered)\n"
            "224 ms  Bearer\n224 ms  Network(Online([10, 45, 1, 2]))\n"
            "288 ms  ping 0 came back after 24 ms\n318 ms  ping 1 came back after 14 ms\n"
            "5 of 5 pings came back\n</script><img src=private.example>\nnetwork 999999\n",
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, obs.__file__, "--from-dir", self.source, "--out", self.out,
             "--trace", self.trace, "--collector-dir", self.root],
            cwd=self.root, check=True,
        )
        data = json.loads((self.out / "report.json").read_text())
        trace, = data["traces"]
        self.assertEqual((trace["sib1_ms"], trace["connected_ms"]), (702, 56))
        self.assertEqual([e["ms"] for e in trace["events"]], [100, 180, 224, 224, 288, 318])
        self.assertEqual([e.get("probe") for e in trace["events"][-2:]], [0, 1])
        self.assertEqual(data["groups"][0]["median_attach_ms"], 2500)
        metrics = (self.out / obs.METRIC_FILE).read_text()
        self.assertEqual(metrics, (self.root / obs.METRIC_FILE).read_text())
        self.assertIn('spiral_nrwave_trace_events{event="reply"} 2\n', metrics)
        self.assertIn('spiral_nrwave_trace_events{event="registered"} 1\n', metrics)
        self.assertIn('spiral_nrwave_trace_stage_seconds{stage="connected"} 0.056\n', metrics)
        self.assertIn('spiral_nrwave_trace_offset_seconds{event="registered"} 0.18\n', metrics)
        for artifact in self.out.iterdir():
            content = artifact.read_text(encoding="utf-8")
            for token in ("private-source", "private.example", "999999", "10, 45", "/*REPORT*/"):
                self.assertNotIn(token, content)

    def test_dashboard_permits_only_the_trusted_code_and_style(self):
        self.trial()
        obs.generate(self.source, self.out, [])
        html = (self.out / "index.html").read_text(encoding="utf-8")
        policy = re.search(r'Content-Security-Policy" content="([^"]+)"', html)[1]
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("unsafe-inline", policy)
        for tag in ("script", "style"):
            body = html.split(f"<{tag}>")[1].split(f"</{tag}>")[0]
            digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}'", policy.split("; "))
        self.assertIn('<output id="detail">', html)
        self.assertIn('<h2 id="attempts">Benchmark trials</h2>', html)

    def test_profile_isolation_units_targets_and_missing_measurements(self):
        for number in range(30):
            self.trial(number)
        self.trial(30, ue="srsue", profile="n3-fdd", cpu_ms=None, peak_rss_kib=None, attach_ms=None,
                   ping_sent=0, ping_received=0, error="ping")
        report = obs.collect(self.source, [])
        self.assertEqual(report["traces"], [])
        metrics = obs.prometheus(report)
        labels = '{ue="newmodem",profile="n53-tdd"}'
        for metric, value in [("cpu_cores", "0.05"), ("median_attach_seconds", "2.5"),
                              ("peak_rss_bytes", "307200"), ("targets_met", "1"),
                              ("attachment_ratio", "1"), ("replies", "150"), ("loss_ratio", "0")]:
            self.assertIn(f"spiral_nrwave_{metric}{labels} {value}\n", metrics)
        reference = '{ue="srsue",profile="n3-fdd"}'
        for absent in ("cpu_cores", "median_attach_seconds", "peak_rss_bytes", "targets_met", "loss_ratio"):
            self.assertNotIn(f"spiral_nrwave_{absent}{reference}", metrics)
        self.assertIn(f"spiral_nrwave_attempts{reference} 1", metrics)
        self.assertNotIn("trace_events", metrics)

    def test_handover_and_release_do_not_create_registration_or_replies(self):
        self.trace.write_text("12 ms  Moving(2)\n20 ms  Moved { offset_hz: -8, advance: 9 }\n"
                              "32 ms  Released\n0 of 5 pings came back\n")
        trace = obs.read_trace(self.trace)
        self.assertEqual([item["event"] for item in trace["events"]], ["moving", "moved", "released"])
        self.assertNotIn("sib1_ms", trace)

    def test_invalid_data_never_published(self):
        self.trial(ue='bad"\nlabel')
        with self.assertRaises(ValueError):
            obs.generate(self.source, self.out, [], self.root)
        self.trial()
        for raw in ("", "only free text", "SIB1 after 5 ms\nSIB1 after 7 ms"):
            self.trace.write_text(raw)
            with self.assertRaises(ValueError):
                obs.generate(self.source, self.out, [self.trace], self.root)
        self.trace.write_text("4 ms  Lost")
        with self.assertRaises(ValueError):
            obs.generate(self.source, self.out, [self.trace, self.trace], self.root)
        (self.source / "alias.json").symlink_to(self.source / "1.json")
        with self.assertRaises(ValueError):
            obs.generate(self.source, self.out, [], self.root)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.root / obs.METRIC_FILE).exists())

    def test_atomic_publication_preserves_prior_snapshot_and_rejects_symlinks(self):
        target = self.root / obs.METRIC_FILE
        target.write_text("previous")
        with patch.object(obs.os, "replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                obs.publish(self.root, "changed")
        self.assertEqual(target.read_text(), "previous")
        self.assertEqual(set(self.root.iterdir()), {self.source, target})
        obs.publish(self.root, "fresh")
        self.assertEqual(target.read_text(), "fresh")
        (self.source / obs.METRIC_FILE).symlink_to(target)
        with self.assertRaises(ValueError):
            obs.publish(self.source, "invalid")
        self.assertEqual(target.read_text(), "fresh")


if __name__ == "__main__":
    unittest.main()
