#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Vendor-agnostic QEMU ARM64 qualification harness for SpiralGalaxy device ports.

Validates any SpiralGalaxy `port.json` (such as `devices/qemu/arm64-virt/port.json`
or a draft bring-up scaffold like `devices/lenovo/tb350fu/port.qemu-scaffold.json`)
using two modes:

  --mode dry-run  Offline, zero-QEMU validation of GPT 4K geometry, CRC32 headers,
                  Ed25519 `SPGROOT1` sealing/tamper rejection, and write-window
                  boundary invariants. Runs cleanly in CI without QEMU.

  --mode live     QEMU component checks with a harness-specific init. A read-only
                  boot exercises the shared USERDATA audit. Three writable boots
                  check loop bounds, a raw persistent counter and temporary
                  OverlayFS. Optional inputs enable real SPGROOT1 checks and an
                  in-guest OTA state-machine test. --common-init-probe also
                  checks recovery startup via the repository /init on a
                  modified, read-only virtual disk. Reports skipped checks.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_release  # noqa: E402
try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path  # noqa: E402
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path  # noqa: E402

SECTOR_512 = 512
SENTINEL_BYTES = b"SPIRAL_POST_WINDOW_SENTINEL_OK!!" * 128  # 4096 bytes


def parse_partition_index(device_node: str) -> int:
    """Derive 1-based GPT partition number from a Linux device node (e.g. /dev/vda1 -> 1)."""
    end = len(device_node)
    start = end
    while start > 0 and device_node[start - 1].isdigit():
        start -= 1
    if start == end:
        raise ValueError(f"Cannot infer partition index from device_node={device_node!r}")
    idx = int(device_node[start:end])
    if not (1 <= idx <= 128):
        raise ValueError(f"GPT partition index out of range [1..128]: {idx}")
    return idx


def validate_port_geometry(profile: dict[str, Any]) -> dict[str, Any]:
    """Validate and extract exact GPT + write-window geometry from a port profile."""
    s = profile["storage"]
    lbs = int(s["logical_block_size"])
    if lbs not in (512, 4096):
        raise ValueError(f"Unsupported logical_block_size: {lbs}")
    sectors_per_lba = lbs // SECTOR_512

    start_512b = int(s["start_512b"])
    size_512b = int(s["size_512b"])
    if start_512b % sectors_per_lba != 0 or size_512b % sectors_per_lba != 0:
        raise ValueError("start_512b and size_512b must align to logical_block_size")

    sealed_root_bytes = int(s["sealed_root_bytes"])
    seal_area_bytes = int(s["seal_area_bytes"])
    writable_offset_bytes = int(s["writable_offset_bytes"])
    writable_length_bytes = int(s["writable_length_bytes"])
    if any(n <= 0 or n % lbs for n in (sealed_root_bytes, seal_area_bytes, writable_offset_bytes, writable_length_bytes)):
        raise ValueError("Storage extents must be positive and aligned to logical_block_size")

    part_bytes = size_512b * SECTOR_512
    sealed_total = sealed_root_bytes + seal_area_bytes
    if writable_offset_bytes < sealed_total:
        raise ValueError("writable_offset_bytes overlaps sealed rootfs + seal area")
    if writable_offset_bytes + writable_length_bytes > part_bytes:
        raise ValueError("writable window exceeds partition size")

    start_lba = start_512b // sectors_per_lba
    size_lba = size_512b // sectors_per_lba
    end_lba = start_lba + size_lba - 1
    # Reserve space for backup GPT table + header (at least 6 LBAs, aligned to 1 MiB)
    min_total_lba = end_lba + 1 + max(6, (1024 * 1024) // lbs)
    total_512b = min_total_lba * sectors_per_lba

    part_index = parse_partition_index(s["device_node"])
    first_512b = start_512b + writable_offset_bytes // SECTOR_512
    limit_512b = first_512b + writable_length_bytes // SECTOR_512

    return {
        "partition_name": str(s["partition_name"]),
        "device_node": str(s["device_node"]),
        "bus_device": str(s["bus_device"]),
        "partition_index": part_index,
        "logical_block_size": lbs,
        "sectors_per_lba": sectors_per_lba,
        "start_512b": start_512b,
        "size_512b": size_512b,
        "start_lba": start_lba,
        "end_lba": end_lba,
        "total_lba": min_total_lba,
        "total_512b": total_512b,
        "total_bytes": total_512b * SECTOR_512,
        "part_offset_bytes": start_512b * SECTOR_512,
        "part_bytes": part_bytes,
        "sealed_root_bytes": sealed_root_bytes,
        "seal_area_bytes": seal_area_bytes,
        "sealed_total_bytes": sealed_total,
        "writable_offset_bytes": writable_offset_bytes,
        "writable_length_bytes": writable_length_bytes,
        "write_window_512b": [first_512b, limit_512b],
    }


def write_gpt_disk(disk_path: Path, geom: dict[str, Any]) -> None:
    """Create a sparse GPT disk image matching exact 512B/4K logical-block geometry."""
    lbs = geom["logical_block_size"]
    total_lba = geom["total_lba"]
    total_bytes = geom["total_bytes"]
    start_lba = geom["start_lba"]
    end_lba = geom["end_lba"]
    part_idx = geom["partition_index"]
    part_name = geom["partition_name"]

    entry_sectors = (128 * 128 + lbs - 1) // lbs
    first_usable = 2 + entry_sectors
    last_usable = total_lba - 1 - entry_sectors - 1
    if start_lba < first_usable or end_lba > last_usable:
        raise ValueError(
            f"Partition LBAs [{start_lba}, {end_lba}] outside usable GPT range [{first_usable}, {last_usable}]"
        )

    mbr = bytearray(512)
    mbr[446:462] = struct.pack(
        "<BBBBBBBBII", 0x00, 0x00, 0x02, 0x00, 0xEE, 0xFF, 0xFF, 0xFF, 1, 0xFFFFFFFF
    )
    mbr[510:512] = b"\x55\xAA"

    entries = bytearray(128 * 128)
    type_guid = uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4").bytes_le
    part_guid = uuid.uuid5(uuid.NAMESPACE_DNS, f"spiralgalaxy.{part_name}.{part_idx}").bytes_le
    name_utf16 = part_name.encode("utf-16le")[:72].ljust(72, b"\x00")
    entry = struct.pack("<16s16sQQQ72s", type_guid, part_guid, start_lba, end_lba, 0, name_utf16)
    slot = part_idx - 1
    entries[slot * 128 : (slot + 1) * 128] = entry
    entries_crc = zlib.crc32(entries) & 0xFFFFFFFF

    disk_guid = uuid.uuid5(uuid.NAMESPACE_DNS, f"spiralgalaxy.disk.{part_name}").bytes_le
    backup_entries_lba = total_lba - 1 - entry_sectors

    def make_hdr(cur_lba: int, bak_lba: int, ent_lba: int) -> bytes:
        raw = struct.pack(
            "<8sIIIIQQQQ16sQIII",
            b"EFI PART",
            0x00010000,
            92,
            0,
            0,
            cur_lba,
            bak_lba,
            first_usable,
            last_usable,
            disk_guid,
            ent_lba,
            128,
            128,
            entries_crc,
        )
        crc = zlib.crc32(raw) & 0xFFFFFFFF
        return (raw[:16] + struct.pack("<I", crc) + raw[20:]).ljust(lbs, b"\x00")

    safe_disk = sanitize_cli_path(disk_path)
    with safe_disk.open("w+b") as f:
        f.truncate(total_bytes)
        f.seek(0)
        f.write(mbr)
        f.seek(1 * lbs)
        f.write(make_hdr(1, total_lba - 1, 2))
        f.seek(2 * lbs)
        f.write(entries)
        f.seek(backup_entries_lba * lbs)
        f.write(entries)
        f.seek((total_lba - 1) * lbs)
        f.write(make_hdr(total_lba - 1, 1, backup_entries_lba))


def verify_gpt_disk(disk_path: Path, geom: dict[str, Any]) -> dict[str, Any]:
    """Read back and verify primary + backup GPT headers, CRCs, and partition entry."""
    lbs = geom["logical_block_size"]
    total_lba = geom["total_lba"]
    entry_sectors = (128 * 128 + lbs - 1) // lbs
    backup_entries_lba = total_lba - 1 - entry_sectors

    safe_disk = sanitize_cli_path(disk_path, must_exist=True)
    with safe_disk.open("rb") as f:
        mbr = f.read(512)
        if mbr[510:512] != b"\x55\xAA" or mbr[450] != 0xEE:
            raise ValueError("Invalid protective MBR")

        tables = []
        for label, lba, expected_entries in (("primary", 1, 2), ("backup", total_lba - 1, backup_entries_lba)):
            f.seek(lba * lbs)
            hdr = f.read(92)
            sig, rev, hdr_sz, hdr_crc, _rsv, cur, _bak, _first_u, _last_u, _guid, ent_lba, num_e, ent_sz, ent_crc = (
                struct.unpack("<8sIIIIQQQQ16sQIII", hdr)
            )
            if (sig, rev, hdr_sz, num_e, ent_sz, cur, ent_lba) != (b"EFI PART", 0x00010000, 92, 128, 128, lba, expected_entries):
                raise ValueError(f"{label} GPT header geometry mismatch")
            zeroed = hdr[:16] + b"\x00\x00\x00\x00" + hdr[20:]
            if (zlib.crc32(zeroed) & 0xFFFFFFFF) != hdr_crc:
                raise ValueError(f"{label} GPT header CRC mismatch")

            f.seek(ent_lba * lbs)
            ent_bytes = f.read(128 * 128)
            if len(ent_bytes) != num_e * ent_sz or (zlib.crc32(ent_bytes) & 0xFFFFFFFF) != ent_crc:
                raise ValueError(f"{label} GPT entries CRC mismatch")
            tables.append(ent_bytes)

        entries, backup_entries = tables
        if entries != backup_entries:
            raise ValueError("Primary and backup GPT entries differ")

        slot = geom["partition_index"] - 1
        raw_entry = entries[slot * 128 : (slot + 1) * 128]
        _tg, _pg, got_start, got_end, _attr, raw_name = struct.unpack("<16s16sQQQ72s", raw_entry)
        got_name = raw_name.decode("utf-16le").rstrip("\x00")
        if (got_start, got_end, got_name) != (geom["start_lba"], geom["end_lba"], geom["partition_name"]) or got_end >= backup_entries_lba:
            raise ValueError("GPT partition does not match port geometry")

    return {
        "gpt_verified": True,
        "partition_name": got_name,
        "start_lba": got_start,
        "end_lba": got_end,
        "logical_block_size": lbs,
    }


def outside_ranges(geom: dict[str, Any], sentinel_len: int | None = None) -> dict[str, tuple[int, int]]:
    """Absolute [start, end) ranges. Only offline samples may cap the post-window tail."""
    start = geom["part_offset_bytes"] + geom["writable_offset_bytes"]
    end = start + geom["writable_length_bytes"]
    ranges = {"before_window": (0, start)}
    if sentinel_len is None:
        ranges["after_window"] = (end, geom["total_bytes"])
    else:
        ranges["post_window_sentinel"] = (end, min(end + sentinel_len, geom["part_offset_bytes"] + geom["part_bytes"]))
    return ranges


def compute_outside_hashes(disk_path: Path, geom: dict[str, Any], sentinel_len: int | None = None) -> dict[str, str]:
    """Stream the complete disk outside the writable window unless sampling explicitly."""

    def hash_range(f, offset: int, length: int) -> str:
        h = hashlib.sha256()
        f.seek(offset)
        rem = length
        while rem > 0:
            buf = f.read(min(1024 * 1024, rem))
            if not buf:
                raise ValueError("Short read while hashing outside writable window")
            h.update(buf)
            rem -= len(buf)
        return h.hexdigest()

    safe_disk = sanitize_cli_path(disk_path, must_exist=True)
    if safe_disk.stat().st_size != geom["total_bytes"]:
        raise ValueError("Disk size no longer matches port geometry")
    with safe_disk.open("rb") as f:
        return {name: hash_range(f, start, end - start)
                for name, (start, end) in outside_ranges(geom, sentinel_len).items()}


def _archive_paths(stage_dir: Path) -> list[Path]:
    all_paths: list[Path] = []
    for root, dirs, files in os.walk(stage_dir):
        dirs.sort()
        files.sort()
        rp = Path(root)
        if rp != stage_dir:
            all_paths.append(rp)
        for name in files:
            all_paths.append(rp / name)
        # Include symlinked directories if any
        symlink_dirs = [d for d in dirs if (rp / d).is_symlink()]
        for d in symlink_dirs:
            all_paths.append(rp / d)
            dirs.remove(d)
    return all_paths


def pack_cpio_gz(stage_dir: Path, out_cpio_gz: Path) -> None:
    """Create a deterministic newc CPIO gzipped initramfs archive from `stage_dir`."""
    buf = io.BytesIO()

    def write_entry(rel: str, mode: int, data: bytes, mtime: int = 1700000000, nlink: int = 1) -> None:
        name = rel.encode("utf-8") + b"\x00"
        hdr = (
            f"070701{0:08x}{mode:08x}{0:08x}{0:08x}{nlink:08x}{mtime:08x}"
            f"{len(data):08x}{0:08x}{0:08x}{0:08x}{0:08x}{len(name):08x}{0:08x}"
        ).encode("ascii")
        buf.write(hdr)
        buf.write(name)
        pad = (-buf.tell()) % 4
        if pad:
            buf.write(b"\x00" * pad)
        if data:
            buf.write(data)
            pad2 = (-buf.tell()) % 4
            if pad2:
                buf.write(b"\x00" * pad2)

    for p in _archive_paths(stage_dir):
        rel = p.relative_to(stage_dir).as_posix()
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            target = os.readlink(p).encode("utf-8")
            write_entry(rel, stat.S_IFLNK | 0o777, target)
        elif stat.S_ISDIR(st.st_mode):
            write_entry(rel, stat.S_IFDIR | (st.st_mode & 0o7777), b"", nlink=2)
        elif stat.S_ISREG(st.st_mode):
            write_entry(rel, stat.S_IFREG | (st.st_mode & 0o7777), p.read_bytes())

    write_entry("TRAILER!!!", 0, b"")
    out_cpio_gz.parent.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(out_cpio_gz, "wb", compresslevel=1, mtime=0) as gz:
        gz.write(buf.getvalue())


def detect_qemu_accel() -> list[str]:
    sysname = platform.system().lower()
    mach = platform.machine().lower()
    if sysname == "darwin" and mach in ("arm64", "aarch64"):
        return ["-machine", "virt,accel=hvf", "-cpu", "host"]
    if sysname == "linux" and mach in ("aarch64", "arm64") and os.access("/dev/kvm", os.R_OK | os.W_OK):
        return ["-machine", "virt,accel=kvm", "-cpu", "host"]
    return ["-machine", "virt", "-cpu", "cortex-a57"]


def run_dry_run(port_path: Path, out_dir: Path | None = None) -> dict[str, Any]:
    safe_port = sanitize_cli_path(port_path, must_exist=True)
    safe_out = sanitize_cli_path(out_dir) if out_dir is not None else None
    profile = json.loads(safe_port.read_text(encoding="utf-8"))
    geom = validate_port_geometry(profile)

    tmp_ctx = tempfile.TemporaryDirectory(prefix="spiral-qemu-dry-") if safe_out is None else None
    work = Path(tmp_ctx.name) if tmp_ctx else safe_out
    assert work is not None
    work.mkdir(parents=True, exist_ok=True)

    try:
        keys = build_release.init_keys(work / "keys", force=True)
        # Create a compact 64 KiB synthetic payload to exercise real SPGROOT1 Ed25519 sealing & tamper rejection
        raw_payload = work / "synthetic-root.bin"
        raw_payload.write_bytes(b"SPIRAL_SCAFFOLD_ROOTFS_BLOCK" * 2340 + b"\x00" * 16)
        sealed_img = work / "sealed-root.img"
        seal_info = build_release.seal_rootfs(raw_payload, Path(keys["private_key"]), sealed_img)
        verified = build_release.verify_seal(sealed_img, Path(keys["public_der"]))

        tampered = work / "tampered-root.img"
        tb = bytearray(sealed_img.read_bytes())
        tb[0] ^= 0x01
        tampered.write_bytes(tb)
        tamper_rejected = False
        try:
            build_release.verify_seal(tampered, Path(keys["public_der"]))
        except ValueError:
            tamper_rejected = True
        if not tamper_rejected:
            raise RuntimeError("Tampered SPGROOT1 image was unexpectedly accepted")

        disk = work / "scaffold-gpt.raw"
        write_gpt_disk(disk, geom)
        gpt_info = verify_gpt_disk(disk, geom)

        # Plant post-window sentinel if space remains after writable window
        w_end = geom["part_offset_bytes"] + geom["writable_offset_bytes"] + geom["writable_length_bytes"]
        if w_end + len(SENTINEL_BYTES) <= geom["part_offset_bytes"] + geom["part_bytes"]:
            with disk.open("r+b") as f:
                f.seek(w_end)
                f.write(SENTINEL_BYTES)

        outside = compute_outside_hashes(disk, geom, sentinel_len=len(SENTINEL_BYTES))
        summary = {
            "mode": "dry-run",
            "scope": "offline_synthetic",
            "status": "QEMU_SCAFFOLD_DRY_RUN_OK",
            "device_id": profile["id"],
            "port_status": profile["status"],
            "geometry": {
                "partition_name": geom["partition_name"],
                "device_node": geom["device_node"],
                "bus_device": geom["bus_device"],
                "logical_block_size": geom["logical_block_size"],
                "start_512b": geom["start_512b"],
                "size_512b": geom["size_512b"],
                "write_window_512b": geom["write_window_512b"],
                "writable_mib": geom["writable_length_bytes"] // (1024 * 1024),
            },
            "gpt": gpt_info,
            "spgroot1_seal": {
                "payload_bytes": seal_info["payload_bytes"],
                "payload_sha256": verified["sha256"],
                "tamper_rejected": tamper_rejected,
            },
            "outside_window_hashes": outside,
            "outside_window_ranges_bytes": outside_ranges(geom, len(SENTINEL_BYTES)),
        }
        return summary
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


COMMON_BIN = TOOLS_DIR.parent / "runtime/initramfs-common/usr/bin"


def _validate_probe_options(verify_root_bin: Path | None, release_key_pem: Path | None,
                            rootfs_ext4: Path | None, common_init_probe: bool) -> None:
    if bool(verify_root_bin) != bool(release_key_pem):
        raise ValueError("--verify-root-bin and --key must be supplied together")
    if common_init_probe and not verify_root_bin:
        raise ValueError("--common-init-probe requires --verify-root-bin and --key")
    if rootfs_ext4 and not verify_root_bin:
        raise ValueError("--rootfs requires --verify-root-bin and --key")


def _live_target(safe_port: Path, safe_kernel: Path, safe_stage: Path,
                 safe_rootfs: Path | None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    qemu = shutil.which("qemu-system-aarch64")
    if not qemu:
        raise RuntimeError("qemu-system-aarch64 not found in PATH")
    if not safe_kernel.is_file():
        raise FileNotFoundError(f"ARM64 kernel Image not found: {safe_kernel}")
    if not safe_stage.is_dir():
        raise FileNotFoundError(f"Initramfs stage directory not found: {safe_stage}")

    profile = json.loads(safe_port.read_text(encoding="utf-8"))
    geom = validate_port_geometry(profile)
    if not re.fullmatch(r"/dev/vda[1-9]\d*", geom["device_node"], re.ASCII):
        raise ValueError("Live QEMU checks require a virtual /dev/vda partition profile")
    if safe_rootfs and (not safe_rootfs.is_file() or safe_rootfs.stat().st_size != geom["sealed_root_bytes"]):
        raise ValueError("--rootfs must match sealed_root_bytes exactly")
    return qemu, profile, geom


def _negative_init(geom: dict[str, Any], use_crypto_verify: bool) -> str:
    part_dev = geom["device_node"]
    part_dev_name = part_dev.removeprefix("/dev/")
    start_512b = geom["start_512b"]
    size_512b = geom["size_512b"]
    neg_crypto_block = (
        """
test -x /usr/bin/spiral-verify-storage-root
test ! -e /run/spiral-diag/autostart
/usr/bin/spiral-autostart-from-userdata
busybox grep -qx DISK_AUTOSTART_FALLBACK_SEAL_OR_DEPLOYMENT_STAGE_77 /run/spiral-diag/autostart
test ! -e /run/spiral-private/storage-ready
test ! -e /run/spiral-private/persistence-ready
test ! -e /run/spiral-diag/boot-mode
echo "SCAFFOLD_TAMPER_REJECTED_OK"
"""
        if use_crypto_verify
        else ""
    )
    return f"""#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
trap 'echo SCAFFOLD_NEGATIVE_TEST_FAILED; busybox poweroff -f' EXIT
mount -t devtmpfs -o nosuid,noexec devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs -o ro,nosuid,nodev,noexec sysfs /sys

# Verify QEMU virt DT identity
dt_compat=$(busybox tr '\\0' ',' < /sys/firmware/devicetree/base/compatible)
echo "DT_COMPAT=$dt_compat"
[ "$dt_compat" = "linux,dummy-virt," ]
echo "SCAFFOLD_DT_OK"

for n in $(busybox seq 1 8); do test -b {part_dev} && break; sleep 1; done
test -b {part_dev}
audit=$(/usr/bin/spiral-userdata-audit)
echo "$audit"
[ "$audit" = "USERDATA_AUDIT_OK DEVICE={part_dev_name} START_512B={start_512b} SIZE_512B={size_512b} UFS_READ_ONLY NO_MOUNT" ]
echo "SCAFFOLD_SHARED_AUDIT_OK"

{neg_crypto_block}
trap - EXIT
busybox poweroff -f
"""

def _coldboot_init(geom: dict[str, Any], use_crypto_verify: bool, use_ota: bool) -> str:
    part_dev = geom["device_node"]
    part_dev_name = part_dev.removeprefix("/dev/")
    start_512b = geom["start_512b"]
    size_512b = geom["size_512b"]
    lbs = geom["logical_block_size"]
    sealed_total = geom["sealed_total_bytes"]
    w_off = geom["writable_offset_bytes"]
    w_len = geom["writable_length_bytes"]
    w_sectors_512 = w_len // 512
    w_blocks_4k = w_len // 4096
    verify_step = (
        f"""
echo SCAFFOLD_SPGROOT1_BEGIN
rootdev=$("$loop_tool" --read-only --find --show --sector-size {lbs} --sizelimit {sealed_total} {part_dev})
/usr/bin/spiral-verify-storage-root "$rootdev"
echo "SCAFFOLD_SPGROOT1_VERIFIED_OK"
"$loop_tool" -d "$rootdev" || true
"""
        if use_crypto_verify
        else ""
    )
    ota_step = (
        """
if [ -x /usr/bin/spiral-ota-slot ]; then
    meta=/tmp/ota-state/slot-meta.txt
    busybox mkdir -p /tmp/ota-state
    if [ "$cnt" = 1 ]; then
        echo SCAFFOLD_OTA_BEGIN
        /usr/bin/spiral-ota-slot status "$meta" | busybox grep -q 'ACTIVE_SLOT=a'
        if /usr/bin/spiral-ota-slot stage "$meta" b 1 2 2>/dev/null; then exit 87; else test "$?" = 67; fi
        /usr/bin/spiral-ota-slot stage "$meta" b 2 1
        sel1=$(/usr/bin/spiral-ota-slot select "$meta")
        echo "OTA_TRIAL_1=$sel1"
        printf '%s\\n' "$sel1" | busybox grep -q 'SLOT=b MODE=TRIAL'
        # Simulate failed trial boot (unconfirmed) -> must rollback to a!
        sel2=$(/usr/bin/spiral-ota-slot select "$meta")
        echo "OTA_ROLLBACK=$sel2"
        printf '%s\\n' "$sel2" | busybox grep -q 'SLOT=a MODE=ROLLBACK_TO_ACTIVE'
        # Re-stage b with tries=2, boot trial, and confirm permanently
        /usr/bin/spiral-ota-slot stage "$meta" b 2 2
        sel3=$(/usr/bin/spiral-ota-slot select "$meta")
        printf '%s\\n' "$sel3" | busybox grep -q 'SLOT=b MODE=TRIAL'
        /usr/bin/spiral-ota-slot confirm "$meta" "$sel3" | busybox grep -q 'OTA_CONFIRMED ACTIVE=b GENERATION=2'
        # Both immutable A and active B must now reject new images.
        if /usr/bin/spiral-ota-slot stage "$meta" a 3 2 2>/dev/null; then exit 88; else test "$?" = 68; fi
        if /usr/bin/spiral-ota-slot stage "$meta" b 3 2 2>/dev/null; then exit 89; else test "$?" = 66; fi
        echo "SCAFFOLD_OTA_STATE_MACHINE_OK"
    fi
fi
"""
        if use_ota
        else ""
    )
    return f"""#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
trap 'echo SCAFFOLD_COLDBOOT_FAILED; busybox poweroff -f' EXIT
mount -t devtmpfs -o nosuid,noexec devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs -o ro,nosuid,nodev,noexec sysfs /sys

for n in $(busybox seq 1 8); do test -b {part_dev} && break; sleep 1; done
test -b {part_dev}
. /etc/spiral-device.conf
base=/sys/class/block/{part_dev_name}
busybox grep -Fqx "PARTNAME=$SPIRAL_PART_NAME" "$base/uevent"
[ "$(busybox cat "$base/start")" = "{start_512b}" ]
[ "$(busybox cat "$base/size")" = "{size_512b}" ]
bus_real=$(busybox readlink -f "$base")
echo "BLOCK_REAL=$bus_real"
printf '%s' "$bus_real" | busybox grep -Fq "/$SPIRAL_STORAGE_BUS/"
echo "SCAFFOLD_GPT_GEOMETRY_OK"

# BusyBox ash may prefer its built-in losetup, which lacks --sizelimit.
loop_tool=/usr/sbin/losetup
[ -x "$loop_tool" ] || loop_tool=/sbin/losetup
boot_id=$(busybox cat /proc/sys/kernel/random/boot_id)
echo "BOOT_ID=$boot_id"

{verify_step}

# Attach bounded writable window loop device (exact {w_len} bytes)
datadev=$("$loop_tool" --find --show --sector-size {lbs} --offset {w_off} --sizelimit {w_len} {part_dev})
[ "$(busybox cat "/sys/class/block/${{datadev##*/}}/size")" = "{w_sectors_512}" ]

# Prove out-of-bounds write immediately past bounded window is rejected
if busybox dd if=/dev/zero of="$datadev" bs=4096 seek={w_blocks_4k} count=1 conv=notrunc 2>/dev/null; then
    exit 90
fi
echo "SCAFFOLD_OOB_WRITE_REJECTED_OK"

# Raw structured persistent state inside the bounded window (pure initramfs, zero external mkfs dependency)
state_hdr=$(busybox dd if="$datadev" bs=4096 count=1 2>/dev/null | busybox tr -cd 'A-Za-z0-9_=:\\n' | busybox head -n 1 || true)
case "$state_hdr" in
    SPIRAL_SCAFFOLD_CNT=*)
        prev=${{state_hdr#SPIRAL_SCAFFOLD_CNT=}}
        cnt=$((prev + 1))
        ;;
    *)
        cnt=1
        ;;
esac
printf 'SPIRAL_SCAFFOLD_CNT=%s\\n' "$cnt" | busybox dd of="$datadev" bs=4096 count=1 conv=sync,notrunc 2>/dev/null
busybox sync
echo "BOOT_COUNT=$cnt"

# Exercise OverlayFS with temporary lower and upper directories
busybox mkdir -p /tmp/ov-lo /tmp/ov-up /tmp/ov-wk /tmp/ov-mnt
printf 'RO_BASELINE_OK\\n' > /tmp/ov-lo/baseline.txt
mount -t overlay -o lowerdir=/tmp/ov-lo,upperdir=/tmp/ov-up,workdir=/tmp/ov-wk overlay /tmp/ov-mnt
busybox grep -qx RO_BASELINE_OK /tmp/ov-mnt/baseline.txt
printf 'OVERLAY_WRITABLE_BOOT=%s\\n' "$cnt" > /tmp/ov-mnt/upper.txt
[ ! -e /tmp/ov-lo/upper.txt ]
busybox umount /tmp/ov-mnt
echo "SCAFFOLD_OVERLAYFS_OK"

{ota_step}

"$loop_tool" -d "$datadev"
busybox sync
echo "SCAFFOLD_COLDBOOT_${{cnt}}_OK"
trap - EXIT
busybox poweroff -f
"""

def _check_boot_markers(n: int, out: str, lines: set[str], boot_ids: set[str]) -> None:
    for req in (
        "SCAFFOLD_GPT_GEOMETRY_OK",
        "SCAFFOLD_OOB_WRITE_REJECTED_OK",
        "SCAFFOLD_OVERLAYFS_OK",
        f"BOOT_COUNT={n}",
        f"SCAFFOLD_COLDBOOT_{n}_OK",
    ):
        if req not in lines:
            raise RuntimeError(f"Cold boot {n} missing {req}:\n{out[-1500:]}")
    ids = [ln.removeprefix("BOOT_ID=") for ln in lines if ln.startswith("BOOT_ID=")]
    if len(ids) != 1 or str(uuid.UUID(ids[0])) != ids[0] or ids[0] in boot_ids:
        raise RuntimeError(f"Cold boot {n} missing a distinct boot ID")
    boot_ids.add(ids[0])


@dataclass
class _LiveGuest:
    """One scratch GPT disk and stage, shared only by the boots of this run."""

    work: Path
    ev_dir: Path
    qemu: str
    kernel: Path
    accel_args: list[str]
    timeout_sec: int
    geom: dict[str, Any]
    checks: dict[str, str]
    current_check: str = "gpt"

    @property
    def disk(self) -> Path:
        return self.work / "qemu-scaffold-gpt.raw"

    @property
    def stage(self) -> Path:
        return self.work / "stage"

    def prepare_disk(self, safe_key: Path | None, safe_rootfs: Path | None) -> dict[str, str]:
        geom, disk, work = self.geom, self.disk, self.work
        sealed_bytes = geom["sealed_root_bytes"]
        sealed_total = geom["sealed_total_bytes"]
        sealed_file = work / "sealed-root.img"
        if safe_key:
            self.current_check = "spgroot1"
            raw_root = safe_rootfs or work / "raw-root.img"
            if not safe_rootfs:
                with raw_root.open("wb") as f:
                    f.truncate(sealed_bytes)
                    f.seek(0)
                    f.write(b"SPIRAL_QEMU_SEALED_BASELINE_V1\n" * 128)
            build_release.seal_rootfs(raw_root, safe_key, sealed_file)
            if sealed_file.stat().st_size != sealed_total:
                raise ValueError("Sealed payload size does not match port geometry")
            # Copy sealed root into exact partition offset on GPT disk
            with sealed_file.open("rb") as src, disk.open("r+b") as dst:
                dst.seek(geom["part_offset_bytes"])
                shutil.copyfileobj(src, dst, length=4 * 1024 * 1024)
        else:
            # Pure synthetic marker check when no external Ed25519 verifier binary is supplied
            with disk.open("r+b") as dst:
                dst.seek(geom["part_offset_bytes"])
                dst.write(b"SPIRAL_QEMU_SYNTHETIC_BASELINE\n")

        # 3. Plant post-window sentinel right after writable window
        self.current_check = "outside_window"
        post_off = geom["part_offset_bytes"] + geom["writable_offset_bytes"] + geom["writable_length_bytes"]
        if post_off + len(SENTINEL_BYTES) <= geom["part_offset_bytes"] + geom["part_bytes"]:
            with disk.open("r+b") as dst:
                dst.seek(post_off)
                dst.write(SENTINEL_BYTES)

        return compute_outside_hashes(disk, geom)

    def install_helper(self, src: Path, name: str) -> None:
        dst = ensure_child_path(self.stage, "usr", "bin", name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        dst.chmod(0o755)

    def prepare_stage(self, safe_stage: Path, device_conf: str, safe_verify: Path | None, safe_ota: Path | None) -> None:
        self.current_check = "shared_userdata_audit"
        shutil.copytree(safe_stage, self.stage, symlinks=True)
        conf_path = ensure_child_path(self.stage, "etc", "spiral-device.conf")
        conf_path.parent.mkdir(parents=True, exist_ok=True)
        conf_path.write_text(device_conf, encoding="utf-8")
        self.install_helper(COMMON_BIN / "spiral-userdata-audit", "spiral-userdata-audit")
        if safe_verify:
            for name in ("spiral-autostart-from-userdata", "spiral-activate-sealed-root"):
                self.install_helper(COMMON_BIN / name, name)
            self.install_helper(safe_verify, "spiral-verify-storage-root")
        if safe_ota:
            self.install_helper(safe_ota, "spiral-ota-slot")

    def boot(self, init_script: str, log_name: str, *, readonly: bool) -> str:
        stage = self.stage
        drive = "probe" if readonly else "userdata"
        options = "readonly=on" if readonly else "cache=writeback"
        lbs = self.geom["logical_block_size"]
        init_path = stage / "init"
        init_path.unlink(missing_ok=True)
        init_path.write_text(init_script, encoding="utf-8")
        init_path.chmod(0o755)
        initrd = self.work / f"{log_name}.cpio.gz"
        pack_cpio_gz(stage, initrd)
        cmd = [
            self.qemu,
            *self.accel_args,
            "-m",
            "1024",
            "-nodefaults",
            "-nographic",
            "-serial",
            "stdio",
            "-kernel",
            str(self.kernel),
            "-initrd",
            str(initrd),
            "-drive",
            f"if=none,id={drive},file={self.disk},format=raw,{options}",
            "-device",
            f"virtio-blk-device,drive={drive},logical_block_size={lbs},physical_block_size={lbs}",
            "-append",
            "console=ttyAMA0 loglevel=4 panic=1",
            "-no-reboot",
        ]
        log_path = self.ev_dir / f"{log_name}.log"
        with log_path.open("wb") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=self.timeout_sec, check=True)
        output = log_path.read_text(encoding="utf-8", errors="replace")
        if "Kernel panic - not syncing" in output:
            raise RuntimeError(f"Kernel panic during {log_name}, see {log_path}")
        return output

    def probe_common_init(self, model: str) -> None:
        self.current_check = "common_init_fallback"
        # Execute the repository /init as PID 1. Only the final USB
        # diagnostics endpoint is replaced by a read-only observer.
        for name in ("spiral-host-key", "spiral-ram-supervisor"):
            self.install_helper(COMMON_BIN / name, name)
        observer = ensure_child_path(self.stage, "usr", "bin", "usb-diag")
        observer.unlink(missing_ok=True)
        observer.write_text("""#!/bin/sh
set -eu
trap 'echo SCAFFOLD_COMMON_INIT_FAILED; busybox poweroff -f' EXIT
test -s /run/ssh-host.pub
busybox awk '$2 == "/sys" && $4 ~ /^ro,/ {ok=1} END {exit !ok}' /proc/mounts
test ! -e /run/spiral-private/storage-ready
test ! -e /run/spiral-private/persistence-ready
for n in 1 2 3 4 5; do
    test -s /run/spiral-diag/rootfs && break
    sleep 1
done
busybox grep -qx ROOTFS_WAITING_FOR_APPROVED_BUNDLE /run/spiral-diag/rootfs
echo SCAFFOLD_COMMON_INIT_FALLBACK_OK
trap - EXIT
busybox poweroff -f
""", encoding="utf-8")
        observer.chmod(0o755)
        common_log = self.boot(
            (COMMON_BIN.parents[1] / "init").read_text(encoding="utf-8"),
            "qemu-common-init-fallback", readonly=True,
        )
        required = {
            "SPIRALGALAXY_EARLY_USERSPACE",
            "SPIRAL_DEVICE_TREE_MATCH=" + model,
            "SPIRAL_AUTOSTART=DISK_AUTOSTART_FALLBACK_SEAL_OR_DEPLOYMENT_STAGE_77",
            "SPIRAL_STAGE_USB_DIAG",
            "SCAFFOLD_COMMON_INIT_FALLBACK_OK",
        }
        common_lines = {line.strip() for line in common_log.splitlines()}
        if not required <= common_lines or "SCAFFOLD_COMMON_INIT_FAILED" in common_lines:
            raise RuntimeError(f"Common init fallback failed: {common_log[-1500:]}")
        self.checks["common_init_fallback"] = "passed"

    def probe_readonly(self, use_crypto_verify: bool, common_init_probe: bool, model: str) -> None:
        # Change one byte on the scratch disk, then restore it before the writable boots.
        tamper_offset = self.geom["part_offset_bytes"] + 4096
        if use_crypto_verify:
            with self.disk.open("r+b") as f:
                f.seek(tamper_offset)
                baseline = f.read(1)
                f.seek(tamper_offset)
                f.write(bytes([baseline[0] ^ 1]))
        neg_log = self.boot(_negative_init(self.geom, use_crypto_verify), "qemu-negative-test", readonly=True)
        neg_lines = {ln.strip() for ln in neg_log.splitlines()}
        for marker in ("SCAFFOLD_DT_OK", "SCAFFOLD_SHARED_AUDIT_OK"):
            if marker not in neg_lines:
                raise RuntimeError(f"Negative QEMU test missing {marker}:\n{neg_log[-1500:]}")
        self.checks["shared_userdata_audit"] = "passed"
        if use_crypto_verify:
            self.current_check = "tamper_fallback"
            if "SCAFFOLD_TAMPER_REJECTED_OK" not in neg_lines:
                raise RuntimeError(f"Missing shared activation rejection:\n{neg_log[-1500:]}")
            self.checks["tamper_fallback"] = "passed"
            if common_init_probe:
                self.probe_common_init(model)
            with self.disk.open("r+b") as f:
                f.seek(tamper_offset)
                f.write(baseline)
        if "SCAFFOLD_NEGATIVE_TEST_FAILED" in neg_lines:
            raise RuntimeError("Read-only probe failed")

    def report_boot_failure(self, n: int, lines: set[str], use_crypto_verify: bool, use_ota: bool) -> None:
        self.checks["cold_boots"] = "failed"
        if use_crypto_verify and "SCAFFOLD_SPGROOT1_BEGIN" in lines and "SCAFFOLD_SPGROOT1_VERIFIED_OK" not in lines:
            self.current_check = "spgroot1"
        if use_ota and "SCAFFOLD_OTA_BEGIN" in lines and "SCAFFOLD_OTA_STATE_MACHINE_OK" not in lines:
            self.current_check = "ota_state_machine"
        raise RuntimeError(f"Cold boot {n} reported failure")

    def cold_boots(self, use_crypto_verify: bool, use_ota: bool) -> int:
        init = _coldboot_init(self.geom, use_crypto_verify, use_ota)
        boot_ids: set[str] = set()
        for n in (1, 2, 3):
            self.current_check = "cold_boots"
            out = self.boot(init, f"qemu-coldboot-{n}", readonly=False)
            lines = {ln.strip() for ln in out.splitlines()}
            if "SCAFFOLD_COLDBOOT_FAILED" in lines:
                self.report_boot_failure(n, lines, use_crypto_verify, use_ota)
            _check_boot_markers(n, out, lines, boot_ids)
            if use_crypto_verify:
                self.current_check = "spgroot1"
                if not {"SEALED_ROOT_HASH_AND_SIGNATURE_OK", "SCAFFOLD_SPGROOT1_VERIFIED_OK"} <= lines:
                    raise RuntimeError(f"Cold boot {n} missing successful verifier output")
            if n == 1 and use_ota:
                self.current_check = "ota_state_machine"
                if "SCAFFOLD_OTA_STATE_MACHINE_OK" not in lines:
                    raise RuntimeError("OTA state-machine check did not report pass")
                self.checks["ota_state_machine"] = "passed"
        self.checks["cold_boots"] = "passed"
        if use_crypto_verify:
            self.checks["spgroot1"] = "passed"
        return len(boot_ids)

    def check_outside_window(self, before: dict[str, str]) -> dict[str, str]:
        self.current_check = "outside_window"
        after = compute_outside_hashes(self.disk, self.geom)
        if before != after:
            raise RuntimeError(f"Outside-window bytes mutated!\nbefore={before}\nafter={after}")
        self.checks["outside_window"] = "passed"
        return after


def _complete_report(summary: dict[str, Any], guest: _LiveGuest, boot_count: int,
                     outside_after: dict[str, str]) -> None:
    checks = guest.checks
    use_crypto_verify = checks["spgroot1"] == "passed"
    complete = all(result == "passed" for name, result in checks.items()
                   if name not in ("full_common_init", "common_init_fallback"))
    summary.update({
        "status": "QEMU_SCAFFOLD_COMPONENTS_PASSED" if complete else "QEMU_SCAFFOLD_COMPONENTS_PARTIAL",
        "cold_boots": 3,
        "distinct_boot_ids": boot_count,
        "spgroot1_crypto_verified": True if use_crypto_verify else None,
        "tamper_rejected": True if use_crypto_verify else None,
        "oob_write_rejected": True,
        "overlayfs_verified": True,
        "ota_state_machine_verified": True if checks["ota_state_machine"] == "passed" else None,
        "ab_ota_rollback_verified": None,
        "outside_window_byte_exact": True,
        "outside_window_ranges_bytes": outside_ranges(guest.geom),
        "outside_window_hashes": outside_after,
    })


def run_live_qemu(
    port_path: Path,
    kernel_path: Path,
    stage_dir: Path,
    *,
    ota_slot_bin: Path | None = None,
    verify_root_bin: Path | None = None,
    release_key_pem: Path | None = None,
    rootfs_ext4: Path | None = None,
    evidence_dir: Path | None = None,
    timeout_sec: int = 90,
    common_init_probe: bool = False,
) -> dict[str, Any]:
    """Run component checks on the virtual storage layout from port_path."""
    _validate_probe_options(verify_root_bin, release_key_pem, rootfs_ext4, common_init_probe)
    safe_port = sanitize_cli_path(port_path, must_exist=True)
    safe_kernel = sanitize_cli_path(kernel_path, must_exist=True)
    safe_stage = sanitize_cli_path(stage_dir, must_exist=True)
    safe_ota = sanitize_cli_path(ota_slot_bin, must_exist=True) if ota_slot_bin else None
    safe_verify = sanitize_cli_path(verify_root_bin, must_exist=True) if verify_root_bin else None
    safe_key = sanitize_cli_path(release_key_pem, must_exist=True) if release_key_pem else None
    safe_rootfs = sanitize_cli_path(rootfs_ext4, must_exist=True) if rootfs_ext4 else None
    safe_ev = sanitize_cli_path(evidence_dir) if evidence_dir is not None else None

    qemu, profile, geom = _live_target(safe_port, safe_kernel, safe_stage, safe_rootfs)
    device_conf = build_release.render_port(safe_port, str(uuid.uuid4()))["device_conf"]
    accel_args = detect_qemu_accel()

    # Never mix logs from separate runs, including a previous successful summary.
    ev_dir = safe_ev or Path(tempfile.mkdtemp(prefix="spiral-qemu-evidence-"))
    ev_dir.mkdir(parents=True, exist_ok=True)
    if any(ev_dir.iterdir()):
        ev_dir = Path(tempfile.mkdtemp(prefix="run-", dir=ev_dir))
    print(f"QEMU evidence directory: {ev_dir}", file=sys.stderr)
    use_crypto_verify = safe_verify is not None
    checks = {
        "gpt": "not_run",
        "shared_userdata_audit": "not_run",
        "tamper_fallback": "not_run" if use_crypto_verify else "skipped",
        "cold_boots": "not_run",
        "spgroot1": "not_run" if use_crypto_verify else "skipped",
        "ota_state_machine": "not_run" if safe_ota else "skipped",
        "outside_window": "not_run",
        "common_init_fallback": "not_run" if common_init_probe else "skipped",
        "full_common_init": "skipped",
    }
    summary_path = ev_dir / "qualification-summary.json"
    summary = {
        "mode": "live",
        "scope": "qemu_components",
        "payload": "supplied_rootfs" if safe_rootfs else "synthetic",
        "device_id": profile["id"],
        "port_status": profile["status"],
        "accel": accel_args,
        "write_window_512b": geom["write_window_512b"],
        "checks": checks,
        "evidence_dir": str(ev_dir),
    }

    work = Path(tempfile.mkdtemp(prefix="spiral-qemu-live-"))
    guest = _LiveGuest(work, ev_dir, qemu, safe_kernel, accel_args, timeout_sec, geom, checks)
    try:
        write_gpt_disk(guest.disk, geom)
        summary["gpt"] = verify_gpt_disk(guest.disk, geom)
        checks["gpt"] = "passed"
        before = guest.prepare_disk(safe_key, safe_rootfs)
        guest.prepare_stage(safe_stage, device_conf, safe_verify, safe_ota)
        guest.probe_readonly(use_crypto_verify, common_init_probe, profile["id"]["model"])
        boot_count = guest.cold_boots(use_crypto_verify, safe_ota is not None)
        after = guest.check_outside_window(before)
        _complete_report(summary, guest, boot_count, after)
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary
    except Exception as exc:
        checks[guest.current_check] = "failed"
        summary.update(status="QEMU_SCAFFOLD_COMPONENTS_FAILED", error=str(exc))
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="SpiralGalaxy generic QEMU ARM64 scaffold qualification harness")
    ap.add_argument("--port", required=True, type=Path, help="Path to device port.json (or port.qemu-scaffold.json)")
    ap.add_argument("--mode", choices=("dry-run", "live"), default="dry-run")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output directory for dry-run artifacts or live evidence")
    ap.add_argument("--kernel", type=Path, default=None, help="ARM64 Linux kernel Image (required for --mode live)")
    ap.add_argument("--stage", type=Path, default=None, help="Initramfs stage directory (required for --mode live)")
    ap.add_argument("--ota-slot-bin", type=Path, default=None, help="ARM64 spiral-ota-slot for a simulated in-guest OTA state test")
    ap.add_argument("--verify-root-bin", type=Path, default=None, help="ARM64 verify-sealed-root binary matching --key")
    ap.add_argument("--key", type=Path, default=None, help="Ed25519 private key PEM matching --verify-root-bin")
    ap.add_argument("--rootfs", type=Path, default=None, help="Optional raw rootfs image to seal with --key")
    ap.add_argument("--common-init-probe", action="store_true", help="Also boot the shared /init on a tampered read-only virtual disk")
    ap.add_argument("--timeout", type=int, default=90, help="Per-boot QEMU timeout in seconds")
    args = ap.parse_args()

    if args.mode == "dry-run":
        if args.common_init_probe:
            ap.error("--common-init-probe requires --mode live")
        result = run_dry_run(args.port, out_dir=args.out_dir)
    else:
        if not args.kernel or not args.stage:
            ap.error("--mode live requires --kernel and --stage")
        result = run_live_qemu(
            args.port,
            args.kernel,
            args.stage,
            ota_slot_bin=args.ota_slot_bin,
            verify_root_bin=args.verify_root_bin,
            release_key_pem=args.key,
            rootfs_ext4=args.rootfs,
            evidence_dir=args.out_dir,
            timeout_sec=args.timeout,
            common_init_probe=args.common_init_probe,
        )

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
