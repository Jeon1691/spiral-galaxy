#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline preparation of per-device files for a SpiralGalaxy rootfs bundle."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import BinaryIO


# Mirrors verifiers/verify-{wifi,hostkey}-profile.c.
PROFILES = {"wifi": (b"SPGWIFI1", 130), "ssh-host": (b"SPGSSH01", 256)}
INPUTS = ("SPIRAL_DEVICE_CONF", "SPIRAL_PROVISION_DIR", "SPIRAL_RELEASE_PUB")


def local_path(path: Path) -> Path:
    """Mirror the host path guard for standalone bundles, rejecting links below trusted roots."""
    if ".." in path.parts:
        raise ValueError("Parent traversal is not allowed in provisioning paths")
    roots = [Path.cwd(), Path.home(), Path(tempfile.gettempdir())]
    extra = os.environ.get("SPIRAL_ALLOWED_ROOTS", "")
    roots.extend(Path(p.strip()) for p in extra.split(os.pathsep) if p.strip())
    absolute = path.absolute()
    # Compare canonical roots so platform aliases such as macOS /var still work.
    for root in roots:
        base = root.resolve()
        if base == base.parent:
            continue
        candidate = base / absolute.relative_to(root) if absolute.is_relative_to(root) else absolute
        if not candidate.is_relative_to(base):
            continue
        resolved = candidate.resolve()
        if resolved != candidate:
            raise ValueError("Symlinks are not allowed in provisioning paths")
        return resolved
    raise ValueError("Path outside work, home, temporary or SPIRAL_ALLOWED_ROOTS directories")


def open_regular(path: Path) -> BinaryIO:
    path = local_path(path)
    if not path.is_file():
        raise ValueError(f"{path.name} must be a regular file")
    return open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW))


def read_private(path: Path, limit: int) -> bytes:
    with open_regular(path) as file:
        info = os.fstat(file.fileno())
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError(f"{path.name} must be a regular file with mode 0600")
        data = file.read(limit + 1)
        if not 0 < len(data) <= limit:
            raise ValueError(f"Invalid {path.name} size")
        return data


def write_private(path: Path, data: bytes) -> None:
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
        file.write(data)


def check_payload(name: str, payload: bytes) -> None:
    if name == "wifi":
        if not re.fullmatch(rb"(?:[0-9a-f]{2}){1,32}\n[0-9a-f]{64}\n", payload):
            raise ValueError("Expected a hexadecimal SSID and PSK on two lines")
    else:
        with tempfile.TemporaryDirectory() as td:
            key = Path(td) / "hostkey"
            write_private(key, payload)
            result = subprocess.run(["dropbearkey", "-y", "-f", key], capture_output=True)
            if result.returncode or not re.search(rb"^ssh-ed25519 ", result.stdout, re.MULTILINE):
                raise ValueError("Expected a Dropbear Ed25519 host key")


def openssl_header(header: bytes, key: Path, signature: bytes | None = None) -> bytes:
    openssl = shutil.which("/opt/homebrew/opt/openssl@3/bin/openssl") or shutil.which("openssl")
    if not openssl:
        raise ValueError("OpenSSL is required for profile signing and verification")
    with open_regular(key) as key_file, tempfile.TemporaryDirectory() as td:
        # Ed25519 needs a seekable message. Only fixed filenames reach pkeyutl.
        (Path(td) / "header").write_bytes(header)
        cmd = [Path(openssl).resolve(), "pkeyutl", "-rawin", "-inkey", "/dev/stdin", "-in", "header"]
        if signature is None:
            cmd += ["-sign"]
        else:
            (Path(td) / "sig").write_bytes(signature)
            cmd += ["-verify", "-pubin", "-keyform", "DER", "-sigfile", "sig"]
        result = subprocess.run(cmd, cwd=td, stdin=key_file, capture_output=True)
        if result.returncode or (signature is None and len(result.stdout) != 64):
            raise ValueError("Profile signing or verification failed")
        return result.stdout


def sign_profiles(source: Path, out: Path, key: Path, generation: int) -> None:
    if not 1 <= generation <= 999999999:
        raise ValueError("Generation must be in 1..999999999")
    out = local_path(out)
    signed = {}
    for name, (magic, limit) in PROFILES.items():
        payload = read_private(source / name, limit)
        check_payload(name, payload)
        header = magic + struct.pack(">II", generation, len(payload)) + hashlib.sha256(payload).digest()
        signed[name] = header + openssl_header(header, key) + payload
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, blob in signed.items():
        write_private(out / (name + ".signed"), blob)


def verified_profiles(source: Path, pub: Path) -> dict[str, bytes]:
    generations = set()
    files = {}
    for name, (magic, limit) in PROFILES.items():
        filename = name + ".signed"
        blob = read_private(source / filename, 112 + limit)
        if len(blob) <= 112 or blob[:8] != magic:
            raise ValueError(f"Invalid {filename} header")
        generation, length = struct.unpack(">II", blob[8:16])
        payload = blob[112:]
        if not 1 <= generation <= 999999999 or length != len(payload):
            raise ValueError(f"Invalid {filename} generation or payload size")
        openssl_header(blob[:48], pub, blob[48:112])
        if hashlib.sha256(payload).digest() != blob[16:48]:
            raise ValueError(f"Invalid {filename} payload digest")
        check_payload(name, payload)
        generations.add(generation)
        files[filename] = blob
    if len(generations) != 1:
        raise ValueError("Wi-Fi and host key generations differ")
    return files


def device_settings(conf: Path) -> dict[str, str]:
    # Parse the generated config as data, never source it on the build host.
    values = {}
    with open_regular(conf) as file:
        lines = file.read().decode("utf-8").splitlines()
    for line in lines:
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"SPIRAL_([A-Z0-9_]+)='([^']*)'", line)
        if not match or match[1] in values:
            raise ValueError("Malformed or duplicate device setting")
        values[match[1]] = match[2]
    return values


def persistence_plan(conf: Path, size_mib: int) -> bytes:
    values = device_settings(conf)

    def number(name: str) -> int:
        value = values.get(name, "")
        if not re.fullmatch(r"[1-9]\d{0,19}", value, re.ASCII):
            raise ValueError(f"Missing or invalid SPIRAL_{name}")
        return int(value)

    model = values.get("DEVICE_MODEL", "")
    state_uuid = values.get("STATE_UUID", "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", model):
        raise ValueError("Invalid device model")
    parsed = uuid.UUID(state_uuid)
    if str(parsed) != state_uuid or not parsed.int:
        raise ValueError("Expected a canonical, nonzero state UUID")
    offset, length = number("STATE_OFFSET"), number("STATE_LENGTH")
    root_limit = number("ROOT_SIZELIMIT")
    if root_limit != size_mib * 1024 * 1024 + 4096:
        raise ValueError("Image size does not match the device rootfs extent")
    if (offset < root_limit or offset % 4096 or length % 4096
            or number("STATE_SECTORS_512B") * 512 != length
            or offset + length > number("PART_SIZE_512B") * 512):
        raise ValueError("Invalid persistent state geometry")
    if "OTA_SLOT_B_OFFSET" in values and offset + length > number("OTA_SLOT_B_OFFSET"):
        raise ValueError("Persistent state overlaps OTA slot B")
    plan = f"SPIRAL_STATE_V1 MODEL={model} OFFSET={offset} LENGTH={length} UUID={state_uuid}\n"
    if len(plan) > 180:
        raise ValueError("Persistence plan exceeds the runtime read limit")
    return plan.encode("ascii")


def check_dnf_release(root: Path, distro: str, version: str) -> None:
    root = local_path(root)
    release = root / "etc/os-release"
    if release.is_symlink() or not release.exists():
        release = root / "usr/lib/os-release"
    if not release.resolve().is_relative_to(root.resolve()) or not release.is_file():
        raise ValueError("No os-release in DNF rootfs")
    fields = {}
    for line in release.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        fields[key] = value.strip("\"'")
    actual = fields.get("VERSION_ID", "")
    if fields.get("ID") != distro or not re.fullmatch(re.escape(version) + r"(?:\.\d+)*", actual, re.ASCII):
        raise ValueError(f"DNF rootfs does not match {distro} {version}")


def prepare(root: Path, size_mib: int) -> str:
    root = local_path(root)
    dest = root / "etc/spiral"
    if (root / "etc").is_symlink() or dest.is_symlink():
        raise ValueError("Expected a regular rootfs configuration directory")
    for name in ("wifi.signed", "ssh-host.signed", "persistence.plan"):
        if (dest / name).is_symlink() or (dest / name).exists():
            raise ValueError(f"Refusing to reuse existing {name} in the base tree")
    if not any(key in os.environ for key in INPUTS):
        return "base"
    if not all(os.environ.get(key) for key in INPUTS):
        raise ValueError("Provisioning requires " + ", ".join(INPUTS))
    conf, source, pub = (Path(os.environ[key]) for key in INPUTS)
    plan = persistence_plan(conf, size_mib)
    files = verified_profiles(source, pub)
    files["persistence.plan"] = plan
    if os.geteuid() != 0:
        raise ValueError("Provisioning requires UID 0 in the image builder or fakeroot")
    dest.mkdir(mode=0o755, exist_ok=True)
    for name, blob in files.items():
        path = dest / name
        write_private(path, blob)
        info = path.lstat()
        if info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError(f"Expected root-owned {name} with mode 0600")
    return "provisioned"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sign = sub.add_parser("sign", help="Sign a private pair of per-device profiles offline")
    sign.add_argument("--input-dir", type=Path, required=True)
    sign.add_argument("--out", type=Path, required=True)
    sign.add_argument("--key", type=Path, required=True)
    sign.add_argument("--generation", type=int, required=True)
    stage = sub.add_parser("prepare", help="Stage verified profiles in a fresh rootfs")
    stage.add_argument("root", type=Path)
    stage.add_argument("size_mib", type=int)
    stage.add_argument("--dnf-release", nargs=2, metavar=("ID", "VERSION"))
    args = parser.parse_args()
    try:
        if args.command == "sign":
            sign_profiles(args.input_dir, args.out, args.key, args.generation)
            print(f"SPIRAL_PROFILES_SIGNED generation={args.generation}")
        else:
            if args.dnf_release:
                check_dnf_release(args.root, *args.dnf_release)
            print(prepare(args.root, args.size_mib))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Profile preparation failed: {exc}\n")


if __name__ == "__main__":
    main()
