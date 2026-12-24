#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Generic SHA-256-verified upstream patch fetcher for any SpiralGalaxy device port."""

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")


def validate_manifest(data: dict) -> None:
    repo = data.get("upstream_repo", "")
    commit = data.get("pinned_commit", "")
    patches = data.get("patches")
    if not isinstance(repo, str) or not repo.startswith("https://github.com/"):
        raise ValueError("upstream_repo must be an https://github.com/<owner>/<repo> URL")
    if not isinstance(commit, str) or not HEX40.fullmatch(commit):
        raise ValueError("pinned_commit must be a 40-character lowercase hex SHA-1")
    if not isinstance(patches, list) or not patches:
        raise ValueError("patches must be a non-empty list")
    seen = set()
    for idx, entry in enumerate(patches):
        if not isinstance(entry, dict):
            raise ValueError(f"patches[{idx}] must be an object")
        for key in ("name", "repo_path", "target", "sha256"):
            if not isinstance(entry.get(key), str) or not entry[key]:
                raise ValueError(f"patches[{idx}].{key} must be a non-empty string")
        if not HEX64.fullmatch(entry["sha256"]):
            raise ValueError(f"patches[{idx}].sha256 must be a 64-character lowercase hex digest")
        if ".." in entry["name"] or "/" in entry["name"] or ".." in entry["target"] or "/" in entry["target"]:
            raise ValueError(f"patches[{idx}] contains unsafe path segment")
        pair = (entry["target"], entry["name"])
        if pair in seen:
            raise ValueError(f"duplicate patch entry {pair}")
        seen.add(pair)


def raw_base_url(upstream_repo: str, commit: str) -> str:
    slug = upstream_repo.removeprefix("https://github.com/").rstrip("/")
    return f"https://raw.githubusercontent.com/{slug}/{commit}"


def fetch_patches(manifest_path: Path, out_dir: Path, *, check_only: bool = False) -> int:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    validate_manifest(data)
    if check_only:
        print(f"MANIFEST_VALID patches={len(data['patches'])} commit={data['pinned_commit']}")
        return 0

    base = raw_base_url(data["upstream_repo"], data["pinned_commit"])
    for entry in data["patches"]:
        target_dir = out_dir / entry["target"]
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / entry["name"]
        if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == entry["sha256"]:
            print(f"OK (cached) {entry['target']}/{entry['name']}")
            continue
        url = f"{base}/{entry['repo_path']}"
        print(f"Fetching {entry['repo_path']} ...")
        with urllib.request.urlopen(url, timeout=30) as resp:
            payload = resp.read()
        got = hashlib.sha256(payload).hexdigest()
        if got != entry["sha256"]:
            raise SystemExit(
                f"SHA-256 mismatch for {entry['name']}:\n  expected: {entry['sha256']}\n  got:      {got}"
            )
        dest.write_bytes(payload)
        print(f"OK (verified) {entry['target']}/{entry['name']}")

    print(f"ALL_{len(data['patches'])}_UPSTREAM_PATCHES_VERIFIED_OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", type=Path, required=True, help="Path to device UPSTREAM-PATCHES.json")
    ap.add_argument("--out-dir", type=Path, help="Output cache directory (default: <manifest_dir>/upstream-cache)")
    ap.add_argument("--check-only", action="store_true", help="Validate manifest schema without network access")
    args = ap.parse_args()
    out_dir = args.out_dir or (args.manifest.resolve().parent / "upstream-cache")
    return fetch_patches(args.manifest, out_dir, check_only=args.check_only)


if __name__ == "__main__":
    sys.exit(main())
