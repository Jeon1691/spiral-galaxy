# SpiralGalaxy Multi-OS / Multi-Distro ARM64 Rootfs Guide

SpiralGalaxy is **not locked to Debian 12 (`bookworm`)**. Its mainline/GKI kernels, SCSI/UFS write-window guard, Ed25519 `SPGROOT1` rootfs verifier, bounded ext4 + OverlayFS persistence, atomic A/B OTA state machine, and shared initramfs runtime (`runtime/initramfs-common/`) are **distribution- and libc-agnostic**.

The generator supplies **20 built-in ARM64 Linux recipes across 8 package managers** — **Debian (`12`, `13`, `sid`)**, **Devuan `5`**, **Ubuntu (`22.04`, `24.04`, `24.10`)**, **Alpine Linux (`3.20`, `3.21`, `edge`, `musl`)**, **Fedora `41`**, **Rocky Linux `9`**, **AlmaLinux `9`**, **openSUSE (`Tumbleweed`, `Leap 15.6`)**, **Arch Linux ARM**, **Void Linux (`glibc` & `musl`)**, **Gentoo Stage3**, **NixOS**, or any custom ARM64 tarball/OCI image. CI checks recipe generation and shell syntax for all 20. Section 4 records component checks for five extracted userlands on one handset. Each OS and port pairing still needs its own image build and boot evidence.

---

## 1. How Distribution-Agnostic Boot Works

| Boot Layer | Multi-OS Mechanism | Legacy Debian 12 Compatibility |
|---|---|---|
| **Root Version Marker** (`spiral-validate-disk-profile`) | Accepts `spiral-rootfs-v2`, `spiral-linux-storage-v2`, or `spiral-<distro>-storage-v[12]` | Still accepts `spiral-debian12-storage-v1` |
| **OS Detection & Telemetry** (`rootfs-helpers.sh`) | Bounded, non-executing parse of `/etc/os-release` (fallback `/etc/spiral/os-profile.conf`) → publishes `/run/spiral-diag/{os-release,os-label,os-token}` | Automatically detects `debian:12` (`DEBIAN 12 ARM64`) |
| **Package DB Integrity** (`spiral_check_pkg_db`) | Auto-dispatches `dpkg --audit` + `apt` (Debian/Devuan/Ubuntu), `apk info` (Alpine), `rpm -qa` (Fedora/Rocky/Alma/openSUSE), `pacman -Q` (Arch), `xbps-query` (Void), `/var/db/pkg` (Gentoo Portage), `/nix/store` (NixOS), or POSIX `/bin/sh` check (custom) | Runs `apt --version` + `dpkg --audit` |
| **8 GiB Ext4 Auto-Expansion** (`spiral_exec_e2fsprog`) | Auto-locates `dumpe2fs`/`e2fsck`/`resize2fs` in `/sbin` or `/usr/sbin` and runs via the rootfs's own dynamic linker: `glibc-multiarch` (`/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1`), **`musl` (`/lib/ld-musl-aarch64.so.1`)**, or `glibc` (`/lib64` / `/lib`) | Uses `/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1` |
| **Health & A/B OTA Gate** (`spiral-loopback-profile`, `spiral-ota-confirm`, `spiral-drm-ui`) | Accepts both `SPIRAL_ROOTFS_OK` and `SPIRAL_DEBIAN_OK`; `spiral-drm-ui` dynamically renders `/run/spiral-diag/os-label` | Zero breaking changes for deployed `SPIRAL_DEBIAN_OK` phones |
| **Server Bring-Up & SSH** (`spiral-linux-server` / `spiral-debian-server`) | Distro-conditional cache permissions, `busybox wget`/BusyBox `date` clock-sync fallback (no `curl`/GNU `date` required), OpenSSH `UsePAM` auto-probe (omits `UsePAM no` on Alpine `musl` OpenSSH), `/var/empty` + `/run/sshd`, and optional Dropbear fallback | Identical `:2223` OpenSSH & `/etc/spiral/autostart.d/*` UX |

---

## 2. Built-In Declarative Profiles (`profiles/os/`)

List all built-in ARM64 OS profiles:
```bash
python3 tools/build_rootfs.py list
```

| Profile ID | OS / Version | libc | Package Manager | OCI Source | Native Bootstrapper |
|---|---|---|---|---|---|
| `debian-12` / `debian-13` / `debian-sid` | Debian 12 (`bookworm`), 13 (`trixie`), `sid` | `glibc-multiarch` | `apt` / `dpkg` | `debian:{12,13,sid}-slim` | `debootstrap` |
| `devuan-5` | Devuan 5 (`daedalus`, systemd-free) | `glibc-multiarch` | `apt` / `dpkg` | `dyne/devuan:daedalus` | `debootstrap` |
| `ubuntu-22.04` / `24.04` / `24.10` | Ubuntu `jammy`, `noble`, `oracular` | `glibc-multiarch` | `apt` / `dpkg` | `ubuntu:{22.04,24.04,24.10}` | `debootstrap` |
| `alpine-3.20` / `3.21` / `edge` | Alpine Linux `3.20`, `3.21`, `edge` | `musl` | `apk` | `alpine:{3.20,3.21,edge}` | `apk-minirootfs` |
| `fedora-41` / `rocky-9` / `alma-9` | Fedora 41, Rocky Linux 9, AlmaLinux 9 | `glibc` | `dnf` / `microdnf` | `fedora:41`, `{rockylinux,almalinux}:9-minimal` | `dnf-installroot` |
| `opensuse-tumbleweed` / `leap-15.6` | openSUSE Tumbleweed & Leap 15.6 | `glibc` | `zypper` / `rpm` | `opensuse/{tumbleweed,leap:15.6}` | `zypper-root` |
| `arch-arm64` | Arch Linux ARM | `glibc` | `pacman` | `lopsided/archlinux:latest` | `tarball` |
| `void-arm64` / `void-arm64-musl` | Void Linux ARM64 (`glibc` & `musl`) | `glibc` / `musl` | `xbps` | `void-linux/void-{glibc,musl}-full` | `xbps-install` |
| `gentoo-arm64` | Gentoo Stage3 ARM64 | `glibc` | `portage` | `gentoo/stage3:arm64-openrc` | `tarball` |
| `nixos-arm64` | NixOS / Nix ARM64 | `glibc` | `nix` | `nixos/nix:latest` | `tarball` |
| `custom.example.json` | Any ARM64 Linux tarball/OCI | `glibc` / `musl` | `custom` | Custom OCI image | Local tarball (`SPIRAL_ROOTFS_TARBALL`) |

---

## 3. Building and sealing a device image

### Generate a device plan
```bash
# Example 1: Galaxy S21 (SM-G991N) with Debian 13 (trixie)
python3 tools/build_release.py plan \
  --port devices/samsung/sm-g991n/port.json \
  --os debian-13 \
  --out ./out-s21-debian13

# Example 2: Fresh Galaxy S20 Ultra (SM-G988N) with Alpine Linux 3.21 (musl)
python3 tools/build_release.py plan \
  --port devices/samsung/sm-g988n/port.json \
  --os alpine-3.21 \
  --out ./out-s20u-alpine

# Example 3: Galaxy S8+ (SM-G955N) with Ubuntu 24.04 LTS (noble)
python3 tools/build_release.py plan \
  --port devices/samsung/sm-g955n/port.json \
  --os ubuntu-24.04 \
  --out ./out-s8plus-ubuntu
```

The plan uses the Rust CLI with the locked dependencies available offline. For an existing installation pass `--state-uuid` with its verified state UUID. A newly generated UUID requires a matching, independently prepared state filesystem, including the `.spiral-state` marker and `upper` and `work` directories. These commands do not create that filesystem or write to a handset.

### Prepare private device profiles offline

By default both generated builders produce a **base** tree without device profiles. A base image can be used for component testing. Autonomous disk boot requires a **provisioned** image. Use a trusted Linux builder with Python 3, OpenSSL 3+, Dropbear tools, e2fsprogs and either a native bootstrapper or an ARM64-capable OCI runtime.

Keep a private per-device directory outside the checkout. For the example below, set `PRIVATE` to its absolute path. The directory must contain two separate locations.

- `keys/` holds the existing release keypair generated by `tools/build_release.py init-keys`. Its public key must match the compiled initramfs verifiers. For a new deployment only, initialize an empty key directory before building those verifiers.
- `input/` holds two mode-0600 files. The `wifi` file contains exactly two newline-terminated lines, a 1–32 byte SSID encoded as lowercase hex and a 64-character lowercase hex PSK. The `ssh-host` file is a unique Dropbear Ed25519 host key in Dropbear format. A new one can be created with `dropbearkey -t ed25519 -f "$PRIVATE/input/ssh-host"`.

The provisioning helper accepts paths under the working directory, home directory or temporary directory. For other volumes, explicitly list trusted directories on the relevant host, for example `export SPIRAL_ALLOWED_ROOTS=/mnt/signing:/mnt/plan`. Use direct paths without `..` or symlinks below these directories. If the shell and Python choose different temporary directories, set `TMPDIR` to the directory used by `mktemp -d`.

Sign both files under the same generation on the offline host. Use a new output directory per generation. Existing signed artifacts can be used directly. Signatures authenticate the payloads but do not encrypt them. Treat both files and resulting images as private.

```bash
umask 077
python3 profiles/os/provision_rootfs.py sign \
  --input-dir "$PRIVATE/input" --out "$PRIVATE/profiles-1" \
  --key "$PRIVATE/keys/release_ed25519.pem" --generation 1
```

### Build the provisioned tree and image

Use the generated config from the same plan and provide all three inputs to the selected builder. Only the public key and signed pair are needed on the image builder. Keep the signing key offline. Run in a build environment where staged files have UID 0, such as a Linux user namespace with mapped root. The helper checks signatures, shared generation, payload formats, image size, UUID and state geometry, then installs the two signed files and `persistence.plan` in `/etc/spiral`. Check for `stage=provisioned` and a successful packing result.

```bash
plan=./out-s20u-alpine
SPIRAL_DEVICE_CONF="$plan/spiral-device.conf" \
SPIRAL_PROVISION_DIR="$PRIVATE/profiles-1" \
SPIRAL_RELEASE_PUB="$PRIVATE/keys/release_ed25519.der" \
  sh "$plan/rootfs-builder/build-rootfs-oci.sh" "$PRIVATE/rootfs.ext4" 768
```

The same variables work with `build-rootfs-native.sh` or `prepare-rootfs-tree.sh <fresh-tree> 768` for an already extracted tree. The latter runs entirely offline. Bootstrapping packages can require network access. Native DNF recipes restrict installation to the profile mirror. Set `SPIRAL_DNF_GPGKEY` to an absolute path to the trusted distribution signing key if it is not already installed. The DNF preparation step checks the OS ID and version in the extracted tree before packing.

The standalone generator accepts 64–4095 MiB to fit the 32-bit seal length. Device plans currently require 768 MiB and a 4096-byte seal. Choose a new output name on a filesystem supporting hard links. The builders publish the final path only after `mkfs.ext4` succeeds and refuse to overwrite existing images. Seal only the prepared image on the offline signer.

```bash
umask 077
python3 tools/build_release.py seal-rootfs \
  --rootfs "$PRIVATE/rootfs.ext4" \
  --key "$PRIVATE/keys/release_ed25519.pem" \
  --out "$PRIVATE/sealed-root.img"
python3 tools/build_release.py verify-seal \
  --sealed "$PRIVATE/sealed-root.img" \
  --pub "$PRIVATE/keys/release_ed25519.der"
```

Successful offline verification covers the image seal. Boot, persistence and OTA qualification are separate checks.

---

## 4. Live Physical ARM64 Verification (Galaxy S20 Ultra `SM-G988N`)

Verified directly on physical ARM64 silicon (`SM-G988N`, Qualcomm Snapdragon 865, `6.18.0-spiral-g988n-r13-sctp`) against real upstream ARM64 OCI images extracted and validated with `tools/build_rootfs.py` and `runtime/initramfs-common/usr/lib/spiral/rootfs-helpers.sh`:

| Distribution | Detected `os-label` | Package DB Check | OpenSSH `sshd -t` (`UsePAM` probe) | Rootfs Dynamic Linker `dumpe2fs` on 4K ext4 |
|---|---|---|---|---|
| **Alpine Linux `3.21` (`musl`)** | `ALPINE 3.21.10 ARM64` | `APK_OK` (`apk info`) | `PASS` (`UsePAM` cleanly omitted on musl) | `PASS` via `/lib/ld-musl-aarch64.so.1` (`/usr/sbin/dumpe2fs`, `32768` × 4K blocks) |
| **Debian `13` (`trixie`)** | `DEBIAN 13 ARM64` | `APT_OK DPKG_AUDIT_OK` | `PASS` (`UsePAM no` enabled) | `PASS` via `/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1` (`65536` × 4K blocks) |
| **Ubuntu `24.04` (`noble`)** | `UBUNTU 24.04 ARM64` | `APT_OK DPKG_AUDIT_OK` | `PASS` (`UsePAM no`, 0 warnings) | `PASS` via `/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1` (`65536` × 4K blocks) |
| **Rocky Linux `9.9` (`dnf`)** | `ROCKY 9.9 ARM64` | `RPM_OK` (`rpm -qa`) | `PASS` (`UsePAM no`, 0 warnings) | `PASS` via `/lib/ld-linux-aarch64.so.1` (`/sbin/dumpe2fs`, `65536` × 4K blocks) |
| **openSUSE Tumbleweed (`zypper`)** | `OPENSUSE-TUMBLEWEED 20261223 ARM64` | `ZYPPER_RPM_OK` (`rpm -qa`) | `PASS` (`UsePAM no`, 0 warnings) | `PASS` via `/lib/ld-linux-aarch64.so.1` (`/sbin/dumpe2fs`, `65536` × 4K blocks) |
