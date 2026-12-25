# Samsung Galaxy S8+ (`SM-G955N` / `KR` / `dream2lteks`)

**Status: `hardware-verified` (`R31` Production Server · Linux `6.18.0-spiral-g955n-r31` · Debian 12 ARM64 · Live Wi-Fi A/B OTA + S2MPS17 ACPM + Touch + Podman + WireGuard)**

This directory contains the reference hardware-qualified device port definition and kernel artifacts for the Korean Samsung Galaxy S8+ (`SM-G955N`, `SKC`, Exynos 8895, `ro.revision=10`).

## Contents

- [`port.json`](port.json): Declarative device profile (`9 GiB` kernel write window: `8 GiB` persistent ext4 overlay `[1 GiB, 9 GiB)` + `1 GiB` Slot-B signed `SPGROOT1` OTA bay `[9 GiB, 10 GiB)`) validated against [`catalog/ports/samsung.json`](../../../catalog/ports/samsung.json) via `spiralctl port validate`.
- [`kernel/`](kernel/): Pinned upstream patch manifest (`UPSTREAM-PATCHES.json`, including `FTS8CD56` capacitive touch and 8-patch `S2MPS17` ACPM PMIC regulator chain), R25/R27/R28 server config fragments, MAX77865 WDT keepalive + hardware `charging_enabled` driver + unit tests, 9-channel Exynos 8895 TMU `hwmon` driver, SCSI write-window guard, and DTS patch.
- Qualification & benchmark reports:
  - [`docs/G955N-R25-QUALIFICATION-20261224.md`](../../../docs/G955N-R25-QUALIFICATION-20261224.md) (baseline B1–B3)
  - [`docs/G955N-R27-SERVER-QUALIFICATION-20261225.md`](../../../docs/G955N-R27-SERVER-QUALIFICATION-20261225.md) (R27–R30 server stack, Podman/Caddy/Prometheus/TMU, `FTS8CD56` touch & battery UI)
  - [`docs/G955N-POWER-THERMAL-BENCHMARK-20261225.md`](../../../docs/G955N-POWER-THERMAL-BENCHMARK-20261225.md) (`R31` live Wi-Fi A/B OTA + automatic rollback, real `S2MPS17` ACPM regulators, `spiral-drm-ui` v2, Podman + Prometheus textfile + WireGuard `wg0` mesh, and 9-channel CPU/thermal/charge-guard benchmark)

## Verified Hardware Results (`R25`)

On physical `SM-G955N` hardware (`6.18.0-spiral-g955n-r25` + sealed `USERDATA`), this port passed three consecutive cold boots (**B1 → B2 → B3**) authenticating autonomously over Wi-Fi SSH (`UID=10001`) with a pre-pinned host key and **zero USB credential injection**, including a completely untethered (USB-disconnected) cold boot completing in **14 seconds**:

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
- **Cryptographic integrity & least privilege**: Ed25519 + SHA-256 verification (`SPGROOT1`) before mounting `USERDATA`, kernel SCSI write guard limiting writes strictly to `[1 GiB, 9 GiB)` (`8 GiB` bounded overlay, auto-expanded seamlessly from `256 MiB`) on audited `sda24`, non-root `UID=10001` forced-command Dropbear SSH and loopback health HTTP (`SPIRAL_DEBIAN_OK`).

## Verified Production Server Stack (`R27`)

Building on the `R25` baseline (which ran 16.5 h continuously with 11,577 charger WDT kicks and zero Wi-Fi errors), **`R27`** (`6.18.0-spiral-g955n-r27`) was qualified live on physical `SM-G955N` across `BOOT_COUNT 7 → 11` (see [`docs/G955N-R27-SERVER-QUALIFICATION-20261225.md`](../../../docs/G955N-R27-SERVER-QUALIFICATION-20261225.md)):

- **Package manager & server workloads**: Live HTTPS `apt-get update` + installation of 20 Debian 12 ARM64 packages (`nginx-light`, `sqlite3`, `jq`, `nftables`, `wireguard-tools`, `python3-minimal`, `cron`; `143 → 163` total packages), dual-stack IPv4/IPv6 `nginx` LAN HTTP 200, kernel `nftables`, kernel `WireGuard` + `/dev/net/tun`, `cgroups v2` (`cpu io memory pids`), Linux namespaces (`unshare`), `Seccomp`, and HTTP UTC clock sync.
- **Autonomous remote `reboot`/`poweroff`**: `CONFIG_POWER_RESET_SYSCON=y` + `CONFIG_SYSCON_REBOOT_MODE=y` + static `spiral-powerctl` (`/sbin/reboot`, `/sbin/poweroff`) verified with zero-touch remote SSH reboot (~18 s Wi-Fi return).
- **Zero-touch service autostart**: `/etc/spiral/autostart.d/` + `spiral-service` CLI automatically launches `nginx` and `cron` on every boot (`AUTOSTART_DONE 10-nginx.sh:OK 20-cron.sh:OK`).
- **Live hardware battery longevity control**: `g955n-max77865-input.c` exposes `/sys/class/power_supply/max77865-wired/charging_enabled` (`0x15 ↔ 0x14`, keeping `BUCK` + `WDTEN` active), enabling `spiral-battery-guard` to enforce `SOC_HIGH_PAUSE` with `POWER_wired_online=1` and **`0 mA`** battery current.
- **32× bounded overlay expansion**: Automatic one-time offline `e2fsck`/`resize2fs` expanded the existing `256 MiB` overlay to **`8 GiB`** (`7.5 GiB` usable, `7.5 GiB` free) with zero data loss and zero `USERDATA` reflashing.

## Real-Silicon Bring-Up Notes (`R23 → R25`)

Five real-silicon issues were isolated and fixed during `SM-G955N` bring-up (full log in [`docs/G955N-R25-QUALIFICATION-20261224.md`](../../../docs/G955N-R25-QUALIFICATION-20261224.md)):

1. **MAX77865 ~80 s charger watchdog (`R23`)**: `sboot` leaves `MAX77865_WDTEN` (`CHG_CNFG_00` `0xB7` `BIT(4)`) enabled. Without periodic `WDTCLR` (`CHG_CNFG_06` `0xBD` `BIT(0)`), wired charging stops permanently after ~80 s. Fixed in [`kernel/patches/g955n-max77865-input.c`](kernel/patches/g955n-max77865-input.c) without modifying charge limits or protection thresholds.
2. **Samsung `sboot.bin` sparse header format (`R23`)**: Stock `sboot.bin` hardcodes 32-byte file headers and 16-byte chunk headers (`fhs=32, chs=16`), rejecting AOSP `img2simg` (`fhs=28, chs=12`) on Odin Slice 4 (`120 MiB`). Solved with [`tools/sboot_sparse.py`](../../../tools/sboot_sparse.py) (`RAW` + `DONT_CARE`, forced 100% `RAW` prefix across the `SPGROOT1` hashed span).
3. **UFS `PWM_G1` bottleneck (`R24`)**: Applying pinned TurboCE UFS HS-B + Hibern8/shutdown/suspend-isolation patches (`0062`, `0064`, `0065`, `0068`, `0069`, `0093`, `0105`) with `ufs_exynos.exynos8895_hs_trial=1` accelerated 768 MiB verification >700×.
4. **TZASC `secure_camera` SError (`R24b`)**: Unreserved `0xd0000000` (20 MiB) triggered an asynchronous ARM64 SError (`ESR 0xbe000000`) once page cache crossed Bank 1. Resolved by adding `no-map` reservations for `0xd0000000` and `0xe0000000` (25 MiB), enabling the upper 2 GiB DRAM bank, and adding `POSIX_FADV_DONTNEED` per 64 MiB chunk in [`verifiers/verify-sealed-root.c`](../../../verifiers/verify-sealed-root.c).
5. **Wi-Fi PCIe 32-bit DMA with 4 GiB RAM (`R25`)**: Enabling the upper 2 GiB bank at `0x880000000` without `CONFIG_ZONE_DMA32=y` placed `arm64_dma_phys_limit` above 4 GiB, causing `brcmfmac` host data frames to fail while BCM4361 hardware `ndoe` still replied to IPv6 NDP. Fixed by enabling `CONFIG_ZONE_DMA32=y` in [`kernel/configs/sm-g955n-r25.fragment`](kernel/configs/sm-g955n-r25.fragment).

## Validate & Generate Device Configs

```bash
# Validate port profile against catalog/ports/samsung.json
cargo run -p spiral-cli -- port validate devices/samsung/sm-g955n/port.json

# Generate kernel SCSI write-window header deterministically from port.json
cargo run -p spiral-cli -- port generate-header devices/samsung/sm-g955n/port.json

# Render /etc/spiral-device.conf for runtime/initramfs-common
cargo run -p spiral-cli -- port render-conf devices/samsung/sm-g955n/port.json --state-uuid "$(uuidgen | tr 'A-Z' 'a-z')"

# Fetch and SHA-256-verify pinned upstream kernel patches
python3 tools/fetch_upstream_patches.py --manifest devices/samsung/sm-g955n/kernel/UPSTREAM-PATCHES.json
```
