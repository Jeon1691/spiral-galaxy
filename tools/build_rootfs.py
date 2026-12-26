#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Declarative multi-OS / multi-distro ARM64 rootfs builder for SpiralGalaxy.

Eliminates any Debian 12 hardcoding by generating reproducible ARM64 ext4 rootfs
build scripts and SpiralGalaxy metadata (`/etc/spiral-root-version`,
`/etc/spiral/os-profile.conf`, `/usr/share/spiral/health/health.txt`) from
declarative OS profiles in `profiles/os/*.json` (Debian 12/13/sid, Ubuntu 24.04+,
Alpine 3.21 musl, Fedora 41, Arch Linux ARM, or custom ARM64 tarballs/OCI images).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = REPO_ROOT / "profiles" / "os"
MAX_MIB = 0xFFFFFFFF // (1024 * 1024)  # SPGROOT1 uses a uint32 payload length.

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9._:+/-]{1,64}$")
OCI_RE = re.compile(r"^[A-Za-z0-9._:/@-]{3,160}$")
URL_RE = re.compile(r"^https?://[A-Za-z0-9._:/%+-]{3,200}$")
MARKER_RE = re.compile(r"^(spiral-rootfs-v2|spiral-linux-storage-v2|spiral-[a-z0-9][a-z0-9._-]{1,31}-storage-v[12])$")
ALLOWED_LIBC = {"glibc-multiarch", "glibc", "musl"}
ALLOWED_PKG_MGR = {"apt", "apk", "dnf", "zypper", "pacman", "xbps", "portage", "nix", "custom"}
ALLOWED_NATIVE_METHODS = {
    "debootstrap",
    "apk-minirootfs",
    "dnf-installroot",
    "zypper-root",
    "xbps-install",
    "tarball",
}
ALLOWED_ARCH = {"arm64", "aarch64"}


def list_builtin_profiles(profiles_dir: Path = PROFILES_DIR) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not profiles_dir.is_dir():
        return out
    for p in sorted(profiles_dir.glob("*.json")):
        if p.name.endswith(".example.json"):
            continue
        raw = json.loads(p.read_text(encoding="utf-8"))
        validated = validate_os_profile(raw)
        validated["profile_path"] = str(p)
        out.append(validated)
    return out


def resolve_os_profile(os_ref: str, profiles_dir: Path = PROFILES_DIR) -> Path:
    """Resolve a built-in profile ID (e.g. `debian-13`, `alpine-3.21`) or JSON file path."""
    if not os_ref or "\x00" in os_ref:
        raise ValueError("Empty or invalid OS profile reference")
    if ID_RE.fullmatch(os_ref):
        cand = ensure_child_path(profiles_dir, f"{os_ref}.json")
        if cand.is_file():
            return cand
    path = sanitize_cli_path(Path(os_ref), must_exist=True)
    if not path.is_file():
        raise FileNotFoundError(f"OS profile not found: {os_ref}")
    return path


def validate_os_profile(spec: dict[str, Any]) -> dict[str, Any]:
    if spec.get("schema") != 1:
        raise ValueError(f"Unsupported OS profile schema: {spec.get('schema')!r}")

    pid = str(spec.get("id", ""))
    distro_id = str(spec.get("distro_id", ""))
    version_id = str(spec.get("version_id", ""))
    codename = str(spec.get("codename", ""))
    arch = str(spec.get("arch", ""))
    libc = str(spec.get("libc", ""))
    pkg_mgr = str(spec.get("package_manager", ""))
    marker = str(spec.get("root_version_marker", ""))
    name = str(spec.get("name", ""))
    size_mib = int(spec.get("recommended_rootfs_mib", 768))
    ssh_pam = bool(spec.get("ssh_supports_pam", libc != "musl"))

    if not ID_RE.fullmatch(pid):
        raise ValueError(f"Invalid OS profile id: {pid!r}")
    if not ID_RE.fullmatch(distro_id):
        raise ValueError(f"Invalid distro_id: {distro_id!r}")
    if not TOKEN_RE.fullmatch(version_id) or not TOKEN_RE.fullmatch(codename):
        raise ValueError(f"Invalid version_id/codename: {version_id!r}/{codename!r}")
    if arch not in ALLOWED_ARCH:
        raise ValueError(f"Unsupported arch {arch!r}; expected {sorted(ALLOWED_ARCH)}")
    if libc not in ALLOWED_LIBC:
        raise ValueError(f"Unsupported libc {libc!r}; expected {sorted(ALLOWED_LIBC)}")
    if pkg_mgr not in ALLOWED_PKG_MGR:
        raise ValueError(f"Unsupported package_manager {pkg_mgr!r}; expected {sorted(ALLOWED_PKG_MGR)}")
    if not MARKER_RE.fullmatch(marker):
        raise ValueError(f"Invalid root_version_marker: {marker!r}")
    if not name or len(name) > 96 or any(ch in name for ch in ("\n", "\r", "'", '"', "`", "$")):
        raise ValueError(f"Invalid profile name: {name!r}")
    if not (64 <= size_mib <= MAX_MIB):
        raise ValueError(f"recommended_rootfs_mib out of range [64..{MAX_MIB}]: {size_mib}")

    return {
        "schema": 1,
        "id": pid,
        "name": name,
        "distro_id": distro_id,
        "version_id": version_id,
        "codename": codename,
        "arch": arch,
        "libc": libc,
        "package_manager": pkg_mgr,
        "root_version_marker": marker,
        "recommended_rootfs_mib": size_mib,
        "ssh_supports_pam": ssh_pam,
        "bootstrap": _validate_bootstrap(spec.get("bootstrap")),
    }


def _validate_bootstrap(bs: object) -> dict[str, Any]:
    if not isinstance(bs, dict):
        raise ValueError("Missing bootstrap object")
    oci_image = str(bs.get("oci_image", ""))
    native_method = str(bs.get("native_method", ""))
    mirror = str(bs.get("mirror", ""))
    packages = bs.get("packages", [])

    if not OCI_RE.fullmatch(oci_image):
        raise ValueError(f"Invalid bootstrap.oci_image: {oci_image!r}")
    if native_method not in ALLOWED_NATIVE_METHODS:
        raise ValueError(f"Unsupported bootstrap.native_method: {native_method!r}")
    if not URL_RE.fullmatch(mirror):
        raise ValueError(f"Invalid bootstrap.mirror URL: {mirror!r}")
    if not isinstance(packages, list):
        raise ValueError("bootstrap.packages must be a list")
    clean_pkgs: list[str] = []
    for pkg in packages:
        sp = str(pkg)
        if not TOKEN_RE.fullmatch(sp):
            raise ValueError(f"Invalid package name: {sp!r}")
        clean_pkgs.append(sp)

    return {
        "oci_image": oci_image,
        "native_method": native_method,
        "mirror": mirror,
        "packages": clean_pkgs,
    }


def _render_os_profile_conf(cfg: dict[str, Any]) -> str:
    return (
        "# Generated by tools/build_rootfs.py — SpiralGalaxy rootfs OS metadata\n"
        f"SPIRAL_OS_PROFILE='{cfg['id']}'\n"
        f"SPIRAL_OS_ID='{cfg['distro_id']}'\n"
        f"SPIRAL_OS_VERSION='{cfg['version_id']}'\n"
        f"SPIRAL_OS_CODENAME='{cfg['codename']}'\n"
        f"SPIRAL_OS_LIBC='{cfg['libc']}'\n"
        f"SPIRAL_OS_PKG_MANAGER='{cfg['package_manager']}'\n"
        f"SPIRAL_OS_SSH_PAM='{'yes' if cfg['ssh_supports_pam'] else 'no'}'\n"
    )


def _pkg_install_snippet(cfg: dict[str, Any]) -> str:
    pm = cfg["package_manager"]
    pkgs = " ".join(cfg["bootstrap"]["packages"])
    if not pkgs:
        return "true"
    if pm == "apt":
        return (
            "export DEBIAN_FRONTEND=noninteractive; "
            "apt-get update -qq && "
            f"apt-get install -y --no-install-recommends {pkgs} && "
            "rm -rf /var/lib/apt/lists/*"
        )
    if pm == "apk":
        return f"apk update && apk add --no-cache {pkgs}"
    if pm == "dnf":
        return (
            "if command -v microdnf >/dev/null 2>&1; then "
            f"microdnf -y install --nodocs --setopt=install_weak_deps=0 {pkgs} && microdnf clean all; "
            "else "
            f"dnf -y install --setopt=install_weak_deps=False {pkgs} && dnf clean all; "
            "fi"
        )
    if pm == "zypper":
        return f"zypper --non-interactive --no-gpg-checks install --no-recommends {pkgs} && zypper clean --all"
    if pm == "pacman":
        return f"pacman -Sy --noconfirm {pkgs} && pacman -Scc --noconfirm"
    if pm == "xbps":
        return f"xbps-install -Suy {pkgs} && xbps-remove -O"
    if pm in ("portage", "nix"):
        return "true"
    return "true"


SIZE_CHECK = f"""case "$SIZE_MIB" in
    ''|0*|*[!0-9]*) echo "Invalid rootfs size" >&2; exit 64 ;;
esac
[ "$SIZE_MIB" -ge 64 ] && [ "$SIZE_MIB" -le {MAX_MIB} ] || {{
    echo "Rootfs size must be between 64 and {MAX_MIB} MiB" >&2; exit 64
}}"""


def _render_prepare_tree_script(cfg: dict[str, Any], *, size_mib: int, legacy_marker: bool = False) -> str:
    marker = "spiral-debian12-storage-v1" if legacy_marker else cfg["root_version_marker"]
    health_token = "SPIRAL_DEBIAN_OK" if marker == "spiral-debian12-storage-v1" else "SPIRAL_ROOTFS_OK"
    os_conf = _render_os_profile_conf(cfg).rstrip("\n")
    release = ""
    if cfg["bootstrap"]["native_method"] == "dnf-installroot" or cfg["package_manager"] == "dnf":
        release = f" --dnf-release {cfg['distro_id']} {cfg['version_id']}"
    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Inject SpiralGalaxy rootfs metadata into an extracted ARM64 rootfs directory
# for profile: {cfg['id']} ({cfg['name']}).
set -eu
# Health files must remain traversable by UID 10001 even on a private build host.
umask 022

ROOTFS_DIR="${{1:?Usage: $0 <extracted-rootfs-dir>}}"
SIZE_MIB="${{2:-{size_mib}}}"
{SIZE_CHECK}
[ -d "$ROOTFS_DIR/etc" ] || {{ echo "Not a valid rootfs directory: $ROOTFS_DIR" >&2; exit 1; }}
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
stage=$(python3 "$SCRIPT_DIR/provision_rootfs.py" prepare "$ROOTFS_DIR" "$SIZE_MIB"{release})

mkdir -p "$ROOTFS_DIR/etc/spiral" "$ROOTFS_DIR/etc/spiral/autostart.d" \\
         "$ROOTFS_DIR/usr/share/spiral/health" "$ROOTFS_DIR/usr/local/sbin" "$ROOTFS_DIR/usr/local/bin"

printf '%s\\n' '{marker}' > "$ROOTFS_DIR/etc/spiral-root-version"
chmod 644 "$ROOTFS_DIR/etc/spiral-root-version"

cat > "$ROOTFS_DIR/etc/spiral/os-profile.conf" <<'EOF'
{os_conf}
EOF
chmod 644 "$ROOTFS_DIR/etc/spiral/os-profile.conf"

printf '%s\\n' '{health_token}' > "$ROOTFS_DIR/usr/share/spiral/health/health.txt"
chmod 444 "$ROOTFS_DIR/usr/share/spiral/health/health.txt"

echo "SPIRAL_ROOTFS_TREE_PREPARED profile={cfg['id']} marker={marker} health={health_token} stage=$stage"
"""


def _pack_rootfs(cfg: dict[str, Any], method: str) -> str:
    return f"""sh "$SCRIPT_DIR/prepare-rootfs-tree.sh" "$WORK/root" "$SIZE_MIB"
echo "=== Packing ${{SIZE_MIB}} MiB 4K ext4 image -> $OUT_IMG ==="
umask 077
if [ -e "$OUT_IMG" ] || [ -L "$OUT_IMG" ]; then
    echo "Refusing to overwrite an existing image" >&2; exit 1
fi
(
    tmp_img=$(mktemp "${{OUT_IMG}}.tmp.XXXXXX")
    trap 'rm -f -- "$tmp_img"' EXIT
    trap 'exit 1' HUP INT TERM
    truncate -s "${{SIZE_MIB}}M" "$tmp_img"
    mkfs.ext4 -q -F -b 4096 -L "spiral-{cfg['distro_id']}" -d "$WORK/root" "$tmp_img"
    # Publish atomically on the same filesystem, even if another build finished first.
    python3 -c 'import os, sys; os.link(*sys.argv[1:])' "$tmp_img" "$OUT_IMG"
)
echo "SPIRAL_{method}_ROOTFS_BUILT profile={cfg['id']} image=$OUT_IMG size_mib=$SIZE_MIB"
"""


def _render_oci_build_script(cfg: dict[str, Any], *, size_mib: int) -> str:
    oci_img = cfg["bootstrap"]["oci_image"]
    install_cmd = _pkg_install_snippet(cfg)
    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Build a reproducible 4K-block ext4 ARM64 rootfs image for {cfg['name']}
# using an OCI runtime (podman or docker, --platform linux/arm64) without root loop mounts.
set -eu
umask 022

OUT_IMG="${{1:-./rootfs-{cfg['id']}.ext4}}"
SIZE_MIB="${{2:-{size_mib}}}"
{SIZE_CHECK}
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
CTR_BIN="${{SPIRAL_OCI_BIN:-}}"
if [ -z "$CTR_BIN" ]; then
    if command -v podman >/dev/null 2>&1; then
        CTR_BIN=podman
    elif command -v docker >/dev/null 2>&1; then
        CTR_BIN=docker
    else
        echo "Neither podman nor docker found in PATH." >&2
        exit 1
    fi
fi

WORK=$(mktemp -d)
CNAME="spiral-rootfs-{cfg['id']}-$$"
cleanup() {{
    "$CTR_BIN" rm -f "$CNAME" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}}
trap cleanup EXIT

echo "=== Extracting ARM64 {cfg['id']} from {oci_img} via $CTR_BIN ==="
NET_ARG=""
[ "$(basename "$CTR_BIN")" = "podman" ] && NET_ARG="--network host"
# shellcheck disable=SC2086
"$CTR_BIN" run --name "$CNAME" --platform linux/arm64 $NET_ARG "{oci_img}" \\
    /bin/sh -c '{install_cmd}'

mkdir -p "$WORK/root"
"$CTR_BIN" export -o "$WORK/rootfs.tar" "$CNAME"
tar -C "$WORK/root" -xf "$WORK/rootfs.tar"
rm -f "$WORK/rootfs.tar"
# Remove container-only marker files
rm -f "$WORK/root/.dockerenv" "$WORK/root/run/.containerenv"

{_pack_rootfs(cfg, "OCI")}"""


def _render_native_build_script(cfg: dict[str, Any], *, size_mib: int) -> str:
    method = cfg["bootstrap"]["native_method"]
    mirror = cfg["bootstrap"]["mirror"]
    codename = cfg["codename"]
    pkgs_csv = ",".join(cfg["bootstrap"]["packages"])
    pkgs_sp = " ".join(cfg["bootstrap"]["packages"])

    if method == "debootstrap":
        bootstrap_block = f"""command -v debootstrap >/dev/null 2>&1 || {{ echo "debootstrap not installed" >&2; exit 1; }}
debootstrap --arch=arm64 --variant=minbase --include="{pkgs_csv}" \\
    "{codename}" "$WORK/root" "{mirror}" """
    elif method == "apk-minirootfs":
        bootstrap_block = f"""MINI_URL="${{ALPINE_MINIROOTFS_URL:-{mirror}/releases/aarch64/alpine-minirootfs-{cfg['version_id']}.0-aarch64.tar.gz}}"
curl -fsSL "$MINI_URL" -o "$WORK/minirootfs.tar.gz"
tar -C "$WORK/root" -xzf "$WORK/minirootfs.tar.gz"
cp -f /etc/resolv.conf "$WORK/root/etc/resolv.conf" 2>/dev/null || true
chroot "$WORK/root" /sbin/apk update
chroot "$WORK/root" /sbin/apk add --no-cache {pkgs_sp}"""
    elif method == "dnf-installroot":
        repo = "spiral-" + cfg["distro_id"]
        bootstrap_block = f"""command -v dnf >/dev/null 2>&1 || {{ echo "dnf not installed" >&2; exit 1; }}
set --
if [ -n "${{SPIRAL_DNF_GPGKEY:-}}" ]; then
    set -- "--setopt={repo}.gpgkey=file://$SPIRAL_DNF_GPGKEY"
fi
dnf -y --releasever="{cfg['version_id']}" --forcearch=aarch64 \\
    --repofrompath="{repo},{mirror}" --repo="{repo}" --setopt={repo}.gpgcheck=1 "$@" \\
    --installroot="$WORK/root" --setopt=install_weak_deps=False \\
    install {pkgs_sp}
dnf -y --installroot="$WORK/root" clean all"""
    elif method == "zypper-root":
        bootstrap_block = f"""command -v zypper >/dev/null 2>&1 || {{ echo "zypper not installed" >&2; exit 1; }}
zypper --root "$WORK/root" --non-interactive ar -f "{mirror}" oss
zypper --root "$WORK/root" --non-interactive --gpg-auto-import-keys install --no-recommends {pkgs_sp}
zypper --root "$WORK/root" clean --all"""
    elif method == "xbps-install":
        bootstrap_block = f"""command -v xbps-install >/dev/null 2>&1 || {{ echo "xbps-install not installed" >&2; exit 1; }}
XBPS_ARCH=aarch64 xbps-install -S -y -R "{mirror}" -r "$WORK/root" base-minimal {pkgs_sp}"""
    else:
        bootstrap_block = f"""TARBALL="${{SPIRAL_ROOTFS_TARBALL:-}}"
if [ -n "$TARBALL" ]; then
    tar -C "$WORK/root" -xf "$TARBALL"
else
    curl -fsSL "{mirror}" -o "$WORK/rootfs.tar.gz"
    tar -C "$WORK/root" -xzf "$WORK/rootfs.tar.gz"
fi"""

    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Native Linux bootstrapper ({method}) for {cfg['name']}.
set -eu
umask 022

OUT_IMG="${{1:-./rootfs-{cfg['id']}.ext4}}"
SIZE_MIB="${{2:-{size_mib}}}"
{SIZE_CHECK}
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

WORK=$(mktemp -d)
cleanup() {{ rm -rf "$WORK"; }}
trap cleanup EXIT
mkdir -p "$WORK/root"

echo "=== Bootstrapping {cfg['name']} via {method} ==="
{bootstrap_block}

{_pack_rootfs(cfg, "NATIVE")}"""


def generate_rootfs_bundle(
    os_ref: str,
    out_dir: Path,
    *,
    size_mib: int | None = None,
    legacy_marker: bool = False,
    profiles_dir: Path = PROFILES_DIR,
) -> dict[str, Any]:
    prof_path = resolve_os_profile(os_ref, profiles_dir=profiles_dir)
    raw = json.loads(prof_path.read_text(encoding="utf-8"))
    cfg = validate_os_profile(raw)
    final_size = size_mib if size_mib is not None else cfg["recommended_rootfs_mib"]
    if not (64 <= final_size <= MAX_MIB):
        raise ValueError(f"size_mib out of range [64..{MAX_MIB}]: {final_size}")

    safe_out = sanitize_cli_path(out_dir)
    safe_out.mkdir(parents=True, exist_ok=True)

    marker = "spiral-debian12-storage-v1" if legacy_marker else cfg["root_version_marker"]
    health_token = "SPIRAL_DEBIAN_OK" if marker == "spiral-debian12-storage-v1" else "SPIRAL_ROOTFS_OK"

    written: list[str] = []

    def emit(name: str, content: str, *, executable: bool = False) -> None:
        p = ensure_child_path(safe_out, name)
        p.write_text(content, encoding="utf-8")
        if executable:
            p.chmod(0o755)
        written.append(str(p))

    emit("os-profile.conf", _render_os_profile_conf(cfg))
    emit("spiral-root-version", marker + "\n")
    emit("health.txt", health_token + "\n")
    emit("provision_rootfs.py", (PROFILES_DIR / "provision_rootfs.py").read_text(encoding="utf-8"))
    emit("prepare-rootfs-tree.sh", _render_prepare_tree_script(cfg, size_mib=final_size, legacy_marker=legacy_marker), executable=True)
    emit("build-rootfs-oci.sh", _render_oci_build_script(cfg, size_mib=final_size), executable=True)
    emit("build-rootfs-native.sh", _render_native_build_script(cfg, size_mib=final_size), executable=True)

    manifest = {
        "schema": 1,
        "profile_id": cfg["id"],
        "name": cfg["name"],
        "distro_id": cfg["distro_id"],
        "version_id": cfg["version_id"],
        "libc": cfg["libc"],
        "package_manager": cfg["package_manager"],
        "root_version_marker": marker,
        "health_token": health_token,
        "rootfs_size_mib": final_size,
        "oci_image": cfg["bootstrap"]["oci_image"],
        "native_method": cfg["bootstrap"]["native_method"],
        "files": written,
    }
    emit("rootfs-plan.json", json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SpiralGalaxy multi-OS / multi-distro ARM64 rootfs builder")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List built-in ARM64 OS profiles under profiles/os/")

    p_gen = sub.add_parser("generate", help="Generate rootfs build scripts & metadata for an OS profile")
    p_gen.add_argument("--os", required=True, help="Built-in OS profile ID (e.g. debian-13, ubuntu-24.04, alpine-3.21, fedora-41, arch-arm64) or path to JSON profile")
    p_gen.add_argument("--out", type=Path, required=True, help="Output directory for generated build bundle")
    p_gen.add_argument("--size-mib", type=int, default=None, help="Override ext4 rootfs image size in MiB (default: profile recommended_rootfs_mib)")
    p_gen.add_argument("--legacy-marker", action="store_true", help="Emit legacy spiral-debian12-storage-v1 marker for older initramfs compatibility")

    args = ap.parse_args(argv)
    if args.cmd == "list":
        for prof in list_builtin_profiles():
            print(
                f"{prof['id']:14s}  {prof['libc']:16s}  {prof['package_manager']:7s}  "
                f"{prof['root_version_marker']:28s}  {prof['name']}"
            )
    else:
        res = generate_rootfs_bundle(
            args.os,
            args.out,
            size_mib=args.size_mib,
            legacy_marker=args.legacy_marker,
        )
        print(
            f"ROOTFS_BUNDLE_OK profile={res['profile_id']} libc={res['libc']} "
            f"pkg={res['package_manager']} marker={res['root_version_marker']} size_mib={res['rootfs_size_mib']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
