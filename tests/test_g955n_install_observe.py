import contextlib
import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "observe", Path(__file__).resolve().parents[1] / "tools/g955n-install-observe.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

STATUS = """SPIRAL_SSH_OK DEBIAN=12 ARCH=aarch64 KERNEL=6.18.0-spiral UID=10001 RAM_ONLY
POWER_capacity=52
POWER_status=Charging
POWER_wired_online=1
POWER_wired_status=Charging
"""
USB = "USB_LINK=configured WIRED_INPUT=ONLINE RECOVERY=IDLE COUNT=0\n"


class ObserveTest(unittest.TestCase):
    def test_exact_positive(self):
        self.assertEqual(m.verify_power_and_usb(STATUS, USB), 52)

    def test_power_fails_closed(self):
        cases = (
            STATUS.replace("POWER_status=Charging", "POWER_status=Unknown"),
            STATUS.replace("POWER_wired_status=Charging", "POWER_wired_status=Discharging"),
            STATUS.replace("POWER_wired_status=Charging", "POWER_wired_status=Not Charging"),
            STATUS.replace("POWER_wired_online=1", "POWER_wired_online=0"),
            STATUS.replace("POWER_capacity=52", "POWER_capacity=unknown"),
            STATUS.replace("POWER_capacity=52", "POWER_capacity=25"),
            STATUS + "POWER_status=Charging\n",
            STATUS.replace("POWER_status=Charging\n", ""),
            STATUS.replace("RAM_ONLY", "PERSISTENT"),
        )
        for status in cases:
            with self.subTest(status=status), self.assertRaises(m.Hold):
                m.verify_power_and_usb(status, USB)

    def test_usb_fails_closed(self):
        for usb in ("", USB.replace("configured", "disconnected"), USB.replace("IDLE", "BUSY")):
            with self.subTest(usb=usb), self.assertRaises(m.Hold):
                m.verify_power_and_usb(STATUS, usb)

    def test_preflight_marker_only_after_every_gate(self):
        for fixture, audit, failed_artifact, expected in (
            ([52, 52, 53], m.TARGET + "\n", False, True),
            ([52, 51, 52], m.TARGET + "\n", False, False),
            ([52], "wrong target\n", False, False),
            ([52], m.TARGET + "\n", True, False),
        ):
            with self.subTest(fixture=fixture, audit=audit, failed_artifact=failed_artifact):
                output = io.StringIO()
                with patch.object(m, "sample", side_effect=fixture), \
                     patch.object(m, "diag", return_value=audit), \
                     patch.object(m, "run", side_effect=m.Hold("artifact failed") if failed_artifact else None), \
                     patch.object(m.time, "sleep"), contextlib.redirect_stdout(output):
                    if expected:
                        m.preflight("en0")
                    else:
                        with self.assertRaises(m.Hold):
                            m.preflight("en0")
                self.assertEqual("READONLY_PREFLIGHT_PASS" in output.getvalue(), expected)


if __name__ == "__main__":
    unittest.main()
