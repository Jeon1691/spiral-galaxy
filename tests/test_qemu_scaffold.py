# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for tools/run_qemu_scaffold.py across QEMU ARM64 virt and MediaTek scaffolds."""

import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import run_qemu_scaffold as rqs  # noqa: E402


def small_profile():
    profile = json.loads((REPO_ROOT / "devices/qemu/arm64-virt/port.json").read_text())
    profile["storage"].update(
        size_512b=16384,
        sealed_root_bytes=65536,
        writable_offset_bytes=1024 * 1024,
        writable_length_bytes=2 * 1024 * 1024,
    )
    return profile


class TestQemuScaffold(unittest.TestCase):
    def test_dry_run_qemu_arm64_virt_port(self):
        port = REPO_ROOT / "devices/qemu/arm64-virt/port.json"
        res = rqs.run_dry_run(port)
        self.assertEqual(res["status"], "QEMU_SCAFFOLD_DRY_RUN_OK")
        self.assertEqual(res["device_id"]["manufacturer"], "qemu")
        self.assertEqual(res["device_id"]["model"], "ARM64-VIRT")
        self.assertEqual(res["port_status"], "vm-verified")
        self.assertEqual(res["geometry"]["write_window_512b"], [2099200, 18876416])
        self.assertEqual(res["geometry"]["writable_mib"], 8192)
        self.assertTrue(res["gpt"]["gpt_verified"])
        self.assertEqual(res["gpt"]["partition_name"], "USERDATA")
        self.assertTrue(res["spgroot1_seal"]["tamper_rejected"])

    def test_dry_run_mediatek_tb350fu_qemu_scaffold(self):
        port = REPO_ROOT / "devices/lenovo/tb350fu/port.qemu-scaffold.json"
        res = rqs.run_dry_run(port)
        self.assertEqual(res["status"], "QEMU_SCAFFOLD_DRY_RUN_OK")
        self.assertEqual(res["device_id"]["manufacturer"], "lenovo")
        self.assertEqual(res["device_id"]["model"], "TB350FU")
        self.assertEqual(res["port_status"], "draft")
        self.assertEqual(res["gpt"]["partition_name"], "userdata")
        self.assertEqual(res["geometry"]["write_window_512b"], [2099200, 18876416])
        self.assertTrue(res["spgroot1_seal"]["tamper_rejected"])

    def test_dry_run_samsung_s911n_qemu_scaffold(self):
        port = REPO_ROOT / "devices/samsung/sm-s911n/port.qemu-scaffold.json"
        res = rqs.run_dry_run(port)
        self.assertEqual(res["status"], "QEMU_SCAFFOLD_DRY_RUN_OK")
        self.assertEqual(res["device_id"]["manufacturer"], "samsung")
        self.assertEqual(res["device_id"]["model"], "SM-S911N")
        self.assertEqual(res["port_status"], "draft")
        self.assertEqual(res["gpt"]["partition_name"], "userdata")
        self.assertEqual(res["geometry"]["write_window_512b"], [2099200, 18876416])
        self.assertTrue(res["spgroot1_seal"]["tamper_rejected"])

    def test_outside_window_invariance_detects_post_window_mutation(self):
        port = REPO_ROOT / "devices/qemu/arm64-virt/port.json"
        profile = json.loads(port.read_text(encoding="utf-8"))
        geom = rqs.validate_port_geometry(profile)
        with tempfile.TemporaryDirectory() as td:
            disk = Path(td) / "disk.raw"
            rqs.write_gpt_disk(disk, geom)
            before = rqs.compute_outside_hashes(disk, geom, sentinel_len=4096)

            # Writing strictly INSIDE the 8 GiB window must leave all outside hashes unchanged
            inside_off = geom["part_offset_bytes"] + geom["writable_offset_bytes"] + 4096
            with disk.open("r+b") as f:
                f.seek(inside_off)
                f.write(b"INSIDE_WINDOW_MUTATION_OK")
            after_inside = rqs.compute_outside_hashes(disk, geom, sentinel_len=4096)
            self.assertEqual(before, after_inside)

            # Writing 1 byte AFTER the 8 GiB window must be caught immediately
            outside_off = geom["part_offset_bytes"] + geom["writable_offset_bytes"] + geom["writable_length_bytes"]
            with disk.open("r+b") as f:
                f.seek(outside_off)
                f.write(b"X")
            after_outside = rqs.compute_outside_hashes(disk, geom, sentinel_len=4096)
            self.assertNotEqual(before["post_window_sentinel"], after_outside["post_window_sentinel"])

    def test_rejects_misaligned_or_overlapping_geometry(self):
        port = REPO_ROOT / "devices/qemu/arm64-virt/port.json"
        bad = json.loads(port.read_text(encoding="utf-8"))
        bad["storage"]["writable_offset_bytes"] = 4096
        with self.assertRaises(ValueError):
            rqs.validate_port_geometry(bad)
        bad["storage"]["writable_offset_bytes"] = 1024 ** 3 + 1
        with self.assertRaises(ValueError):
            rqs.validate_port_geometry(bad)

    def test_complete_live_ranges_detect_distant_changes_and_truncation(self):
        geom = rqs.validate_port_geometry(small_profile())
        with tempfile.TemporaryDirectory() as td:
            disk = Path(td) / "disk.raw"
            rqs.write_gpt_disk(disk, geom)
            before = rqs.compute_outside_hashes(disk, geom)
            window_end = geom["write_window_512b"][1] * 512
            with disk.open("r+b") as f:
                # Beyond the previous 1 MiB sentinel, still inside the partition.
                f.seek(window_end + 2 * 1024 * 1024)
                f.write(b"X")
            after = rqs.compute_outside_hashes(disk, geom)
            self.assertNotEqual(before["after_window"], after["after_window"])
            with disk.open("r+b") as f:
                # Check the gap between the primary GPT and the partition.
                f.seek(128 * 1024)
                f.write(b"Y")
            self.assertNotEqual(before["before_window"], rqs.compute_outside_hashes(disk, geom)["before_window"])
            with disk.open("r+b") as f:
                f.truncate(geom["total_bytes"] - 1)
            with self.assertRaisesRegex(ValueError, "Disk size"):
                rqs.compute_outside_hashes(disk, geom)

    def test_partial_verifier_arguments_are_rejected_before_boot(self):
        for flag in ("verify_root_bin", "release_key_pem", "rootfs_ext4"):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, "--verify-root-bin"):
                rqs.run_live_qemu(Path("port"), Path("kernel"), Path("stage"), **{flag: Path("file")})


class TestLiveReporting(unittest.TestCase):
    """Run host orchestration against synthetic serial logs. No guest is booted."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.port = self.root / "port.json"
        self.port.write_text(json.dumps(small_profile()))
        self.kernel = self.root / "Image"
        self.kernel.write_bytes(b"fixture")
        self.stage = self.root / "stage"
        self.stage.mkdir()
        (self.stage / "init").write_text("original")
        self.ev = self.root / "evidence"
        self.inits = []
        self.probe_bytes = []

    def simulate(self, *, signed=False, ota=False, omit=None, failed_boot=None, common=False, failed_step=None):
        args = {"common_init_probe": common}
        if signed:
            keys = rqs.build_release.init_keys(self.root / "keys")
            args.update(verify_root_bin=self.kernel, release_key_pem=Path(keys["private_key"]))
        if ota:
            args["ota_slot_bin"] = self.kernel
        run = subprocess.run
        which = rqs.shutil.which

        def fake_qemu(cmd, **kwargs):
            if cmd[0] != "mock-qemu":
                return run(cmd, **kwargs)
            n = len(self.inits)
            stage = Path(cmd[cmd.index("-initrd") + 1]).parent / "stage"
            init = (stage / "init").read_text()
            self.inits.append(init)
            run(["sh", "-n", str(stage / "init")], check=True)
            audit = "usr/bin/spiral-userdata-audit"
            self.assertEqual((stage / audit).read_bytes(), (REPO_ROOT / "runtime/initramfs-common" / audit).read_bytes())
            drive = cmd[cmd.index("-drive") + 1]
            probe = common and n == 1
            if common and n > 1:
                n -= 1
            self.assertEqual("readonly=on" in drive, n == 0 or probe)
            with Path(drive.split("file=")[1].split(",")[0]).open("rb") as disk:
                disk.seek(1024 * 1024 + 4096)
                self.probe_bytes.append(disk.read(1))
            if probe:
                self.assertEqual(init, (REPO_ROOT / "runtime/initramfs-common/init").read_text())
                self.assertIn("ROOTFS_WAITING_FOR_APPROVED_BUNDLE", (stage / "usr/bin/usb-diag").read_text())
                markers = [
                    "SPIRALGALAXY_EARLY_USERSPACE", "SPIRAL_DEVICE_TREE_MATCH=ARM64-VIRT",
                    "SPIRAL_AUTOSTART=DISK_AUTOSTART_FALLBACK_SEAL_OR_DEPLOYMENT_STAGE_77",
                    "SPIRAL_STAGE_USB_DIAG", "SCAFFOLD_COMMON_INIT_FALLBACK_OK",
                ]
            elif n == 0:
                markers = ["SCAFFOLD_DT_OK", "SCAFFOLD_SHARED_AUDIT_OK"]
                if signed:
                    markers.append("SCAFFOLD_TAMPER_REJECTED_OK")
            else:
                markers = [
                    "SCAFFOLD_GPT_GEOMETRY_OK", "SCAFFOLD_OOB_WRITE_REJECTED_OK", "SCAFFOLD_OVERLAYFS_OK",
                    f"BOOT_ID={uuid.UUID(int=n)}", f"BOOT_COUNT={n}", f"SCAFFOLD_COLDBOOT_{n}_OK",
                ]
                if signed:
                    markers.extend(["SEALED_ROOT_HASH_AND_SIGNATURE_OK", "SCAFFOLD_SPGROOT1_VERIFIED_OK"])
                if ota and n == 1:
                    markers.append("SCAFFOLD_OTA_STATE_MACHINE_OK")
                if failed_step:
                    markers = [failed_step, "SCAFFOLD_COLDBOOT_FAILED"]
            kwargs["stdout"].write("\n".join(m for m in markers if m != omit).encode())
            if n == failed_boot:
                self.assertTrue(kwargs["check"])
                raise subprocess.CalledProcessError(1, cmd)

        def lookup(binary):
            return "mock-qemu" if binary == "qemu-system-aarch64" else which(binary)

        with patch.object(rqs.shutil, "which", lookup), patch.object(rqs.subprocess, "run", fake_qemu), \
             patch.object(rqs.build_release, "render_port", return_value={"device_conf": "# fixture\n"}):
            return rqs.run_live_qemu(self.port, self.kernel, self.stage, evidence_dir=self.ev, **args)

    def test_partial_does_not_claim_unexecuted_checks(self):
        result = self.simulate()
        self.assertEqual(result["status"], "QEMU_SCAFFOLD_COMPONENTS_PARTIAL")
        for name in ("spgroot1", "tamper_fallback", "ota_state_machine", "full_common_init"):
            self.assertEqual(result["checks"][name], "skipped")
        for name in ("spgroot1_crypto_verified", "tamper_rejected", "ab_ota_rollback_verified"):
            self.assertIsNone(result[name])
        self.assertIn("/usr/bin/spiral-userdata-audit", self.inits[0])
        self.assertNotIn("SCAFFOLD_TAMPER_REJECTED_OK", self.inits[0])
        self.assertNotIn("SCAFFOLD_SPGROOT1_VERIFIED_OK", self.inits[1])
        self.assertEqual((self.stage / "init").read_text(), "original")

    def test_complete_component_checks_and_tamper_restoration(self):
        result = self.simulate(signed=True, ota=True)
        self.assertEqual(result["status"], "QEMU_SCAFFOLD_COMPONENTS_PASSED")
        self.assertEqual(result["scope"], "qemu_components")
        self.assertEqual(result["payload"], "synthetic")
        self.assertEqual(result["checks"]["full_common_init"], "skipped")
        self.assertTrue(result["tamper_rejected"])
        self.assertTrue(result["ota_state_machine_verified"])
        self.assertIsNone(result["ab_ota_rollback_verified"])
        self.assertIn("/usr/bin/spiral-autostart-from-userdata", self.inits[0])
        self.assertNotIn("> /run/spiral-diag/boot-mode", self.inits[0])
        self.assertIn('confirm "$meta" "$sel3"', self.inits[1])
        self.assertEqual(self.probe_bytes, [b"\x01", b"\x00", b"\x00", b"\x00"])

    def test_common_init_probe_uses_shared_pid_one_and_tampered_readonly_disk(self):
        result = self.simulate(signed=True, ota=True, common=True)
        self.assertEqual(result["checks"]["common_init_fallback"], "passed")
        self.assertEqual(result["checks"]["full_common_init"], "skipped")
        self.assertEqual(self.probe_bytes, [b"\x01"] * 2 + [b"\x00"] * 3)

    def test_common_init_probe_requires_actual_recovery(self):
        with self.assertRaisesRegex(RuntimeError, "Common init fallback failed"):
            self.simulate(signed=True, common=True, omit="SCAFFOLD_COMMON_INIT_FALLBACK_OK")
        result = json.loads((self.ev / "qualification-summary.json").read_text())
        self.assertEqual(result["checks"]["common_init_fallback"], "failed")

    def test_nonzero_verifier_exit_marks_check_failed(self):
        with self.assertRaisesRegex(RuntimeError, "reported failure"):
            self.simulate(signed=True, failed_step="SCAFFOLD_SPGROOT1_BEGIN")
        result = json.loads((self.ev / "qualification-summary.json").read_text())
        self.assertEqual(result["checks"]["spgroot1"], "failed")

    def test_nonzero_ota_exit_marks_check_failed(self):
        with self.assertRaisesRegex(RuntimeError, "reported failure"):
            self.simulate(ota=True, failed_step="SCAFFOLD_OTA_BEGIN")
        result = json.loads((self.ev / "qualification-summary.json").read_text())
        self.assertEqual(result["checks"]["ota_state_machine"], "failed")

    def test_missing_tamper_result_fails_with_retained_log(self):
        with self.assertRaisesRegex(RuntimeError, "activation rejection"):
            self.simulate(signed=True, omit="SCAFFOLD_TAMPER_REJECTED_OK")
        result = json.loads((self.ev / "qualification-summary.json").read_text())
        self.assertEqual(result["checks"]["tamper_fallback"], "failed")
        self.assertEqual(result["checks"]["cold_boots"], "not_run")
        self.assertTrue((self.ev / "qemu-negative-test.log").is_file())

    def test_success_marker_alone_does_not_replace_verifier_output(self):
        with self.assertRaisesRegex(RuntimeError, "verifier output"):
            self.simulate(signed=True, omit="SEALED_ROOT_HASH_AND_SIGNATURE_OK")
        result = json.loads((self.ev / "qualification-summary.json").read_text())
        self.assertEqual(result["checks"]["spgroot1"], "failed")

    def test_failed_process_preserves_logs_and_prior_report(self):
        self.ev.mkdir()
        prior = self.ev / "qualification-summary.json"
        prior.write_text("prior report")
        with self.assertRaises(subprocess.CalledProcessError):
            self.simulate(failed_boot=2)
        self.assertEqual(prior.read_text(), "prior report")
        report, = self.ev.glob("run-*/qualification-summary.json")
        result = json.loads(report.read_text())
        self.assertEqual(result["status"], "QEMU_SCAFFOLD_COMPONENTS_FAILED")
        self.assertEqual(result["checks"]["cold_boots"], "failed")
        self.assertIn("BOOT_COUNT=2", (report.parent / "qemu-coldboot-2.log").read_text())


if __name__ == "__main__":
    unittest.main()
