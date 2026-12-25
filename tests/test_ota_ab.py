# SPDX-License-Identifier: GPL-2.0-only
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.build_release import init_keys, seal_rootfs, verify_seal

ROOT = Path(__file__).resolve().parents[1]
OTA_SLOT_C = ROOT / "verifiers/spiral-ota-slot.c"
OTA_APPLY = ROOT / "runtime/initramfs-common/usr/bin/spiral-ota-apply"
OTA_CONFIRM = ROOT / "runtime/initramfs-common/usr/bin/spiral-ota-confirm"


class OtaAbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.bin = Path(cls._td.name) / "spiral-ota-slot"
        subprocess.run(
            ["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(OTA_SLOT_C), "-o", str(cls.bin)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _run_slot(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.bin), *args], capture_output=True, text=True, check=False)

    def test_stage_trial_confirm_and_anti_downgrade(self):
        with tempfile.TemporaryDirectory() as td:
            st = str(Path(td) / "ota-slots.conf")

            # Missing state defaults safely to Slot A CONFIRMED
            r0 = self._run_slot("select", st)
            self.assertEqual(r0.returncode, 0, r0.stderr)
            self.assertIn("SLOT=a MODE=CONFIRMED", r0.stdout)

            # Reject staging onto active slot 'a' and reject downgrade/equal generation
            self.assertEqual(self._run_slot("stage", st, "a", "2").returncode, 66)
            self.assertEqual(self._run_slot("stage", st, "b", "1").returncode, 67)

            # Stage Slot B generation 2 with 2 trials
            r_stage = self._run_slot("stage", st, "b", "2", "2")
            self.assertEqual(r_stage.returncode, 0, r_stage.stderr)
            self.assertIn("OTA_STAGED SLOT=b GENERATION=2 TRIAL_LEFT=2", r_stage.stdout)

            # Boot 1 selects Slot B in TRIAL mode and decrements trial counter atomically
            r_sel = self._run_slot("select", st)
            self.assertEqual(r_sel.returncode, 0)
            self.assertIn("SLOT=b MODE=TRIAL TRIAL_LEFT=1 ACTIVE=a GENERATION=2", r_sel.stdout)

            # Confirm promotes Slot B -> ACTIVE
            r_conf = self._run_slot("confirm", st)
            self.assertEqual(r_conf.returncode, 0)
            self.assertIn("OTA_CONFIRMED ACTIVE=b GENERATION=2", r_conf.stdout)

            # Next boot runs Slot B CONFIRMED
            r_next = self._run_slot("select", st)
            self.assertEqual(r_next.returncode, 0)
            self.assertIn("SLOT=b MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=b GENERATION=2", r_next.stdout)

    def test_automatic_rollback_after_unconfirmed_trials(self):
        with tempfile.TemporaryDirectory() as td:
            st = str(Path(td) / "ota-slots.conf")
            self.assertEqual(self._run_slot("stage", st, "b", "2", "2").returncode, 0)

            # Trial 1 crashes / never confirms
            r1 = self._run_slot("select", st)
            self.assertIn("SLOT=b MODE=TRIAL TRIAL_LEFT=1 ACTIVE=a", r1.stdout)

            # Trial 2 crashes / never confirms
            r2 = self._run_slot("select", st)
            self.assertIn("SLOT=b MODE=TRIAL TRIAL_LEFT=0 ACTIVE=a", r2.stdout)

            # Boot 3 automatically rolls back to known-good Slot A!
            r3 = self._run_slot("select", st)
            self.assertEqual(r3.returncode, 0)
            self.assertIn("SLOT=a MODE=ROLLBACK_TO_ACTIVE TRIAL_LEFT=0 ACTIVE=a GENERATION=1", r3.stdout)

            # Subsequent boot remains stably on Slot A CONFIRMED
            r4 = self._run_slot("select", st)
            self.assertIn("SLOT=a MODE=CONFIRMED", r4.stdout)

    def test_ota_apply_and_confirm_end_to_end_with_signed_spgroot1(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            keys = init_keys(tdp / "keys")
            raw = tdp / "rootfs.raw"
            raw.write_bytes(b"DEBIAN12_SLOT_B_IMAGE" + b"\x00" * (65536 - 21))
            sealed = tdp / "rootfs.sealed.img"
            seal_rootfs(raw, Path(keys["private_key"]), sealed)

            slot_a = tdp / "slot_a.img"
            slot_b = tdp / "slot_b.img"
            slot_a.write_bytes(b"\x00" * sealed.stat().st_size)
            slot_b.write_bytes(b"\x00" * sealed.stat().st_size)
            state_file = tdp / "ota-slots.conf"

            # Wrapper verifier delegating to tools/build_release.py verify-seal
            verifier = tdp / "verify-wrapper.sh"
            verifier.write_text(
                f"#!/bin/sh\nset -eu\nexec python3 \"{ROOT / 'tools/build_release.py'}\" verify-seal --sealed \"$1\" --pub \"{keys['public_der']}\"\n",
                encoding="utf-8",
            )
            verifier.chmod(0o755)

            # 1. Tampered image must fail closed with rc=77 and leave slot_b untouched
            bad = tdp / "tampered.img"
            bad_bytes = bytearray(sealed.read_bytes())
            bad_bytes[128] ^= 0x01
            bad.write_bytes(bytes(bad_bytes))
            r_bad = subprocess.run(
                [
                    "sh", str(OTA_APPLY),
                    "--image", str(bad),
                    "--generation", "2",
                    "--state-file", str(state_file),
                    "--slot-a-dev", str(slot_a),
                    "--slot-b-dev", str(slot_b),
                    "--verifier", str(verifier),
                    "--slot-tool", str(self.bin),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_bad.returncode, 77)
            self.assertEqual(slot_b.read_bytes(), b"\x00" * sealed.stat().st_size)

            # 2. Valid signed image writes Slot B, re-verifies on disk, and stages trial
            r_ok = subprocess.run(
                [
                    "sh", str(OTA_APPLY),
                    "--image", str(sealed),
                    "--generation", "2",
                    "--state-file", str(state_file),
                    "--slot-a-dev", str(slot_a),
                    "--slot-b-dev", str(slot_b),
                    "--verifier", str(verifier),
                    "--slot-tool", str(self.bin),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("OTA_STAGED SLOT=b GENERATION=2", r_ok.stdout)
            self.assertTrue(verify_seal(slot_b, Path(keys["public_der"]))["verified"])

            # 3. spiral-ota-confirm refuses until DISK_OVERLAY + SPIRAL_DEBIAN_OK are present
            diag = tdp / "diag"
            diag.mkdir()
            health = tdp / "health.txt"
            env = {
                **os.environ,
                "SPIRAL_OTA_SLOT_TOOL": str(self.bin),
                "SPIRAL_DIAG_DIR": str(diag),
                "SPIRAL_LOOPBACK_HEALTH": str(health),
            }
            r_refuse = subprocess.run(["sh", str(OTA_CONFIRM), str(state_file)], env=env, capture_output=True, text=True)
            self.assertEqual(r_refuse.returncode, 70)

            (diag / "boot-mode").write_text("DISK_OVERLAY\n", encoding="utf-8")
            health.write_text("SPIRAL_DEBIAN_OK\n", encoding="utf-8")
            r_conf = subprocess.run(["sh", str(OTA_CONFIRM), str(state_file)], env=env, capture_output=True, text=True, check=True)
            self.assertIn("OTA_CONFIRMED ACTIVE=b GENERATION=2", r_conf.stdout)


if __name__ == "__main__":
    unittest.main()
