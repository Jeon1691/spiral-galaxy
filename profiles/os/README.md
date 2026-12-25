# SpiralGalaxy Multi-OS / Multi-Distro ARM64 Rootfs Profiles

SpiralGalaxy's early-userspace initramfs (`runtime/initramfs-common/`), Ed25519 `SPGROOT1` rootfs seal, bounded UFS write window, and A/B OTA state machine are **Linux-distribution-agnostic**. Any ARM64 Linux userland (glibc or musl) can run on any SpiralGalaxy-supported handset without editing shared kernel or initramfs code.

## Built-In Declarative Profiles

| Profile ID | Distribution | libc | Package Manager | Root Version Marker |
|---|---|---|---|---|
| `debian-12` | Debian 12 (`bookworm`) ARM64 | `glibc-multiarch` | `apt` / `dpkg` | `spiral-debian12-storage-v1` (legacy-compatible) |
| `debian-13` | Debian 13 (`trixie`) ARM64 | `glibc-multiarch` | `apt` / `dpkg` | `spiral-rootfs-v2` |
| `ubuntu-24.04` | Ubuntu 24.04 LTS (`noble`) ARM64 | `glibc-multiarch` | `apt` / `dpkg` | `spiral-rootfs-v2` |
| `alpine-3.21` | Alpine Linux `3.21` ARM64 | `musl` | `apk` | `spiral-rootfs-v2` |
| `fedora-41` | Fedora `41` ARM64 | `glibc` | `dnf` / `rpm` | `spiral-rootfs-v2` |
| `arch-arm64` | Arch Linux ARM (`aarch64`) | `glibc` | `pacman` | `spiral-rootfs-v2` |
| `custom.example.json` | Custom ARM64 tarball or OCI image (Debian `sid`, Void, NixOS, Gentoo, etc.) | `glibc` / `musl` | `custom` | `spiral-rootfs-v2` |

## Usage

1. **Generate an OS-specific rootfs build bundle** (OCI/Podman/Docker extraction OR native bootstrap):
   ```bash
   python3 tools/build_rootfs.py --os debian-13 --out ./out-debian13
   python3 tools/build_rootfs.py --os alpine-3.21 --out ./out-alpine
   python3 tools/build_rootfs.py --os ubuntu-24.04 --out ./out-ubuntu
   python3 tools/build_rootfs.py --profile ./my-os.json --out ./out-custom
   ```
2. **Generate a complete device build plan targeting any OS profile**:
   ```bash
   python3 tools/build_release.py plan \
     --port devices/samsung/sm-g991n/port.json \
     --os alpine-3.21 \
     --out ./out-s21-alpine
   ```
3. **Build, seal (`SPGROOT1`), and verify offline**:
   ```bash
   sh ./out-alpine/build-rootfs-oci.sh ./out-alpine/rootfs.ext4
   python3 tools/build_release.py seal-rootfs \
     --rootfs ./out-alpine/rootfs.ext4 \
     --key ./keys/release_ed25519.pem \
     --out ./out-alpine/sealed-root.img
   ```

See [`docs/MULTI-OS-ROOTFS.md`](../../docs/MULTI-OS-ROOTFS.md) for architecture details and backward-compatibility guarantees.
