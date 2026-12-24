#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Repack a Samsung Android boot.img using a stock reference header and uniLoader payload."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path


def padded(data: bytes, page: int = 2048) -> bytes:
    return data + bytes(-len(data) % page)


def repack_boot(stock: bytes, loader: bytes) -> bytes:
    head = bytearray(stock[:2048])
    kern, _, disk, _, secondary, _, _, page, dt, _ = struct.unpack_from("<10I", head, 8)
    if page != 2048 or secondary != 0:
        raise ValueError(f"Unsupported Android boot header geometry: page={page} secondary={secondary}")
    disk_start = page + ((kern + page - 1) // page) * page
    dt_start = disk_start + ((disk + page - 1) // page) * page
    parts = [loader, stock[disk_start : disk_start + disk], b"", stock[dt_start : dt_start + dt]]
    if not parts[3].startswith(b"DTBH"):
        raise ValueError("Stock reference boot.img does not contain a Samsung DTBH section")
    trailer = stock[dt_start + ((dt + page - 1) // page) * page :]
    if not trailer.startswith(b"SEANDROIDENFORCE"):
        raise ValueError("Stock reference boot.img does not end with SEANDROIDENFORCE")

    struct.pack_into("<I", head, 8, len(loader))
    checksum = hashlib.sha1()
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

    stock = args.stock.read_bytes()
    if args.stock_sha256 and hashlib.sha256(stock).hexdigest() != args.stock_sha256:
        raise SystemExit("Stock boot.img SHA-256 mismatch")

    loader = args.loader.read_bytes()
    for f in args.verify_embedded:
        count = loader.count(f.read_bytes())
        if count != 1:
            raise SystemExit(f"Expected {f} to be embedded exactly once in loader, found {count}")

    out = repack_boot(stock, loader)
    args.output.write_bytes(out)
    sha = hashlib.sha256(out).hexdigest()
    headroom = len(stock) - len(out)
    print(f"BOOT_PACK_OK bytes={len(out)} headroom={headroom} sha256={sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
