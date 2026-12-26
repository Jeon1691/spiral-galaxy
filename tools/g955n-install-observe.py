#!/usr/bin/env python3
"""Read-only, fail-closed checks via the existing SM-G955N diagnostics."""
import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path.home() / "Downloads/SpiralGalaxy-G955N-Debian/native-preflight"
STOCK = Path.home() / "Downloads/SM-G955N-SKC-stock-recovery-20261216"
HELPER = ROOT / "userdata-preflight-r16/host-wifi-power.py"
VALIDATOR = ROOT / "userdata-autostart-r17/validate-install-target.py"
TRIAL_SUMS = "userdata-persistence-r19/trial-restore-sha256.txt"
TARGET = ("USERDATA_AUDIT_OK DEVICE=sda24 START_512B=9956352 "
          "SIZE_512B=239894528 UFS_READ_ONLY NO_MOUNT")
MIN_CAPACITY = 50  # Conservative project checkpoint, not Samsung's flashing threshold.


class Hold(Exception):
    pass


def run(argv, label, *, cwd=None, data=None, timeout=50):
    try:
        result = subprocess.run(argv, cwd=cwd, input=data, capture_output=True,
                                text=True, check=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise Hold(f"{label}: unavailable or unsuccessful") from None
    return result.stdout


def field(output, key):
    values = re.findall(r"^" + re.escape(key) + r"=(.*)$", output, re.MULTILINE)
    if len(values) != 1:
        raise Hold(f"Missing or duplicate {key}")
    return values[0]


def verify_power_and_usb(status, usb):
    ssh_lines = [line for line in status.splitlines() if line.startswith("SPIRAL_SSH_OK")]
    if len(ssh_lines) != 1 or not re.fullmatch(
        r"SPIRAL_SSH_OK DEBIAN=12 ARCH=aarch64 KERNEL=[\w.-]+ UID=10001 RAM_ONLY", ssh_lines[0]
    ):
        raise Hold("Pinned R16 diagnostic Wi-Fi SSH health is unverified")
    capacity = field(status, "POWER_capacity")
    if not re.fullmatch(r"(0|[1-9]\d?|100)", capacity, re.ASCII):
        raise Hold("Battery capacity is unknown or invalid")
    if field(status, "POWER_status") != "Charging":
        raise Hold("Battery status is not Charging")
    if field(status, "POWER_wired_status") != "Charging":
        raise Hold("Wired power status is not Charging")
    if field(status, "POWER_wired_online") != "1":
        raise Hold("Wired input is not online")
    if not re.fullmatch(r"USB_LINK=configured WIRED_INPUT=ONLINE RECOVERY=IDLE COUNT=\d+\n?", usb, re.ASCII):
        raise Hold("USB data link is absent, unconfigured, or recovering")
    if int(capacity) < MIN_CAPACITY:
        raise Hold(f"Battery below {MIN_CAPACITY}% project minimum")
    return int(capacity)


def diag(action, interface=None):
    cmd = [sys.executable, str(HELPER), action]
    if interface is not None:
        cmd += ["--interface", interface]
    return run(cmd, action)


def sample(interface):
    status = diag("wifi-check", interface)
    usb = diag("wifi-usb-state", interface)
    return verify_power_and_usb(status, usb)


def preflight(interface):
    first = sample(interface)
    print(f"LIVE_SAMPLE_1_CHARGING battery={first}%", flush=True)
    # Existing helper requires the actual diagnostic USB path for this command.
    audit = diag("userdata-audit")
    if audit != TARGET + "\n":
        raise Hold("Exact read-only USERDATA audit did not match")
    run([sys.executable, str(VALIDATOR)], "stock and live PIT cross-check", data=audit)
    run(["/usr/bin/shasum", "-a", "256", "-c", "firmware-sha256.txt"],
        "stock recovery SHA-256", cwd=STOCK, timeout=600)
    run(["/usr/bin/shasum", "-a", "256", "-c", TRIAL_SUMS],
        "trial artifact SHA-256", cwd=ROOT, timeout=600)
    print("TARGET_AND_ARCHIVED_ARTIFACT_DIGESTS_VERIFIED", flush=True)
    for index in (2, 3):
        time.sleep(10)
        capacity = sample(interface)
        print(f"LIVE_SAMPLE_{index}_CHARGING battery={capacity}%", flush=True)
        if capacity < first:
            raise Hold("Battery declined during charging observations")
        first = capacity
    print("READONLY_PREFLIGHT_PASS_NOT_INSTALL_AUTHORIZATION")
    print("EXACT_INSTALL_ARTIFACT_SIGNATURE_AND_POSTBOOT_NOT_CHECKED_BY_THIS_TOOL")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", default="en0", help="Mac Wi-Fi enN interface")
    args = parser.parse_args()
    if not re.fullmatch(r"en\d{1,2}", args.interface, re.ASCII):
        parser.error("expected a macOS enN interface")
    try:
        preflight(args.interface)
    except Hold as exc:
        print(f"HOLD_NO_WRITE: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("HOLD_NO_WRITE: interrupted", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
