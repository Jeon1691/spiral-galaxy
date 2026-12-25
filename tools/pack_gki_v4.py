#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Generic Android GKI v4 image inspector and repacker (boot, init_boot, vendor_kernel_boot).

Preserves stock header metadata, DTB blobs, and partition size limits while
repacking unsigned Android GKI v4 images for SpiralGalaxy native Debian ports:
- `boot`: ANDROID! v4 kernel-only image (replaces kernel Image / Image.lz4)
- `init_boot`: ANDROID! v4 early-userspace ramdisk image (replaces ramdisk)
- `vendor_kernel_boot`: VNDRBOOT v4 vendor ramdisk + DTB image (replaces vendor
  ramdisk while preserving the stock DTB and bootconfig byte-for-byte)
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path
from typing import Dict

try:
    from tools._path_guard import sanitize_cli_path
except ImportError:
    from _path_guard import sanitize_cli_path

BOOT_V4_PAGE = 4096
BOOT_V4_SIG_SIZE_OFFSET = 1580
VNDRBOOT_V4_HDR_SIZE_OFFSET = 2092
VNDRBOOT_V4_DTB_SIZE_OFFSET = 2100
VNDRBOOT_V4_TABLE_SIZE_OFFSET = 2112
VNDRBOOT_V4_TABLE_ENTRIES_OFFSET = 2116
VNDRBOOT_V4_TABLE_ENTRY_SIZE_OFFSET = 2120
VNDRBOOT_V4_BOOTCONFIG_SIZE_OFFSET = 2124


def padded(data: bytes, page: int) -> bytes:
    return data + bytes(-len(data) % page)


def align_up(value: int, page: int) -> int:
    return ((value + page - 1) // page) * page


def inspect_gki_v4(image: bytes) -> Dict[str, object]:
    """Parse an ANDROID! v4 or VNDRBOOT v4 image header and return section metadata."""
    magic = image[:8]
    if magic == b"ANDROID!":
        if len(image) < BOOT_V4_PAGE:
            raise ValueError("Truncated ANDROID! v4 image")
        kernel_sz, ramdisk_sz, _os_ver, hdr_sz = struct.unpack_from("<4I", image, 8)
        hdr_ver = struct.unpack_from("<I", image, 40)[0]
        sig_sz = struct.unpack_from("<I", image, BOOT_V4_SIG_SIZE_OFFSET)[0]
        if hdr_ver != 4:
            raise ValueError(f"Expected ANDROID! header version 4, got {hdr_ver}")
        k_off = BOOT_V4_PAGE
        r_off = k_off + align_up(kernel_sz, BOOT_V4_PAGE)
        return {
            "magic": "ANDROID!",
            "header_version": hdr_ver,
            "header_size": hdr_sz,
            "page_size": BOOT_V4_PAGE,
            "kernel_size": kernel_sz,
            "ramdisk_size": ramdisk_sz,
            "signature_size": sig_sz,
            "kernel_sha256": hashlib.sha256(image[k_off : k_off + kernel_sz]).hexdigest()
            if kernel_sz
            else "",
            "ramdisk_sha256": hashlib.sha256(image[r_off : r_off + ramdisk_sz]).hexdigest()
            if ramdisk_sz
            else "",
            "total_bytes": len(image),
        }

    if magic == b"VNDRBOOT":
        if len(image) < 2128:
            raise ValueError("Truncated VNDRBOOT v4 image")
        hdr_ver, page_sz = struct.unpack_from("<2I", image, 8)
        if hdr_ver != 4 or page_sz not in (2048, 4096):
            raise ValueError(f"Unsupported VNDRBOOT v4 geometry: ver={hdr_ver} page={page_sz}")
        ramdisk_sz = struct.unpack_from("<I", image, 24)[0]
        hdr_sz = struct.unpack_from("<I", image, VNDRBOOT_V4_HDR_SIZE_OFFSET)[0]
        dtb_sz = struct.unpack_from("<I", image, VNDRBOOT_V4_DTB_SIZE_OFFSET)[0]
        tbl_sz = struct.unpack_from("<I", image, VNDRBOOT_V4_TABLE_SIZE_OFFSET)[0]
        tbl_cnt = struct.unpack_from("<I", image, VNDRBOOT_V4_TABLE_ENTRIES_OFFSET)[0]
        tbl_esz = struct.unpack_from("<I", image, VNDRBOOT_V4_TABLE_ENTRY_SIZE_OFFSET)[0]
        bc_sz = struct.unpack_from("<I", image, VNDRBOOT_V4_BOOTCONFIG_SIZE_OFFSET)[0]

        off_hdr = align_up(hdr_sz, page_sz)
        off_ramdisk = off_hdr
        off_dtb = off_ramdisk + align_up(ramdisk_sz, page_sz)
        off_tbl = off_dtb + align_up(dtb_sz, page_sz)
        off_bc = off_tbl + align_up(tbl_sz, page_sz)

        return {
            "magic": "VNDRBOOT",
            "header_version": hdr_ver,
            "header_size": hdr_sz,
            "page_size": page_sz,
            "ramdisk_size": ramdisk_sz,
            "dtb_size": dtb_sz,
            "ramdisk_table_size": tbl_sz,
            "ramdisk_table_entries": tbl_cnt,
            "ramdisk_table_entry_size": tbl_esz,
            "bootconfig_size": bc_sz,
            "ramdisk_offset": off_ramdisk,
            "dtb_offset": off_dtb,
            "table_offset": off_tbl,
            "bootconfig_offset": off_bc,
            "ramdisk_sha256": hashlib.sha256(image[off_ramdisk : off_ramdisk + ramdisk_sz]).hexdigest()
            if ramdisk_sz
            else "",
            "dtb_sha256": hashlib.sha256(image[off_dtb : off_dtb + dtb_sz]).hexdigest()
            if dtb_sz
            else "",
            "total_bytes": len(image),
        }

    raise ValueError(f"Unrecognized GKI v4 magic {magic!r}")


def repack_boot_v4(stock: bytes, kernel: bytes) -> bytes:
    """Repack an ANDROID! v4 kernel-only boot.img with a replacement kernel image."""
    info = inspect_gki_v4(stock)
    if info["magic"] != "ANDROID!":
        raise ValueError("Stock boot reference must be an ANDROID! v4 image")
    if not kernel:
        raise ValueError("Replacement kernel image is empty")

    hdr = bytearray(stock[:BOOT_V4_PAGE])
    struct.pack_into("<2I", hdr, 8, len(kernel), 0)
    struct.pack_into("<I", hdr, BOOT_V4_SIG_SIZE_OFFSET, 0)
    out = bytes(hdr) + padded(kernel, BOOT_V4_PAGE)
    if len(out) > len(stock):
        raise ValueError(f"Repacked boot v4 ({len(out)} B) exceeds stock size ({len(stock)} B)")
    return out


def repack_init_boot_v4(stock: bytes, ramdisk: bytes) -> bytes:
    """Repack an ANDROID! v4 init_boot.img with a replacement LZ4/gzip ramdisk."""
    info = inspect_gki_v4(stock)
    if info["magic"] != "ANDROID!":
        raise ValueError("Stock init_boot reference must be an ANDROID! v4 image")
    if not ramdisk:
        raise ValueError("Replacement init_boot ramdisk is empty")

    hdr = bytearray(stock[:BOOT_V4_PAGE])
    struct.pack_into("<2I", hdr, 8, 0, len(ramdisk))
    struct.pack_into("<I", hdr, BOOT_V4_SIG_SIZE_OFFSET, 0)
    out = bytes(hdr) + padded(ramdisk, BOOT_V4_PAGE)
    if len(out) > len(stock):
        raise ValueError(f"Repacked init_boot v4 ({len(out)} B) exceeds stock size ({len(stock)} B)")
    return out


def repack_vendor_kernel_boot_v4(stock: bytes, ramdisk: bytes) -> bytes:
    """Repack a VNDRBOOT v4 vendor_kernel_boot.img while preserving stock DTB & bootconfig."""
    info = inspect_gki_v4(stock)
    if info["magic"] != "VNDRBOOT":
        raise ValueError("Stock vendor_kernel_boot reference must be a VNDRBOOT v4 image")
    if not ramdisk:
        raise ValueError("Replacement vendor ramdisk is empty")

    page = int(info["page_size"])
    hdr_sz = int(info["header_size"])
    dtb_off = int(info["dtb_offset"])
    dtb_sz = int(info["dtb_size"])
    tbl_off = int(info["table_offset"])
    tbl_sz = int(info["ramdisk_table_size"])
    tbl_cnt = int(info["ramdisk_table_entries"])
    tbl_esz = int(info["ramdisk_table_entry_size"])
    bc_off = int(info["bootconfig_offset"])
    bc_sz = int(info["bootconfig_size"])

    dtb = stock[dtb_off : dtb_off + dtb_sz]
    bootconfig = stock[bc_off : bc_off + bc_sz] if bc_sz else b""

    hdr = bytearray(stock[: align_up(hdr_sz, page)])
    struct.pack_into("<I", hdr, 24, len(ramdisk))

    # Update single-entry vendor ramdisk table if present
    tbl_bytes = b""
    if tbl_sz > 0:
        if tbl_cnt != 1 or tbl_esz < 12 or tbl_sz < tbl_esz:
            raise ValueError(
                f"Expected single-entry vendor ramdisk table for vendor_kernel_boot; "
                f"got entries={tbl_cnt} entry_size={tbl_esz} table_size={tbl_sz}"
            )
        tbl = bytearray(stock[tbl_off : tbl_off + tbl_sz])
        struct.pack_into("<2I", tbl, 0, len(ramdisk), 0)  # size, offset=0
        tbl_bytes = padded(bytes(tbl), page)

    out = bytes(hdr) + padded(ramdisk, page) + padded(dtb, page) + tbl_bytes
    if bootconfig:
        out += padded(bootconfig, page)

    if len(out) > len(stock):
        raise ValueError(
            f"Repacked vendor_kernel_boot v4 ({len(out)} B) exceeds stock size ({len(stock)} B)"
        )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    insp = sub.add_parser("inspect", help="Inspect an Android GKI v4 boot/init_boot/vendor_kernel_boot image")
    insp.add_argument("image", type=Path)

    for kind, payload_arg in (
        ("boot", "--kernel"),
        ("init-boot", "--ramdisk"),
        ("vendor-kernel-boot", "--ramdisk"),
    ):
        p = sub.add_parser(f"repack-{kind}", help=f"Repack a GKI v4 {kind} image")
        p.add_argument("--stock", type=Path, required=True, help=f"Stock {kind}.img reference")
        p.add_argument("--stock-sha256", help="Optional expected SHA-256 of stock image")
        p.add_argument(payload_arg, type=Path, required=True, help="Replacement payload path")
        p.add_argument("--output", type=Path, required=True, help="Output image path")

    args = ap.parse_args()
    if args.cmd == "inspect":
        img_path = sanitize_cli_path(args.image, must_exist=True)
        info = inspect_gki_v4(img_path.read_bytes())
        for k, v in info.items():
            print(f"{k}={v}")
        return 0

    stock_path = sanitize_cli_path(args.stock, must_exist=True)
    output_path = sanitize_cli_path(args.output)
    stock = stock_path.read_bytes()
    if args.stock_sha256 and hashlib.sha256(stock).hexdigest() != args.stock_sha256:
        raise SystemExit("Stock GKI v4 reference image SHA-256 mismatch")

    if args.cmd == "repack-boot":
        payload_path = sanitize_cli_path(args.kernel, must_exist=True)
        out = repack_boot_v4(stock, payload_path.read_bytes())
    elif args.cmd == "repack-init-boot":
        payload_path = sanitize_cli_path(args.ramdisk, must_exist=True)
        out = repack_init_boot_v4(stock, payload_path.read_bytes())
    else:
        payload_path = sanitize_cli_path(args.ramdisk, must_exist=True)
        out = repack_vendor_kernel_boot_v4(stock, payload_path.read_bytes())

    output_path.write_bytes(out)
    sha = hashlib.sha256(out).hexdigest()
    headroom = len(stock) - len(out)
    print(f"GKI_V4_PACK_OK kind={args.cmd} bytes={len(out)} headroom={headroom} sha256={sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
