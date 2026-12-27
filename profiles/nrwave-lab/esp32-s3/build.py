#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Replay the recorded cell on the host and cross-link two offline ESP32-S3 benches."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from _path_guard import sanitize_cli_path

PIN = "68d3b533c653906fca58b8353e505f27dad5e092"
TARGET = "xtensa-esp32s3-none-elf"
TESTS = ("finds_the_cell", "finds_the_announcement", "reads_sib1")


def output(cwd, *args):
    return subprocess.check_output(args, cwd=cwd, text=True, env={**os.environ, "LC_ALL": "C"}).strip()


def sections(table):
    """Read the pinned RAM layout in bench/esp32s3/ram.ld from GNU size -A."""
    result = {}
    for line in table.splitlines():
        parts = line.split()
        if parts and parts[0] in (".text", ".data", ".bss", ".stack"):
            name = parts[0][1:]
            if len(parts) != 3 or name in result or not parts[1].isdecimal():
                raise ValueError("Unexpected size table")
            result[name] = int(parts[1])
    if not all(result.get(k) for k in ("text", "data", "stack")):
        raise ValueError("Incomplete ESP32-S3 section table")
    result.setdefault("bss", 0)  # GNU size can omit an empty BSS.
    if (result["text"] > 104 * 1024 or result["stack"] < 64 * 1024
            or sum(result[k] for k in ("data", "bss", "stack")) > 284 * 1024):
        raise ValueError("Outside the pinned bench RAM limits")
    return result


def replay(src):
    result = output(src, "cargo", "+stable", "test", "--frozen", "-p", "nrwave",
                    "--target-dir", src.parent / "host-target", "--test", "live_cell",
                    "--features", "small-blocks", "--", "--color", "never")
    if not all(f"test {name} ... ok" in result.splitlines() for name in TESTS):
        raise ValueError("Missing recorded-cell test results")
    return {"compiler": output(src, "rustc", "+stable", "-V"), "passed": list(TESTS)}


def phone_memory(src):
    # Use the firmware's library features, independently of the two timing benches.
    layout = output(src, "cargo", "+esp", "rustc", "--locked", "-Zbuild-std=core", "--release",
                    "--target-dir", src.parent / "layout", "-p", "nrwave", "--lib", "--target", TARGET,
                    "--features", "esp32s3,small-blocks", "--", "-Zprint-type-sizes")
    match = re.search(r"^print-type-size type: `phone::Memory`: ([1-9][0-9]*) bytes,", layout, re.MULTILINE)
    if not match:
        raise ValueError("Missing Xtensa phone::Memory layout")
    return int(match[1])


def cross_build(src, out):
    bench = src / "bench/esp32s3"
    target_dir = src.parent / "target"
    images = {}
    for feature in ("search", "test"):
        output(bench, "cargo", "+esp", "build", "--locked", "--release", "--target", TARGET,
               "--target-dir", target_dir, "--features", feature)
        # Both mutually exclusive features produce the same Cargo output path.
        elf = target_dir / TARGET / "release/newmodem-bench"
        image = out / f"{feature}.elf"
        shutil.copyfile(elf, image)
        data = image.read_bytes()
        # ELF32, little endian, executable, EM_XTENSA.
        if data[:6] != b"\x7fELF\x01\x01" or data[16:20] != b"\x02\x00\x5e\x00":
            raise ValueError("Expected an Xtensa ELF executable")
        sizes = sections(output(bench, "xtensa-esp-elf-size", "-A", image))
        images[feature] = {"sha256": hashlib.sha256(data).hexdigest(),
                           "section_bytes": sizes}
    if images["search"]["sha256"] == images["test"]["sha256"]:
        raise ValueError("Expected two different bench images")
    return {"target": TARGET, "phone_memory_small_blocks_bytes": phone_memory(src),
            "compiler": output(bench, "rustc", "+esp", "-V"),
            "linker": output(bench, "xtensa-esp-elf-gcc", "-dumpfullversion"), "images": images}


def build(destination, host_only):
    if os.path.lexists(destination):
        raise FileExistsError("Choose a new output directory")
    out = sanitize_cli_path(destination)
    local = os.environ.get("NRWAVE_SOURCE")
    repo = sanitize_cli_path(local, must_exist=True) if local else "https://github.com/HeroesLament/newmodem.git"
    with tempfile.TemporaryDirectory(prefix="nrwave-s3-") as work:
        src = Path(work) / "src"
        output(work, "git", "clone", "--quiet", "--no-local", "--no-checkout", "--", repo, src)
        output(src, "git", "checkout", "--quiet", "--detach", PIN)
        if output(src, "git", "rev-parse", "HEAD") != PIN:
            raise ValueError("Unexpected newmodem commit")
        host = replay(src)
        out.mkdir(mode=0o700)
        target = None if host_only else cross_build(src, out)
        report = {"upstream": PIN, "host_iq_small_blocks": host, "cross_build": target,
                  "board_execution": "not_run", "radio": "not_run"}
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="New output directory")
    parser.add_argument("--host-only", action="store_true", help="Skip both ESP32-S3 cross-builds")
    args = parser.parse_args()
    try:
        build(args.out, args.host_only)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")
