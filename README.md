# SpiralGalaxy

**SpiralGalaxy** turns repurposable Samsung Galaxy Exynos hardware into hardened, headless, native **Debian 12 ARM64** micro-servers — running directly on mainline **Linux 6.18** with cryptographic rootfs verification, a hardware-enforced SCSI write-window guard, sustained battery charging, and autonomous Wi-Fi SSH cold boots (no Android userland, no containers).

> **Hardware Scope & Safety Notice**
> - **Qualified on physical hardware**: Korean Samsung Galaxy S8+ (**`SM-G955N`**, `samsung,dream2lteks`, `SKC`, Exynos 8895, `ro.revision=10`) running `6.18.0-spiral-g955n-r25`.
> - **Unverified / Held**: **`SM-G950N`** (`dreamlte`) and all other cataloged models remain `HOLD` until independently verified with device-specific recovery assets and explicit operator sign-off.
> - **Never flash images built for one Samsung model/revision onto another.** No proprietary Samsung firmware, bootloaders, Wi-Fi blobs, or private keys are distributed in this repository.

---

## Verified Hardware Results (`SM-G955N` · `R25`)

On physical `SM-G955N` hardware (`6.18.0-spiral-g955n-r25` + sealed `USERDATA`), SpiralGalaxy passed three consecutive cold boots (**B1 → B2 → B3**) authenticating autonomously over Wi-Fi SSH (`UID=10001`) with a pre-pinned host key and **zero USB credential injection**, including a completely untethered (USB-disconnected) cold boot completing in **14 seconds**:

| Boot | Transport / USB State | Kernel → Wi-Fi SSH | `BOOT_COUNT` | Distinct `BOOT_ID` | Power / Battery | Result |
|---|---|---:|---:|---|---|---|
| Boot 0 (`R24b`) | USB diagnostics (`en15`) | 44 s | `1` | `72de0d9b-…-842756c21db9` | `68% → 71%`, `+1.02 A`, `Charging`, `wdt_kicks=91` | `DISK_OVERLAY` |
| **B1 (`R25`)** | Autonomous Wi-Fi (`USB_LINK=configured`) | **16 s** | **`2`** | `034e8597-…-b970d742fee9` | `78%`, `4.148 V`, `+1.04 A`, `Charging`, `wdt_kicks=4` | **PASS** |
| **B2 (`R25`)** | Autonomous Wi-Fi (`USB_LINK=configured`) | **19 s** | **`3`** | `ee993d65-…-6234a509df13` | `86%`, `4.247 V`, `+1.04 A`, `Charging`, `wdt_kicks=4` | **PASS** |
| **B3 (`R25`)** | **Autonomous Wi-Fi (USB unplugged)** | **14 s** | **`4`** | `d756914a-…-fe3c864dfc5e` | `86%`, `4.076 V`, `-0.57 A`, `Discharging`, `wdt_kicks=0` | **PASS** |

Verified on every physical boot:
- **UFS HS-B 2-lane**: `Power mode changed to : FAST series_B G_1 L_2` (~235 MB/s sequential read; 768 MiB rootfs SHA-256 verification finishes in ~3–4 s instead of ~40 min on `UFS_PWM_G1`).
- **Full 4 GiB DRAM with TZASC & DMA32 isolation**: `MemTotal: 3918576 kB` (`ZONE_DMA32` + `ZONE_NORMAL`), `secure-camera@d0000000` (20 MiB) and `secure-firmware@e0000000` (25 MiB) marked `no-map`.
- **Sustained charging past bootloader WDT**: MAX77865 hardware charger watchdog (`~80 s`) kept alive via conditional `WDTCLR` (`0xBD |= 0x01`) only while external power is online (`wdt_kicks=0` on battery).
- **Cryptographic integrity & least privilege**: Ed25519 + SHA-256 verification (`SPGROOT1`) before mounting `USERDATA`, kernel SCSI write guard limiting writes strictly to `[1 GiB, 1.25 GiB)` on audited `sda24`, non-root `UID=10001` forced-command Dropbear SSH and loopback health HTTP (`SPIRAL_DEBIAN_OK`).

---

## Boot & Security Architecture

```text
Samsung sboot.bin (stock bootloader, unmodified)
  └─► uniLoader (SM-G955N early framebuffer handoff, BOOT partition ID 7)
        └─► Mainline Linux 6.18 (6.18.0-spiral-g955n-r25)
              ├─ UFS HS-B 2-lane (read-only by default; guarded sd.c write window)
              ├─ MAX77865 fuel gauge + conditional WDTCLR keepalive
              ├─ ZONE_DMA32 (<4 GiB) + upper 2 GiB DRAM bank + TZASC no-map carveouts
              └─ initramfs (/init)
                   ├─ 1. Verify DT model/compatible == SM-G955N (samsung,dream2lteks)
                   ├─ 2. Audit sda24 GPT geometry (start=9956352, size=239894528, 4K RO)
                   ├─ 3. Verify 768 MiB sealed ext4 rootfs (SPGROOT1 Ed25519 + SHA-256)
                   ├─ 4. Mount ro,noload lower rootfs + verify signed Wi-Fi & SSH hostkey
                   ├─ 5. Enable SCSI write window ONLY for [1 GiB, 1.25 GiB) state ext4
                   ├─ 6. Mount bounded overlayfs, increment atomic boot-counter, start HTTP (UID 10001)
                   └─ 7. Bring up BCM4361 Wi-Fi (link-local IPv6) + Dropbear SSH (UID 10001) + USB diag
```

---

## Hardware Engineering Notes (`R23 → R25`)

Five real-silicon issues were isolated and fixed during SM-G955N bring-up (see [docs/G955N-R25-QUALIFICATION-20261224.md](docs/G955N-R25-QUALIFICATION-20261224.md)):

1. **MAX77865 ~80 s charger watchdog (`R23`)**: `sboot` leaves `MAX77865_WDTEN` (`CHG_CNFG_00` `0xB7` `BIT(4)`) enabled. Without periodic `WDTCLR` (`CHG_CNFG_06` `0xBD` `BIT(0)`), wired charging stops permanently after ~80 s. Fixed cleanly in [`devices/samsung/sm-g955n/kernel/patches/g955n-max77865-input.c`](devices/samsung/sm-g955n/kernel/patches/g955n-max77865-input.c) without modifying charge limits or protection thresholds.
2. **Samsung `sboot.bin` sparse header format (`R23`)**: Stock `sboot.bin` hardcodes 32-byte file headers and 16-byte chunk headers (`fhs=32, chs=16`), rejecting AOSP `img2simg` (`fhs=28, chs=12`) on Odin Slice 4 (`120 MiB`). Solved with [`tools/sboot_sparse.py`](tools/sboot_sparse.py) (`RAW` + `DONT_CARE`, forced 100% `RAW` prefix across the `SPGROOT1` hashed span).
3. **UFS `PWM_G1` bottleneck (`R24`)**: Applying pinned TurboCE UFS HS-B + Hibern8/shutdown/suspend-isolation patches (`0062`, `0064`, `0065`, `0068`, `0069`, `0093`, `0105`) with `ufs_exynos.exynos8895_hs_trial=1` accelerated 768 MiB verification >700×.
4. **TZASC `secure_camera` SError (`R24b`)**: Unreserved `0xd0000000` (20 MiB) triggered an asynchronous ARM64 SError (`ESR 0xbe000000`) once page cache crossed Bank 1. Resolved by adding `no-map` reservations for `0xd0000000` and `0xe0000000` (25 MiB), enabling the upper 2 GiB DRAM bank, and adding `POSIX_FADV_DONTNEED` per 64 MiB chunk in [`verifiers/verify-sealed-root.c`](verifiers/verify-sealed-root.c).
5. **Wi-Fi PCIe 32-bit DMA with 4 GiB RAM (`R25`)**: Enabling the upper 2 GiB bank at `0x880000000` without `CONFIG_ZONE_DMA32=y` placed `arm64_dma_phys_limit` above 4 GiB, causing `brcmfmac` host data frames to fail while BCM4361 hardware `ndoe` still replied to IPv6 NDP. Fixed by enabling `CONFIG_ZONE_DMA32=y` in [`devices/samsung/sm-g955n/kernel/configs/sm-g955n-r25.fragment`](devices/samsung/sm-g955n/kernel/configs/sm-g955n-r25.fragment).

---

## Multi-Device Extensible Architecture

SpiralGalaxy strictly separates **manufacturer-agnostic shared components** from **declarative per-device ports**:

| Path | Role |
|---|---|
| [`catalog/ports/<manufacturer>.json`](catalog/ports/) | Read-only manufacturer device inventory (`catalog-only`, `external-report`, `hardware-verified`) |
| [`crates/spiral-catalog/`](crates/spiral-catalog/) | Vendor-agnostic Rust catalog & `PortProfile` schema validator + `spiral-write-window.h` / `spiral-device.conf` generator |
| [`crates/spiral-cli/`](crates/spiral-cli/) | `spiralctl` CLI (`catalog list/lookup`, `port validate/generate-header/render-conf`) |
| [`crates/spiral-arm64-smoke/`](crates/spiral-arm64-smoke/) | Generic ARM64 hardware/VM identity smoke probe (reads `/etc/spiral-device.conf` or CLI target flags) |
| [`runtime/initramfs-common/`](runtime/initramfs-common/) | Shared hardened early-userspace init, partition audit, sealed rootfs mount, bounded overlay, and SSH supervisor driven by `/etc/spiral-device.conf` |
| [`verifiers/`](verifiers/) | Static C Ed25519/SHA-256 verifiers (`SPGROOT1`, `SPGSSH01`, `SPGWIFI1`, `SPGRFS01`) and SCSI write-window toggle |
| [`devices/<manufacturer>/<model>/`](devices/) | Per-device `port.json`, pinned upstream patch manifest, board patches, and kernel config fragment ([`devices/samsung/sm-g955n/`](devices/samsung/sm-g955n/), [`devices/samsung/sm-g950n/`](devices/samsung/sm-g950n/), [`devices/_template/`](devices/_template/)) |
| [`tools/`](tools/) | Profile-driven host tools (`fetch_upstream_patches.py`, `sboot_sparse.py`, `pack_boot.py`, `collect-physical-boot.sh`, `model_gate.py`, preflight observer) |
| [`tests/`](tests/) | Python unit tests (`model_gate`, `g955n-install-observe`, `sboot_sparse`, `device_ports`) |
| [`docs/`](docs/) | Qualification reports, preflight decision cards, and architecture records |

To port a new model (Exynos, Qualcomm, MediaTek, etc.) with **zero changes to shared Rust, C, or initramfs code**, follow [`devices/_template/README.md`](devices/_template/README.md).

---

## Quick Verification (No Phone Required)

All host unit tests and profile checks run offline on Linux or macOS without any physical handset attached:

```bash
# 1. Rust formatting & workspace tests (spiral-catalog + spiral-cli + spiral-arm64-smoke)
cargo fmt --all -- --check
cargo test --locked --workspace

# 2. List catalog and validate all device port profiles via spiralctl
cargo run --locked -p spiral-cli -- catalog list
cargo run --locked -p spiral-cli -- port validate devices/samsung/sm-g955n/port.json

# 3. Python unit tests (model_gate, install observer, sboot_sparse, device ports)
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v

# 4. C host unit tests (MAX77865 WDT keepalive policy)
cc -O2 -Wall -Wextra -Werror devices/samsung/sm-g955n/kernel/tests/test-wdt-keepalive.c -o /tmp/test-wdt-keepalive \
  && /tmp/test-wdt-keepalive && rm -f /tmp/test-wdt-keepalive
```

For reproducible kernel & verifier builds, see [`devices/samsung/sm-g955n/README.md`](devices/samsung/sm-g955n/README.md), [`runtime/README.md`](runtime/README.md), and [`verifiers/Makefile`](verifiers/Makefile).

---

## Security & Responsible Use

- Read [`SECURITY.md`](SECURITY.md) before modifying boot or partition tooling.
- Generate your own offline Ed25519 signing keys (`verifiers/release-pub.h` is git-ignored) and unique state partition UUID before building deployment images.
- Keep verified stock recovery firmware and PIT backups offline before flashing any partition, and never pass `--pit`, `--erase`, or `--skip-size-check` when flashing individual partitions.

---

## License & Credits

This repository is licensed under the **GNU General Public License v2.0 only (`GPL-2.0-only`)** — see [`LICENSE`](LICENSE).
Upstream projects, kernel authors, and references are credited in [`CREDITS.md`](CREDITS.md).
