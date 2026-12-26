# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for SpiralGalaxy multi-OS / multi-distro ARM64 rootfs & runtime support."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.build_release import build_plan
from tools.build_rootfs import generate_rootfs_bundle, list_builtin_profiles, validate_os_profile

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "runtime/initramfs-common/usr/lib/spiral/rootfs-helpers.sh"
OTA_CONFIRM = ROOT / "runtime/initramfs-common/usr/bin/spiral-ota-confirm"


class MultiOsRootfsTests(unittest.TestCase):
    def test_all_builtin_os_profiles_validate_and_generate_valid_scripts(self):
        profiles = list_builtin_profiles()
        ids = {p["id"] for p in profiles}
        self.assertTrue(
            {
                "debian-12",
                "debian-13",
                "debian-sid",
                "devuan-5",
                "ubuntu-22.04",
                "ubuntu-24.04",
                "ubuntu-24.10",
                "alpine-3.20",
                "alpine-3.21",
                "alpine-edge",
                "fedora-41",
                "rocky-9",
                "alma-9",
                "opensuse-tumbleweed",
                "opensuse-leap-15.6",
                "arch-arm64",
                "void-arm64",
                "void-arm64-musl",
                "gentoo-arm64",
                "nixos-arm64",
            }.issubset(ids),
            f"Missing expected OS profiles; got {sorted(ids)}",
        )
        self.assertGreaterEqual(len(profiles), 20)

        with tempfile.TemporaryDirectory() as td:
            for prof in profiles:
                out = Path(td) / prof["id"]
                res = generate_rootfs_bundle(prof["id"], out)
                self.assertEqual(res["profile_id"], prof["id"])
                self.assertEqual(res["libc"], prof["libc"])
                self.assertEqual(res["package_manager"], prof["package_manager"])
                if prof["id"] == "debian-12":
                    self.assertEqual(res["root_version_marker"], "spiral-debian12-storage-v1")
                    self.assertEqual(res["health_token"], "SPIRAL_DEBIAN_OK")
                else:
                    self.assertEqual(res["root_version_marker"], "spiral-rootfs-v2")
                    self.assertEqual(res["health_token"], "SPIRAL_ROOTFS_OK")

                for sh_name in ("prepare-rootfs-tree.sh", "build-rootfs-oci.sh", "build-rootfs-native.sh"):
                    sh_path = out / sh_name
                    self.assertTrue(sh_path.is_file(), f"Missing {sh_name} for {prof['id']}")
                    chk = subprocess.run(["sh", "-n", str(sh_path)], capture_output=True, text=True)
                    self.assertEqual(chk.returncode, 0, f"sh -n failed for {prof['id']}/{sh_name}: {chk.stderr}")

            # Verify custom.example.json also validates and generates cleanly
            custom_out = Path(td) / "custom"
            custom_res = generate_rootfs_bundle(str(ROOT / "profiles/os/custom.example.json"), custom_out)
            self.assertEqual(custom_res["profile_id"], "custom-linux")
            self.assertEqual(custom_res["root_version_marker"], "spiral-rootfs-v2")

    def test_rejects_invalid_os_profiles_and_shell_injection(self):
        valid = json.loads((ROOT / "profiles/os/alpine-3.21.json").read_text(encoding="utf-8"))

        bad_pkg = json.loads(json.dumps(valid))
        bad_pkg["bootstrap"]["packages"].append("curl;rm -rf /")
        with self.assertRaises(ValueError):
            validate_os_profile(bad_pkg)

        bad_libc = json.loads(json.dumps(valid))
        bad_libc["libc"] = "bionic"
        with self.assertRaises(ValueError):
            validate_os_profile(bad_libc)

        bad_marker = json.loads(json.dumps(valid))
        bad_marker["root_version_marker"] = "arbitrary-untrusted-v1"
        with self.assertRaises(ValueError):
            validate_os_profile(bad_marker)

    def test_build_release_plan_supports_non_debian12_os_profiles(self):
        with tempfile.TemporaryDirectory() as td:
            for os_id, expected_libc, expected_pm in (
                ("debian-13", "glibc-multiarch", "apt"),
                ("ubuntu-24.04", "glibc-multiarch", "apt"),
                ("alpine-3.21", "musl", "apk"),
                ("fedora-41", "glibc", "dnf"),
            ):
                out = Path(td) / os_id
                plan = build_plan(
                    ROOT / "devices/samsung/sm-g991n/port.json",
                    out,
                    repo_root=ROOT,
                    os_profile=os_id,
                )
                self.assertEqual(plan["os_profile"]["id"], os_id)
                self.assertEqual(plan["os_profile"]["libc"], expected_libc)
                self.assertEqual(plan["os_profile"]["package_manager"], expected_pm)
                self.assertEqual(plan["os_profile"]["rootfs_size_mib"], 768)
                self.assertTrue((out / "rootfs-builder/build-rootfs-oci.sh").is_file())
                self.assertTrue((out / "rootfs-builder/prepare-rootfs-tree.sh").is_file())

    def test_rootfs_helpers_detect_multiple_distros_and_reject_tampered_markers(self):
        cases = [
            ("debian", "12", "usr/bin/dpkg", "apt", "DEBIAN 12 ARM64", "spiral-debian12-storage-v1"),
            ("debian", "13", "usr/bin/dpkg", "apt", "DEBIAN 13 ARM64", "spiral-rootfs-v2"),
            ("ubuntu", "24.04", "usr/bin/dpkg", "apt", "UBUNTU 24.04 ARM64", "spiral-rootfs-v2"),
            ("alpine", "3.21", "sbin/apk", "apk", "ALPINE 3.21 ARM64", "spiral-rootfs-v2"),
            ("fedora", "41", "usr/bin/rpm", "dnf", "FEDORA 41 ARM64", "spiral-rootfs-v2"),
            ("rocky", "9", "usr/bin/rpm", "dnf", "ROCKY 9 ARM64", "spiral-rootfs-v2"),
            ("opensuse-tumbleweed", "rolling", "usr/bin/zypper", "zypper", "OPENSUSE-TUMBLEWEED ARM64", "spiral-rootfs-v2"),
            ("arch", "rolling", "usr/bin/pacman", "pacman", "ARCH ARM64", "spiral-linux-storage-v2"),
            ("void", "rolling", "usr/bin/xbps-query", "xbps", "VOID ARM64", "spiral-rootfs-v2"),
            ("gentoo", "rolling", "usr/bin/emerge", "portage", "GENTOO ARM64", "spiral-rootfs-v2"),
        ]
        with tempfile.TemporaryDirectory() as td:
            for distro_id, ver_id, pm_rel, expected_pm, expected_label, marker in cases:
                root = Path(td) / f"root-{distro_id}-{ver_id}"
                diag = Path(td) / f"diag-{distro_id}-{ver_id}"
                (root / "etc").mkdir(parents=True)
                pm_bin = root / pm_rel
                pm_bin.parent.mkdir(parents=True, exist_ok=True)
                pm_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                pm_bin.chmod(0o755)
                (root / "etc/os-release").write_text(
                    f'ID={distro_id}\nVERSION_ID="{ver_id}"\nPRETTY_NAME="{distro_id} {ver_id}"\n',
                    encoding="utf-8",
                )
                ver_file = root / "etc/spiral-root-version"
                ver_file.write_text(marker + "\n", encoding="utf-8")

                r = subprocess.run(
                    [
                        "sh",
                        "-eu",
                        "-c",
                        f'. "{HELPERS}"; '
                        f'spiral_validate_root_version "{ver_file}"; '
                        f'spiral_publish_os_diag "{root}" "{diag}"',
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(r.returncode, 0)
                self.assertEqual((diag / "os-label").read_text(encoding="utf-8").strip(), expected_label)
                self.assertEqual((diag / "os-token").read_text(encoding="utf-8").strip(), f"{distro_id}:{ver_id}")
                self.assertIn(f"PKG_MGR={expected_pm}", (diag / "os-release").read_text(encoding="utf-8"))

            # Symlinked or unknown spiral-root-version must fail closed
            bad_root = Path(td) / "bad"
            (bad_root / "etc").mkdir(parents=True)
            bad_ver = bad_root / "etc/spiral-root-version"
            bad_ver.write_text("untrusted-marker\n", encoding="utf-8")
            r_bad = subprocess.run(
                ["sh", "-c", f'. "{HELPERS}"; spiral_validate_root_version "{bad_ver}"'],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(r_bad.returncode, 0)

            real_ok = bad_root / "real-ok"
            real_ok.write_text("spiral-rootfs-v2\n", encoding="utf-8")
            link_ver = bad_root / "etc/link-version"
            link_ver.symlink_to(real_ok)
            r_link = subprocess.run(
                ["sh", "-c", f'. "{HELPERS}"; spiral_validate_root_version "{link_ver}"'],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(r_link.returncode, 0)

            # Health token check accepts BOTH SPIRAL_ROOTFS_OK and SPIRAL_DEBIAN_OK, rejects others
            r_tok = subprocess.run(
                [
                    "sh",
                    "-eu",
                    "-c",
                    f'. "{HELPERS}"; '
                    'spiral_health_token_ok SPIRAL_DEBIAN_OK; '
                    'spiral_health_token_ok SPIRAL_ROOTFS_OK; '
                    '! spiral_health_token_ok SPIRAL_BAD_OK',
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_tok.returncode, 0, r_tok.stderr)

    def test_all_updated_initramfs_scripts_pass_sh_syntax(self):
        scripts = [
            HELPERS,
            ROOT / "runtime/initramfs-common/usr/bin/spiral-validate-disk-profile",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-activate-sealed-root",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-try-persistent-overlay",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-loopback-profile",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-ota-confirm",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-health",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-ram-supervisor",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-debian-server",
            ROOT / "runtime/initramfs-common/usr/bin/spiral-linux-server",
        ]
        for s in scripts:
            self.assertTrue(s.is_file(), f"Missing script {s}")
            r = subprocess.run(["sh", "-n", str(s)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"sh -n failed for {s}: {r.stderr}")

    def test_ota_confirm_accepts_both_spiral_rootfs_ok_and_legacy_spiral_debian_ok(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            fake_slot = tdp / "fake-slot"
            fake_slot.write_text("#!/bin/sh\necho CONFIRMED_OK \"$@\"\n", encoding="utf-8")
            fake_slot.chmod(0o755)
            diag = tdp / "diag"
            diag.mkdir()
            (diag / "boot-mode").write_text("DISK_OVERLAY\n", encoding="utf-8")
            trial = "SLOT=b MODE=TRIAL TRIAL_LEFT=0 ACTIVE=a GENERATION=2"
            (diag / "ota-slot").write_text(trial + "\n", encoding="utf-8")
            health = tdp / "health.txt"
            state = tdp / "slot.state"

            for token in ("SPIRAL_DEBIAN_OK", "SPIRAL_ROOTFS_OK"):
                health.write_text(token + "\n", encoding="utf-8")
                r = subprocess.run(
                    ["sh", str(OTA_CONFIRM), str(state)],
                    env={
                        "PATH": "/usr/bin:/bin",
                        "SPIRAL_OTA_SLOT_TOOL": str(fake_slot),
                        "SPIRAL_DIAG_DIR": str(diag),
                        "SPIRAL_LOOPBACK_HEALTH": str(health),
                    },
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(r.returncode, 0, f"OTA confirm failed for {token}: {r.stderr}")
                self.assertEqual(f"CONFIRMED_OK confirm {state} {trial}", r.stdout.strip())


if __name__ == "__main__":
    unittest.main()
