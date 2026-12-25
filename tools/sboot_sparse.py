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
import hashlib
import json
import os
import struct
import sys
from pathlib import Path
from typing import List, Tuple

try:
    from tools._path_guard import sanitize_cli_path
except ImportError:
    from _path_guard import sanitize_cli_path

SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4

SBOOT_FILE_HDR_SZ = 32
SBOOT_CHUNK_HDR_SZ = 16
DEFAULT_BLK_SZ = 4096
DEFAULT_MAX_RAW_BLKS = 16384  # 64 MiB per RAW chunk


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
    raw_size = safe_raw.stat().st_size
    if raw_size == 0 or raw_size % blk_sz != 0:
        raise ValueError(f"Input size {raw_size} must be a non-zero multiple of {blk_sz}")
    if raw_prefix_bytes < 0 or raw_prefix_bytes > raw_size or raw_prefix_bytes % blk_sz != 0:
        raise ValueError(
            f"raw_prefix_bytes ({raw_prefix_bytes}) must be in [0, {raw_size}] and aligned to {blk_sz}"
        )

    total_blks = raw_size // blk_sz
    prefix_blks = raw_prefix_bytes // blk_sz
    chunks: List[Tuple[int, int, int]] = []  # (chunk_type, start_blk, nblks)

    # 1. Prefix forced to 100% RAW chunks
    cur = 0
    while cur < prefix_blks:
        n = min(max_raw_blks, prefix_blks - cur)
        chunks.append((CHUNK_RAW, cur, n))
        cur += n

    # 2. Remainder encoded as RAW (non-zero blocks) and DONT_CARE (all-zero blocks)
    zero_blk = bytes(blk_sz)
    with safe_raw.open("rb") as src:
        src.seek(raw_prefix_bytes)
        run_type = None
        run_start = prefix_blks
        run_n = 0
        for b in range(prefix_blks, total_blks):
            data = src.read(blk_sz)
            if len(data) != blk_sz:
                raise ValueError("Unexpected short read from raw image")
            ct = CHUNK_DONT_CARE if data == zero_blk else CHUNK_RAW
            if ct == run_type and (ct == CHUNK_DONT_CARE or run_n < max_raw_blks):
                run_n += 1
            else:
                if run_type is not None:
                    chunks.append((run_type, run_start, run_n))
                run_type = ct
                run_start = b
                run_n = 1
        if run_type is not None:
            chunks.append((run_type, run_start, run_n))

    assert sum(c[2] for c in chunks) == total_blks

    with safe_raw.open("rb") as src, safe_out.open("wb") as dst:
        hdr = struct.pack(
            "<IHHHHIIIII",
            SPARSE_MAGIC,
            1,
            0,
            SBOOT_FILE_HDR_SZ,
            SBOOT_CHUNK_HDR_SZ,
            blk_sz,
            total_blks,
            len(chunks),
            0,
            0,
        )
        assert len(hdr) == SBOOT_FILE_HDR_SZ
        dst.write(hdr)

        for ctype, start_blk, nblks in chunks:
            if ctype == CHUNK_RAW:
                tsz = SBOOT_CHUNK_HDR_SZ + nblks * blk_sz
                dst.write(struct.pack("<HHIII", CHUNK_RAW, 0, nblks, tsz, 0))
                src.seek(start_blk * blk_sz)
                rem = nblks * blk_sz
                while rem:
                    buf = src.read(min(1024 * 1024, rem))
                    if not buf:
                        raise ValueError("Unexpected EOF while writing RAW chunk")
                    dst.write(buf)
                    rem -= len(buf)
            elif ctype == CHUNK_DONT_CARE:
                dst.write(struct.pack("<HHIII", CHUNK_DONT_CARE, 0, nblks, SBOOT_CHUNK_HDR_SZ, 0))
            else:
                raise ValueError(f"Unsupported chunk type {ctype:#x}")

        dst.flush()
        os.fsync(dst.fileno())

    return len(chunks), safe_out.stat().st_size


def verify_sboot_sparse(
    simg_path: Path,
    *,
    expected_raw_prefix_bytes: int = 0,
    max_partition_512b_sectors: int = 0,
) -> Tuple[int, str]:
    """Validate sboot fhs=32/chs=16 structure and compute expanded SHA-256."""
    safe_simg = sanitize_cli_path(simg_path, must_exist=True)
    with safe_simg.open("rb") as f:
        hdr = f.read(SBOOT_FILE_HDR_SZ)
        if len(hdr) != SBOOT_FILE_HDR_SZ:
            raise ValueError("Truncated sparse file header")
        magic, maj, _minv, fhs, chs, blk_sz, tblks, tchunks, _crc, _pad = struct.unpack(
            "<IHHHHIIIII", hdr
        )
        if magic != SPARSE_MAGIC or maj != 1:
            raise ValueError(f"Invalid sparse header magic={magic:#x} major={maj}")
        if fhs != SBOOT_FILE_HDR_SZ or chs != SBOOT_CHUNK_HDR_SZ:
            raise ValueError(f"Expected sboot fhs=32, chs=16; got fhs={fhs}, chs={chs}")
        if blk_sz == 0 or blk_sz % 4096 != 0:
            raise ValueError(f"Expected 4 KiB-aligned block size; got {blk_sz}")
        if max_partition_512b_sectors and (tblks * (blk_sz // 512)) > max_partition_512b_sectors:
            raise ValueError("Expanded sparse image exceeds target partition size")

        prefix_blks = expected_raw_prefix_bytes // blk_sz
        out_blk = 0
        h = hashlib.sha256()
        zero_buf = bytes(min(1024 * 1024, max(blk_sz, 4096)))

        for idx in range(tchunks):
            ch = f.read(SBOOT_CHUNK_HDR_SZ)
            if len(ch) != SBOOT_CHUNK_HDR_SZ:
                raise ValueError(f"Truncated chunk header at chunk {idx}")
            ct, _res, nblks, tsz, _cpad = struct.unpack("<HHIII", ch)
            byte_len = nblks * blk_sz
            if ct == CHUNK_RAW:
                if tsz != SBOOT_CHUNK_HDR_SZ + byte_len:
                    raise ValueError(f"Bad RAW chunk total_sz at chunk {idx}")
                rem = byte_len
                while rem:
                    buf = f.read(min(1024 * 1024, rem))
                    if not buf:
                        raise ValueError(f"Truncated RAW data at chunk {idx}")
                    h.update(buf)
                    rem -= len(buf)
            elif ct == CHUNK_DONT_CARE:
                if tsz != SBOOT_CHUNK_HDR_SZ:
                    raise ValueError(f"Bad DONT_CARE chunk total_sz at chunk {idx}")
                if out_blk < prefix_blks:
                    raise ValueError(
                        f"DONT_CARE chunk at block {out_blk} violates raw_prefix_bytes ({expected_raw_prefix_bytes})"
                    )
                rem = byte_len
                while rem:
                    n = min(len(zero_buf), rem)
                    h.update(zero_buf[:n])
                    rem -= n
            else:
                raise ValueError(f"Unsupported sboot chunk type {ct:#x} at chunk {idx}")
            out_blk += nblks

        if out_blk != tblks:
            raise ValueError(f"Chunk block total {out_blk} != header total_blks {tblks}")
        if f.read(1):
            raise ValueError("Trailing bytes after last sparse chunk")

        return tblks * blk_sz, h.hexdigest()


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
