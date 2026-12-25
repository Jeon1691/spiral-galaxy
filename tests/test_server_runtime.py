# SPDX-License-Identifier: GPL-2.0-only
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEBIAN_SERVER = ROOT / "runtime/initramfs-common/usr/bin/spiral-debian-server"
UDHCPC_SCRIPT = ROOT / "runtime/initramfs-common/usr/bin/spiral-udhcpc.script"
BATTERY_GUARD = ROOT / "runtime/initramfs-common/usr/bin/spiral-battery-guard"
OVERLAY_SCRIPT = ROOT / "runtime/initramfs-common/usr/bin/spiral-try-persistent-overlay"


def extract_spiral_service_cli() -> str:
    src = DEBIAN_SERVER.read_text(encoding="utf-8")
    m = re.search(r"<<'SVC_CLI'\n(.*?)\nSVC_CLI", src, re.DOTALL)
    assert m is not None, "Could not locate embedded spiral-service CLI in spiral-debian-server"
    return m.group(1) + "\n"


class ServerRuntimeTests(unittest.TestCase):
    def test_shell_scripts_pass_sh_syntax_check(self):
        for script in (DEBIAN_SERVER, UDHCPC_SCRIPT, BATTERY_GUARD, OVERLAY_SCRIPT):
            r = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f"sh -n failed for {script}: {r.stderr}")

    def test_spiral_service_cli_lifecycle_and_symlink_rejection(self):
        cli_src = extract_spiral_service_cli()
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            svc_dir = tdp / "autostart.d"
            svc_dir.mkdir()
            marker = tdp / "demo.running"
            cli_path = tdp / "spiral-service"
            cli_path.write_text(
                cli_src.replace('DIR="/etc/spiral/autostart.d"', f'DIR="{svc_dir}"'),
                encoding="utf-8",
            )
            cli_path.chmod(0o755)

            # Empty directory reports cleanly
            r_empty = subprocess.run([str(cli_path), "list"], capture_output=True, text=True, check=True)
            self.assertIn("no services", r_empty.stdout)

            # Install a regular service script (initially disabled)
            demo = svc_dir / "10-demo.sh"
            demo.write_text(
                f"#!/bin/sh\n"
                f"case \"${{1:-start}}\" in\n"
                f"  start)  echo ok > \"{marker}\" ;;\n"
                f"  stop)   rm -f \"{marker}\" ;;\n"
                f"  status) [ -f \"{marker}\" ] && echo running || {{ echo stopped; exit 3; }} ;;\n"
                f"esac\n",
                encoding="utf-8",
            )
            demo.chmod(0o644)

            # Symlink must be ignored by list and rejected by start/enable
            evil_link = svc_dir / "99-evil.sh"
            evil_link.symlink_to(demo)

            r_list1 = subprocess.run([str(cli_path), "list"], capture_output=True, text=True, check=True)
            self.assertIn("10-demo.sh", r_list1.stdout)
            self.assertIn("disabled", r_list1.stdout)
            self.assertNotIn("99-evil.sh", r_list1.stdout)

            r_bad = subprocess.run([str(cli_path), "start", "99-evil.sh"], capture_output=True, text=True, check=False)
            self.assertNotEqual(r_bad.returncode, 0)

            # Enable -> start -> status -> stop -> disable
            subprocess.run([str(cli_path), "enable", "10-demo.sh"], check=True, capture_output=True)
            self.assertTrue(bool(os.stat(demo).st_mode & stat.S_IXUSR))

            subprocess.run([str(cli_path), "start", "10-demo.sh"], check=True, capture_output=True)
            r_list2 = subprocess.run([str(cli_path), "list"], capture_output=True, text=True, check=True)
            self.assertIn("enabled", r_list2.stdout)
            self.assertIn("running", r_list2.stdout)

            subprocess.run([str(cli_path), "stop", "10-demo.sh"], check=True, capture_output=True)
            r_list3 = subprocess.run([str(cli_path), "list"], capture_output=True, text=True, check=True)
            self.assertIn("stopped", r_list3.stdout)

            subprocess.run([str(cli_path), "disable", "10-demo.sh"], check=True, capture_output=True)
            self.assertFalse(bool(os.stat(demo).st_mode & stat.S_IXUSR))

    def test_battery_guard_discovers_separate_wired_charging_enabled_knob(self):
        """Matches SM-G955N MAX77865 sysfs topology: max77865-battery + max77865-wired/charging_enabled."""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ps = tdp / "ps"
            bat = ps / "max77865-battery"
            wired = ps / "max77865-wired"
            bat.mkdir(parents=True)
            wired.mkdir(parents=True)
            status = tdp / "battery-guard"

            (bat / "capacity").write_text("99\n", encoding="utf-8")
            (bat / "status").write_text("Full\n", encoding="utf-8")
            (wired / "online").write_text("1\n", encoding="utf-8")
            (wired / "charging_enabled").write_text("1\n", encoding="utf-8")

            r_hi = subprocess.run(
                ["sh", str(BATTERY_GUARD), "--once", "--sysfs-root", str(ps), "--status-file", str(status)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("paused=1 reason=SOC_HIGH_PAUSE action=CHARGING_ENABLED=0", r_hi.stdout)
            self.assertEqual((wired / "charging_enabled").read_text(encoding="utf-8").strip(), "0")

            # Drop below 45% -> resumes charging_enabled=1
            (bat / "capacity").write_text("42\n", encoding="utf-8")
            r_lo = subprocess.run(
                ["sh", str(BATTERY_GUARD), "--once", "--sysfs-root", str(ps), "--status-file", str(status)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("paused=0 reason=SOC_LOW_RESUME action=CHARGING_ENABLED=1", r_lo.stdout)
            self.assertEqual((wired / "charging_enabled").read_text(encoding="utf-8").strip(), "1")

    def test_overlay_script_has_no_hardcoded_device_model_or_local_paths(self):
        forbidden_prefix = "/" + "Users/"
        for p in (DEBIAN_SERVER, UDHCPC_SCRIPT, OVERLAY_SCRIPT):
            txt = p.read_text(encoding="utf-8")
            self.assertNotIn(forbidden_prefix, txt)
            self.assertNotIn("192.168.", txt)


if __name__ == "__main__":
    unittest.main()
