# SPDX-License-Identifier: GPL-2.0-only
"""Build the Linux QRTR monitor and run only socket-free synthetic tests."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ModemStatusTest(unittest.TestCase):
    def test_status_messages(self):
        source = Path(__file__).resolve().parents[1] / "tools" / "g988n-modem"
        cc = ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2"]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "test"
            subprocess.run([*cc, source / "test.c", "-o", exe], check=True)
            subprocess.run([exe], check=True)
            if sys.platform == "linux":
                subprocess.run([*cc, source / "status.c", "-o", exe], check=True)
                usage = subprocess.run([exe, "--invalid"], capture_output=True)
                self.assertEqual(usage.returncode, 2)
                self.assertEqual(usage.stdout, b"")
                self.assertIn(b"Usage", usage.stderr)
