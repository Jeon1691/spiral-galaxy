# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for SpiralGalaxy Open5GS 5GC + SDR gNB + SCTP + Baseband Test Lab tooling."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.gen_5g_lab import generate_5g_lab_bundle, validate_5g_spec

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_SPEC = ROOT / "profiles/ran-5g/topology.example.json"


class Ran5gLabTests(unittest.TestCase):
    def test_generates_complete_open5gs_srsran_baseband_bundle_and_valid_shell_scripts(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "lab-out"
            summary = generate_5g_lab_bundle(EXAMPLE_SPEC, out)

            self.assertEqual(summary["plmn"], "001-01")
            self.assertEqual(summary["amf_ngap"], "10.77.0.2:38412")
            self.assertEqual(summary["sdr_driver"], "uhd")
            self.assertEqual(summary["band"], "n78")
            self.assertEqual(summary["subscriber_count"], 1)

            amf = (out / "open5gs/amf.yaml").read_text(encoding="utf-8")
            upf = (out / "open5gs/upf.yaml").read_text(encoding="utf-8")
            gnb_sdr = (out / "gnb/gnb-sdr.yaml").read_text(encoding="utf-8")
            gnb_zmq = (out / "gnb/gnb-zmq.yaml").read_text(encoding="utf-8")
            ue_zmq = (out / "ue/ue-zmq.conf").read_text(encoding="utf-8")

            self.assertIn("port: 38412", amf)
            self.assertIn("mcc: 001", amf)
            self.assertIn("t3512:", amf)
            self.assertIn("dev: ogstun", upf)
            self.assertIn("device_driver: uhd", gnb_sdr)
            self.assertIn("ngap_enable: true", gnb_sdr)
            self.assertIn("device_driver: zmq", gnb_zmq)
            self.assertIn("imsi = 001010000000001", ue_zmq)
            run_sh = (out / "containers/run-open5gs-podman.sh").read_text(encoding="utf-8")
            prov_sh = (out / "open5gs/provision-test-ue.sh").read_text(encoding="utf-8")
            self.assertIn("DB_URI=mongodb://127.0.0.1/open5gs", run_sh)
            self.assertIn("--ulimit nofile=65536:65536", run_sh)
            self.assertIn("mongosh", prov_sh)

            for sh_rel in (
                "open5gs/ogstun-setup.sh",
                "open5gs/provision-test-ue.sh",
                "baseband/verify-sctp-kernel.sh",
                "baseband/capture-baseband-test.sh",
                "containers/run-open5gs-podman.sh",
            ):
                script = out / sh_rel
                self.assertTrue(script.is_file(), f"Missing generated script {sh_rel}")
                res = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"sh -n failed for {sh_rel}: {res.stderr}")

    def test_rejects_commercial_plmn_by_default_and_invalid_keys(self):
        spec = json.loads(EXAMPLE_SPEC.read_text(encoding="utf-8"))

        # Commercial MCC (e.g. 450 KR) must fail closed unless explicitly overridden
        bad_plmn = json.loads(json.dumps(spec))
        bad_plmn["plmn"]["mcc"] = "450"
        bad_plmn["subscribers"][0]["imsi"] = "450010000000001"
        with self.assertRaises(ValueError):
            validate_5g_spec(bad_plmn, allow_custom_plmn=False)
        # Explicit opt-in succeeds
        ok = validate_5g_spec(bad_plmn, allow_custom_plmn=True)
        self.assertEqual(ok["plmn"]["mcc"], "450")

        # Missing RF safety acknowledgement must fail closed
        no_ack = json.loads(json.dumps(spec))
        no_ack["rf_safety_ack"] = "NONE"
        with self.assertRaises(ValueError):
            validate_5g_spec(no_ack)

        # Short Milenage key must fail closed
        bad_key = json.loads(json.dumps(spec))
        bad_key["subscribers"][0]["k"] = "1234"
        with self.assertRaises(ValueError):
            validate_5g_spec(bad_key)

    def test_kernel_sctp_and_gtp_enabled_in_server_fragments(self):
        ran_frag = (ROOT / "profiles/ran-5g/kernel-5g-sctp-sdr.fragment").read_text(encoding="utf-8")
        for sym in ("CONFIG_IP_SCTP=y", "CONFIG_INET_SCTP_DIAG=y", "CONFIG_NF_CT_PROTO_SCTP=y", "CONFIG_GTP=y", "CONFIG_TUN=y"):
            self.assertIn(sym, ran_frag)

        for frag_rel in (
            "devices/samsung/sm-g991n/kernel/configs/sm-g991n-r1-server.fragment",
            "devices/samsung/sm-g955n/kernel/configs/sm-g955n-r28-server.fragment",
            "devices/samsung/sm-g988n/kernel/configs/sm-g988n-server.fragment",
            "devices/qemu/arm64-virt/kernel/configs/qemu-arm64-virt-server.fragment",
        ):
            txt = (ROOT / frag_rel).read_text(encoding="utf-8")
            self.assertIn("CONFIG_IP_SCTP=y", txt, f"Missing SCTP in {frag_rel}")
            self.assertIn("CONFIG_GTP=y", txt, f"Missing GTP in {frag_rel}")


if __name__ == "__main__":
    unittest.main()
