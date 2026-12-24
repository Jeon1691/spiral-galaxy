# SM-G955N · Charging Root Cause & R23 Production Bundle Preparation (2026-12-24 KST)

**Decision: HOLD_NO_WRITE for USERDATA (R23 BOOT-only charging verification PASSED on physical SM-G955N; sustained wired charging confirmed at +1.17 A / +1.31 A avg past 136 s uptime, climbing 4% -> 6%; awaiting ≥50% battery margin and separate authorization before USERDATA install).**

## 1. Live Charging Diagnosis on Physical SM-G955N (R16)

Reconnected over USB (`SM-G955N RAM Diagnostics`, `/dev/cu.usbmodemSPIRAL_LAB_R101`, `en15`). Read-only `host-wifi-power.py power` observations after fresh cold boot:

| Time (KST) | `POWER_capacity` | `POWER_wired_online` | `POWER_wired_status` | `POWER_status` |
|---|---|---|---|---|
| 18:45:08 | 3% | 1 | `Charging` | `Unknown` |
| 18:45:23 | 3% | 1 | `Charging` | `Unknown` |
| 18:45:35 | 3% | 1 | `Charging` | `Unknown` |
| 18:47:13 | **4% (+1%)** | 1 | **`Discharging`** | `Unknown` |
| 18:47:28 – 19:00:16 | 4% | 1 | `Discharging` | `Unknown` |

### Root cause (verified in live telemetry + kernel sources)
1. **Charging physically works on this handset** (`3% -> 4%` within the first ~80–120 seconds of boot while bootloader-configured charging was active).
2. **MAX77865 hardware charger watchdog (~80s) expires under R16**:
   - In Samsung's Exynos 8895 driver (`ace2nutzer/Samsung_dreamlte_Kernel` @ `54feaea9`, `drivers/battery_v2/max77865_charger.c`), `CHG_CNFG_00` (`0xB7`) enables `MAX77865_WDTEN` (`BIT(4)`), and the driver periodically kicks `MAX77865_WDTCLR` (`BIT(0)`) in `CHG_CNFG_06` (`0xBD`).
   - R16's `g955n-max77865-input.c` only reads `0xB2`/`0xB4` and never clears `WDTCLR`. After ~80s, the hardware watchdog trips (`DETAILS_01 & 0x0F == 0x0B`), stopping charging (`Discharging`) while `CHGIN_OK=1` (`wired_online=1`).
3. **`POWER_status=Unknown` on R16 fuel gauge**:
   - R16's `max77865_battery.c` hardcoded `POWER_SUPPLY_STATUS_UNKNOWN` because TurboCE proposals `0148` (supplier status forwarding) and `0153` (`current_now`/`current_avg` with 10 mΩ shunt) were not yet applied.

## 2. R23 Kernel, BOOT, and Sealed USERDATA Pipeline (Offline / VM Verified Only)

Built under `~/Downloads/SpiralGalaxy-G955N-Debian/native-preflight/production-r23/`:

- **Kernel `6.18.0-spiral-g955n-r23`** (`CONFIG_SCSI_DEBUG=n`, `guarded-sd-v2.patch` intact):
  - Applied pinned TurboCE proposals (`f8f41b82`): `0148-mainline-sm-g955n-battery-charge-status.patch` + `0153-mainline-sm-g955n-battery-current.patch` (`maxim,rsns-microohm = <10000>` in `exynos8895-dream2lteks.dts`).
  - Updated `g955n-max77865-input.c` to kick `WDTCLR` (`0xBD |= 0x01`) every 5s **only when an input is online and `WDTEN` (`0xB7 & 0x10`) is set**—without altering charge current, float voltage, input limits, or protection thresholds. Exposes read-only sysfs telemetry (`chg_details_raw`, `chg_cnfg00_raw`, `wdt_kicks`).
  - Compiled cleanly with `W=1`; host unit test `test-wdt-keepalive.c` passed (`MAX77865_WDT_KEEPALIVE_UNIT_TESTS_OK`).
- **Initramfs & BOOT (`SM-G955N-r23-BOOT.unsigned.img`)**:
  - Dedicated R23 Ed25519 signing keypair (`host-only/release_ed25519.pem`, pubkey DER SHA-256 `5dcf4919...`) and state UUID (`5fe785a9-93e2-4a2b-a744-6917c96be9ec`), with all 4 static ARM64 verifiers recompiled against R23's public key.
  - Fixed latent R19 bug caught during positive-path QEMU test: `busybox` lacked the `blkid` applet; installed real Debian ARM64 `/usr/sbin/blkid` and updated `spiral-try-persistent-overlay`.
  - Integrated persistent atomic `boot-counter`, read-only B1–B3 `boot-info` & `smoke` (`spiral-arm64-smoke`) commands, expanded `power` telemetry (`voltage_now`, `current_now`, `current_avg`, `chg_details_raw`, `chg_cnfg00_raw`, `wdt_kicks`), and R21 loopback HTTP (`127.0.0.1:8081`, UID `10001`).
  - Preserved exact `RAM_ONLY` fallback compatibility with `tools/g955n-install-observe.py` when `USERDATA` is untouched.
  - Deterministic double-pack verified: `34,125,840` bytes (`3,068,176` bytes headroom under stock BOOT), SHA-256 `debf38181043755b29d576de2461df19af5875838d2cb805443e6341cb548481`.
- **Sealed USERDATA Builder (`build-r23-userdata.py`) & Pre-Flash Verifier (`verify-preflash-bundle.py`)**:
  - Assembles the 1.25 GiB layout (768 MiB sealed 4K ext4 + 4 KiB `SPGROOT1` Ed25519 seal + zero gap + 256 MiB 4K state ext4) and compresses to a ~170 MiB 4096-byte Android sparse `.simg` with byte-exact `simg2img` round-trip SHA-256 verification.
  - Supports `--mode vm-test` (verified) and `--mode production-keychain --confirm-production-seal` (reads Wi-Fi PSK from macOS Keychain without logging secrets; not yet executed).

## 3. Verification Results (VM & Local Only — Not Physical Handset Qualification)

- `verify-r23-qemu.sh` (**PASS**):
  - Untouched/absent USERDATA cleanly falls back to `RAM_ONLY` (`KERNEL=6.18.0-spiral-g955n-r23`).
  - 1-byte tampered rootfs rejected with exit `77` before mount or profile loading.
  - 3 independent QEMU cold boots on 4 KiB GPT `USERDATA` (decoded from `.simg`): 3 distinct `BOOT_ID`s, `BOOT_COUNT=1->2->3`, `BOOT_MODE=DISK_OVERLAY`, fixed `FIXTURE_SHA256` match, pre-pinned host key match, `spiral-arm64-smoke --vm` OK & physical-mode rejected, `quiet` overlay profile & `.deb` package persisted across Boot 1→2→3, `apt-get check` / `dpkg --audit` clean, out-of-bounds loop write rejected, and byte-exact SHA-256 outside `[1 GiB, 1.25 GiB)` unchanged after all 3 boots.
- Repo tests: Python `13/13 OK`, Rust `spiral-catalog` `15/15 OK`.
- Physical R23 BOOT-only verification (**PASS**, 2026-12-24 19:08–19:10 KST, `USERDATA` untouched):
  - Flashed `BOOT` partition ID `7` only (`34,125,840 B`, SHA-256 `debf38181043755b29d576de2461df19af5875838d2cb805443e6341cb548481`), log: `production-r23/evidence/physical-r23-boot-flash.log`.
  - Clean fallback to `RAM_ONLY` (`AUTOSTART=DISK_AUTOSTART_FALLBACK_SEAL_OR_DEPLOYMENT_STAGE_77`, `UFS=READ_ONLY DISKS=4 RO=4 NO_MOUNTS`, `USERDATA_AUDIT_OK DEVICE=sda24`).
  - `spiral-arm64-smoke` executed natively in `hardware` mode (`"model":"SM-G955N","kernel":"6.18.0-spiral-g955n-r23"`).
  - **Sustained charging past 80 s MAX77865 WDT window confirmed**:
    - `t=+6 s` (19:08:41 KST): `capacity=4%`, `voltage_now=3.857 V`, `current_now=+1.13 A`, `current_avg=+0.85 A`, `status=Charging`, `wired_status=Charging`, `chg_details_raw=0x31`, `chg_cnfg00_raw=0x15`, `wdt_kicks=2`.
    - `t=+136 s` (19:10:51 KST): `capacity=6% (+2%)`, `voltage_now=3.880 V`, `current_now=+1.17 A`, `current_avg=+1.31 A`, `status=Charging`, `wired_status=Charging`, `chg_details_raw=0x31`, `chg_cnfg00_raw=0x15`, `wdt_kicks=27`.
  - **R23 RAM Debian + Keychain Wi-Fi restore & preflight gate check (19:12–19:13 KST)**:
    - Restored Debian 12 RAM rootfs (`ROOTFS_READY_RAM APT_OK DPKG_AUDIT_OK`), R23-signed release (`RELEASE_ACTIVE_RAM 1`), and Keychain Wi-Fi (`WIFI_CONNECTED LINK_LOCAL_ONLY fe80::53:47ff:fe95:5010`).
    - Verified Wi-Fi SSH over `en0`: `POWER_capacity=7%`, `POWER_voltage_now=3.889 V`, `POWER_current_now=+1.19 A`, `POWER_current_avg=+1.26 A`, `POWER_status=Charging`, `POWER_wired_status=Charging`, `POWER_wdt_kicks=54`, `USB_LINK=configured WIRED_INPUT=ONLINE RECOVERY=IDLE COUNT=0`, `uptime_seconds=274`.
    - `tools/g955n-install-observe.py --interface en0` passed every SSH/charging/USB check and stopped strictly at `HOLD_NO_WRITE: Battery below 50% project minimum` (`rc=1`).
  - **Production USERDATA bundle sealed & verified (19:13 KST, no physical USERDATA write performed)**:
    - Built via `build-r23-userdata.py --mode production-keychain --confirm-production-seal` (Keychain Wi-Fi PSK + dedicated production Dropbear Ed25519 host key; VM staging directory cleaned after sealing, `VM_STAGE_CLEANED_OK`).
    - Sparse payload: `production/SM-G955N-r23-USERDATA.simg` (`178,008,540 B`, SHA-256 `4943099521f4c283fa91eac6b05fdd287e3af2e8cbdf0f43f62d9aaa3a71f4ae`), `simg2img` round-trip verified byte-exact against 1.25 GiB raw (`673d1f179389dc64e6dc8d5f25c85fb276a6336578a5017fb9dcfd8a1cd15136`).
    - Pre-pinned device SSH host public key recorded locally in `production/production_known_hosts` (redacted for public docs).
    - `verify-preflash-bundle.py` passed (`PREFLASH_VERIFICATION_OK_SEPARATE_AUTHORIZATION_REQUIRED`, `rc=0`).
- Remaining steps once battery reaches ≥50% and owner gives separate authorization: pass `tools/g955n-install-observe.py --interface en0`, flash `-p USERDATA SM-G955N-r23-USERDATA.simg` (R23 BOOT is already on partition ID 7, or flash both `-p BOOT` + `-p USERDATA`), and verify B1–B3 hardware cold boots (3 distinct `BOOT_ID`s, `BOOT_COUNT=1→2→3`, autonomous Wi-Fi SSH with pre-pinned host key, persistent fixture/package/overlay HTTP, and physical SCSI write-guard).
