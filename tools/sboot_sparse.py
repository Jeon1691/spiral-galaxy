#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Samsung Exynos sboot-native Android sparse image encoder and validator.

Standard AOSP img2simg emits 28-byte file headers and 12-byte chunk headers
(fhs=28, chs=12). Samsung Exynos 8895 sboot.bin hardcodes 32-byte file headers
and 16-byte chunk headers (fhs=32, chs=16) when flashing sparse partitions such
as USERDATA over Odin/LOKE.

This module encodes raw 4 KiB-aligned disk images into sboot-compatible sparse
images using only RAW (0xCAC1) and DONT_CARE (0xCAC3) chunks, with an optional
byte prefix forced to 100% RAW so cryptographically hashed regions never leave
stale UFS blocks unwritten.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Tuple

try:
    from tools import _sparse
    from tools._path_guard import sanitize_cli_path
except ImportError:
    import _sparse
    from _path_guard import sanitize_cli_path

SPARSE_MAGIC = _sparse.SPARSE_MAGIC
CHUNK_RAW = _sparse.CHUNK_RAW
CHUNK_FILL = _sparse.CHUNK_FILL
CHUNK_DONT_CARE = _sparse.CHUNK_DONT_CARE
DEFAULT_BLK_SZ = _sparse.DEFAULT_BLK_SZ
DEFAULT_MAX_RAW_BLKS = _sparse.DEFAULT_MAX_RAW_BLKS
CHUNK_CRC32 = 0xCAC4
SBOOT_FILE_HDR_SZ = _sparse.SBOOT.header.size
SBOOT_CHUNK_HDR_SZ = _sparse.SBOOT.chunk.size


def encode_sboot_sparse(
    raw_path: Path,
    out_path: Path,
    *,
    blk_sz: int = DEFAULT_BLK_SZ,
    raw_prefix_bytes: int = 0,
    max_raw_blks: int = DEFAULT_MAX_RAW_BLKS,
) -> Tuple[int, int]:
    """Encode raw_path into a Samsung sboot-native sparse image at out_path.

    Returns (chunk_count, output_bytes).
    """
    safe_raw = sanitize_cli_path(raw_path, must_exist=True)
    safe_out = sanitize_cli_path(out_path)
    return _sparse.encode(
        _sparse.SBOOT, safe_raw, safe_out, blk_sz, raw_prefix_bytes, max_raw_blks
    )


def verify_sboot_sparse(
    simg_path: Path,
    *,
    expected_raw_prefix_bytes: int = 0,
    max_partition_512b_sectors: int = 0,
) -> Tuple[int, str]:
    """Validate sboot fhs=32/chs=16 structure and compute expanded SHA-256."""
    safe_simg = sanitize_cli_path(simg_path, must_exist=True)
    return _sparse.verify(
        _sparse.SBOOT, safe_simg, expected_raw_prefix_bytes, max_partition_512b_sectors
    )


def storage_from_port_profile(profile_path: Path) -> Tuple[int, int, int]:
    """Return (logical_block_size, raw_prefix_bytes, size_512b) from a device port.json."""
    safe_profile = sanitize_cli_path(profile_path, must_exist=True)
    data = json.loads(safe_profile.read_text(encoding="utf-8"))
    storage = data["storage"]
    if storage.get("sparse_format") != "samsung-sboot-32x16":
        raise ValueError(
            f"Port profile {profile_path} uses sparse_format={storage.get('sparse_format')!r}, "
            "not 'samsung-sboot-32x16'"
        )
    blk = int(storage["logical_block_size"])
    raw_prefix = int(storage["sealed_root_bytes"]) + int(storage["seal_area_bytes"])
    max_sectors = int(storage["size_512b"])
    return blk, raw_prefix, max_sectors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    enc = sub.add_parser("encode", help="Encode a raw image into Samsung sboot sparse format")
    enc.add_argument("input", type=Path)
    enc.add_argument("output", type=Path)
    enc.add_argument("--port-profile", type=Path, help="Optional devices/<mfr>/<model>/port.json")
    enc.add_argument("--block-size", type=int, default=None)
    enc.add_argument("--raw-prefix-bytes", type=int, default=None)
    enc.add_argument("--max-raw-blocks", type=int, default=DEFAULT_MAX_RAW_BLKS)

    ver = sub.add_parser("verify", help="Verify a Samsung sboot sparse image and print expanded SHA-256")
    ver.add_argument("input", type=Path)
    ver.add_argument("--port-profile", type=Path, help="Optional devices/<mfr>/<model>/port.json")
    ver.add_argument("--raw-prefix-bytes", type=int, default=None)
    ver.add_argument("--max-partition-512b-sectors", type=int, default=None)

    args = ap.parse_args()
    prof_blk, prof_prefix, prof_sectors = (
        storage_from_port_profile(args.port_profile) if args.port_profile else (DEFAULT_BLK_SZ, 0, 0)
    )
    if args.cmd == "encode":
        blk_sz = prof_blk if args.block_size is None else args.block_size
        raw_prefix = prof_prefix if args.raw_prefix_bytes is None else args.raw_prefix_bytes
        chunks, nbytes = encode_sboot_sparse(
            args.input,
            args.output,
            blk_sz=blk_sz,
            raw_prefix_bytes=raw_prefix,
            max_raw_blks=args.max_raw_blocks,
        )
        exp_bytes, exp_sha = verify_sboot_sparse(
            args.output,
            expected_raw_prefix_bytes=raw_prefix,
            max_partition_512b_sectors=prof_sectors,
        )
        print(
            f"SBOOT_SPARSE_OK chunks={chunks} sparse_bytes={nbytes} "
            f"expanded_bytes={exp_bytes} expanded_sha256={exp_sha}"
        )
    else:
        raw_prefix = prof_prefix if args.raw_prefix_bytes is None else args.raw_prefix_bytes
        max_sectors = (
            prof_sectors if args.max_partition_512b_sectors is None else args.max_partition_512b_sectors
        )
        exp_bytes, exp_sha = verify_sboot_sparse(
            args.input,
            expected_raw_prefix_bytes=raw_prefix,
            max_partition_512b_sectors=max_sectors,
        )
        print(f"SBOOT_SPARSE_VERIFY_OK expanded_bytes={exp_bytes} expanded_sha256={exp_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
