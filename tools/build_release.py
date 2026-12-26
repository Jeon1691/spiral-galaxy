#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""One-click reproducible build and provisioning orchestrator for SpiralGalaxy.

Subcommands:
  init-keys    Generate an offline Ed25519 signing keypair, C public-key header
               (`release-pub.h`), and deployment state UUID in an out-of-tree dir.
  plan         Validate a device `port.json` against `catalog/ports/`, generate
               `spiral-write-window.h` and `spiral-device.conf`, verify pinned
               `UPSTREAM-PATCHES.json` if present, and emit a deterministic
               `build-plan.json` for reproducible image construction.
  seal-rootfs  Append the exact 4096-byte `SPGROOT1` Ed25519 + SHA-256 trailer
               to a raw rootfs image.
  verify-seal  Verify a sealed `SPGROOT1` rootfs image offline before flashing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
    from tools.build_rootfs import generate_rootfs_bundle
    from tools.fetch_upstream_patches import validate_manifest
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path
    from build_rootfs import generate_rootfs_bundle
    from fetch_upstream_patches import validate_manifest

MAGIC_SPGROOT1 = b"SPGROOT1"
SEAL_AREA_BYTES = 4096


def find_openssl() -> str:
    for cand in ("/opt/homebrew/opt/openssl@3/bin/openssl", "openssl"):
        found = shutil.which(cand)
        if found:
            return found
    raise RuntimeError("openssl binary not found in PATH")


def init_keys(out_dir: Path, force: bool = False) -> dict[str, str]:
    safe_out = sanitize_cli_path(out_dir)
    safe_out.mkdir(parents=True, exist_ok=True)
    priv = ensure_child_path(safe_out, "release_ed25519.pem")
    pub_der = ensure_child_path(safe_out, "release_ed25519.der")
    pub_hdr = ensure_child_path(safe_out, "release-pub.h")
    uuid_file = ensure_child_path(safe_out, "state-uuid.txt")

    if priv.exists() and not force:
        raise FileExistsError(f"Refusing to overwrite existing key {priv} (pass --force)")

    openssl = find_openssl()
    subprocess.run([openssl, "genpkey", "-algorithm", "ED25519", "-out", str(priv)], check=True)
    os.chmod(priv, 0o600)
    subprocess.run(
        [openssl, "pkey", "-in", str(priv), "-pubout", "-outform", "DER", "-out", str(pub_der)],
        check=True,
    )
    der_bytes = pub_der.read_bytes()
    if len(der_bytes) != 44:
        raise RuntimeError(f"Unexpected Ed25519 SPKI DER length: {len(der_bytes)}")
    raw_pub = der_bytes[12:]
    assert len(raw_pub) == 32

    hex_items = ", ".join(f"0x{b:02x}" for b in raw_pub)
    pub_hdr.write_text(
        "/* SPDX-License-Identifier: GPL-2.0-only */\n"
        "/* Generated offline by tools/build_release.py — DO NOT COMMIT private keys. */\n"
        "#ifndef SPIRAL_RELEASE_PUB_H\n"
        "#define SPIRAL_RELEASE_PUB_H\n"
        "static const unsigned char release_pub[32] = {\n"
        f"    {hex_items}\n"
        "};\n"
        "#endif\n",
        encoding="utf-8",
    )
    state_uuid = str(uuid.uuid4())
    uuid_file.write_text(state_uuid + "\n", encoding="utf-8")

    return {
        "private_key": str(priv),
        "public_der": str(pub_der),
        "public_header": str(pub_hdr),
        "state_uuid": state_uuid,
        "public_der_sha256": hashlib.sha256(der_bytes).hexdigest(),
    }


def render_port(port_path: Path, state_uuid: str, repo_root: Path | None = None) -> dict[str, Any]:
    """Use the same catalog validation and storage layout as the initramfs builder."""
    source = Path(__file__).resolve().parents[1]
    repo = sanitize_cli_path(repo_root, must_exist=True) if repo_root is not None else source
    port = sanitize_cli_path(port_path, must_exist=True)
    binary = os.environ.get("SPIRALCTL")
    command = [binary] if binary else [
        "cargo", "run", "--quiet", "--locked", "--offline", "-p", "spiral-cli", "--",
    ]
    command.extend([
        "port", "render", str(port), "--state-uuid", state_uuid,
        "--ports-dir", str(repo / "catalog" / "ports"),
    ])
    result = subprocess.run(command, cwd=source, text=True, capture_output=True)
    if result.returncode:
        raise ValueError(f"Port rendering failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def build_plan(
    port_path: Path,
    out_dir: Path,
    state_uuid: str | None = None,
    repo_root: Path | None = None,
    os_profile: str = "debian-12",
) -> dict[str, Any]:
    repo = sanitize_cli_path(repo_root, must_exist=True) if repo_root is not None else Path(__file__).resolve().parents[1]
    safe_port = sanitize_cli_path(port_path, must_exist=True)
    safe_out = sanitize_cli_path(out_dir)
    profile = json.loads(safe_port.read_text(encoding="utf-8"))
    resolved_uuid = str(uuid.uuid4()) if state_uuid is None else state_uuid.lower()
    rendered = render_port(safe_port, resolved_uuid, repo)
    first, limit = rendered["write_window_512b"]
    hdr = rendered["write_window_header"]
    conf = rendered["device_conf"]
    storage = profile["storage"]
    if storage["sealed_root_bytes"] != 768 * 1024 * 1024 or storage["seal_area_bytes"] != SEAL_AREA_BYTES:
        raise ValueError("The device verifier requires a 768 MiB rootfs and 4096-byte seal")
    upstream_manifest = safe_port.parent / "kernel/UPSTREAM-PATCHES.json"
    if upstream_manifest.is_file():
        validate_manifest(json.loads(upstream_manifest.read_text(encoding="utf-8")))
    safe_out.mkdir(parents=True, exist_ok=True)

    hdr_path = ensure_child_path(safe_out, "spiral-write-window.h")
    conf_path = ensure_child_path(safe_out, "spiral-device.conf")
    hdr_path.write_text(hdr, encoding="utf-8")
    conf_path.write_text(conf, encoding="utf-8")

    # Generate declarative OS rootfs bundle matching the port's sealed_root_bytes
    sealed_mib = int(profile["storage"]["sealed_root_bytes"]) // (1024 * 1024)
    rootfs_out = ensure_child_path(safe_out, "rootfs-builder")
    rootfs_plan = generate_rootfs_bundle(
        os_profile,
        rootfs_out,
        size_mib=sealed_mib,
        profiles_dir=repo / "profiles" / "os",
    )

    # Verify committed header parity if present in the device directory
    committed_hdr = safe_port.parent / "kernel/patches/spiral-write-window.h"
    header_matches_committed = committed_hdr.is_file() and committed_hdr.read_text(encoding="utf-8") == hdr

    # Select sparse & boot tools declaratively from port.json
    sparse_fmt = profile["storage"]["sparse_format"]
    if sparse_fmt == "samsung-sboot-32x16":
        sparse_tool = "tools/sboot_sparse.py"
    elif sparse_fmt == "aosp-28x12":
        sparse_tool = "tools/aosp_sparse.py"
    else:
        sparse_tool = "tools/run_qemu_scaffold.py"
    kernel_base = profile["boot"]["kernel_base"]
    boot_fmt = profile["boot"]["format"]
    if boot_fmt == "efi":
        boot_tool = "tools/run_qemu_scaffold.py"
    elif "gki" in kernel_base:
        boot_tool = "tools/pack_gki_v4.py"
    else:
        boot_tool = "tools/pack_boot.py"

    configs_dir = safe_port.parent / "kernel/configs"
    config_fragments = sorted(str(p.relative_to(repo)) for p in configs_dir.glob("*.fragment")) if configs_dir.is_dir() else []

    plan = {
        "schema": 1,
        "device_id": profile["id"],
        "status": profile["status"],
        "os_profile": {
            "id": rootfs_plan["profile_id"],
            "name": rootfs_plan["name"],
            "distro_id": rootfs_plan["distro_id"],
            "version_id": rootfs_plan["version_id"],
            "libc": rootfs_plan["libc"],
            "package_manager": rootfs_plan["package_manager"],
            "root_version_marker": rootfs_plan["root_version_marker"],
            "rootfs_size_mib": rootfs_plan["rootfs_size_mib"],
        },
        "state_uuid": resolved_uuid,
        "write_window_512b": [first, limit],
        "writable_mib": int(profile["storage"]["writable_length_bytes"]) // (1024 * 1024),
        "state_length_bytes": storage["state_length_bytes"],
        "ota_slot_b_offset_bytes": storage.get("ota_slot_b_offset_bytes"),
        "header_matches_committed": header_matches_committed,
        "provisioning": {
            "default": "base-only",
            "deployment_env": {
                "SPIRAL_DEVICE_CONF": str(conf_path),
                "SPIRAL_PROVISION_DIR": "<private-directory>",
                "SPIRAL_RELEASE_PUB": "<release_ed25519.der>",
            },
        },
        "generated_files": {
            "write_window_header": str(hdr_path),
            "device_conf": str(conf_path),
            "rootfs_builder_dir": str(rootfs_out),
        },
        "pipeline_steps": [
            {
                "step": "validate_port",
                "cmd": f"cargo run --locked -p spiral-cli -- port validate {safe_port.relative_to(repo)}",
            },
            {
                "step": "build_rootfs",
                "os_profile": rootfs_plan["profile_id"],
                "oci_cmd": f"sh {rootfs_out}/build-rootfs-oci.sh {safe_out}/rootfs-{rootfs_plan['profile_id']}.ext4 {sealed_mib}",
                "native_cmd": f"sh {rootfs_out}/build-rootfs-native.sh {safe_out}/rootfs-{rootfs_plan['profile_id']}.ext4 {sealed_mib}",
            },
            {
                "step": "fetch_upstream_patches",
                "cmd": (
                    f"python3 tools/fetch_upstream_patches.py --manifest {upstream_manifest.relative_to(repo)}"
                    if upstream_manifest.is_file()
                    else "none (no UPSTREAM-PATCHES.json)"
                ),
            },
            {
                "step": "build_verifiers",
                "cmd": "make -C verifiers CROSS_COMPILE=aarch64-linux-gnu-",
            },
            {
                "step": "build_drm_ui",
                "cmd": "make -C runtime/drm-ui CC=aarch64-linux-gnu-gcc",
            },
            {
                "step": "kernel_fragments",
                "fragments": config_fragments,
            },
            {
                "step": "seal_rootfs",
                "cmd": f"python3 tools/build_release.py seal-rootfs --rootfs <rootfs.ext4> --key <release_ed25519.pem> --out {safe_out}/sealed-root.img",
            },
            {
                "step": "encode_sparse",
                "tool": sparse_tool,
                "format": sparse_fmt,
            },
            {
                "step": "repack_boot",
                "tool": boot_tool,
                "boot_format": profile["boot"]["format"],
            },
        ],
    }
    plan_path = ensure_child_path(safe_out, "build-plan.json")
    plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    return plan


def seal_rootfs(rootfs_path: Path, priv_key_path: Path, out_path: Path) -> dict[str, Any]:
    """Stream-hash `rootfs_path` and append an SPGROOT1 4096-byte Ed25519 seal block.

    Seal block layout (4096 bytes — wire-compatible with verifiers/verify-sealed-root.c):
      [0..8)    b"SPGROOT1"
      [8..12)   uint32_be version (1)
      [12..16)  uint32_be payload_bytes
      [16..48)  raw 32-byte SHA-256 of payload
      [48..112) raw 64-byte Ed25519 signature over bytes [0..48)
      [112..4096) zero padding
    """
    safe_rootfs = sanitize_cli_path(rootfs_path, must_exist=True)
    safe_priv_key = sanitize_cli_path(priv_key_path, must_exist=True)
    safe_out = sanitize_cli_path(out_path)
    expected_size = safe_rootfs.stat().st_size
    if expected_size == 0 or expected_size % 4096 != 0 or expected_size > 0xFFFFFFFF:
        raise ValueError(f"Rootfs size must be a positive 4K-aligned uint32 (got {expected_size})")
    if safe_out.exists() and (safe_out.samefile(safe_rootfs) or safe_out.samefile(safe_priv_key)):
        raise ValueError("Sealed output must be distinct from its inputs")
    openssl = find_openssl()
    h = hashlib.sha256()
    size = 0
    safe_out.parent.mkdir(parents=True, exist_ok=True)
    with safe_rootfs.open("rb") as src, safe_out.open("wb") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            dst.write(chunk)
            size += len(chunk)

        if size != expected_size:
            raise ValueError("Rootfs size changed during sealing")

        digest = h.digest()
        signed_hdr = MAGIC_SPGROOT1 + struct.pack(">II", 1, size) + digest
        with tempfile.TemporaryDirectory() as td:
            msg_p = Path(td) / "hdr.bin"
            sig_p = Path(td) / "hdr.sig"
            key_copy = Path(td) / "sign.pem"
            msg_p.write_bytes(signed_hdr)
            key_copy.write_bytes(safe_priv_key.read_bytes())
            os.chmod(key_copy, 0o600)
            subprocess.run(
                [openssl, "pkeyutl", "-sign", "-rawin", "-inkey", str(key_copy), "-in", str(msg_p), "-out", str(sig_p)],
                check=True,
            )
            sig = sig_p.read_bytes()
        if len(sig) != 64:
            raise RuntimeError(f"Unexpected Ed25519 signature length: {len(sig)}")
        trailer = (signed_hdr + sig).ljust(SEAL_AREA_BYTES, b"\x00")
        dst.write(trailer)

    return {"payload_bytes": size, "sha256": digest.hex(), "sealed_bytes": size + SEAL_AREA_BYTES}


def verify_seal(sealed_path: Path, pub_der_path: Path) -> dict[str, Any]:
    safe_sealed = sanitize_cli_path(sealed_path, must_exist=True)
    safe_pub_der = sanitize_cli_path(pub_der_path, must_exist=True)
    openssl = find_openssl()
    total = safe_sealed.stat().st_size
    if total <= SEAL_AREA_BYTES or (total - SEAL_AREA_BYTES) % 4096 != 0:
        raise ValueError(f"Invalid sealed image size: {total}")
    payload_len = total - SEAL_AREA_BYTES

    h = hashlib.sha256()
    with safe_sealed.open("rb") as f:
        rem = payload_len
        while rem > 0:
            buf = f.read(min(1024 * 1024, rem))
            if not buf:
                raise EOFError("Truncated sealed image")
            h.update(buf)
            rem -= len(buf)
        trailer = f.read(SEAL_AREA_BYTES)

    if len(trailer) != SEAL_AREA_BYTES or trailer[:8] != MAGIC_SPGROOT1:
        raise ValueError("Missing or invalid SPGROOT1 magic")
    version, declared_len = struct.unpack(">II", trailer[8:16])
    if version != 1:
        raise ValueError(f"Unsupported SPGROOT1 version {version}")
    if declared_len != payload_len:
        raise ValueError(f"Declared payload length {declared_len} != actual {payload_len}")
    expected_digest = trailer[16:48]
    actual_digest = h.digest()
    if actual_digest != expected_digest:
        raise ValueError("SPGROOT1 SHA-256 mismatch (tampered payload)")

    sig = trailer[48:112]
    with tempfile.TemporaryDirectory() as td:
        msg_p = Path(td) / "hdr.bin"
        sig_p = Path(td) / "hdr.sig"
        pub_copy = Path(td) / "pub.der"
        msg_p.write_bytes(trailer[:48])
        sig_p.write_bytes(sig)
        pub_copy.write_bytes(safe_pub_der.read_bytes())
        r = subprocess.run(
            [
                openssl,
                "pkeyutl",
                "-verify",
                "-rawin",
                "-pubin",
                "-inkey",
                str(pub_copy),
                "-keyform",
                "DER",
                "-in",
                str(msg_p),
                "-sigfile",
                str(sig_p),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if r.returncode != 0:
            raise ValueError(f"SPGROOT1 Ed25519 signature verification failed: {r.stderr.strip()}")

    return {"payload_bytes": payload_len, "sha256": actual_digest.hex(), "verified": True}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SpiralGalaxy reproducible build & provisioning orchestrator")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_keys = sub.add_parser("init-keys", help="Generate offline Ed25519 keypair, release-pub.h, and state UUID")
    p_keys.add_argument("--out", type=Path, required=True)
    p_keys.add_argument("--force", action="store_true")

    p_plan = sub.add_parser("plan", help="Generate deterministic build plan, write-window header, and device.conf")
    p_plan.add_argument("--port", type=Path, required=True)
    p_plan.add_argument("--out", type=Path, required=True)
    p_plan.add_argument("--state-uuid", default=None)
    p_plan.add_argument(
        "--os",
        default="debian-12",
        help="Target Linux OS profile ID (debian-12, debian-13, ubuntu-24.04, alpine-3.21, fedora-41, arch-arm64) or JSON path",
    )

    p_seal = sub.add_parser("seal-rootfs", help="Append SPGROOT1 Ed25519 + SHA-256 trailer to raw rootfs")
    p_seal.add_argument("--rootfs", type=Path, required=True)
    p_seal.add_argument("--key", type=Path, required=True)
    p_seal.add_argument("--out", type=Path, required=True)

    p_ver = sub.add_parser("verify-seal", help="Verify SPGROOT1 sealed rootfs offline")
    p_ver.add_argument("--sealed", type=Path, required=True)
    p_ver.add_argument("--pub", type=Path, required=True)

    args = ap.parse_args(argv)
    if args.cmd == "init-keys":
        res = init_keys(args.out, force=args.force)
        print(f"KEYS_INITIALIZED uuid={res['state_uuid']} pub_sha256={res['public_der_sha256']}")
    elif args.cmd == "plan":
        res = build_plan(args.port.resolve(), args.out, state_uuid=args.state_uuid, os_profile=args.os)
        print(
            f"BUILD_PLAN_OK model={res['device_id']['model']} os={res['os_profile']['id']} "
            f"writable_mib={res['writable_mib']} header_match={res['header_matches_committed']}"
        )
    elif args.cmd == "seal-rootfs":
        res = seal_rootfs(args.rootfs, args.key, args.out)
        print(f"SEAL_ROOTFS_OK bytes={res['payload_bytes']} sha256={res['sha256']}")
    elif args.cmd == "verify-seal":
        res = verify_seal(args.sealed, args.pub)
        print(f"VERIFY_SEAL_OK bytes={res['payload_bytes']} sha256={res['sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
