# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the ESP32-S3 bench builder. No toolchain or board required."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "profiles/nrwave-lab/esp32-s3/build.py"
spec = importlib.util.spec_from_file_location("build_esp32s3", BUILDER)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

TABLE = """section  size  addr
.text       89600    1077379072
.data       76800    1070211072
.bss        65000    1070287872
.stack      67584    1070352880
.comment    31       0
"""


class Esp32BenchTest(unittest.TestCase):
    def test_linker_budget(self):
        self.assertEqual(bench.sections(TABLE), dict(text=89600, data=76800, bss=65000, stack=67584))
        for bad in [TABLE.replace("89600", "106497"), TABLE.replace("67584", "65535"),
                    TABLE.replace("65000", "160000"), TABLE.replace(".stack", ".missing"),
                    TABLE + ".text 123 0", TABLE.replace("65000", "-1")]:
            with self.subTest(table=bad), self.assertRaises(ValueError):
                bench.sections(bad)

    def test_host_replay_requires_each_named_result(self):
        transcript = "\n".join("test " + name + " ... ok" for name in bench.TESTS)
        with patch.object(bench, "output", side_effect=[transcript, "rustc test"]):
            self.assertEqual(bench.replay(ROOT)["passed"], list(bench.TESTS))
        with patch.object(bench, "output", return_value=transcript.replace("reads_sib1", "other")):
            with self.assertRaises(ValueError):
                bench.replay(ROOT)

    def test_host_only_records_scope_and_leaves_existing_output_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "receipt"
            with patch.object(bench, "output", side_effect=["", "", bench.PIN]), \
                    patch.object(bench, "replay", return_value={}), patch.object(bench, "cross_build") as cross:
                bench.build(out, True)
                cross.assert_not_called()
            report = json.loads((out / "report.json").read_text())
            self.assertIsNone(report["cross_build"])
            self.assertEqual(report["board_execution"], "not_run")
            self.assertEqual(report["radio"], "not_run")
            with self.assertRaises(FileExistsError):
                bench.build(out, False)

    def test_upstream_pin(self):
        self.assertIn(f"pin={bench.PIN}\n", (BUILDER.parents[1] / "build-ue.sh").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(bench, "output", side_effect=["", "", "wrong-commit"]), \
                    self.assertRaises(ValueError):
                bench.build(Path(tmp) / "out", False)
            self.assertFalse((Path(tmp) / "out").exists())

    def test_cross_build_preserves_two_distinct_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            result = base / "target" / bench.TARGET / "release/newmodem-bench"
            result.parent.mkdir(parents=True)
            header = b"\x7fELF\x01\x01" + bytes(10) + b"\x02\x00\x5e\x00"

            def fake_tool(_cwd, *args):
                if "rustc" in args and "--lib" in args:
                    self.assertIn("esp32s3,small-blocks", args)
                    return "print-type-size type: `phone::Memory`: 123456 bytes, alignment: 16 bytes"
                if args[0] == "cargo":
                    self.assertIn("build", args)
                    result.write_bytes(header + args[-1].encode())
                if args[0] == "xtensa-esp-elf-size":
                    return TABLE
                return "test version"

            with patch.object(bench, "output", side_effect=fake_tool):
                summary = bench.cross_build(base / "src", base)
            self.assertEqual(summary["target"], bench.TARGET)
            self.assertEqual(summary["phone_memory_small_blocks_bytes"], 123456)
            for feature in ("search", "test"):
                self.assertEqual((base / f"{feature}.elf").read_bytes(), header + feature.encode())
                self.assertEqual(summary["images"][feature]["section_bytes"]["text"], 89600)

    def test_host_artifact_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "target" / bench.TARGET / "release/newmodem-bench"
            result.parent.mkdir(parents=True)
            result.write_bytes(b"\x7fELF\x02\x01")
            with patch.object(bench, "output"), self.assertRaises(ValueError):
                bench.cross_build(Path(tmp) / "src", Path(tmp))

    def test_wrong_type_does_not_count_as_phone_memory(self):
        with patch.object(bench, "output", return_value="print-type-size type: `ue::Receiver`: 512 bytes,"):
            with self.assertRaises(ValueError):
                bench.phone_memory(ROOT)
