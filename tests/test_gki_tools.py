# SPDX-License-Identifier: GPL-2.0-only
import hashlib
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.aosp_sparse import (
    AOSP_CHUNK_HDR_SZ,
    AOSP_FILE_HDR_SZ,
    CHUNK_DONT_CARE,
    CHUNK_FILL,
    CHUNK_RAW,
    SPARSE_MAGIC,
    encode_aosp_sparse,
    storage_from_port_profile,
    verify_aosp_sparse,
)
from tools.pack_gki_v4 import (
    BOOT_V4_PAGE,
    inspect_gki_v4,
    repack_boot_v4,
    repack_init_boot_v4,
    repack_vendor_kernel_boot_v4,
)

ROOT = Path(__file__).resolve().parents[1]


class AospSparseTests(unittest.TestCase):
    def test_encode_and_verify_with_raw_prefix_and_zero_fill_state_window(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            raw = tdp / "disk.raw"
            simg = tdp / "disk.simg"
            blk = 4096
            # Layout:
            # [0..4 blks)   : sealed root prefix (contains zero block that MUST stay RAW)
            # [4..8 blks)   : unallocated zero gap -> DONT_CARE
            # [8..12 blks)  : writable state slice (mix of non-zero + zero -> RAW + FILL=0)
            content = (
                b"R" * blk
                + bytes(blk)
                + b"S" * blk
                + b"E" * blk
                + bytes(4 * blk)
                + b"W" * blk
                + bytes(2 * blk)
                + b"T" * blk
            )
            raw.write_bytes(content)
            expected_sha = hashlib.sha256(content).hexdigest()

            chunks, _ = encode_aosp_sparse(
                raw,
                simg,
                blk_sz=blk,
                raw_prefix_bytes=4 * blk,
                zero_fill_range=(8 * blk, 4 * blk),
            )
            self.assertGreaterEqual(chunks, 4)

            exp_bytes, exp_sha = verify_aosp_sparse(
                simg,
                expected_raw_prefix_bytes=4 * blk,
                expected_zero_fill_range=(8 * blk, 4 * blk),
                max_partition_512b_sectors=(12 * blk) // 512,
            )
            self.assertEqual(exp_bytes, len(content))
            self.assertEqual(exp_sha, expected_sha)

            # Inspect chunk types directly to prove FILL=0 was emitted inside state slice
            data = simg.read_bytes()
            pos = AOSP_FILE_HDR_SZ
            types = []
            while pos < len(data):
                ct, _, _nblks, tsz = struct.unpack_from("<HHII", data, pos)
                types.append(ct)
                pos += tsz
            self.assertIn(CHUNK_RAW, types)
            self.assertIn(CHUNK_DONT_CARE, types)
            self.assertIn(CHUNK_FILL, types)

    def test_verify_rejects_dont_care_inside_required_zero_fill_state_range(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            raw = tdp / "disk.raw"
            simg = tdp / "disk.simg"
            blk = 4096
            raw.write_bytes(b"A" * (2 * blk) + bytes(4 * blk))
            # Encode WITHOUT zero_fill_range so blocks [2..6) become DONT_CARE
            encode_aosp_sparse(raw, simg, blk_sz=blk, raw_prefix_bytes=2 * blk)
            with self.assertRaises(ValueError):
                verify_aosp_sparse(
                    simg,
                    expected_raw_prefix_bytes=2 * blk,
                    expected_zero_fill_range=(4 * blk, 2 * blk),
                )

    def test_storage_from_pixel10_port_profile_and_rejects_sboot(self):
        blk, raw_prefix, zf_range, max_sectors = storage_from_port_profile(
            ROOT / "devices/google/pixel-10/port.json"
        )
        self.assertEqual(blk, 4096)
        self.assertEqual(raw_prefix, 768 * 1024 * 1024 + 4096)
        self.assertEqual(zf_range, (1024 * 1024 * 1024, 8 * 1024 * 1024 * 1024))
        self.assertEqual(max_sectors, 212392104)

        with self.assertRaises(ValueError):
            storage_from_port_profile(ROOT / "devices/samsung/sm-g955n/port.json")


class PackGkiV4Tests(unittest.TestCase):
    def _make_android_v4(self, total_size: int, ksize: int, rsize: int) -> bytes:
        hdr = bytearray(BOOT_V4_PAGE)
        hdr[0:8] = b"ANDROID!"
        struct.pack_into("<4I", hdr, 8, ksize, rsize, 0x10000000, 1584)
        struct.pack_into("<I", hdr, 40, 4)  # header_version = 4
        struct.pack_into("<I", hdr, 1580, 128)  # simulated AVB signature size
        body = bytearray(total_size)
        body[:BOOT_V4_PAGE] = hdr
        return bytes(body)

    def test_repack_boot_and_init_boot_v4(self):
        stock_boot = self._make_android_v4(64 * 1024, 16384, 0)
        new_kernel = b"K" * 12000
        out_boot = repack_boot_v4(stock_boot, new_kernel)
        info = inspect_gki_v4(out_boot)
        self.assertEqual(info["kernel_size"], len(new_kernel))
        self.assertEqual(info["ramdisk_size"], 0)
        self.assertEqual(info["signature_size"], 0)
        self.assertEqual(info["kernel_sha256"], hashlib.sha256(new_kernel).hexdigest())

        stock_ib = self._make_android_v4(32 * 1024, 0, 8192)
        new_rd = b"R" * 9000
        out_ib = repack_init_boot_v4(stock_ib, new_rd)
        ib_info = inspect_gki_v4(out_ib)
        self.assertEqual(ib_info["kernel_size"], 0)
        self.assertEqual(ib_info["ramdisk_size"], len(new_rd))
        self.assertEqual(ib_info["ramdisk_sha256"], hashlib.sha256(new_rd).hexdigest())

        with self.assertRaises(ValueError):
            repack_init_boot_v4(stock_ib, b"X" * (40 * 1024))

    def test_repack_vendor_kernel_boot_v4_preserves_dtb_byte_for_byte(self):
        page = 2048
        orig_rd = b"V" * 3000
        orig_dtb = b"\xd0\x0d\xfe\xed" + b"DTB_BYTES" * 300
        orig_bc = b"androidboot.test=1\n"

        def pad(b: bytes) -> bytes:
            return b + bytes(-len(b) % page)

        hdr = bytearray(4096)
        hdr[0:8] = b"VNDRBOOT"
        struct.pack_into("<2I", hdr, 8, 4, page)
        struct.pack_into("<I", hdr, 24, len(orig_rd))
        struct.pack_into("<I", hdr, 2092, 2128)  # header_size
        struct.pack_into("<I", hdr, 2100, len(orig_dtb))
        tbl = bytearray(108)
        struct.pack_into("<2I", tbl, 0, len(orig_rd), 0)
        struct.pack_into("<4I", hdr, 2112, len(tbl), 1, len(tbl), len(orig_bc))

        stock = bytes(hdr) + pad(orig_rd) + pad(orig_dtb) + pad(bytes(tbl)) + pad(orig_bc) + bytes(16384)
        new_rd = b"N" * 5000
        out = repack_vendor_kernel_boot_v4(stock, new_rd)
        info = inspect_gki_v4(out)
        self.assertEqual(info["ramdisk_size"], len(new_rd))
        self.assertEqual(info["ramdisk_sha256"], hashlib.sha256(new_rd).hexdigest())
        self.assertEqual(info["dtb_size"], len(orig_dtb))
        self.assertEqual(info["dtb_sha256"], hashlib.sha256(orig_dtb).hexdigest())
        self.assertLessEqual(len(out), len(stock))


class ModOptsForwarderTests(unittest.TestCase):
    def test_spiral_load_mod_opts_parses_cmdline_and_bootconfig(self):
        script = ROOT / "runtime/initramfs-common/usr/bin/spiral-load-mod-opts"
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cmdline = tdp / "cmdline"
            bootconfig = tdp / "bootconfig"
            opts = tdp / "opts.tsv"
            cmdline.write_text(
                'workqueue.power_efficient=1 spmi_smartdv.load_sequential=1 '
                'dyndbg="func alloc +p" gs_drm_connector.panel0_name=d:panel-gs-flea.010203 '
                'aoc_core.aoc_enable_gsa_boot=1\n',
                encoding="utf-8",
            )
            bootconfig.write_text(
                'androidboot.hardware = "frankel"\n'
                'kernel.gs_drm_connector.panel0_serial = "SNTEST01"\n'
                'gs-drm-connector.panel0_name = "google-flea.00001234"\n'
                'max77779_pmic.load_sequential = "1"\n',
                encoding="utf-8",
            )
            subprocess.run(
                ["sh", str(script), "--cmdline", str(cmdline), "--bootconfig", str(bootconfig), "extract", str(opts)],
                check=True,
            )
            res = subprocess.run(
                ["sh", str(script), "args-for", "gs-drm-connector.ko", str(opts)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.stdout.strip(), "panel0_name=google-flea.00001234 panel0_serial=SNTEST01")

            res_seq = subprocess.run(
                ["sh", str(script), "args-for", "spmi-smartdv.ko", str(opts)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_seq.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
