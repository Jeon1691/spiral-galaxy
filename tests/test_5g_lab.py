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
    def test_dns_default_and_override_are_validated(self):
        spec = json.loads(EXAMPLE_SPEC.read_text(encoding="utf-8"))
        core = spec["core"]
        default = core.pop("ue_dns_ip")
        self.assertEqual(validate_5g_spec(spec)["core"]["ue_dns_ip"], default)
        core["ue_dns_ip"] = core["ue_gateway_ip"]
        self.assertEqual(validate_5g_spec(spec)["core"]["ue_dns_ip"], core["ue_gateway_ip"])
        core["ue_dns_ip"] = "invalid"
        with self.assertRaises(ValueError):
            validate_5g_spec(spec)

    def test_rejects_non_ascii_imsi_digits(self):
        spec = json.loads(EXAMPLE_SPEC.read_text(encoding="utf-8"))
        subscriber = spec["subscribers"][0]
        subscriber["imsi"] = subscriber["imsi"][:-1] + "\u0661"
        with self.assertRaisesRegex(ValueError, "imsi"):
            validate_5g_spec(spec)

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

    def test_g988n_usb3_dual_role_config_and_dts_reg_window(self):
        frag = (
            ROOT / "devices/samsung/sm-g988n/kernel/configs/sm-g988n-server.fragment"
        ).read_text(encoding="utf-8")
        for sym in (
            "CONFIG_USB_DWC3_DUAL_ROLE=y",
            "CONFIG_USB_XHCI_HCD=y",
            "CONFIG_USB_ROLE_SWITCH=y",
            "CONFIG_TYPEC_MAX77705=y",
            "CONFIG_PHY_QCOM_QMP_COMBO=y",
        ):
            self.assertIn(sym, frag)

        dts = (
            ROOT / "devices/samsung/sm-g988n/kernel/patches/sm8250-samsung-z3q.dts"
        ).read_text(encoding="utf-8")
        # Regression guard: upstream sm8250.dtsi maps only 0xcd00, which faults at DWC3_LLUCTL(0) 0xd024
        self.assertIn("reg = <0x0 0x0a600000 0x0 0xe000>;", dts)
        self.assertIn('role-switch-default-mode = "peripheral";', dts)
        self.assertIn("vreg_l18a_0p9", dts)

        patch = (
            ROOT / "devices/samsung/sm-g988n/kernel/patches/max77705-usbc-dualrole-pd.patch"
        ).read_text(encoding="utf-8")
        self.assertIn("role_policy", patch)
        self.assertIn("USBC_REG_MAX", patch)

        dockerfile = (
            ROOT / "profiles/ran-5g/Dockerfile.ran-zmq-uhd-arm64"
        ).read_text(encoding="utf-8")
        self.assertIn("FFTW_ESTIMATE", dockerfile)
        self.assertIn("spiral-zmq-rf-broker", dockerfile)
        self.assertIn("USER ranlab", dockerfile)

    def test_expanded_multislice_lab_script_renders_all_configs(self):
        script = ROOT / "profiles/ran-5g/run-5g-sa-expanded-lab.sh"
        self.assertTrue(script.is_file())
        syntax = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "expanded"
            res = subprocess.run(
                ["sh", str(script), "verify-local", str(out_dir)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("VERIFY_LOCAL_OK files=7", res.stdout)
            self.assertIn("--unmute-blocks 0,100", res.stdout)
            gnb = (out_dir / "gnb_multislice.yaml").read_text(encoding="utf-8")
            self.assertIn("sst: 2", gnb)
            self.assertIn("sd: 1", gnb)
            ue2 = (out_dir / "ue2_urllc.conf").read_text(encoding="utf-8")
            self.assertIn("apn = urllc", ue2)
            self.assertIn("nssai-sst = 2", ue2)
            self.assertIn("nssai-sd = 1", ue2)
            s2 = (out_dir / "sec_s2_badk.conf").read_text(encoding="utf-8")
            self.assertIn("00000000000000000000000000000000", s2)
            caddy = (out_dir / "caddy-5gc-metrics.snippet").read_text(encoding="utf-8")
            self.assertIn("handle_path /5gc/*", caddy)
            self.assertIn("10.77.0.2:9090", caddy)

    def test_spiral_usb_role_script_fail_safe_guard_and_policy_switch(self):
        script = ROOT / "profiles/ran-5g/spiral-usb-role.sh"
        self.assertTrue(script.is_file())
        syntax = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        with tempfile.TemporaryDirectory() as td:
            mock_usbc = Path(td) / "usbc"
            mock_usbc.mkdir()
            policy = mock_usbc / "role_policy"
            status_file = mock_usbc / "usb_status"
            pidfile = Path(td) / "guard.pid"
            policy.write_text("peripheral\n", encoding="utf-8")
            status_file.write_text("policy=peripheral applied_role=device\n", encoding="utf-8")

            env = {
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "SPIRAL_USBC_DEV": str(mock_usbc),
                "SPIRAL_WLAN_IFACE": "wlan_nonexistent_test0",
                "SPIRAL_USB_WATCHDOG_PID": str(pidfile),
            }

            # 1. Fail-closed: must refuse host/auto when Wi-Fi interface is down/missing
            refused = subprocess.run(
                ["sh", str(script), "host"], env=env, capture_output=True, text=True
            )
            self.assertEqual(refused.returncode, 1)
            self.assertIn("REFUSED", refused.stderr)
            self.assertEqual(policy.read_text(encoding="utf-8").strip(), "peripheral")

            # 2. Invalid --lease argument must fail with exit code 2
            bad_lease = subprocess.run(
                ["sh", str(script), "host", "--lease", "abc"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad_lease.returncode, 2)

            # 3. Explicit --force-no-wifi switches to host, then peripheral reverts cleanly
            forced = subprocess.run(
                ["sh", str(script), "host", "--force-no-wifi"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(policy.read_text(encoding="utf-8").strip(), "host")

            reverted = subprocess.run(
                ["sh", str(script), "peripheral"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(reverted.returncode, 0, reverted.stderr)
            self.assertEqual(policy.read_text(encoding="utf-8").strip(), "peripheral")

            st = subprocess.run(
                ["sh", str(script), "status"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(st.returncode, 0, st.stderr)
            self.assertIn("wifi_wlan_nonexistent_test0=unhealthy", st.stdout)


if __name__ == "__main__":
    unittest.main()
