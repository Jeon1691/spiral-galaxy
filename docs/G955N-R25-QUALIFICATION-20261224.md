# SM-G955N · Production Debian 12 ARM64 Bring-Up & Physical B1–B3 Qualification (R23 → R25, 2026-12-24 KST)

**Status: QUALIFIED ON PHYSICAL SM-G955N (`samsung,dream2lteks`, SKC, `ro.revision=10`) — Autonomous cold-boot native Debian 12 ARM64 server over Wi-Fi SSH (`en0`) verified across 3 consecutive R25 cold boots (4 total physical `DISK_OVERLAY` cold boots), including a completely untethered (USB-disconnected) cold boot completing in 14 seconds.**

## 1. Hardware Root Causes Resolved (R23 → R25)

| Milestone | Hardware Symptom Observed on SM-G955N | Verified Root Cause | Surgical Fix |
|---|---|---|---|
| **R23 (Charging)** | Charging halted after ~80 s (`Discharging` while `wired_online=1`) | Bootloader enables MAX77865 ~80 s charger watchdog (`CHG_CNFG_00` `0xB7` `BIT(4)`); R16 never cleared `WDTCLR` (`0xBD` `BIT(0)`) | Applied TurboCE `0148` + `0153` (`10 mΩ` shunt) + conditional `WDTCLR` keepalive in `g955n-max77865-input.c` (kicks only when `online > 0 && WDTEN`); proven `4% -> 86%` sustained `+1.04..+1.31 A` charging, `wdt_kicks=0` on battery |
| **R23 (Sparse Flash)** | `USERDATA` flash failed on Slice 4 (`120 MiB`) with `LOKE FAIL! [-1]` | Disassembly of local stock `sboot.bin` (`0x82360`/`0x82440`) confirmed Samsung `sboot` hardcodes `file_hdr_sz=32, chunk_hdr_sz=16` sparse headers | Implemented Samsung-native `fhs=32, chs=16` (`RAW` + `DONT_CARE`) encoder in `production-r23/build-r23-userdata.py` with `simg2img` round-trip verification; `SM-G955N-r23-USERDATA.simg` flashed cleanly in 28 s |
| **R24 (UFS Speed)** | 768 MiB rootfs SHA-256 verification stalled >20 min at `random: crng init done` | R23 pinned UFS link to `UFS_PWM_G1` 1-lane (~0.3 MB/s) | Applied TurboCE pinned (`f8f41b82`) UFS HS-B & Hibern8/shutdown/suspend-isolation patches (`0062`, `0064`, `0065`, `0068`, `0069`, `0093`, `0105`) + `ufs_exynos.exynos8895_hs_trial=1` in DTB `bootargs` → **`FAST series_B G_1 L_2` (~235 MB/s, >700× speedup)** |
| **R24b (TZASC SError)** | `SPIRAL_VERIFY_ROOT` flew to `512/768 MiB (2.2s)` then froze silently | Double page-caching (`/dev/loop0` + `/dev/sda24`) pushed buddy allocator past Bank 1 (`968 MiB`) into unreserved Samsung TZASC `secure_camera` (`0xd0000000`, 20 MiB) | Added `secure-camera@d0000000` (`20 MiB`, `no-map`, TurboCE `0081`), `secure-firmware@e0000000` (`25 MiB`, `no-map`, Samsung `exynos8895-rmem.dtsi`), upper 2 GiB clean DRAM bank (`<8 0x80000000 0x80000000>`, TurboCE `0116`), plus `posix_fadvise(POSIX_FADV_DONTNEED)` every 64 MiB in `verify-sealed-root.c` |
| **R25 (Wi-Fi DMA)** | R24b booted `DISK_OVERLAY` in ~15 s and answered IPv6 NDP (`BCM4361` firmware `ndoe` offload), but dropped host `ping6`/SSH over Wi-Fi | With upper 2 GiB bank enabled (`0x880000000`), `CONFIG_ZONE_DMA32` was unset (`# CONFIG_ZONE_DMA32 is not set`), putting `arm64_dma_phys_limit` above 4 GiB and breaking 32-bit PCIe DMA for `brcmfmac` | Enabled `CONFIG_ZONE_DMA32=y` (matching TurboCE `mainline618-bringup.fragment`) + fixed initramfs `/tmp` mode to `1777` for non-root `ramcheck` (`UID=10001`) |

## 2. Final Deployed Artifacts (Deterministic & Verified)

- **Partition ID 7 (`BOOT`)**: `production-r25/SM-G955N-r25-BOOT.unsigned.img`
  - Kernel: `6.18.0-spiral-g955n-r25` (`CONFIG_SCSI_DEBUG=n`, `CONFIG_ZONE_DMA32=y`, `guarded-sd-v2.patch` intact)
  - Size: `33,921,040 B` (`3,272,976 B` headroom under stock `boot.android-reference.img`)
  - Deterministic SHA-256: `f825c4424ba0c3db6fcf4fdd151689a697eec58c70d5be52fba2d92adc50fe29`
  - Flash log: `production-r25/evidence/physical-r25-boot-flash.log` (`-p BOOT` only; zero `--pit`, `--erase`, or `--skip-size-check`)
  - QEMU qualification: `production-r25/evidence/qemu-qualification-summary.txt` (`R25_FULL_QEMU_THREE_COLDBOOT_QUALIFICATION_PASSED`)
- **Partition ID 24 (`USERDATA`)**: `production-r23/production/SM-G955N-r23-USERDATA.simg` (untouched across R24/R24b/R25 `BOOT` upgrades)
  - Size: `805,515,680 B` (Samsung `fhs=32, chs=16` sparse; raw 1.25 GiB SHA-256 `402e0b0a529c7da7a05b2ecff6163e44c52f528e3bc34336ed7d44260657960d`)
  - Sparse SHA-256: `d8da7b208adb4c34cf9440a42caf9af057f790899f09a9268bf357f2c05ab0e3`
  - State UUID: `5fe785a9-93e2-4a2b-a744-6917c96be9ec` (`[1 GiB, 1.25 GiB)` writable window)
  - Ed25519 release pubkey DER SHA-256: `5dcf4919478689ccf06ecc790fa792296a4c5b054f3905c248e480beb590524b`
  - Pre-pinned SSH host pubkey: stored locally in `production/production_known_hosts` (redacted for public docs)
  - Fixture SHA-256: `c1e3097291901f3749c782cd80a42c45ebbddc02c24b8d6c0637893217904492`
  - Flash log: `production-r23/evidence/physical-r23-userdata-flash-v2.log`

## 3. Physical B1–B3 Cold-Boot Verification Summary (`SM-G955N`)

All R25 boots authenticated autonomously over macOS Wi-Fi (`en0` → `fe80::53:47ff:fe95:5010:2222`, `UID=10001`) using **only** pre-pinned `production-r23/production/production_known_hosts` with **zero USB credential injection**:

| Boot | Kernel | Transport / USB State | `uptime_seconds` | `BOOT_COUNT` | Distinct `BOOT_ID` | Power / Battery | Overlay / Fixture / `ramcheck` |
|---|---|---|---|---|---|---|---|
| Boot 0 (R24b) | `6.18.0-spiral-g955n-r24` | USB `en15` (read-only) | 44 s → 461 s | `1` | `72de0d9b-b5f2-49cc-8ee3-842756c21db9` | `68% -> 71%`, `+1.02 A`, `Charging`, `wdt_kicks=91` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact |
| **B1 (R25)** | `6.18.0-spiral-g955n-r25` | **Autonomous Wi-Fi `en0`** (`USB_LINK=configured`) | **16 s** | **`2`** | `034e8597-a149-4128-88bb-b970d742fee9` | `78%`, `4.148 V`, `+1.04 A`, `Charging`, `wdt_kicks=4` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B2 (R25)** | `6.18.0-spiral-g955n-r25` | **Autonomous Wi-Fi `en0`** (`USB_LINK=configured`) | **19 s** | **`3`** | `ee993d65-f96f-43cb-b04c-6234a509df13` | `86%`, `4.247 V`, `+1.04 A`, `Charging`, `wdt_kicks=4` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B3 (R25)** | `6.18.0-spiral-g955n-r25` | **Autonomous Wi-Fi `en0`, ZERO USB CABLE** (`USB_LINK=not attached`, `WIRED_INPUT=OFFLINE`) | **14 s** | **`4`** | `d756914a-6493-446f-a269-fe3c864dfc5e` | `86%`, `4.076 V`, `-0.57 A`, `Discharging`, `wdt_kicks=0` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |

### Common Hardware Telemetry Verified on B1, B2, and B3
- `exynos-ufshc 11120000.ufs: UFS PCS and PMA ready, rx=2 tx=2 clock=177666667`
- `exynos-ufshc 11120000.ufs: UniPro PA_PWRMODE confirmation=0x0 indication=0x1`
- `exynos-ufshc 11120000.ufs: UFS HS PHY calibrated and locked`
- `exynos-ufshc 11120000.ufs: Power mode changed to : FAST series_B G_1 L_2`
- `MemTotal: 3918576 kB` (`Node 0, zone DMA32: present 509951`, `Node 0, zone Normal: present 524288`)
- `WLAN_operstate=up`, `WLAN_carrier=1`, `WLAN_rx_errors=0`, `WLAN_tx_errors=0`
- `spiral-arm64-smoke`: `mode="hardware"`, `model="SM-G955N"`, `arch="aarch64"`, `kernel="6.18.0-spiral-g955n-r25"`
- Evidence logs: `production-r25/evidence/physical-b1-wifi.log`, `physical-b2-wifi.log`, `physical-b3-wifi.log`.
