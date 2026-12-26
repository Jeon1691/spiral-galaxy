# SpiralGalaxy Multi-OS / Multi-Distro ARM64 Rootfs Profiles

SpiralGalaxy's early-userspace initramfs (`runtime/initramfs-common/`), Ed25519 `SPGROOT1` rootfs seal, bounded UFS write window, and A/B OTA state machine are **Linux-distribution-agnostic**. The 20 recipes cover script generation. See the [component checks](../../docs/MULTI-OS-ROOTFS.md#4-live-physical-arm64-verification-galaxy-s20-ultra-sm-g988n) for the five distributions exercised on the S20 Ultra.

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

Run from the repository root. Each command generates a base image recipe, including the optional offline provisioning helper.

```bash
python3 tools/build_rootfs.py generate --os debian-13 --out ./out-debian13
python3 tools/build_rootfs.py generate --os alpine-3.21 --out ./out-alpine
python3 tools/build_rootfs.py generate --os ubuntu-24.04 --out ./out-ubuntu
python3 tools/build_rootfs.py generate --os ./profiles/os/custom.example.json --out ./out-custom
```

For an integrated plan, use the port's rootfs size and generated device config.

```bash
python3 tools/build_release.py plan \
  --port devices/samsung/sm-g991n/port.json \
  --os alpine-3.21 \
  --out ./out-s21-alpine
```

A base build lacks the signed device profiles needed for disk boot. Follow the [device provisioning and sealing guide](../../docs/MULTI-OS-ROOTFS.md#3-building-and-sealing-a-device-image) to prepare device-specific artifacts offline. Keep signed profiles and provisioned images private.
