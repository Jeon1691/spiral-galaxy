# SPDX-License-Identifier: GPL-2.0-only
import json
import stat
import tempfile
import unittest
from pathlib import Path

from tools.build_release import build_plan, init_keys, render_port, seal_rootfs, verify_seal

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

    def test_reject_invalid_size_before_touching_seal_output(self):
        with tempfile.TemporaryDirectory() as td:
            raw, key, out = (Path(td) / name for name in ("input", "unused", "output"))
            key.touch()
            out.write_bytes(b"previous")
            for size in (0, 4095, 1 << 32):
                with raw.open("wb") as handle:
                    handle.truncate(size)
                with self.assertRaisesRegex(ValueError, "uint32"):
                    seal_rootfs(raw, key, out)
                self.assertEqual(out.read_bytes(), b"previous")

    def test_release_render_rejects_bad_catalog_identity_and_ota_overlap(self):
        source = ROOT / "devices/samsung/sm-g991n/port.json"
        with tempfile.TemporaryDirectory() as td:
            port = Path(td) / "port.json"
            for section, key, bad in [("id", "model", "UNKNOWN-PORT"), ("storage", "state_length_bytes", 9 << 30)]:
                data = json.loads(source.read_text())
                data[section][key] = bad
                port.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "Port rendering failed"):
                    render_port(port, "00000000-0000-4000-8000-000000000001")

    def test_plan_normalizes_state_uuid_and_rejects_invalid_before_writing(self):
        port = ROOT / "devices/samsung/sm-g991n/port.json"
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "plan"
            for invalid in ("", "bad", "00000000-0000-0000-0000-000000000000"):
                with self.assertRaises(ValueError):
                    build_plan(port, out, state_uuid=invalid)
                self.assertFalse(out.exists())
            uuid = "A0B0C0D0-0000-4000-8000-000000000001"
            plan = build_plan(port, out, state_uuid=uuid)
            self.assertEqual(plan["state_uuid"], uuid.lower())
            self.assertIn(f"SPIRAL_STATE_UUID='{uuid.lower()}'", (out / "spiral-device.conf").read_text())

    def test_build_plan_matches_all_hardware_verified_ports(self):
        ports = [
            ("devices/samsung/sm-g955n/port.json", "tools/sboot_sparse.py", "tools/pack_boot.py", 9216),
            ("devices/samsung/sm-g991n/port.json", "tools/aosp_sparse.py", "tools/pack_boot.py", 9216),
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
                self.assertEqual(plan["state_length_bytes"], 8 << 30)
                conf = (out / "spiral-device.conf").read_text()
                self.assertIn("SPIRAL_STATE_LENGTH='8589934592'", conf)
                if expected_mib == 9216:
                    self.assertEqual(plan["ota_slot_b_offset_bytes"], 9 << 30)
                    self.assertIn("SPIRAL_OTA_SLOT_B_OFFSET='9663676416'", conf)
                else:
                    self.assertIsNone(plan["ota_slot_b_offset_bytes"])
                    self.assertNotIn("SPIRAL_OTA_SLOT_B_OFFSET", conf)
                steps = {s["step"]: s for s in plan["pipeline_steps"]}
                self.assertEqual(steps["encode_sparse"]["tool"], expected_sparse)
                self.assertEqual(steps["repack_boot"]["tool"], expected_boot)
                self.assertTrue((out / "build-plan.json").is_file())
                self.assertTrue((out / "spiral-device.conf").is_file())


if __name__ == "__main__":
    unittest.main()
