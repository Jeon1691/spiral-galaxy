# SPDX-License-Identifier: GPL-2.0-only
"""Shared block planning, encoding and verification for the two Android sparse layouts."""

import hashlib
import os
from pathlib import Path
from struct import Struct
from typing import BinaryIO, Iterator, NamedTuple

SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
DEFAULT_BLK_SZ = 4096
DEFAULT_MAX_RAW_BLKS = 16384  # 64 MiB per RAW chunk
BUFFER_SIZE = 1024 * 1024


class SparseFormat(NamedTuple):
    name: str
    header: Struct
    chunk: Struct
    supports_fill: bool


# sboot pads both structures with a reserved 32-bit word.
AOSP = SparseFormat("AOSP", Struct("<IHHHHIIII"), Struct("<HHII"), True)
SBOOT = SparseFormat("sboot", Struct("<IHHHHIIII4x"), Struct("<HHII4x"), False)


class Chunk(NamedTuple):
    kind: int
    start: int
    blocks: int


def _fill_blocks(span: tuple[int, int] | None, blk_sz: int) -> range:
    if span is None:
        return range(0)
    offset, length = span
    return range(offset // blk_sz, (offset + length) // blk_sz)


def _validate_span(span: tuple[int, int] | None, raw_size: int, blk_sz: int) -> None:
    if span is None:
        return
    offset, length = span
    if offset < 0 or length < 0 or offset + length > raw_size:
        raise ValueError(f"zero_fill_range {span} out of bounds for size {raw_size}")
    if offset % blk_sz or length % blk_sz:
        raise ValueError(f"zero_fill_range {span} must be aligned to {blk_sz}")


def _runs(src: BinaryIO, blk_sz: int, blocks: range, fill: range, limit: int) -> Iterator[Chunk]:
    """Coalesce adjacent blocks of the same kind without crossing the RAW chunk limit."""
    zero = bytes(blk_sz)
    src.seek(blocks.start * blk_sz)
    start = blocks.start
    kind = None
    for index in blocks:
        data = src.read(blk_sz)
        if len(data) != blk_sz:
            raise ValueError("Unexpected short read from raw image")
        current = CHUNK_RAW
        if data == zero:
            current = CHUNK_FILL if index in fill else CHUNK_DONT_CARE
        if current == kind and (kind != CHUNK_RAW or index - start < limit):
            continue
        if kind is not None:
            yield Chunk(kind, start, index - start)
        kind = current
        start = index
    if kind is not None:
        yield Chunk(kind, start, blocks.stop - start)


def _raw_slabs(src: BinaryIO, remaining: int, eof_message: str) -> Iterator[bytes]:
    while remaining:
        data = src.read(min(BUFFER_SIZE, remaining))
        if not data:
            raise ValueError(eof_message)
        yield data
        remaining -= len(data)


def _write_chunk(src: BinaryIO, dst: BinaryIO, fmt: SparseFormat, chunk: Chunk, blk_sz: int) -> None:
    kind, start, blocks = chunk
    total = fmt.chunk.size
    if kind == CHUNK_RAW:
        total += blocks * blk_sz
    elif kind == CHUNK_FILL and fmt.supports_fill:
        total += 4
    elif kind != CHUNK_DONT_CARE:
        raise ValueError(f"Unsupported chunk type {kind:#x}")
    dst.write(fmt.chunk.pack(kind, 0, blocks, total))
    if kind == CHUNK_RAW:
        src.seek(start * blk_sz)
        dst.writelines(_raw_slabs(src, blocks * blk_sz, "Unexpected EOF while writing RAW chunk"))
    elif kind == CHUNK_FILL:
        dst.write(bytes(4))


def encode(
    fmt: SparseFormat,
    raw: Path,
    out: Path,
    blk_sz: int,
    raw_prefix_bytes: int,
    max_raw_blks: int,
    zero_fill_range: tuple[int, int] | None = None,
) -> tuple[int, int]:
    raw_size = raw.stat().st_size
    if raw_size == 0 or raw_size % blk_sz != 0:
        raise ValueError(f"Input size {raw_size} must be a non-zero multiple of {blk_sz}")
    if raw_prefix_bytes < 0 or raw_prefix_bytes > raw_size or raw_prefix_bytes % blk_sz != 0:
        raise ValueError(
            f"raw_prefix_bytes ({raw_prefix_bytes}) must be in [0, {raw_size}] and aligned to {blk_sz}"
        )
    if max_raw_blks < 1:
        raise ValueError("max_raw_blks must be positive")
    _validate_span(zero_fill_range, raw_size, blk_sz)
    fill = _fill_blocks(zero_fill_range, blk_sz)
    total = raw_size // blk_sz
    prefix = raw_prefix_bytes // blk_sz

    # Never merge the sealed prefix with the rest of the image.
    chunks = [
        Chunk(CHUNK_RAW, start, min(max_raw_blks, prefix - start))
        for start in range(0, prefix, max_raw_blks)
    ]
    with raw.open("rb") as src:
        chunks.extend(_runs(src, blk_sz, range(prefix, total), fill, max_raw_blks))
        assert sum(c.blocks for c in chunks) == total
        with out.open("wb") as dst:
            dst.write(fmt.header.pack(
                SPARSE_MAGIC, 1, 0, fmt.header.size, fmt.chunk.size, blk_sz, total, len(chunks), 0
            ))
            for chunk in chunks:
                _write_chunk(src, dst, fmt, chunk, blk_sz)
            dst.flush()
            os.fsync(dst.fileno())
    return len(chunks), out.stat().st_size


def _read_header(src: BinaryIO, fmt: SparseFormat, max_sectors: int) -> tuple[int, int, int]:
    header = src.read(fmt.header.size)
    if len(header) != fmt.header.size:
        raise ValueError("Truncated sparse file header")
    magic, major, _, fhs, chs, blk_sz, blocks, chunks, _ = fmt.header.unpack(header)
    if magic != SPARSE_MAGIC or major != 1:
        raise ValueError(f"Invalid sparse header magic={magic:#x} major={major}")
    if fhs != fmt.header.size or chs != fmt.chunk.size:
        raise ValueError(
            f"Expected {fmt.name} fhs={fmt.header.size}, chs={fmt.chunk.size}; got fhs={fhs}, chs={chs}"
        )
    if blk_sz == 0 or blk_sz % 4096 != 0:
        raise ValueError(f"Expected 4 KiB-aligned block size; got {blk_sz}")
    if max_sectors and blocks * (blk_sz // 512) > max_sectors:
        raise ValueError("Expanded sparse image exceeds target partition size")
    return blk_sz, blocks, chunks


def _read_chunk(src: BinaryIO, fmt: SparseFormat, idx: int, start: int, blk_sz: int) -> Chunk:
    header = src.read(fmt.chunk.size)
    if len(header) != fmt.chunk.size:
        raise ValueError(f"Truncated chunk header at chunk {idx}")
    kind, _, blocks, size = fmt.chunk.unpack(header)
    if kind == CHUNK_RAW:
        name, payload = "RAW", blocks * blk_sz
    elif kind == CHUNK_FILL and fmt.supports_fill:
        name, payload = "FILL", 4
    elif kind == CHUNK_DONT_CARE:
        name, payload = "DONT_CARE", 0
    else:
        raise ValueError(f"Unsupported {fmt.name} chunk type {kind:#x} at chunk {idx}")
    if size != fmt.chunk.size + payload:
        raise ValueError(f"Bad {name} chunk total_sz at chunk {idx}")
    return Chunk(kind, start, blocks)


def _check_non_raw(chunk: Chunk, prefix_bytes: int, blk_sz: int, fill: range) -> None:
    if chunk.start < prefix_bytes // blk_sz:
        name = "FILL" if chunk.kind == CHUNK_FILL else "DONT_CARE"
        raise ValueError(f"{name} chunk at block {chunk.start} violates raw_prefix_bytes ({prefix_bytes})")
    end = chunk.start + chunk.blocks
    if chunk.kind == CHUNK_DONT_CARE and fill and chunk.start < fill.stop and end > fill.start:
        raise ValueError(
            f"DONT_CARE chunk [{chunk.start}, {end}) overlaps required zero-fill state range [{fill.start}, {fill.stop})"
        )


def _expanded_slabs(src: BinaryIO, chunk: Chunk, idx: int, blk_sz: int, zeros: bytes) -> Iterator[bytes]:
    remaining = chunk.blocks * blk_sz
    if chunk.kind == CHUNK_RAW:
        yield from _raw_slabs(src, remaining, f"Truncated RAW data at chunk {idx}")
        return

    pattern = zeros
    if chunk.kind == CHUNK_FILL:
        word = src.read(4)
        if len(word) != 4:
            raise ValueError(f"Truncated FILL payload at chunk {idx}")
        if word != bytes(4):
            pattern = word * (len(zeros) // 4)
    while remaining:
        n = min(len(pattern), remaining)
        yield pattern[:n]
        remaining -= n


def verify(
    fmt: SparseFormat,
    image: Path,
    prefix_bytes: int,
    max_sectors: int,
    zero_fill_range: tuple[int, int] | None = None,
) -> tuple[int, str]:
    with image.open("rb") as src:
        blk_sz, total, chunks = _read_header(src, fmt, max_sectors)
        fill = _fill_blocks(zero_fill_range, blk_sz)
        digest = hashlib.sha256()
        zeros = bytes(min(BUFFER_SIZE, blk_sz))
        start = 0
        for idx in range(chunks):
            chunk = _read_chunk(src, fmt, idx, start, blk_sz)
            if chunk.kind != CHUNK_RAW:
                _check_non_raw(chunk, prefix_bytes, blk_sz, fill)
            for data in _expanded_slabs(src, chunk, idx, blk_sz, zeros):
                digest.update(data)
            start += chunk.blocks
        if start != total:
            raise ValueError(f"Chunk block total {start} != header total_blks {total}")
        if src.read(1):
            raise ValueError("Trailing bytes after last sparse chunk")
        return total * blk_sz, digest.hexdigest()
