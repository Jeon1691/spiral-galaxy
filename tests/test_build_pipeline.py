# SPDX-License-Identifier: GPL-2.0-only
import stat
import tempfile
import unittest
from pathlib import Path

from tools.build_release import build_plan, init_keys, seal_rootfs, verify_seal

ROOT = Path(__file__).resolve().parents[1]


class BuildPipelineTests(unittest.TestCase):
    def test_init_keys_and_seal_verify_roundtrip_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            keys = init_keys(tdp / "keys")
            priv = Path(keys["private_key"])
            pub = Path(keys["public_der"])
            hdr = Path(keys["public_header"])

            self.assertTrue(priv.is_file())
            self.assertEqual(stat.S_IMODE(priv.stat().st_mode), 0o600)
            self.assertEqual(pub.stat().st_size, 44)
            self.assertIn("release_pub[32]", hdr.read_text(encoding="utf-8"))

            # Refuse accidental overwrite without --force
            with self.assertRaises(FileExistsError):
                init_keys(tdp / "keys", force=False)

            # Seal a 64 KiB synthetic rootfs and verify
            raw = tdp / "rootfs.ext4"
            raw.write_bytes(b"SPIRAL_TEST_ROOTFS" + b"\x00" * (65536 - 18))
            sealed = tdp / "rootfs.sealed.img"
            sres = seal_rootfs(raw, priv, sealed)
            self.assertEqual(sres["payload_bytes"], 65536)
            self.assertEqual(sres["sealed_bytes"], 65536 + 4096)

            vres = verify_seal(sealed, pub)
            self.assertTrue(vres["verified"])
            self.assertEqual(vres["sha256"], sres["sha256"])

            # Flip 1 byte in payload -> verify_seal must fail closed
            buf = bytearray(sealed.read_bytes())
            buf[4096] ^= 0x01
            tampered = tdp / "tampered.img"
            tampered.write_bytes(bytes(buf))
            with self.assertRaises(ValueError):
                verify_seal(tampered, pub)

    def test_build_plan_matches_all_hardware_verified_ports(self):
        ports = [
            ("devices/samsung/sm-g955n/port.json", "tools/sboot_sparse.py", "tools/pack_boot.py", 9216),
            ("devices/samsung/sm-g988n/port.json", "tools/aosp_sparse.py", "tools/pack_boot.py", 8192),
            ("devices/google/pixel-10/port.json", "tools/aosp_sparse.py", "tools/pack_gki_v4.py", 8192),
            ("devices/qemu/arm64-virt/port.json", "tools/run_qemu_scaffold.py", "tools/run_qemu_scaffold.py", 8192),
        ]
        with tempfile.TemporaryDirectory() as td:
            for rel, expected_sparse, expected_boot, expected_mib in ports:
                out = Path(td) / Path(rel).parent.name
                plan = build_plan(ROOT / rel, out, repo_root=ROOT)
                self.assertTrue(plan["header_matches_committed"], f"Header drift for {rel}")
                self.assertEqual(plan["writable_mib"], expected_mib)
                steps = {s["step"]: s for s in plan["pipeline_steps"]}
                self.assertEqual(steps["encode_sparse"]["tool"], expected_sparse)
                self.assertEqual(steps["repack_boot"]["tool"], expected_boot)
                self.assertTrue((out / "build-plan.json").is_file())
                self.assertTrue((out / "spiral-device.conf").is_file())


if __name__ == "__main__":
    unittest.main()
