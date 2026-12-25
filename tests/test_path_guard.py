# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for tools/_path_guard.py and upstream patch manifest traversal guards."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools._path_guard import ensure_child_path, sanitize_cli_path
from tools.fetch_upstream_patches import validate_manifest


class PathGuardTests(unittest.TestCase):
    def test_accepts_temp_and_repo_paths(self):
        repo_file = Path(__file__).resolve().parents[1] / "README.md"
        self.assertEqual(sanitize_cli_path(repo_file, must_exist=True), repo_file.resolve())
        with tempfile.TemporaryDirectory() as td:
            child = ensure_child_path(Path(td), "nested", "artifact.img")
            self.assertTrue(str(child).startswith(str(Path(td).resolve())))
            self.assertEqual(sanitize_cli_path(child), child)

    def test_rejects_system_paths_and_nul_bytes(self):
        with self.assertRaises(ValueError):
            sanitize_cli_path("/etc/passwd")
        with self.assertRaises(ValueError):
            sanitize_cli_path("bad\x00path")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                ensure_child_path(Path(td), "..", "..", "etc", "passwd")

    def test_fetch_manifest_rejects_repo_and_api_traversal(self):
        base = {
            "upstream_repo": "https://github.com/example/repo",
            "pinned_commit": "0" * 40,
            "patches": [
                {
                    "name": "0001-test.patch",
                    "repo_path": "patches/0001-test.patch",
                    "target": "kernel",
                    "sha256": "a" * 64,
                }
            ],
        }
        validate_manifest(base)

        bad_repo = dict(base, upstream_repo="https://github.com/example/repo/../../evil")
        with self.assertRaises(ValueError):
            validate_manifest(bad_repo)

        bad_rel = dict(
            base,
            patches=[dict(base["patches"][0], repo_path="patches/../../secret.patch")],
        )
        with self.assertRaises(ValueError):
            validate_manifest(bad_rel)


if __name__ == "__main__":
    unittest.main()
