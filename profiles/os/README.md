# SpiralGalaxy Multi-OS / Multi-Distro ARM64 Rootfs Profiles

SpiralGalaxy's early-userspace initramfs (`runtime/initramfs-common/`), Ed25519 `SPGROOT1` rootfs seal, bounded UFS write window, and A/B OTA state machine are **Linux-distribution-agnostic**. Any ARM64 Linux userland (glibc or musl) can run on any SpiralGalaxy-supported handset without editing shared kernel or initramfs code.

## Built-In Declarative Profiles (20 ARM64 Distros · 8 Package Managers)

| Family | Profile IDs | libc | Package Manager | Root Version Marker |
|---|---|---|---|---|
| **Debian** | `debian-12` (`bookworm`), `debian-13` (`trixie`), `debian-sid` (rolling), `devuan-5` (`daedalus`, systemd-free) | `glibc-multiarch` | `apt` / `dpkg` | `spiral-debian12-storage-v1` (`debian-12`), `spiral-rootfs-v2` (others) |
| **Ubuntu** | `ubuntu-22.04` (`jammy`), `ubuntu-24.04` (`noble`), `ubuntu-24.10` (`oracular`) | `glibc-multiarch` | `apt` / `dpkg` | `spiral-rootfs-v2` |
| **Alpine** | `alpine-3.20`, `alpine-3.21`, `alpine-edge` (rolling) | `musl` | `apk` | `spiral-rootfs-v2` |
| **RPM / Enterprise** | `fedora-41`, `rocky-9`, `alma-9` | `glibc` | `dnf` / `microdnf` / `rpm` | `spiral-rootfs-v2` |
| **openSUSE** | `opensuse-tumbleweed` (rolling), `opensuse-leap-15.6` | `glibc` | `zypper` / `rpm` | `spiral-rootfs-v2` |
| **Arch** | `arch-arm64` (rolling) | `glibc` | `pacman` | `spiral-rootfs-v2` |
| **Void** | `void-arm64` (`glibc`), `void-arm64-musl` (`musl`) | `glibc` / `musl` | `xbps` | `spiral-rootfs-v2` |
| **Source / Declarative** | `gentoo-arm64` (Stage3), `nixos-arm64` (`24.11`) | `glibc` | `portage` / `nix` | `spiral-rootfs-v2` |
| **Custom** | `custom.example.json` (any ARM64 tarball or OCI image) | `glibc` / `musl` | `custom` | `spiral-rootfs-v2` |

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
