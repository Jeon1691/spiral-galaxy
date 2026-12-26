# SPDX-License-Identifier: GPL-2.0-only
"""Cross-check the on-disk sparse layouts independently of their shared implementation."""

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from tools.aosp_sparse import encode_aosp_sparse, verify_aosp_sparse
from tools.sboot_sparse import encode_sboot_sparse, verify_sboot_sparse


BLOCK = 4096
HEADER = struct.Struct("<IHHHHIIII")
CHUNK = struct.Struct("<HHII")


class SparseFormatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw = Path(tmp.name) / "source.img"
        self.image = Path(tmp.name) / "out.simg"

    def test_raw_prefix_and_chunk_limit_have_distinct_boundaries(self):
        data = bytes(BLOCK) + b"A" * (3 * BLOCK) + bytes(2 * BLOCK)
        self.raw.write_bytes(data)
        for encode, verify, padding in (
            (encode_aosp_sparse, verify_aosp_sparse, b""),
            (encode_sboot_sparse, verify_sboot_sparse, bytes(4)),
        ):
            with self.subTest(encoder=encode.__name__):
                fhs, chs = 28 + len(padding), 12 + len(padding)
                header = HEADER.pack(0xED26FF3A, 1, 0, fhs, chs, BLOCK, 6, 4, 0)
                expected = bytearray(header + padding)
                for start, count in ((0, 1), (1, 2), (3, 1)):
                    expected.extend(CHUNK.pack(0xCAC1, 0, count, chs + count * BLOCK))
                    expected.extend(padding + data[start * BLOCK:(start + count) * BLOCK])
                expected.extend(CHUNK.pack(0xCAC3, 0, 2, chs) + padding)
                result = encode(self.raw, self.image, raw_prefix_bytes=BLOCK, max_raw_blks=2)
                self.assertEqual(result, (4, len(expected)))
                self.assertEqual(self.image.read_bytes(), expected)
                self.assertEqual(verify(self.image), (len(data), hashlib.sha256(data).hexdigest()))

    def _write_fill_image(self, padding):
        word = bytes(range(4))
        fhs, chs = 28 + len(padding), 12 + len(padding)
        header = HEADER.pack(0xED26FF3A, 1, 0, fhs, chs, BLOCK, 2, 1, 0)
        chunk = CHUNK.pack(0xCAC2, 0, 2, chs + 4)
        self.image.write_bytes(header + padding + chunk + padding + word)
        return word * (2 * BLOCK // 4)

    def test_fill_words_are_aosp_only(self):
        expanded = self._write_fill_image(b"")
        self.assertEqual(verify_aosp_sparse(self.image), (len(expanded), hashlib.sha256(expanded).hexdigest()))
        with self.assertRaisesRegex(ValueError, "Expected sboot"):
            verify_sboot_sparse(self.image)

        self._write_fill_image(bytes(4))
        with self.assertRaisesRegex(ValueError, "Expected AOSP"):
            verify_aosp_sparse(self.image)
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            verify_sboot_sparse(self.image)

    def test_reject_nonpositive_chunk_limits_before_writing(self):
        self.raw.write_bytes(bytes(BLOCK))
        for encode in encode_aosp_sparse, encode_sboot_sparse:
            for limit in (0, -1):
                with self.assertRaisesRegex(ValueError, "max_raw_blks"):
                    encode(self.raw, self.image, raw_prefix_bytes=BLOCK, max_raw_blks=limit)
                self.assertFalse(self.image.exists())
