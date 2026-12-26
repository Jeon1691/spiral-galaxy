# SPDX-License-Identifier: GPL-2.0-only
import fcntl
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
            r_conf = self._run_slot("confirm", st, r_sel.stdout.strip())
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

    def test_confirmation_requires_selected_trial_even_for_legacy_state(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "slot.state"
            st = str(state)
            self.assertEqual(self._run_slot("stage", st, "b", "2", "1").returncode, 0)
            unselected = "SLOT=b MODE=TRIAL TRIAL_LEFT=1 ACTIVE=a GENERATION=2"
            before = state.read_bytes()
            self.assertEqual(self._run_slot("confirm", st, unselected).returncode, 72)
            self.assertEqual(before, state.read_bytes())

            # Old state files have no record of selection. Only the next select may set it.
            state.write_bytes(before.replace(b"TRIAL_SELECTED=0\n", b""))
            self.assertEqual(self._run_slot("confirm", st, unselected).returncode, 72)
            trial = self._run_slot("select", st).stdout.strip()
            self.assertIn("MODE=TRIAL TRIAL_LEFT=0", trial)
            before = state.read_bytes()
            self.assertEqual(self._run_slot("confirm", st).returncode, 72)
            self.assertEqual(self._run_slot("confirm", st, unselected).returncode, 72)
            self.assertEqual(before, state.read_bytes())
            self.assertEqual(self._run_slot("confirm", st, trial).returncode, 0)
            self.assertEqual(self._run_slot("stage", st, "a", "3").returncode, 68)

    def test_ota_preflight_leaves_slots_and_state_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            state = d / "slot.state"
            a, b, image = d / "a", d / "b", d / "image"
            a.write_bytes(b"a" * 4096)
            b.write_bytes(b"b" * 4096)
            image.write_bytes(b"x" * 4096)
            marker = d / "verified"
            verifier = d / "verify"
            verifier.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
            verifier.chmod(0o755)

            def rejected(expected, generation="2", trials="1", size="4096"):
                before = state.read_bytes() if state.exists() else None
                slots = a.read_bytes(), b.read_bytes()
                r = subprocess.run([
                    "sh", str(OTA_APPLY), "--state-file", str(state),
                    "--slot-tool", str(self.bin), "--verifier", str(verifier),
                    "--slot-a-dev", str(a), "--slot-b-dev", str(b),
                    "--image", str(image), "--generation", generation,
                    "--trials", trials, "--slot-size", size,
                ], capture_output=True, text=True)
                self.assertEqual(r.returncode, expected, r.stderr)
                self.assertFalse(marker.exists(), "preflight must precede image processing")
                self.assertEqual(before, state.read_bytes() if state.exists() else None)
                self.assertEqual(slots, (a.read_bytes(), b.read_bytes()))

            for generation in ("bad", " -2", "-1", str(2**64)):
                rejected(64, generation=generation)
            rejected(67, generation="1")
            for trials in ("0", "4", "bad"):
                rejected(64, trials=trials)
            rejected(65, size="4095")
            rejected(65, size="4097")
            b.write_bytes(b"b" * 4095)
            rejected(65)
            b.write_bytes(b"b" * 4096)
            fd = os.open(d, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                rejected(75)
            finally:
                os.close(fd)

            st = str(state)
            self.assertEqual(self._run_slot("stage", st, "b", "2", "1").returncode, 0)
            rejected(75, generation="3")
            trial = self._run_slot("select", st).stdout.strip()
            rejected(75, generation="3")
            self.assertEqual(self._run_slot("confirm", st, trial).returncode, 0)
            rejected(66, generation="3")
            state.write_text("GENERATION=2\n")
            rejected(65)

    def test_failed_ota_bind_disables_apply_but_allows_server_startup(self):
        source = (OTA_APPLY.parent / "spiral-debian-server").read_text()
        bind = source[source.index("ota_src="):source.index('if [ ! -x "$overlay/usr/local/bin/spiral-service"')]
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            marker = d / "ota-state-dir"
            marker.write_text("stale")
            script = """
set -eu
priv=./private
overlay=./overlay
log=./log
busybox() { case "$1" in mkdir|rm) "$@" ;; *) exit 99 ;; esac; }
mountpoint_ok() { [ "$1" = "$priv/persist-state" ]; }
mount() { echo attempted; return 1; }
""" + bind.replace("/run/spiral-diag/", "./") + "\necho continuing\n"
            r = subprocess.run(["sh", "-c", script], cwd=d, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("continuing", r.stdout)
            self.assertIn("attempted", (d / "log").read_text())
            self.assertIn("OTA_STATE_BIND_FAILED", (d / "log").read_text())
            self.assertFalse(marker.exists())

    def test_partition_apply_requires_live_bind_and_booted_slot_a(self):
        # Rewrite absolute paths in a private copy. A stub stops the successful
        # case at check-stage, before any partition or image operation.
        script = OTA_APPLY.read_text().replace("/etc/spiral-device.conf", "./config")
        script = script.replace("/var/lib/spiral-ota", "./ota").replace("/run/spiral-diag", "./diag")
        script = 'stat() { echo 42:99; }\n' + script
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "ota").mkdir()
            (d / "diag").mkdir()
            (d / "image").write_bytes(b"image")
            (d / "diag/boot-mode").write_text("DISK_OVERLAY\n")
            marker = d / "diag/ota-state-dir"
            boot = d / "diag/ota-slot"
            active_a = "SLOT=a MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=a GENERATION=1\n"
            boot.write_text(active_a)
            tool = d / "tool"
            tool.write_text('#!/bin/sh\necho "$1" >&2\nexit 98\n')
            tool.chmod(0o755)

            def check(message, *extra, code=65):
                r = subprocess.run([
                    "sh", "-c", script, "sh", "--image", "./image", "--generation", "2",
                    "--slot-tool", "./tool", "--verifier", "./tool", "--part-dev", "./absent", *extra,
                ], cwd=d, capture_output=True, text=True)
                self.assertEqual(r.returncode, code, r.stderr)
                self.assertEqual(r.stderr.strip(), message)
                self.assertFalse((d / "ota/slot.state").exists())

            check("OTA_STATE_BIND_REQUIRED")
            marker.write_text("42:98\n")
            check("OTA_STATE_BIND_REQUIRED")
            marker.write_text("42:99\n")
            check("OTA_STATE_BIND_REQUIRED", "--state-file", "./elsewhere")
            boot.unlink()
            check("OTA_STAGE_REQUIRES_BOOT_A")
            for line in (
                "SLOT=b MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=b GENERATION=2\n",
                "SLOT=b MODE=TRIAL TRIAL_LEFT=1 ACTIVE=a GENERATION=2\n",
                active_a.replace("CONFIRMED", "FALLBACK_SLOT_B_ERR_80"),
                active_a + active_a,
            ):
                boot.write_text(line)
                check("OTA_STAGE_REQUIRES_BOOT_A")
            for mode in ("CONFIRMED", "ROLLBACK_TO_ACTIVE"):
                boot.write_text(active_a.replace("CONFIRMED", mode))
                check("check-stage", code=98)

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

            def apply(path):
                return subprocess.run(
                    [
                        "sh", str(OTA_APPLY),
                        "--image", str(path),
                        "--generation", "2",
                        "--state-file", str(state_file),
                        "--slot-a-dev", str(slot_a),
                        "--slot-b-dev", str(slot_b),
                        "--slot-size", str(sealed.stat().st_size),
                        "--verifier", str(verifier),
                        "--slot-tool", str(self.bin),
                    ],
                    capture_output=True, text=True,
                )

            # 1. Tampered image must fail closed with rc=77 and leave slot_b untouched
            bad = tdp / "tampered.img"
            bad_bytes = bytearray(sealed.read_bytes())
            bad_bytes[128] ^= 0x01
            bad.write_bytes(bytes(bad_bytes))
            r_bad = apply(bad)
            self.assertEqual(r_bad.returncode, 77, r_bad.stderr)
            self.assertEqual(slot_b.read_bytes(), b"\x00" * sealed.stat().st_size)

            # 2. Valid signed image writes Slot B, re-verifies on disk, and stages trial
            r_ok = apply(sealed)
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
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
            def confirm(expected):
                before = state_file.read_bytes()
                result = subprocess.run(["sh", str(OTA_CONFIRM), str(state_file)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected:
                    self.assertEqual(state_file.read_bytes(), before)
                return result.stdout

            confirm(70)
            (diag / "boot-mode").write_text("DISK_OVERLAY\n")
            confirm(71)
            health.write_text("SPIRAL_DEBIAN_OK\n")
            boot = diag / "ota-slot"
            confirm(72)  # Missing immutable boot diagnostic.
            boot.write_text("SLOT=a MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=a GENERATION=1\n")
            confirm(72)  # Still on the old root.
            first_trial = self._run_slot("select", str(state_file)).stdout
            (diag / "ota-slot-live").write_text(first_trial)
            boot.write_text("SLOT=a MODE=FALLBACK_SLOT_B_ERR_80 TRIAL_LEFT=0 ACTIVE=a GENERATION=1\n")
            confirm(72)  # Fallback must win over the mutable live status.
            final_trial = self._run_slot("select", str(state_file)).stdout
            for invalid in (
                first_trial,
                final_trial.replace("GENERATION=2", "GENERATION=3"),
                final_trial.replace("SLOT=b", "SLOT=a"),
                final_trial.replace("MODE=TRIAL", "MODE=CONFIRMED"),
            ):
                boot.write_text(invalid)
                confirm(72)
            boot.write_text(final_trial)
            self.assertIn("OTA_CONFIRMED ACTIVE=b GENERATION=2", confirm(0))
            self.assertEqual(slot_a.read_bytes(), b"\x00" * sealed.stat().st_size)


if __name__ == "__main__":
    unittest.main()
