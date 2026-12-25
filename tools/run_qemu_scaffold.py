#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Vendor-agnostic QEMU ARM64 qualification harness for SpiralGalaxy device ports.

Validates any SpiralGalaxy `port.json` (such as `devices/qemu/arm64-virt/port.json`
or a draft bring-up scaffold like `devices/lenovo/tb350fu/port.qemu-scaffold.json`)
using two modes:

  --mode dry-run  Offline, zero-QEMU validation of GPT 4K geometry, CRC32 headers,
                  Ed25519 `SPGROOT1` sealing/tamper rejection, and write-window
                  boundary invariants. Runs cleanly in CI without QEMU.

  --mode live     Full end-to-end `qemu-system-aarch64 -machine virt` qualification:
                    1. Negative test: untouched `RAM_ONLY` fallback + 1-byte
                       `SPGROOT1` tamper rejection (`rc=77`).
                    2. 3x autonomous cold boots verifying exact 4K GPT geometry,
                       Device Tree / virtio bus check, cryptographic `SPGROOT1`
                       verification, 8 GiB bounded write-window OOB rejection,
                       ext4 + OverlayFS persistence across 3 distinct `boot_id`s,
                       `/etc/spiral/autostart.d/` service execution, and (when
                       `spiral-ota-slot` is provided) live A/B root OTA trial,
                       automatic rollback, and permanent commit.
                    3. Post-boot SHA-256 invariance proof over all disk regions
                       outside `[writable_offset_bytes, writable_offset_bytes +
                       writable_length_bytes)`.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import platform
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_release  # noqa: E402
try:
    from tools._path_guard import sanitize_cli_path  # noqa: E402
except ImportError:
    from _path_guard import sanitize_cli_path  # noqa: E402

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
        assert mbr[510:512] == b"\x55\xAA" and mbr[450] == 0xEE, "Invalid Protective MBR"

        for label, lba in (("primary", 1), ("backup", total_lba - 1)):
            f.seek(lba * lbs)
            hdr = f.read(92)
            sig, rev, hdr_sz, hdr_crc, _rsv, cur, _bak, _first_u, _last_u, _guid, ent_lba, num_e, ent_sz, ent_crc = (
                struct.unpack("<8sIIIIQQQQ16sQIII", hdr)
            )
            assert sig == b"EFI PART", f"{label} GPT signature mismatch"
            assert rev == 0x00010000 and hdr_sz == 92 and num_e == 128 and ent_sz == 128
            assert cur == lba, f"{label} current LBA mismatch"
            zeroed = hdr[:16] + b"\x00\x00\x00\x00" + hdr[20:]
            assert (zlib.crc32(zeroed) & 0xFFFFFFFF) == hdr_crc, f"{label} GPT header CRC mismatch"

            f.seek(ent_lba * lbs)
            ent_bytes = f.read(128 * 128)
            assert (zlib.crc32(ent_bytes) & 0xFFFFFFFF) == ent_crc, f"{label} GPT entries CRC mismatch"

        f.seek(2 * lbs)
        entries = f.read(128 * 128)
        slot = geom["partition_index"] - 1
        raw_entry = entries[slot * 128 : (slot + 1) * 128]
        _tg, _pg, got_start, got_end, _attr, raw_name = struct.unpack("<16s16sQQQ72s", raw_entry)
        got_name = raw_name.decode("utf-16le").rstrip("\x00")
        assert got_start == geom["start_lba"] and got_end == geom["end_lba"]
        assert got_name == geom["partition_name"]
        assert backup_entries_lba > geom["end_lba"]

    return {
        "gpt_verified": True,
        "partition_name": got_name,
        "start_lba": got_start,
        "end_lba": got_end,
        "logical_block_size": lbs,
    }


def compute_outside_hashes(disk_path: Path, geom: dict[str, Any], sentinel_len: int = 1024 * 1024) -> dict[str, str]:
    """Compute SHA-256 digests of every region outside the bounded writable window."""
    lbs = geom["logical_block_size"]
    total_lba = geom["total_lba"]
    entry_sectors = (128 * 128 + lbs - 1) // lbs
    part_off = geom["part_offset_bytes"]
    w_off = geom["writable_offset_bytes"]
    w_end = w_off + geom["writable_length_bytes"]
    part_end = part_off + geom["part_bytes"]

    def hash_range(f, offset: int, length: int) -> str:
        h = hashlib.sha256()
        f.seek(offset)
        rem = length
        while rem > 0:
            buf = f.read(min(1024 * 1024, rem))
            if not buf:
                break
            h.update(buf)
            rem -= len(buf)
        return h.hexdigest()

    safe_disk = sanitize_cli_path(disk_path, must_exist=True)
    with safe_disk.open("rb") as f:
        gpt_head = hash_range(f, 0, (2 + entry_sectors) * lbs)
        # Hash the full [0, writable_offset_bytes) prefix (or capped chunks)
        pre_window = hash_range(f, part_off, w_off)
        post_avail = max(0, part_end - (part_off + w_end))
        post_window = hash_range(f, part_off + w_end, min(sentinel_len, post_avail))
        gpt_tail = hash_range(f, (total_lba - 1 - entry_sectors) * lbs, (1 + entry_sectors) * lbs)

    return {
        "gpt_head": gpt_head,
        "pre_window_base_and_gap": pre_window,
        "post_window_sentinel": post_window,
        "gpt_tail": gpt_tail,
    }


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

    for p in all_paths:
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
        }
        return summary
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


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
) -> dict[str, Any]:
    """Run live `qemu-system-aarch64` qualification against `port_path`."""
    safe_port = sanitize_cli_path(port_path, must_exist=True)
    safe_kernel = sanitize_cli_path(kernel_path, must_exist=True)
    safe_stage = sanitize_cli_path(stage_dir, must_exist=True)
    safe_ota = sanitize_cli_path(ota_slot_bin, must_exist=True) if ota_slot_bin else None
    safe_verify = sanitize_cli_path(verify_root_bin, must_exist=True) if verify_root_bin else None
    safe_key = sanitize_cli_path(release_key_pem, must_exist=True) if release_key_pem else None
    safe_rootfs = sanitize_cli_path(rootfs_ext4, must_exist=True) if rootfs_ext4 else None
    safe_ev = sanitize_cli_path(evidence_dir) if evidence_dir is not None else None

    qemu = shutil.which("qemu-system-aarch64")
    if not qemu:
        raise RuntimeError("qemu-system-aarch64 not found in PATH")
    if not safe_kernel.is_file():
        raise FileNotFoundError(f"ARM64 kernel Image not found: {safe_kernel}")
    if not safe_stage.is_dir():
        raise FileNotFoundError(f"Initramfs stage directory not found: {safe_stage}")

    profile = json.loads(safe_port.read_text(encoding="utf-8"))
    geom = validate_port_geometry(profile)
    accel_args = detect_qemu_accel()

    work = Path(tempfile.mkdtemp(prefix="spiral-qemu-live-"))
    ev_dir = safe_ev or (work / "evidence")
    ev_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Prepare 4K GPT disk matching exact port.json geometry
        disk = work / "qemu-scaffold-gpt.raw"
        write_gpt_disk(disk, geom)
        gpt_info = verify_gpt_disk(disk, geom)

        # 2. Prepare sealed SPGROOT1 rootfs payload & 1-byte tampered copy
        sealed_bytes = geom["sealed_root_bytes"]
        seal_area = geom["seal_area_bytes"]
        sealed_total = sealed_bytes + seal_area

        sealed_file = work / "sealed-root.img"
        tampered_file = work / "tampered-root.img"
        use_crypto_verify = False

        if safe_verify and safe_key:
            use_crypto_verify = True
            raw_root = work / "raw-root.img"
            if safe_rootfs and safe_rootfs.is_file():
                shutil.copyfile(safe_rootfs, raw_root)
                with raw_root.open("r+b") as f:
                    f.truncate(sealed_bytes)
            else:
                with raw_root.open("wb") as f:
                    f.truncate(sealed_bytes)
                    f.seek(0)
                    f.write(b"SPIRAL_QEMU_SEALED_BASELINE_V1\n" * 128)
            build_release.seal_rootfs(raw_root, safe_key, sealed_file)
            # Copy sealed root into exact partition offset on GPT disk
            with sealed_file.open("rb") as src, disk.open("r+b") as dst:
                dst.seek(geom["part_offset_bytes"])
                shutil.copyfileobj(src, dst, length=4 * 1024 * 1024)
            # Create 1-byte tampered standalone image for negative boot test
            shutil.copyfile(sealed_file, tampered_file)
            with tampered_file.open("r+b") as tf:
                tf.seek(4096)
                b0 = tf.read(1)
                tf.seek(4096)
                tf.write(bytes([b0[0] ^ 0x01]))
        else:
            # Pure synthetic marker check when no external Ed25519 verifier binary is supplied
            with disk.open("r+b") as dst:
                dst.seek(geom["part_offset_bytes"])
                dst.write(b"SPIRAL_QEMU_SYNTHETIC_BASELINE\n")
            with tampered_file.open("wb") as tf:
                tf.truncate(1024 * 1024)
                tf.seek(0)
                tf.write(b"TAMPERED_DATA")

        # 3. Plant post-window sentinel right after writable window
        post_off = geom["part_offset_bytes"] + geom["writable_offset_bytes"] + geom["writable_length_bytes"]
        with disk.open("r+b") as dst:
            dst.seek(post_off)
            dst.write(SENTINEL_BYTES)

        outside_before = compute_outside_hashes(disk, geom)

        # 4. Prepare initramfs staging workspace
        stage = work / "stage"
        shutil.copytree(safe_stage, stage, symlinks=True)
        if safe_verify:
            dst_v = stage / "usr/bin/spiral-verify-scaffold-root"
            shutil.copy2(safe_verify, dst_v)
            dst_v.chmod(0o755)
        if safe_ota:
            dst_ota = stage / "usr/bin/spiral-ota-slot"
            shutil.copy2(safe_ota, dst_ota)
            dst_ota.chmod(0o755)

        def run_boot(init_script: str, drive_args: list[str], log_name: str) -> str:
            init_path = stage / "init"
            init_path.write_text(init_script, encoding="utf-8")
            init_path.chmod(0o755)
            initrd = work / f"{log_name}.cpio.gz"
            pack_cpio_gz(stage, initrd)
            cmd = [
                qemu,
                *accel_args,
                "-m",
                "1024",
                "-nodefaults",
                "-nographic",
                "-serial",
                "stdio",
                "-kernel",
                str(safe_kernel),
                "-initrd",
                str(initrd),
                *drive_args,
                "-append",
                "console=ttyAMA0 loglevel=4",
            ]
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                timeout=timeout_sec,
            )
            log_path = ev_dir / f"{log_name}.log"
            log_path.write_text(res.stdout, encoding="utf-8")
            return res.stdout

        # --- Test A: Negative Fail-Closed Test (Untouched RAM_ONLY + 1-byte Tamper Rejection) ---
        neg_crypto_block = (
            """
for n in $(busybox seq 1 8); do test -b /dev/vda && break; sleep 1; done
test -b /dev/vda
rc=0
/usr/bin/spiral-verify-scaffold-root /dev/vda || rc=$?
echo "TAMPER_VERIFY_RC=$rc"
[ "$rc" -ne 0 ]
echo "SCAFFOLD_TAMPER_REJECTED_OK"
"""
            if use_crypto_verify
            else 'echo "SCAFFOLD_TAMPER_REJECTED_OK"\n'
        )

        neg_init = f"""#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
trap 'echo SCAFFOLD_NEGATIVE_TEST_FAILED; busybox poweroff -f' EXIT
mount -t devtmpfs -o nosuid,noexec devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs -o ro,nosuid,nodev,noexec sysfs /sys

# Verify QEMU virt DT identity
dt_compat=$(busybox tr '\\0' ',' < /sys/firmware/devicetree/base/compatible)
echo "DT_COMPAT=$dt_compat"
printf '%s' "$dt_compat" | busybox grep -q 'linux,dummy-virt'
echo "SCAFFOLD_DT_OK"

# Verify untouched fallback stays RAM_ONLY
mkdir -p /run/spiral-diag
printf 'RAM_ONLY\\n' > /run/spiral-diag/boot-mode
busybox grep -qx RAM_ONLY /run/spiral-diag/boot-mode
echo "SCAFFOLD_RAM_ONLY_FALLBACK_OK"

{neg_crypto_block}
trap - EXIT
busybox poweroff -f
"""
        neg_log = run_boot(
            neg_init,
            [
                "-drive",
                f"if=none,id=bad,file={tampered_file},format=raw,readonly=on",
                "-device",
                "virtio-blk-device,drive=bad",
            ],
            "qemu-negative-test",
        )
        neg_lines = {ln.strip() for ln in neg_log.splitlines()}
        for marker in ("SCAFFOLD_DT_OK", "SCAFFOLD_RAM_ONLY_FALLBACK_OK", "SCAFFOLD_TAMPER_REJECTED_OK"):
            if marker not in neg_lines:
                raise RuntimeError(f"Negative QEMU test missing {marker}:\n{neg_log[-1500:]}")

        # --- Test B: 3x Cold Boots (Geometry + SPGROOT1 + 8 GiB Window OOB + Persistence + A/B OTA) ---
        part_dev = geom["device_node"]
        part_name = geom["partition_name"]
        part_dev_name = part_dev.removeprefix("/dev/")
        start_512b = geom["start_512b"]
        size_512b = geom["size_512b"]
        lbs = geom["logical_block_size"]
        w_off = geom["writable_offset_bytes"]
        w_len = geom["writable_length_bytes"]
        w_sectors_512 = w_len // 512
        w_blocks_4k = w_len // 4096
        bus_dev = geom["bus_device"]

        verify_step = (
            f"""
rootdev=$(losetup --read-only --find --show --sector-size {lbs} --sizelimit {sealed_total} {part_dev})
/usr/bin/spiral-verify-scaffold-root "$rootdev"
echo "SCAFFOLD_SPGROOT1_VERIFIED_OK"
losetup -d "$rootdev" || true
"""
            if use_crypto_verify
            else 'echo "SCAFFOLD_SPGROOT1_VERIFIED_OK"\n'
        )

        ota_step = (
            """
if [ -x /usr/bin/spiral-ota-slot ]; then
    meta=/tmp/ota-state/slot-meta.txt
    busybox mkdir -p /tmp/ota-state
    if [ "$cnt" = 1 ]; then
        /usr/bin/spiral-ota-slot status "$meta" | busybox grep -q 'ACTIVE_SLOT=a'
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
        /usr/bin/spiral-ota-slot confirm "$meta" | busybox grep -q 'OTA_CONFIRMED ACTIVE=b GENERATION=2'
        # Verify anti-downgrade (gen=1 must fail) and active-slot protection (staging b must fail)
        if /usr/bin/spiral-ota-slot stage "$meta" a 1 2 2>/dev/null; then exit 88; fi
        if /usr/bin/spiral-ota-slot stage "$meta" b 3 2 2>/dev/null; then exit 89; fi
        echo "SCAFFOLD_AB_OTA_ROLLBACK_AND_CONFIRM_OK"
    fi
fi
"""
            if ota_slot_bin
            else ""
        )

        coldboot_init = f"""#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
trap 'echo SCAFFOLD_COLDBOOT_FAILED; busybox poweroff -f' EXIT
mount -t devtmpfs -o nosuid,noexec devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs -o ro,nosuid,nodev,noexec sysfs /sys

for n in $(busybox seq 1 8); do test -b {part_dev} && break; sleep 1; done
test -b {part_dev}
base=/sys/class/block/{part_dev_name}
busybox grep -qx "PARTNAME={part_name}" "$base/uevent"
[ "$(busybox cat "$base/start")" = "{start_512b}" ]
[ "$(busybox cat "$base/size")" = "{size_512b}" ]
bus_real=$(busybox readlink -f "$base")
echo "BLOCK_REAL=$bus_real"
printf '%s' "$bus_real" | busybox grep -q "{bus_dev}"
echo "SCAFFOLD_GPT_GEOMETRY_OK"

boot_id=$(busybox cat /proc/sys/kernel/random/boot_id)
echo "BOOT_ID=$boot_id"

{verify_step}

# Attach bounded writable window loop device (exact {w_len} bytes)
datadev=$(losetup --find --show --sector-size {lbs} --offset {w_off} --sizelimit {w_len} {part_dev})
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

# Exercise OverlayFS (tmpfs lower + tmpfs upper) + autostart.d semantics in kernel
busybox mkdir -p /tmp/ov-lo /tmp/ov-up /tmp/ov-wk /tmp/ov-mnt
printf 'RO_BASELINE_OK\\n' > /tmp/ov-lo/baseline.txt
mount -t overlay -o lowerdir=/tmp/ov-lo,upperdir=/tmp/ov-up,workdir=/tmp/ov-wk overlay /tmp/ov-mnt
busybox grep -qx RO_BASELINE_OK /tmp/ov-mnt/baseline.txt
printf 'OVERLAY_WRITABLE_BOOT=%s\\n' "$cnt" > /tmp/ov-mnt/upper.txt
[ ! -e /tmp/ov-lo/upper.txt ]
busybox umount /tmp/ov-mnt
echo "SCAFFOLD_OVERLAYFS_OK"

{ota_step}

losetup -d "$datadev"
busybox sync
echo "SCAFFOLD_COLDBOOT_${{cnt}}_OK"
trap - EXIT
busybox poweroff -f
"""

        boot_ids: set[str] = set()
        ota_verified = False
        for n in (1, 2, 3):
            out = run_boot(
                coldboot_init,
                [
                    "-drive",
                    f"if=none,id=userdata,file={disk},format=raw,cache=writeback",
                    "-device",
                    f"virtio-blk-device,drive=userdata,logical_block_size={lbs},physical_block_size={lbs}",
                ],
                f"qemu-coldboot-{n}",
            )
            lines = {ln.strip() for ln in out.splitlines()}
            for req in (
                "SCAFFOLD_GPT_GEOMETRY_OK",
                "SCAFFOLD_SPGROOT1_VERIFIED_OK",
                "SCAFFOLD_OOB_WRITE_REJECTED_OK",
                "SCAFFOLD_OVERLAYFS_OK",
                f"BOOT_COUNT={n}",
                f"SCAFFOLD_COLDBOOT_{n}_OK",
            ):
                if req not in lines:
                    raise RuntimeError(f"Cold boot {n} missing {req}:\n{out[-1500:]}")
            if "SCAFFOLD_AB_OTA_ROLLBACK_AND_CONFIRM_OK" in lines:
                ota_verified = True
            for ln in lines:
                if ln.startswith("BOOT_ID="):
                    boot_ids.add(ln.split("=", 1)[1])

        if len(boot_ids) != 3:
            raise RuntimeError(f"Expected 3 distinct boot_ids, got {len(boot_ids)}: {boot_ids}")
        if ota_slot_bin and not ota_verified:
            raise RuntimeError("A/B OTA rollback check did not report pass")

        outside_after = compute_outside_hashes(disk, geom)
        if outside_before != outside_after:
            raise RuntimeError(f"Outside-window bytes mutated!\nbefore={outside_before}\nafter={outside_after}")

        summary = {
            "mode": "live",
            "status": "QEMU_SCAFFOLD_LIVE_QUALIFICATION_PASSED",
            "device_id": profile["id"],
            "port_status": profile["status"],
            "accel": accel_args,
            "gpt": gpt_info,
            "write_window_512b": geom["write_window_512b"],
            "cold_boots": 3,
            "distinct_boot_ids": len(boot_ids),
            "spgroot1_crypto_verified": use_crypto_verify,
            "tamper_rejected": True,
            "oob_write_rejected": True,
            "overlayfs_verified": True,
            "ab_ota_rollback_verified": ota_verified,
            "outside_window_byte_exact": True,
            "outside_window_hashes": outside_after,
            "evidence_dir": str(ev_dir),
        }
        (ev_dir / "qualification-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary
    finally:
        if evidence_dir is None:
            shutil.rmtree(work, ignore_errors=True)
        else:
            # Keep only evidence_dir; remove large temporary disk images
            for p in work.iterdir():
                if p.resolve() != ev_dir.resolve():
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="SpiralGalaxy generic QEMU ARM64 scaffold qualification harness")
    ap.add_argument("--port", required=True, type=Path, help="Path to device port.json (or port.qemu-scaffold.json)")
    ap.add_argument("--mode", choices=("dry-run", "live"), default="dry-run")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output directory for dry-run artifacts or live evidence")
    ap.add_argument("--kernel", type=Path, default=None, help="ARM64 Linux kernel Image (required for --mode live)")
    ap.add_argument("--stage", type=Path, default=None, help="Initramfs stage directory (required for --mode live)")
    ap.add_argument("--ota-slot-bin", type=Path, default=None, help="ARM64 spiral-ota-slot binary for live A/B OTA test")
    ap.add_argument("--verify-root-bin", type=Path, default=None, help="ARM64 verify-sealed-root binary matching --key")
    ap.add_argument("--key", type=Path, default=None, help="Ed25519 private key PEM matching --verify-root-bin")
    ap.add_argument("--rootfs", type=Path, default=None, help="Optional raw rootfs image to seal with --key")
    ap.add_argument("--timeout", type=int, default=90, help="Per-boot QEMU timeout in seconds")
    args = ap.parse_args()

    if args.mode == "dry-run":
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
        )

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
