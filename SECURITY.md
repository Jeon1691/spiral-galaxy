# Security Policy & Hardware Safety Boundaries

## Hardware Safety Principles

SpiralGalaxy operates on physical mobile hardware where a bad flash or misaddressed block write can brick a device or damage protected partitions (`BOOTLOADER`, `EFS`, `MODEM`, `RECOVERY`, `SYSTEM`). Every tool and kernel patch in this repository follows fail-closed defaults:

1. **Exact Device Matching**: Every device port declares its exact catalog identity (`manufacturer`, `model`, `market`) and Device Tree strings in `devices/<manufacturer>/<model-slug>/port.json`. Early init (`runtime/initramfs-common/init`) and `spiral-arm64-smoke` load `/etc/spiral-device.conf` rendered from that profile and refuse to proceed if the running Device Tree does not match byte-for-byte. Non-matching devices fail closed with zero storage writes.
2. **Read-Only Storage by Default**: Block storage boots read-only. Writes are gated behind an audited GPT geometry check (`spiral-userdata-audit`) and restricted in the kernel SCSI layer (`spiral-write-window.h`, generated deterministically via `spiralctl port generate-header`) strictly to the profile's declared writable overlay window (for example, `[1 GiB, 1.25 GiB)` inside `USERDATA` on `SM-G955N`).
3. **Cryptographic Rootfs Verification Before Mount**: The 768 MiB Debian rootfs is checked end-to-end against an offline Ed25519 signature and streaming SHA-256 (`SPGROOT1`) before `mount` is invoked. A 1-byte tamper aborts with exit code `77` and falls back to `RAM_ONLY`.
4. **Least-Privilege Remote Access**: SSH (`dropbear`) runs strictly key-only (`-s -w -j -k`), bound to IPv6 link-local addresses, mapped to non-root `UID=10001` with a forced-command allowlist (`spiral-health`).
5. **No Secret Material in Git**: Never commit private Ed25519 keys, Dropbear host keys, Wi-Fi SSIDs/PSKs, macOS Keychain exports, IMEIs, device serial numbers, or stock proprietary firmware blobs.

## Reporting a Security Issue

If you discover a vulnerability in SpiralGalaxy's verifiers, kernel write-window guard, initramfs scripts, or host tooling, please open a private security advisory on GitHub (or avoid posting exploit details publicly until a fix is available).
