# SPDX-License-Identifier: GPL-2.0-only
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATTERY_GUARD = ROOT / "runtime/initramfs-common/usr/bin/spiral-battery-guard"
WATCHDOG = ROOT / "profiles/server/spiral-health-watchdog.sh"


class BatteryGuardTests(unittest.TestCase):
    def _run_guard(self, ps_dir: Path, status_file: Path, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                "sh",
                str(BATTERY_GUARD),
                "--once",
                "--sysfs-root",
                str(ps_dir),
                "--status-file",
                str(status_file),
                *extra,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_input_suspend_pauses_at_high_soc_and_resumes_at_low_soc(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ps = tdp / "ps"
            bat = ps / "battery"
            bat.mkdir(parents=True)
            status = tdp / "guard.status"

            (bat / "capacity").write_text("65\n", encoding="utf-8")
            (bat / "temp").write_text("310\n", encoding="utf-8")
            (bat / "status").write_text("Charging\n", encoding="utf-8")
            (bat / "input_suspend").write_text("0\n", encoding="utf-8")

            r_hi = self._run_guard(ps, status, "--low", "45", "--high", "60")
            self.assertEqual(r_hi.returncode, 0, r_hi.stderr)
            self.assertIn("paused=1 reason=SOC_HIGH_PAUSE action=INPUT_SUSPEND=1", r_hi.stdout)
            self.assertEqual((bat / "input_suspend").read_text(encoding="utf-8").strip(), "1")

            # Drop below low threshold -> resume charging
            (bat / "capacity").write_text("44\n", encoding="utf-8")
            r_lo = self._run_guard(ps, status, "--low", "45", "--high", "60")
            self.assertEqual(r_lo.returncode, 0, r_lo.stderr)
            self.assertIn("paused=0 reason=SOC_LOW_RESUME action=INPUT_SUSPEND=0", r_lo.stdout)
            self.assertEqual((bat / "input_suspend").read_text(encoding="utf-8").strip(), "0")

    def test_thermal_cutoff_overrides_low_soc(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ps = tdp / "ps"
            bat = ps / "battery"
            bat.mkdir(parents=True)
            status = tdp / "guard.status"

            (bat / "capacity").write_text("30\n", encoding="utf-8")
            (bat / "temp").write_text("435\n", encoding="utf-8")  # 43.5 C > 42.0 C limit
            (bat / "status").write_text("Charging\n", encoding="utf-8")
            (bat / "charging_enabled").write_text("1\n", encoding="utf-8")

            r = self._run_guard(ps, status)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("paused=1 reason=THERMAL_PAUSE action=CHARGING_ENABLED=0", r.stdout)
            self.assertEqual((bat / "charging_enabled").read_text(encoding="utf-8").strip(), "0")

    def test_soc_thermal_zone_fallback_pauses_only_above_soc_limit(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ps = tdp / "ps"
            bat = ps / "max77865-battery"
            wired = ps / "max77865-wired"
            tz = tdp / "thermal/thermal_zone0"
            bat.mkdir(parents=True)
            wired.mkdir(parents=True)
            tz.mkdir(parents=True)
            status = tdp / "guard.status"

            # Normal Exynos 8895 SoC temp (48.6 C) at low SoC (40%) must allow charging
            (bat / "capacity").write_text("40\n", encoding="utf-8")
            (bat / "status").write_text("Charging\n", encoding="utf-8")
            (wired / "charging_enabled").write_text("1\n", encoding="utf-8")
            (tz / "temp").write_text("48606\n", encoding="utf-8")

            r_ok = self._run_guard(ps, status, "--thermal-root", str(tdp / "thermal"))
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertIn("soc_c10=486", r_ok.stdout)
            self.assertIn("paused=0 reason=SOC_LOW_RESUME action=CHARGING_ENABLED=1", r_ok.stdout)

            # Overheating SoC (72.5 C >= 70.0 C) must pause charging immediately
            (tz / "temp").write_text("72500\n", encoding="utf-8")
            r_hot = self._run_guard(ps, status, "--thermal-root", str(tdp / "thermal"))
            self.assertEqual(r_hot.returncode, 0, r_hot.stderr)
            self.assertIn("soc_c10=725", r_hot.stdout)
            self.assertIn("paused=1 reason=SOC_THERMAL_PAUSE action=CHARGING_ENABLED=0", r_hot.stdout)
            self.assertEqual((wired / "charging_enabled").read_text(encoding="utf-8").strip(), "0")

    def test_google_bms_hardware_thresholds_and_monitor_only_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ps = tdp / "ps"
            bat = ps / "battery"
            bat.mkdir(parents=True)
            status = tdp / "guard.status"

            (bat / "capacity").write_text("52\n", encoding="utf-8")
            (bat / "temp").write_text("300\n", encoding="utf-8")
            (bat / "status").write_text("Not charging\n", encoding="utf-8")
            (bat / "charge_stop_level").write_text("100\n", encoding="utf-8")
            (bat / "charge_start_level").write_text("0\n", encoding="utf-8")

            r = self._run_guard(ps, status, "--low", "45", "--high", "60")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("action=HW_THRESHOLDS(45-60%)", r.stdout)
            self.assertEqual((bat / "charge_stop_level").read_text(encoding="utf-8").strip(), "60")
            self.assertEqual((bat / "charge_start_level").read_text(encoding="utf-8").strip(), "45")

            # Remove knobs -> graceful monitor-only fallback
            (bat / "charge_stop_level").unlink()
            (bat / "charge_start_level").unlink()
            r_mon = self._run_guard(ps, status)
            self.assertEqual(r_mon.returncode, 0, r_mon.stderr)
            self.assertIn("action=MONITOR_ONLY", r_mon.stdout)

    def test_rejects_invalid_thresholds(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            r = self._run_guard(tdp / "ps", tdp / "st", "--low", "70", "--high", "60")
            self.assertNotEqual(r.returncode, 0)


class HealthWatchdogTests(unittest.TestCase):
    def test_watchdog_trims_oversized_logs_when_threshold_reached(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            log_dir = tdp / "diag"
            log_dir.mkdir()
            big_log = log_dir / "drm-ui.log"
            big_log.write_text("\n".join(f"line-{i}" for i in range(50)) + "\n", encoding="utf-8")
            report = tdp / "watchdog.out"

            # --warn-pct 0 forces trim check regardless of host disk fullness
            r = subprocess.run(
                [
                    "sh",
                    str(WATCHDOG),
                    "--state-mount",
                    str(tdp),
                    "--log-dir",
                    str(log_dir),
                    "--warn-pct",
                    "0",
                    "--trim-lines",
                    "10",
                    "--report",
                    str(report),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("logs_trimmed=1", r.stdout)
            kept = big_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(kept), 10)
            self.assertEqual(kept[-1], "line-49")


if __name__ == "__main__":
    unittest.main()
