#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Repack an Android boot.img (header v0 Samsung DTBH or header v2 DTB) with a uniLoader payload."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

try:
    from tools._path_guard import sanitize_cli_path
except ImportError:
    from _path_guard import sanitize_cli_path


def padded(data: bytes, page: int) -> bytes:
    return data + bytes(-len(data) % page)


def repack_boot_v0_dtbh(stock: bytes, loader: bytes) -> bytes:
    head = bytearray(stock[:2048])
    kern, _, disk, _, secondary, _, _, page, dt, _ = struct.unpack_from("<10I", head, 8)
    if page != 2048 or secondary != 0:
        raise ValueError(f"Unsupported Android v0 boot header geometry: page={page} secondary={secondary}")
    disk_start = page + ((kern + page - 1) // page) * page
    dt_start = disk_start + ((disk + page - 1) // page) * page
    parts = [loader, stock[disk_start : disk_start + disk], b"", stock[dt_start : dt_start + dt]]
    if not parts[3].startswith(b"DTBH"):
        raise ValueError("Stock reference boot.img does not contain a Samsung DTBH section")
    trailer = stock[dt_start + ((dt + page - 1) // page) * page :]
    if not trailer.startswith(b"SEANDROIDENFORCE"):
        raise ValueError("Stock reference boot.img does not end with SEANDROIDENFORCE")

    struct.pack_into("<I", head, 8, len(loader))
    # Android boot_img_hdr v0 id field format mandates SHA-1 (non-security header digest)
    checksum = hashlib.sha1(usedforsecurity=False)
    for part in parts:
        checksum.update(part)
        checksum.update(struct.pack("<I", len(part)))
    head[576:608] = checksum.digest() + b"\0" * 12

    candidate = bytes(head) + b"".join(padded(p, page) for p in parts) + b"SEANDROIDENFORCE"
    if len(candidate) >= len(stock):
        raise ValueError(
            f"Repacked boot image ({len(candidate)} B) must remain smaller than stock ({len(stock)} B)"
        )
    return candidate


def repack_boot_v2(stock: bytes, loader: bytes) -> bytes:
    ksize, _, rsize, _, ssize, _, _, page, hver, _ = struct.unpack_from("<10I", stock, 8)
    if hver != 2 or page not in (2048, 4096) or ssize != 0:
        raise ValueError(f"Unsupported Android v2 boot header geometry: hver={hver} page={page} second={ssize}")
    rdtbo_size, _, _ = struct.unpack_from("<IQI", stock, 1632)
    dtb_size, _ = struct.unpack_from("<IQ", stock, 1648)
    if dtb_size == 0:
        raise ValueError("Stock reference v2 boot.img has empty DTB section")

    def align(n: int) -> int:
        return ((n + page - 1) // page) * page

    k_off = page
    r_off = k_off + align(ksize)
    s_off = r_off + align(rsize)
    rd_off = s_off + align(ssize)
    dtb_off = rd_off + align(rdtbo_size)
    end_off = dtb_off + align(dtb_size)

    ramdisk = stock[r_off : r_off + rsize]
    second = b""
    rdtbo = stock[rd_off : rd_off + rdtbo_size]
    dtb = stock[dtb_off : dtb_off + dtb_size]
    has_seandroid = stock[end_off : end_off + 16] == b"SEANDROIDENFORCE"

    head = bytearray(stock[:page])
    struct.pack_into("<I", head, 8, len(loader))
    if rdtbo_size:
        new_rd_off = page + align(len(loader)) + align(len(ramdisk)) + align(len(second))
        struct.pack_into("<Q", head, 1636, new_rd_off)

    # Android boot_img_hdr v2 id field format mandates SHA-1 (non-security header digest)
    checksum = hashlib.sha1(usedforsecurity=False)
    for part in (loader, ramdisk, second, rdtbo, dtb):
        checksum.update(part)
        checksum.update(struct.pack("<I", len(part)))
    head[576:608] = checksum.digest() + b"\0" * 12

    parts = [loader, ramdisk, second, rdtbo, dtb]
    candidate = bytes(head) + b"".join(padded(p, page) for p in parts if p)
    if has_seandroid:
        candidate += b"SEANDROIDENFORCE"
    if len(candidate) > len(stock):
        raise ValueError(
            f"Repacked boot image ({len(candidate)} B) exceeds stock partition size ({len(stock)} B)"
        )
    return candidate


def repack_boot(stock: bytes, loader: bytes) -> bytes:
    if stock[:8] != b"ANDROID!":
        raise ValueError("Stock reference image does not start with ANDROID! magic")
    _, _, _, _, _, _, _, page, hver_or_dt, _ = struct.unpack_from("<10I", stock, 8)
    if hver_or_dt == 2:
        return repack_boot_v2(stock, loader)
    if page == 2048:
        return repack_boot_v0_dtbh(stock, loader)
    raise ValueError(f"Unsupported Android boot header format (page={page}, field9={hver_or_dt})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stock", type=Path, required=True, help="Path to stock boot.img reference")
    ap.add_argument("--stock-sha256", help="Optional expected SHA-256 of stock boot.img")
    ap.add_argument("--loader", type=Path, required=True, help="Path to built uniLoader binary")
    ap.add_argument("--output", type=Path, required=True, help="Output unsigned boot image path")
    ap.add_argument(
        "--verify-embedded",
        type=Path,
        nargs="*",
        default=[],
        help="Verify each listed file (Image, dtb, initramfs) appears exactly once in --loader",
    )
    args = ap.parse_args()

    stock_path = sanitize_cli_path(args.stock, must_exist=True)
    loader_path = sanitize_cli_path(args.loader, must_exist=True)
    output_path = sanitize_cli_path(args.output)

    stock = stock_path.read_bytes()
    if args.stock_sha256 and hashlib.sha256(stock).hexdigest() != args.stock_sha256:
        raise SystemExit("Stock boot.img SHA-256 mismatch")

    loader = loader_path.read_bytes()
    for f in args.verify_embedded:
        emb_path = sanitize_cli_path(f, must_exist=True)
        count = loader.count(emb_path.read_bytes())
        if count != 1:
            raise SystemExit(f"Expected {emb_path} to be embedded exactly once in loader, found {count}")

    out = repack_boot(stock, loader)
    output_path.write_bytes(out)
    sha = hashlib.sha256(out).hexdigest()
    headroom = len(stock) - len(out)
    print(f"BOOT_PACK_OK bytes={len(out)} headroom={headroom} sha256={sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
