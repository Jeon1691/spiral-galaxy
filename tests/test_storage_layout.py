# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the shared overlay and read-only inventory with temporary files only."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.build_release import render_port

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "runtime/initramfs-common/usr/bin"
UUID = "00000000-0000-4000-8000-000000000001"


class StorageLayoutTests(unittest.TestCase):
    def test_resize_target_and_oversize_refusal(self):
        # Run the real geometry/resize decisions with a fake ext4 probe.
        script = (BIN / "spiral-try-persistent-overlay").read_text()
        probe = script[script.index("target_blocks_4k="):script.index("mount -t ext4 -o ro,")]
        grow = script[script.index("target_mib="):script.index("mount -t ext4 -o rw,")]
        stubs = r"""
set -eu
priv="$PWD"
lo=fixture
loop=fixture
busybox() { "$@"; }
spiral_exec_e2fsprog() {
    case "$2" in
        dumpe2fs)
            printf 'Block count: %s\nBlock size: 4096\n' "$(cat count)" ;;
        e2fsck) echo fsck >> operations ;;
        resize2fs)
            echo "resize $target_blocks_4k" >> operations
            echo "$target_blocks_4k" > count ;;
        *) exit 111 ;;
    esac
}
"""
        for model in ("sm-g955n", "sm-g991n"):
            port = ROOT / "devices/samsung" / model / "port.json"
            conf = render_port(port, UUID)["device_conf"]
            for blocks, expected_rc, actions in (
                (65536, 0, "fsck\nresize 2097152\n"),
                (2097152, 0, ""),
                (2359296, 94, ""),
                ("unavailable", 94, ""),
            ):
                with self.subTest(model=model, blocks=blocks), tempfile.TemporaryDirectory() as td:
                    d = Path(td)
                    (d / "count").write_text(str(blocks))
                    (d / "operations").touch()
                    cmd = stubs + conf + probe.replace("/run/spiral-diag/", "./") + grow
                    res = subprocess.run(["sh", "-c", cmd], cwd=d, text=True, capture_output=True)
                    self.assertEqual(res.returncode, expected_rc, res.stderr)
                    self.assertEqual((d / "operations").read_text(), actions)
                    if blocks == 2359296:
                        self.assertEqual((d / "overlay-size").read_text().strip(), "OVERLAY_MIGRATION_REQUIRED")

    def test_read_only_virtio_partition_audit(self):
        conf = render_port(ROOT / "devices/qemu/arm64-virt/port.json", UUID)["device_conf"]
        script = (BIN / "spiral-userdata-audit").read_text()
        # Substitute only paths and BusyBox applets, leaving the full audit in place.
        script = script.replace("/etc/spiral-device.conf", "./device.conf")
        script = script.replace("root=/sys/class/block", 'root="$PWD/class"\nbusybox() { "$@"; }')
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            dev = d / "platform/a003e00.virtio_mmio/virtio0/block/vda/vda1"
            dev.mkdir(parents=True)
            (d / "class").mkdir()
            (d / "class/vda1").symlink_to(dev)
            (dev / "uevent").write_text("DEVTYPE=partition\nPARTNAME=USERDATA\n")
            (dev / "start").write_text("2048\n")
            (dev / "size").write_text("25161728\n")
            (dev / "ro").write_text("1\n")
            for name, parent_ro, rc in (("vda1", 1, 0), ("vda1", 0, 68), ("sda1", 1, 65)):
                (d / "device.conf").write_text(conf.replace("vda1", name))
                (dev.parent / "ro").write_text(f"{parent_ro}\n")
                res = subprocess.run(["sh", "-c", script], cwd=d, text=True, capture_output=True)
                self.assertEqual(res.returncode, rc, res.stderr)
                if not rc:
                    self.assertIn("USERDATA_AUDIT_OK DEVICE=vda1 START_512B=2048 SIZE_512B=25161728", res.stdout)

    def test_ota_selection_errors_relock_and_boot_a_read_only(self):
        conf = render_port(ROOT / "devices/samsung/sm-g991n/port.json", UUID)["device_conf"]
        script = (BIN / "spiral-autostart-from-userdata").read_text()
        script = script.replace("/etc/spiral-device.conf", "./device.conf").replace("/run/", "./run/")
        script = script.replace('[ -b "$SPIRAL_PART_DEV" ]', 'true')
        script = script.replace("/usr/bin/spiral-", "./spiral-").replace("/usr/sbin/blkid", "./blkid")
        script = script.replace("loop_tool=/usr/sbin/losetup", "loop_tool=./losetup")
        script = script.replace("umask 077", r"""
busybox() {
    case "$1" in
      umount) rm -rf "$2/.spiral-state" "$2/ota"; echo unmount >> actions ;;
      *) "$@" ;;
    esac
}
mount() {
    for dest in "$@"; do :; done
    echo spiral-state-v1 > "$dest/.spiral-state"
}
umask 077""")
        for rc, mode in ((0, "CONFIRMED"), (65, "RECOVERY_SELECT_FAILED_65"), (75, "RECOVERY_SELECT_FAILED_75")):
            with self.subTest(rc=rc), tempfile.TemporaryDirectory() as td:
                d = Path(td)
                (d / "device.conf").write_text(conf)
                for name, body in {
                    "spiral-userdata-audit": "echo USERDATA_AUDIT_OK DEVICE=sda34 START_512B=27082752 SIZE_512B=472694784 UFS_READ_ONLY NO_MOUNT",
                    "losetup": 'if [ "$1" = -d ]; then echo detach >> actions; else echo loop; fi',
                    "blkid": f"""echo 'UUID="{UUID}"'""",
                    "spiral-ota-slot": f"echo SLOT=a MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=a GENERATION=1\nexit {rc}",
                    "spiral-data-toggle": 'echo "$@" >> actions',
                    "spiral-activate-sealed-root": 'echo activate >> actions',
                    "spiral-try-persistent-overlay": 'echo overlay >> actions',
                }.items():
                    (d / name).write_text("#!/bin/sh\n" + body + "\n")
                    (d / name).chmod(0o755)
                res = subprocess.run(["sh", "-c", script], cwd=d, text=True, capture_output=True)
                self.assertEqual(res.returncode, 0, res.stderr)
                actions = ["unmount", "detach", "enable /dev/sda34", "unmount", "detach",
                           "disable /dev/sda34", "activate"]
                self.assertEqual((d / "actions").read_text().splitlines(), actions + ([] if rc else ["overlay"]))
                self.assertIn(f"SLOT=a MODE={mode}", (d / "run/spiral-diag/ota-slot").read_text())
                if rc:
                    self.assertIn("READ_ONLY_OTA", (d / "run/spiral-diag/autostart").read_text())
