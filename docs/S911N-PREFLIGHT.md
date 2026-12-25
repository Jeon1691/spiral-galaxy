# Samsung Galaxy S23 (`SM-S911N` / `KR` / `dm1q`) — Read-Only Preflight & Fail-Closed `HOLD` Decision Card

- **Date**: 2026-12-25
- **Decision**: **`HOLD` (Physical Native Flashing Refused — Bootloader Locked on One UI 9.0 / BIT 8)**
- **Physical Device State**: **100% Untouched** (read-only ADB inventory only; Knox `0x0` preserved; zero flashing, zero unlock attempts, zero writes)
- **Offline Qualification Path**: Runnable `draft` QEMU ARM64 preflight scaffold ([`devices/samsung/sm-s911n/port.qemu-scaffold.json`](../devices/samsung/sm-s911n/port.qemu-scaffold.json))

---

## 1. Why This Device Fails Closed (`HOLD`)

SpiralGalaxy enforces strict fail-closed hardware preflight gating before any unlock or flashing step. Read-only ADB inspection of this Korean Galaxy S23 (`SM-S911N`) captured an unrecoverable official bootloader lock gate:

| Gate | Observed Value (Read-Only ADB) | Verdict |
|---|---|---|
| **Model / Codename / Rev** | `SM-S911N` / `dm1q` (`dm1qksx`) / `LUC` (`KR`) / `ro.revision=13` | Identified |
| **OS / One UI / Patch** | Android 17 (SDK 37) · **One UI 9.0** (`ro.build.version.oneui=90000`) · `2026-12-05` | **Lock-enforced firmware** |
| **Bootloader / Binary Rev** | **`S911NKSS8GZL2`** (**BIT 8** anti-rollback fuse) | **Downgrade blocked** |
| **Bootloader Lock State** | `ro.boot.flash.locked=1`, **`ro.boot.other.locked=1`**, `ro.boot.verifiedbootstate=green`, `ro.boot.vbmeta.device_state=locked`, `ro.oem_unlock_supported=` (empty) | **BLOCKED (No official unlock)** |
| **Knox eFuse** | `ro.boot.warranty_bit=0` (`0x0`, intact) | Preserved untouched |
| **Battery / Power** | `level=100`, `health=2`, `voltage=4.327 V`, `temperature=32.6 °C` | Healthy |

### Technical Root Cause
1. Starting with **Samsung One UI 8+** (and confirmed here on **One UI 9.0**, `ro.build.version.oneui=90000`), Samsung permanently removed official bootloader unlocking (`ro.boot.other.locked=1`) at the bootloader/system level.
2. Because this unit is already on **Binary/Bootloader Version 8 (`S911NKSS8GZL2`)**, Samsung's hardware anti-rollback fuse rejects any Odin attempt to downgrade to One UI 7 (`BIT < 8`) (`SW REV CHECK FAIL`).
3. SpiralGalaxy **never** attempts to bypass, exploit, or defeat locked bootloaders. Flashing unsigned images onto a locked BIT 8 Odin target is rejected by AVB/LOKE and risks bricking. Consequently, this device is held strictly at **`catalog-only` (`HOLD`)** for physical installation.

> **Community Hardware Buying Note**: If you are sourcing a retired Galaxy S23 (`SM-S911N`/`SM-S911B`) for native Linux server use, verify **before purchasing** that the handset is still on **One UI 7 or earlier (`BIT < 8`)** with the **OEM Unlocking** toggle visible in Developer Options. Devices updated to One UI 8/9 (`BIT 8+`) cannot be officially unlocked.

---

## 2. Captured Read-Only Hardware Inventory (`SM-S911N` / `dm1q`)

Recorded strictly via unprivileged `adb shell` (`uid=2000`) and `/proc/config.gz` (serial numbers, identifiers, and personal data excluded):

- **SoC & Memory**: Qualcomm Snapdragon 8 Gen 2 for Galaxy (`SM8550` / `kalama`, `aarch64`), **8 GiB RAM** (`MemTotal: 7,242,464 kB`).
- **Storage**: 256 GB UFS 4.0 (`soc/1d84000.ufshc`, `223 GiB` `/data` F2FS with inline hardware encryption). Non-A/B Samsung dynamic partition layout (`ro.build.ab_update=false`, `ro.boot.dynamic_partitions=true`):
  - `boot` → `/dev/block/sda25`
  - `init_boot` → `/dev/block/sda26`
  - `recovery` → `/dev/block/sda27`
  - `vendor_boot` → `/dev/block/sda28`
  - `vm-bootsys` → `/dev/block/sda29`
  - `super` → `/dev/block/sda30`
  - `dtbo` → `/dev/block/sda37`
  - `userdata` → `/dev/block/sda41`
  - `vbmeta` → `/dev/block/sde20`, `vbmeta_system` → `/dev/block/sda22`
  - Protected partitions (never touched): `efs` (`/dev/block/sda6`), `sec_efs` (`/dev/block/sda9`), `abl`, `tz`, `hyp`, `xbl`, `modem`.
- **Stock Kernel**: Android GKI **`5.15.197-android13-8-34343818-abS911NKSS8GZL2`** (`Clang 14.0.7`, `CONFIG_MODVERSIONS=y`, `CONFIG_ANDROID_KABI_RESERVE=y`, `CONFIG_MODULE_SIG=y` / `CONFIG_MODULE_SIG_PROTECT=y`).
  - Server capabilities already built-in (`=y`) in stock `/proc/config.gz`: `CONFIG_CGROUPS`, `CONFIG_MEMCG`, `CONFIG_NAMESPACES`, `CONFIG_SECCOMP_FILTER`, `CONFIG_OVERLAY_FS`, `CONFIG_WIREGUARD`, `CONFIG_TUN`, `CONFIG_BRIDGE`, `CONFIG_VETH`, `CONFIG_FUSE_FS`, `CONFIG_BPF_SYSCALL`, `CONFIG_INPUT_EVDEV`, `CONFIG_THERMAL`, `CONFIG_SCSI_UFSHCD`.
  - Additional flags needed in [`sm-s911n-gki-5.15.fragment`](../devices/samsung/sm-s911n/kernel/configs/sm-s911n-gki-5.15.fragment) for full Podman/nftables/hwmon server parity: `CONFIG_NF_TABLES`, `CONFIG_SYSVIPC`, `CONFIG_POSIX_MQUEUE`, `CONFIG_USER_NS`, `CONFIG_CGROUP_BPF`, `CONFIG_HWMON`.
- **Wireless**: Qualcomm FastConnect 7800 (`qca6490.ko` + `cnss2.ko` + `cfg80211.ko`, dual-concurrent interface `swlan0`).
- **Display & Touch**: `1080×2340` (`480 dpi`) Dynamic AMOLED 2X (`msm_drm.ko`, `/dev/dri/card0`, `card0-DSI-1`, `/sys/class/backlight/panel0-backlight`) + STMicroelectronics SPI touch (`stm_ts_spi.ko`).
- **Power & Charging**: Maxim `max77705` (`max77705_charger`, `max77705_fuelgauge`, `pdic_max77705`), `pca9481_charger`, `cps4038_charger` (wireless), `sec_direct_charger`.

---

## 3. Re-Evaluation Gate (Only for Pre-One-UI-8 Unlockable `SM-S911N` Units)

A separate `SM-S911N` unit running an officially unlockable pre-One-UI-8 bootloader may leave `HOLD` only after satisfying every gate below:
1. Confirm `ro.boot.flash.locked=0` after official Download Mode unlock (acknowledging permanent Knox `0x1` eFuse trip and factory wipe).
2. Capture an offline stock Odin recovery backup (`AP`/`BL`/`CP`/`CSC` + PIT) matching the exact bootloader binary revision.
3. Capture audited `userdata` (`/dev/block/sda41`) `start_512b`, `size_512b`, `logical_block_size`, and exact `/sys/firmware/devicetree/base/{model,compatible}`.
4. Build open-source AOSP `android13-5.15` (`5.15.197`) GKI kernel preserving `CONFIG_MODVERSIONS` KMI parity + `guarded-sd` write-window guard + `pack_gki_v4.py` (`boot`, `init_boot`, `vendor_boot`), then complete QEMU and physical B1–B3 qualification.

---

## 4. Offline QEMU ARM64 Scaffold Verification (`port.qemu-scaffold.json`)

While physical flashing remains strictly held (`HOLD`), the declarative `draft` QEMU preflight scaffold ([`devices/samsung/sm-s911n/port.qemu-scaffold.json`](../devices/samsung/sm-s911n/port.qemu-scaffold.json)) passed both `--mode dry-run` and live `qemu-system-aarch64` (`-machine virt,accel=hvf -cpu host`) qualification via `tools/run_qemu_scaffold.py`:

- `spiralctl port validate`: `PORT_PROFILE_OK samsung/KR/SM-S911N status=Draft write_window_512b=[2099200, 18876416)`
- Live QEMU ARM64 qualification: **`QEMU_SCAFFOLD_LIVE_QUALIFICATION_PASSED`** (`cold_boots=3`, `distinct_boot_ids=3`, `spgroot1_crypto_verified=true`, `tamper_rejected=true`, `oob_write_rejected=true`, `overlayfs_verified=true`, `ab_ota_rollback_verified=true`, `outside_window_byte_exact=true`).

