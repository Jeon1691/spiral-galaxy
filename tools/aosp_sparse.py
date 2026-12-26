#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Standard AOSP 28x12 Android sparse image encoder and validator for SpiralGalaxy.

Targets Android fastboot / GKI devices (e.g., Google Pixel, Qualcomm, standard
Android bootloaders) expecting standard AOSP sparse headers (fhs=28, chs=12).

Supports three safety properties required by SpiralGalaxy persistent installs:
1. A mandatory 100% RAW (0xCAC1) prefix covering the sealed Debian rootfs and
   its Ed25519 seal page so cryptographically verified blocks are always written.
2. Explicit FILL=0 (0xCAC2) zero-scrubbing across all-zero blocks inside the
   bounded writable state window [writable_offset, writable_offset + length)
   so stale Android FBE ciphertext is actively overwritten on UFS/eMMC.
3. Compact DONT_CARE (0xCAC3) skipping only in the unallocated gap outside the
   RAW prefix and writable state window.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Tuple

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
AOSP_FILE_HDR_SZ = _sparse.AOSP.header.size
AOSP_CHUNK_HDR_SZ = _sparse.AOSP.chunk.size


def encode_aosp_sparse(
    raw_path: Path,
    out_path: Path,
    *,
    blk_sz: int = DEFAULT_BLK_SZ,
    raw_prefix_bytes: int = 0,
    zero_fill_range: Optional[Tuple[int, int]] = None,
    max_raw_blks: int = DEFAULT_MAX_RAW_BLKS,
) -> Tuple[int, int]:
    """Encode raw_path into a standard AOSP 28x12 sparse image at out_path.

    Returns (chunk_count, output_bytes).
    """
    safe_raw = sanitize_cli_path(raw_path, must_exist=True)
    safe_out = sanitize_cli_path(out_path)
    return _sparse.encode(
        _sparse.AOSP, safe_raw, safe_out, blk_sz, raw_prefix_bytes, max_raw_blks, zero_fill_range
    )


def verify_aosp_sparse(
    simg_path: Path,
    *,
    expected_raw_prefix_bytes: int = 0,
    expected_zero_fill_range: Optional[Tuple[int, int]] = None,
    max_partition_512b_sectors: int = 0,
) -> Tuple[int, str]:
    """Validate AOSP 28x12 sparse structure and compute expanded SHA-256."""
    safe_simg = sanitize_cli_path(simg_path, must_exist=True)
    return _sparse.verify(
        _sparse.AOSP, safe_simg, expected_raw_prefix_bytes, max_partition_512b_sectors, expected_zero_fill_range
    )


def storage_from_port_profile(profile_path: Path) -> Tuple[int, int, Tuple[int, int], int]:
    """Return (logical_block_size, raw_prefix_bytes, (writable_off, writable_len), size_512b)."""
    safe_profile = sanitize_cli_path(profile_path, must_exist=True)
    data = json.loads(safe_profile.read_text(encoding="utf-8"))
    storage = data["storage"]
    if storage.get("sparse_format") != "aosp-28x12":
        raise ValueError(
            f"Port profile {profile_path} uses sparse_format={storage.get('sparse_format')!r}, "
            "not 'aosp-28x12'"
        )
    blk = int(storage["logical_block_size"])
    raw_prefix = int(storage["sealed_root_bytes"]) + int(storage["seal_area_bytes"])
    writable_range = (int(storage["writable_offset_bytes"]), int(storage["writable_length_bytes"]))
    max_sectors = int(storage["size_512b"])
    return blk, raw_prefix, writable_range, max_sectors


def parse_range(spec: str) -> Tuple[int, int]:
    parts = spec.split(":", 1)
    if len(parts) != 2:
        raise ValueError(f"Expected START:LEN byte range, got {spec!r}")
    return int(parts[0], 0), int(parts[1], 0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    enc = sub.add_parser("encode", help="Encode a raw image into standard AOSP 28x12 sparse format")
    enc.add_argument("input", type=Path)
    enc.add_argument("output", type=Path)
    enc.add_argument("--port-profile", type=Path, help="Optional devices/<mfr>/<model>/port.json")
    enc.add_argument("--block-size", type=int, default=None)
    enc.add_argument("--raw-prefix-bytes", type=int, default=None)
    enc.add_argument("--zero-fill-range", type=str, default=None, help="START:LEN byte range scrubbed with FILL=0")
    enc.add_argument("--max-raw-blocks", type=int, default=DEFAULT_MAX_RAW_BLKS)

    ver = sub.add_parser("verify", help="Verify an AOSP 28x12 sparse image and print expanded SHA-256")
    ver.add_argument("input", type=Path)
    ver.add_argument("--port-profile", type=Path, help="Optional devices/<mfr>/<model>/port.json")
    ver.add_argument("--raw-prefix-bytes", type=int, default=None)
    ver.add_argument("--zero-fill-range", type=str, default=None)
    ver.add_argument("--max-partition-512b-sectors", type=int, default=None)

    args = ap.parse_args()
    if args.port_profile:
        prof_blk, prof_prefix, prof_zf, prof_sectors = storage_from_port_profile(args.port_profile)
    else:
        prof_blk, prof_prefix, prof_zf, prof_sectors = (DEFAULT_BLK_SZ, 0, None, 0)

    zf_range = parse_range(args.zero_fill_range) if args.zero_fill_range else prof_zf

    if args.cmd == "encode":
        blk_sz = prof_blk if args.block_size is None else args.block_size
        raw_prefix = prof_prefix if args.raw_prefix_bytes is None else args.raw_prefix_bytes
        chunks, nbytes = encode_aosp_sparse(
            args.input,
            args.output,
            blk_sz=blk_sz,
            raw_prefix_bytes=raw_prefix,
            zero_fill_range=zf_range,
            max_raw_blks=args.max_raw_blocks,
        )
        exp_bytes, exp_sha = verify_aosp_sparse(
            args.output,
            expected_raw_prefix_bytes=raw_prefix,
            expected_zero_fill_range=zf_range,
            max_partition_512b_sectors=prof_sectors,
        )
        print(
            f"AOSP_SPARSE_OK chunks={chunks} sparse_bytes={nbytes} "
            f"expanded_bytes={exp_bytes} expanded_sha256={exp_sha}"
        )
    else:
        raw_prefix = prof_prefix if args.raw_prefix_bytes is None else args.raw_prefix_bytes
        max_sectors = (
            prof_sectors if args.max_partition_512b_sectors is None else args.max_partition_512b_sectors
        )
        exp_bytes, exp_sha = verify_aosp_sparse(
            args.input,
            expected_raw_prefix_bytes=raw_prefix,
            expected_zero_fill_range=zf_range,
            max_partition_512b_sectors=max_sectors,
        )
        print(f"AOSP_SPARSE_VERIFY_OK expanded_bytes={exp_bytes} expanded_sha256={exp_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
