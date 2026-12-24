#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Fetch and SHA-256-verify pinned upstream patches from TurboCE/galaxy-s8plus-ubuntu.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="${SCRIPT_DIR}/UPSTREAM-PATCHES.json"
OUT_DIR="${1:-${SCRIPT_DIR}/upstream-cache}"

mkdir -p "${OUT_DIR}/linux-6.18" "${OUT_DIR}/uniloader"

python3 - "${MANIFEST}" "${OUT_DIR}" <<'PY'
import hashlib, json, sys, urllib.request
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text())
out_dir = Path(sys.argv[2])
commit = manifest["pinned_commit"]
base = f"https://raw.githubusercontent.com/TurboCE/galaxy-s8plus-ubuntu/{commit}"

for entry in manifest["patches"]:
    dest = out_dir / entry["target"] / entry["name"]
    url = f"{base}/{entry['repo_path']}"
    if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == entry["sha256"]:
        print(f"OK (cached) {entry['target']}/{entry['name']}")
        continue
    print(f"Fetching {entry['repo_path']} ...")
    with urllib.request.urlopen(url, timeout=30) as resp:
        data = resp.read()
    got = hashlib.sha256(data).hexdigest()
    if got != entry["sha256"]:
        raise SystemExit(
            f"SHA-256 mismatch for {entry['name']}:\n  expected: {entry['sha256']}\n  got:      {got}"
        )
    dest.write_bytes(data)
    print(f"OK (verified) {entry['target']}/{entry['name']}")

print(f"ALL_{len(manifest['patches'])}_UPSTREAM_PATCHES_VERIFIED_OK")
PY
