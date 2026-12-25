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

    def test_sboot_sparse_rejects_aosp_pixel10_port_profile(self):
        with self.assertRaises(ValueError):
            storage_from_port_profile(ROOT / "devices/google/pixel-10/port.json")

    def test_pack_boot_v2_repacks_header_and_preserves_dtb(self):
        import struct
        from tools.pack_boot import repack_boot

        page = 4096
        orig_kernel = b"K" * 5000
        orig_ramdisk = b"R" * 1024
        orig_dtb = b"\xd0\x0d\xfe\xed" + b"D" * 512
        head = bytearray(page)
        head[0:8] = b"ANDROID!"
        struct.pack_into(
            "<10I", head, 8,
            len(orig_kernel), 0x8000, len(orig_ramdisk), 0x2000000,
            0, 0, 0x100, page, 2, 0,
        )
        struct.pack_into("<IQ", head, 1648, len(orig_dtb), 0x1F00000)

        def pad(b: bytes) -> bytes:
            return b + bytes(-len(b) % page)

        stock = bytes(head) + pad(orig_kernel) + pad(orig_ramdisk) + pad(orig_dtb) + b"SEANDROIDENFORCE"
        loader = b"L" * 4096
        repacked = repack_boot(stock, loader)
        self.assertLessEqual(len(repacked), len(stock))
        self.assertTrue(repacked.endswith(b"SEANDROIDENFORCE"))
        new_ksize = struct.unpack_from("<I", repacked, 8)[0]
        self.assertEqual(new_ksize, len(loader))
        self.assertIn(orig_dtb, repacked)
        self.assertIn(loader, repacked)


if __name__ == "__main__":
    unittest.main()
