# SPDX-License-Identifier: GPL-2.0-only
"""Exercise failure and isolation paths without Docker, network or radio hardware."""

import contextlib
import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import run_nrwave_lab as lab


def attached():
    return dict(ue="newmodem", profile="n53-tdd", registered=True, ip_assigned=True,
                ping_sent=5, ping_received=5, elapsed_ms=200, cpu_ms=25,
                peak_rss_kib=1024, attach_ms=123, error=None)


class NrwaveLabTests(unittest.TestCase):
    def test_registration_requires_independent_confirmation(self):
        with patch.object(lab, "station", side_effect=lambda *_: contextlib.nullcontext()), \
                patch.object(lab, "registrations", side_effect=[4, 4, 4, 5]), \
                patch.object(lab, "measure") as measure:
            measure.return_value = attached()
            row = lab.attempt("lab", None, False)
            self.assertEqual(row["error"], "registration")
            self.assertFalse(row["ip_assigned"])
            self.assertEqual(row["ping_sent"], 0)
            self.assertIsNone(row["attach_ms"])
            row["error"] = "timeout"
            measure.return_value = row
            partial = lab.attempt("lab", None, False)
            self.assertTrue(partial["registered"])
            self.assertFalse(partial["ip_assigned"])
            self.assertEqual(partial["error"], "ip")

    def test_connected_and_early_exit_are_not_success(self):
        observe = runpy.run_path(str(lab.LAB / "trial.py"))["observe"]
        row = dict(registered=False, ip_assigned=False, ping_sent=0, ping_received=0)
        observe(row, "connected after 46 ms", 301)
        observe(row, "0 of 5 pings came back", 302)
        self.assertFalse(row["registered"])
        self.assertEqual(row["ping_sent"], 0)
        observe(row, "160 ms  Network(Registered)", 400)
        observe(row, "204 ms  Network(Online([10, 45, 0, 2]))", 530)
        self.assertEqual(row["attach_ms"], 530)
        online = row.copy()
        observe(row, "5020 ms  Lost", 590)
        observe(row, "0 of 5 pings came back", 591)
        self.assertEqual((row["error"], row["ping_sent"]), ("exit", 0))
        observe(online, "5 of 5 pings came back", 690)
        self.assertEqual((online["error"], online["ping_received"]), (None, 5))

    def test_short_run_preserves_failed_trial_and_fails(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lab, "offline"), \
                patch.object(lab, "core", return_value=contextlib.nullcontext("lab")), \
                patch.object(lab, "attempt", return_value=dict(attached(), ping_received=4, error="ping")):
            args = SimpleNamespace(build=Path(tmp), out=Path(tmp) / "run", offline=False,
                                   trials=1, ue="newmodem")
            with self.assertRaisesRegex(RuntimeError, "Incomplete"):
                lab.run(args)
            report = json.loads((args.out / "summary/report.json").read_text())
            self.assertEqual(report["groups"][0]["ping_loss_pct"], 20)
            with self.assertRaises(FileExistsError):
                lab.run(args)

    def test_offline_excludes_core_and_rejects_missing_iq_tests(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lab, "docker") as docker, \
                patch.object(lab, "core") as core:
            (Path(tmp) / "iq-test").touch()
            docker.return_value = "test result: ok. 0 passed"
            with self.assertRaisesRegex(RuntimeError, "recorded-cell"):
                lab.run(SimpleNamespace(build=Path(tmp), offline=True))
            args = docker.call_args.args
            self.assertEqual(args[args.index("--network") + 1], "none")
            self.assertNotIn("--device", args)
            core.assert_not_called()

    def test_timeout_disposes_ue_station_and_ipc_volume(self):
        timeout = subprocess.TimeoutExpired("trial", 45)
        with patch.object(lab, "docker", side_effect=[
                "volume-id", "gnb-id", "gNB started", "ue-id", timeout, "", "", ""]) as docker:
            with lab.iq_socket(True) as iq, lab.station("isolated", iq, True):
                with self.assertRaises(subprocess.TimeoutExpired):
                    lab.measure("isolated", None, iq, True)
            calls = [call.args for call in docker.call_args_list]
            self.assertEqual(calls[-3:], [("rm", "-fv", "ue-id"), ("rm", "-fv", "gnb-id"),
                                          ("volume", "rm", "volume-id")])
            self.assertIn("container:isolated", calls[1])
            ue = calls[3]
            self.assertEqual(ue[ue.index("--network") + 1], "none")
            self.assertNotIn("--privileged", ue)

    def test_core_gateway_matches_the_fixed_ue_pool(self):
        self.assertEqual(lab.GATEWAY, "10.45.0.1")
        for cidr in ("10.48.0.1/16", "10.45.0.1/24", "10.45.0.2/16"):
            with self.subTest(cidr=cidr), self.assertRaises(ValueError):
                lab.lab_gateway(cidr)

    def test_rust_ue_uses_private_scratch_and_the_core_gateway(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                lab, "docker", side_effect=["ue-id", json.dumps(attached()), ""]) as docker:
            (Path(tmp) / "nr-ue").touch()
            lab.measure("test-core", Path(tmp), [], False)
            create = docker.call_args_list[0].args
            self.assertEqual(create[-1], lab.GATEWAY)
            self.assertEqual(create[create.index("--user") + 1], "1000:1000")
            self.assertIn("TMPDIR=/run/nrwave", create)
            mount = create[create.index("--tmpfs") + 1]
            for option in ("mode=0700", "uid=1000", "gid=1000", "noexec", "nosuid", "nodev"):
                self.assertIn(option, mount)
            self.assertIn("--read-only", create)
            self.assertIn("container:test-core", create)

    def test_reference_counts_only_a_complete_iputils_summary(self):
        probe = runpy.run_path(str(lab.LAB / "reference/trial.py"))["probe"]
        route = SimpleNamespace(returncode=0, stdout=f"{lab.GATEWAY} dev tun_srsue src 10.45.0.2")
        for prefix, expected in [("", None), ("9" * 50000, "ping")]:
            line = prefix + "5 packets transmitted, 5 received, 0% packet loss"
            with patch("subprocess.run", side_effect=[route, SimpleNamespace(stdout=line)]):
                row = {"ping_sent": 0, "ping_received": 0}
                self.assertEqual(probe(row, lab.GATEWAY), expected)

    def test_srsue_refuses_local_gateway(self):
        probe = runpy.run_path(str(lab.LAB / "reference/trial.py"))["probe"]
        route = SimpleNamespace(returncode=0, stdout="local 10.45.0.1 dev lo src 10.45.0.1")
        with patch("subprocess.run", return_value=route) as call:
            self.assertEqual(probe({}, lab.GATEWAY), "ip")
            self.assertEqual(call.call_count, 1)


if __name__ == "__main__":
    unittest.main()
