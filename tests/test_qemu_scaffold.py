# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for tools/run_qemu_scaffold.py across QEMU ARM64 virt and MediaTek scaffolds."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import run_qemu_scaffold as rqs  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
