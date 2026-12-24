# SPDX-License-Identifier: GPL-2.0-only
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from tools.sboot_sparse import (
    CHUNK_DONT_CARE,
    SBOOT_CHUNK_HDR_SZ,
    SBOOT_FILE_HDR_SZ,
    encode_sboot_sparse,
    verify_sboot_sparse,
)


class SbootSparseTests(unittest.TestCase):
    def test_roundtrip_with_forced_raw_prefix_and_zero_gap(self):
        blk = 4096
        # Layout: 4 blocks forced RAW (including 2 all-zero blocks), 4 blocks zero gap, 4 blocks state (2 non-zero + 2 zero)
        raw_data = (
            b"\xAA" * blk
            + b"\x00" * blk
            + b"\xBB" * blk
            + b"\x00" * blk
            + b"\x00" * (4 * blk)
            + b"\xCC" * blk
            + b"\x00" * blk
            + b"\xDD" * blk
            + b"\x00" * blk
        )
        expected_sha = hashlib.sha256(raw_data).hexdigest()

        with tempfile.TemporaryDirectory() as td:
            raw_path = Path(td) / "disk.raw"
            simg_path = Path(td) / "disk.simg"
            raw_path.write_bytes(raw_data)

            chunks, sparse_bytes = encode_sboot_sparse(
                raw_path, simg_path, blk_sz=blk, raw_prefix_bytes=4 * blk
            )
            self.assertGreater(chunks, 1)
            self.assertLess(sparse_bytes, len(raw_data))

            exp_bytes, exp_sha = verify_sboot_sparse(
                simg_path,
                expected_raw_prefix_bytes=4 * blk,
                max_partition_512b_sectors=(len(raw_data) // 512),
            )
            self.assertEqual(exp_bytes, len(raw_data))
            self.assertEqual(exp_sha, expected_sha)

            # Confirm header uses Samsung sboot fhs=32, chs=16
            hdr = simg_path.read_bytes()[:SBOOT_FILE_HDR_SZ]
            _, _, _, fhs, chs, _, _, _, _, _ = struct.unpack("<IHHHHIIIII", hdr)
            self.assertEqual((fhs, chs), (32, 16))

    def test_rejects_dont_care_inside_raw_prefix(self):
        blk = 4096
        raw_data = b"\x00" * (4 * blk) + b"\x11" * blk
        with tempfile.TemporaryDirectory() as td:
            raw_path = Path(td) / "disk.raw"
            simg_path = Path(td) / "disk.simg"
            raw_path.write_bytes(raw_data)

            # Encode WITHOUT raw_prefix_bytes -> first 4 blocks become DONT_CARE
            encode_sboot_sparse(raw_path, simg_path, blk_sz=blk, raw_prefix_bytes=0)

            # Verification requiring raw_prefix_bytes=4*blk must fail closed
            with self.assertRaises(ValueError):
                verify_sboot_sparse(simg_path, expected_raw_prefix_bytes=4 * blk)

    def test_rejects_aosp_fhs28_header(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "aosp.simg"
            bad.write_bytes(
                struct.pack("<IHHHHIIIII", 0xED26FF3A, 1, 0, 28, 12, 4096, 1, 1, 0, 0)
                + struct.pack("<HHIII", CHUNK_DONT_CARE, 0, 1, SBOOT_CHUNK_HDR_SZ, 0)
            )
            with self.assertRaises(ValueError):
                verify_sboot_sparse(bad)

    def test_rejects_partition_overflow(self):
        blk = 4096
        raw_data = b"\x55" * (4 * blk)
        with tempfile.TemporaryDirectory() as td:
            raw_path = Path(td) / "disk.raw"
            simg_path = Path(td) / "disk.simg"
            raw_path.write_bytes(raw_data)
            encode_sboot_sparse(raw_path, simg_path, blk_sz=blk)
            with self.assertRaises(ValueError):
                verify_sboot_sparse(simg_path, max_partition_512b_sectors=8)


if __name__ == "__main__":
    unittest.main()
