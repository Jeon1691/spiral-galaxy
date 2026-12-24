# SPDX-License-Identifier: GPL-2.0-only
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tools.fetch_upstream_patches import validate_manifest
from tools.sboot_sparse import storage_from_port_profile

ROOT = Path(__file__).resolve().parents[1]


class DevicePortsTests(unittest.TestCase):
    def test_all_device_port_profiles_have_valid_json_and_matching_catalog(self):
        ports = sorted((ROOT / "devices").glob("*/*/port.json"))
        self.assertGreaterEqual(len(ports), 1, "Expected at least one device port.json")
        for port_file in ports:
            mfr_dir = port_file.parents[1].name
            model_dir = port_file.parent.name
            if mfr_dir.startswith("_"):
                continue
            data = json.loads(port_file.read_text(encoding="utf-8"))
            self.assertEqual(data["id"]["manufacturer"], mfr_dir)
            self.assertEqual(data["id"]["model"].lower(), model_dir)
            cat_file = ROOT / "catalog/ports" / f"{mfr_dir}.json"
            self.assertTrue(cat_file.is_file(), f"Missing catalog file {cat_file}")

    def test_all_upstream_patch_manifests_validate_offline(self):
        manifests = sorted((ROOT / "devices").glob("*/*/kernel/UPSTREAM-PATCHES.json"))
        self.assertGreaterEqual(len(manifests), 1)
        for m in manifests:
            data = json.loads(m.read_text(encoding="utf-8"))
            validate_manifest(data)
            r = subprocess.run(
                [sys.executable, str(ROOT / "tools/fetch_upstream_patches.py"), "--manifest", str(m), "--check-only"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("MANIFEST_VALID", r.stdout)

    def test_sboot_sparse_reads_g955n_port_profile(self):
        blk, raw_prefix, max_sectors = storage_from_port_profile(
            ROOT / "devices/samsung/sm-g955n/port.json"
        )
        self.assertEqual(blk, 4096)
        self.assertEqual(raw_prefix, 768 * 1024 * 1024 + 4096)
        self.assertEqual(max_sectors, 239894528)


if __name__ == "__main__":
    unittest.main()
