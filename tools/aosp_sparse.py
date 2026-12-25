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
import hashlib
import json
import os
import struct
import sys
from pathlib import Path
from typing import List, Optional, Tuple

try:
    from tools._path_guard import sanitize_cli_path
except ImportError:
    from _path_guard import sanitize_cli_path

SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3

AOSP_FILE_HDR_SZ = 28
AOSP_CHUNK_HDR_SZ = 12
DEFAULT_BLK_SZ = 4096
DEFAULT_MAX_RAW_BLKS = 16384  # 64 MiB per RAW chunk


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
    raw_size = safe_raw.stat().st_size
    if raw_size == 0 or raw_size % blk_sz != 0:
        raise ValueError(f"Input size {raw_size} must be a non-zero multiple of {blk_sz}")
    if raw_prefix_bytes < 0 or raw_prefix_bytes > raw_size or raw_prefix_bytes % blk_sz != 0:
        raise ValueError(
            f"raw_prefix_bytes ({raw_prefix_bytes}) must be in [0, {raw_size}] and aligned to {blk_sz}"
        )

    zf_start_blk = 0
    zf_end_blk = 0
    if zero_fill_range is not None:
        zf_off, zf_len = zero_fill_range
        if zf_off < 0 or zf_len < 0 or zf_off + zf_len > raw_size:
            raise ValueError(f"zero_fill_range {zero_fill_range} out of bounds for size {raw_size}")
        if zf_off % blk_sz != 0 or zf_len % blk_sz != 0:
            raise ValueError(f"zero_fill_range {zero_fill_range} must be aligned to {blk_sz}")
        zf_start_blk = zf_off // blk_sz
        zf_end_blk = (zf_off + zf_len) // blk_sz

    total_blks = raw_size // blk_sz
    prefix_blks = raw_prefix_bytes // blk_sz
    chunks: List[Tuple[int, int, int]] = []  # (chunk_type, start_blk, nblks)

    # 1. Sealed prefix forced to 100% RAW chunks
    cur = 0
    while cur < prefix_blks:
        n = min(max_raw_blks, prefix_blks - cur)
        chunks.append((CHUNK_RAW, cur, n))
        cur += n

    # 2. Remainder: RAW for non-zero, FILL=0 inside zero_fill_range, DONT_CARE elsewhere
    zero_blk = bytes(blk_sz)
    with safe_raw.open("rb") as src:
        src.seek(raw_prefix_bytes)
        run_type: Optional[int] = None
        run_start = prefix_blks
        run_n = 0
        for b in range(prefix_blks, total_blks):
            data = src.read(blk_sz)
            if len(data) != blk_sz:
                raise ValueError("Unexpected short read from raw image")
            if data != zero_blk:
                ct = CHUNK_RAW
            elif zf_start_blk <= b < zf_end_blk:
                ct = CHUNK_FILL
            else:
                ct = CHUNK_DONT_CARE

            can_merge = ct == run_type and (ct != CHUNK_RAW or run_n < max_raw_blks)
            if can_merge:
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
            "<IHHHHIIII",
            SPARSE_MAGIC,
            1,
            0,
            AOSP_FILE_HDR_SZ,
            AOSP_CHUNK_HDR_SZ,
            blk_sz,
            total_blks,
            len(chunks),
            0,
        )
        assert len(hdr) == AOSP_FILE_HDR_SZ
        dst.write(hdr)

        for ctype, start_blk, nblks in chunks:
            if ctype == CHUNK_RAW:
                tsz = AOSP_CHUNK_HDR_SZ + nblks * blk_sz
                dst.write(struct.pack("<HHII", CHUNK_RAW, 0, nblks, tsz))
                src.seek(start_blk * blk_sz)
                rem = nblks * blk_sz
                while rem:
                    buf = src.read(min(1024 * 1024, rem))
                    if not buf:
                        raise ValueError("Unexpected EOF while writing RAW chunk")
                    dst.write(buf)
                    rem -= len(buf)
            elif ctype == CHUNK_FILL:
                dst.write(struct.pack("<HHIII", CHUNK_FILL, 0, nblks, AOSP_CHUNK_HDR_SZ + 4, 0))
            elif ctype == CHUNK_DONT_CARE:
                dst.write(struct.pack("<HHII", CHUNK_DONT_CARE, 0, nblks, AOSP_CHUNK_HDR_SZ))
            else:
                raise ValueError(f"Unsupported chunk type {ctype:#x}")

        dst.flush()
        os.fsync(dst.fileno())

    return len(chunks), safe_out.stat().st_size


def verify_aosp_sparse(
    simg_path: Path,
    *,
    expected_raw_prefix_bytes: int = 0,
    expected_zero_fill_range: Optional[Tuple[int, int]] = None,
    max_partition_512b_sectors: int = 0,
) -> Tuple[int, str]:
    """Validate AOSP 28x12 sparse structure and compute expanded SHA-256."""
    safe_simg = sanitize_cli_path(simg_path, must_exist=True)
    with safe_simg.open("rb") as f:
        hdr = f.read(AOSP_FILE_HDR_SZ)
        if len(hdr) != AOSP_FILE_HDR_SZ:
            raise ValueError("Truncated sparse file header")
        magic, maj, _minv, fhs, chs, blk_sz, tblks, tchunks, _crc = struct.unpack(
            "<IHHHHIIII", hdr
        )
        if magic != SPARSE_MAGIC or maj != 1:
            raise ValueError(f"Invalid sparse header magic={magic:#x} major={maj}")
        if fhs != AOSP_FILE_HDR_SZ or chs != AOSP_CHUNK_HDR_SZ:
            raise ValueError(f"Expected AOSP fhs=28, chs=12; got fhs={fhs}, chs={chs}")
        if blk_sz == 0 or blk_sz % 4096 != 0:
            raise ValueError(f"Expected 4 KiB-aligned block size; got {blk_sz}")
        if max_partition_512b_sectors and (tblks * (blk_sz // 512)) > max_partition_512b_sectors:
            raise ValueError("Expanded sparse image exceeds target partition size")

        prefix_blks = expected_raw_prefix_bytes // blk_sz
        zf_start_blk = 0
        zf_end_blk = 0
        if expected_zero_fill_range is not None:
            zf_start_blk = expected_zero_fill_range[0] // blk_sz
            zf_end_blk = (expected_zero_fill_range[0] + expected_zero_fill_range[1]) // blk_sz

        out_blk = 0
        h = hashlib.sha256()
        zero_buf = bytes(min(1024 * 1024, max(blk_sz, 4096)))

        for idx in range(tchunks):
            ch = f.read(AOSP_CHUNK_HDR_SZ)
            if len(ch) != AOSP_CHUNK_HDR_SZ:
                raise ValueError(f"Truncated chunk header at chunk {idx}")
            ct, _res, nblks, tsz = struct.unpack("<HHII", ch)
            byte_len = nblks * blk_sz
            if ct == CHUNK_RAW:
                if tsz != AOSP_CHUNK_HDR_SZ + byte_len:
                    raise ValueError(f"Bad RAW chunk total_sz at chunk {idx}")
                rem = byte_len
                while rem:
                    buf = f.read(min(1024 * 1024, rem))
                    if not buf:
                        raise ValueError(f"Truncated RAW data at chunk {idx}")
                    h.update(buf)
                    rem -= len(buf)
            elif ct == CHUNK_FILL:
                if tsz != AOSP_CHUNK_HDR_SZ + 4:
                    raise ValueError(f"Bad FILL chunk total_sz at chunk {idx}")
                if out_blk < prefix_blks:
                    raise ValueError(
                        f"FILL chunk at block {out_blk} violates raw_prefix_bytes ({expected_raw_prefix_bytes})"
                    )
                fill_word = f.read(4)
                if len(fill_word) != 4:
                    raise ValueError(f"Truncated FILL payload at chunk {idx}")
                if fill_word == b"\x00\x00\x00\x00":
                    rem = byte_len
                    while rem:
                        n = min(len(zero_buf), rem)
                        h.update(zero_buf[:n])
                        rem -= n
                else:
                    pat = fill_word * (min(1024 * 1024, max(blk_sz, 4096)) // 4)
                    rem = byte_len
                    while rem:
                        n = min(len(pat), rem)
                        h.update(pat[:n])
                        rem -= n
            elif ct == CHUNK_DONT_CARE:
                if tsz != AOSP_CHUNK_HDR_SZ:
                    raise ValueError(f"Bad DONT_CARE chunk total_sz at chunk {idx}")
                if out_blk < prefix_blks:
                    raise ValueError(
                        f"DONT_CARE chunk at block {out_blk} violates raw_prefix_bytes ({expected_raw_prefix_bytes})"
                    )
                if zf_end_blk > zf_start_blk and out_blk < zf_end_blk and (out_blk + nblks) > zf_start_blk:
                    raise ValueError(
                        f"DONT_CARE chunk [{out_blk}, {out_blk + nblks}) overlaps required zero-fill state range [{zf_start_blk}, {zf_end_blk})"
                    )
                rem = byte_len
                while rem:
                    n = min(len(zero_buf), rem)
                    h.update(zero_buf[:n])
                    rem -= n
            else:
                raise ValueError(f"Unsupported AOSP chunk type {ct:#x} at chunk {idx}")
            out_blk += nblks

        if out_blk != tblks:
            raise ValueError(f"Chunk block total {out_blk} != header total_blks {tblks}")
        if f.read(1):
            raise ValueError("Trailing bytes after last sparse chunk")

        return tblks * blk_sz, h.hexdigest()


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
