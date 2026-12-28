# SM-G988N · Production Debian 12 ARM64 Bring-Up & Physical B1–B3 Qualification (R1 → R11, 2026-12-24/25 KST)

**Status: QUALIFIED ON PHYSICAL SM-G988N (`samsung,z3q`, Qualcomm Snapdragon 865 `SM8250` / `kona`, `LUC`/`KOO`, `ro.revision=15`) — SpiralGalaxy's first Qualcomm port. Autonomous cold-boot native Debian 12 ARM64 server over Wi-Fi IPv6 SSH (`en0`) verified across 4 consecutive physical `6.18.0-spiral-g988n-r11` `DISK_OVERLAY` cold boots (Boot 0 + B1–B3), including a host-USB-unattached B3 cold boot completing in 14 seconds.**

For the later R14c internal modem experiment, see the [SDX55M qualification report](G988N-MODEM.md).

## 1. Hardware Root Causes Resolved (R1 → R11)

| Milestone | Hardware Symptom Observed on SM-G988N | Verified Root Cause | Surgical Fix |
|---|---|---|---|
| **R1 (Early Boot & Memory)** | Stock Samsung `abl` boots Android `boot.img` v2 (`page_size=4096`) and keeps TZ/PIL/splash/RKP carveouts live across 12 GiB DRAM | Mainline `sm8250-samsung-common.dtsi` lacks `SM-G988N` rev15 reserved-memory regions (`xbl_aop`, `removed_mem`, PIL, `cont_splash` @ `0x9c000000`, `sec_debug`/`ramoops`, `tima`/`rkp`/`uh_heap`) | Authored `sm8250-samsung-z3q.dts` with exact `live-fdt` memory map (`11.8 GiB` visible, `simpledrm` `1440×3200`) and added Android `boot.img` v2 support to `tools/pack_boot.py` with `uniLoader` |
| **R1 (Power / I2C0)** | `i2c-qcom-geni` failed to probe `MAX77705` PMIC/charger/USBC/fuel-gauge on QUP0 SE0 (`0x980000`) | Samsung SM8250 XBL sets `FIFO_IF_DISABLE` on QUP0 SE0 while retaining TrustZone ownership of GPI DMA channels | Ported `i2c_qcom_geni.r8q_force_fifo=1` (`i2c-qcom-geni-force-fifo.patch`, credit `sitsirK/r8q-arch`) to force SE-DMA/FIFO; `MAX77705` PASS2, `max77705-usbc`, and `max17042` fuel gauge probed cleanly |
| **R2–R8 (BCM4375B1 PCIe Wi-Fi)** | PCIe0 RC0 enumerated `[14e4:4475]` and transferred 1.27 MiB firmware/NVRAM to BAR2 TCM cleanly (`mis=0`), but firmware trapped in `brcmf_pcie_setup` (`FW failed to initialize`) | Live BAR2 TCM trap capture (`epc=0x187da2`, `r5=1001`) + Thumb-2 disassembly of `bcmdhd_sta.bin_b1` (`si_lhl_set_lpoclk` / `si_lhl_detect_lpo`) proved BCM4375B1 `PMU->pmustatus` advertises `PST_EXTLPOAVAIL` while the external PM8150 32.768 kHz sleep clock is inactive, triggering `ROMMABLE_ASSERT(0)` after 1001 polls. In addition, IPC shared protocol v7 requires `host_cap` at `sharedram_addr + 84` for RX data completions | Implemented both fixes cleanly in `brcmfmac-bcm4375-hostcap.patch`: (1) `host_cap = 0x00821407` at `shared+84` (credit `Bentlybro/z3s-mainline-linux`), and (2) `brcmf_fw_add_z3q_lpo_default()` injecting `lpo_select=2` (internal 32 kHz LPO2) in `brcmfmac/firmware.c` for `samsung,z3q`. Unmodified stock vendor firmware (`18.41.117`) and NVRAM (`nvram.txt_CS01_semco_b1`) boot in 0.4 s with native PCIe MSI (`irq=160`) and Stage-1 `arm-smmu` |
| **R9 (Multi-Device Runtime & Sparse USERDATA)** | Hardcoded `/dev/sda24` in `spiral-data-toggle`, uppercase-only `partition_name` validation, and racy `sleep 2` IPv6 DAD bind | SM8250 exposes lowercase GPT `PARTNAME=userdata` on `/dev/sda37` and accepts standard AOSP `28x12` Android sparse images over Odin/LOKE | Generalized `spiral-data-toggle` (`[device]` arg), `crates/spiral-catalog/src/port.rs`, and `runtime/initramfs-common/` DAD polling (`!tentative`) without per-device branching |
| **R10 → R11 (UFS Write-Window Guard)** | Boot 0 (`R9`) verified `SPGROOT1` (768 MiB), `SPGSSH01`, `SPGWIFI1`, and `state-4k.ext4` RO mount, then safely fell back to `DISK_RO` (`OVERLAY_RC=96`) | `guarded-sd-g988n.patch` compared `ufshc` MMIO base against `0x1d840000` instead of `0x01d84000` (`1d84000.ufshc`), causing `spiral_is_audited_ufs()` to reject `SPIRAL_ENABLE_DATA` with `-EPERM` | Corrected `mmio.start == 0x01d84000` in `guarded-sd-g988n.patch`, rebuilt clean production `6.18.0-spiral-g988n-r11` (`BOOT`-only flash), and verified `DISK_OVERLAY` activation inside `[26218496, 26742784)` |

## 2. Final Deployed Artifacts (Deterministic & Verified)

- **Partition `BOOT` (`/dev/sda23`)**: `boot-r11.img` (unsigned Android `boot.img` v2 repacked from verified stock `boot.img` via `tools/pack_boot.py`)
  - Kernel: `6.18.0-spiral-g988n-r11` (`CONFIG_ZONE_DMA32=y`, `CONFIG_OVERLAY_FS=y`, `guarded-sd-g988n.patch` + `spiral-write-window.h` intact)
  - Size: `58,966,032 B` (`8,142,832 B` headroom under 64 MiB `BOOT` partition)
  - SHA-256: `8573816b02f9131d47808e7179f6778100208c43312cbef0dfca3987ec3b33dc`
  - Flashed via `samloader flash -p BOOT ... --force` (zero `--pit`, `--erase`, or protected partition writes)
- **Partition `USERDATA` (`/dev/sda37`)**: `SM-G988N-USERDATA.simg` (untouched across `R9` → `R11` `BOOT` upgrade)
  - Layout: `768 MiB` sealed 4 KiB ext4 Debian 12 ARM64 rootfs + `4 KiB` `SPGROOT1` Ed25519 seal + zero gap + `256 MiB` bounded writable 4 KiB ext4 state filesystem (`[1 GiB, 1.25 GiB)`)
  - Sparse format: Standard AOSP `28x12` (`fhs=28, chs=12`), 100% RAW across `[0, 768 MiB + 4 KiB)`, `simg2img` round-trip verified byte-exact
  - Sparse size / SHA-256: `805,515,580 B` / `64ea66ad02a452a6b292015db342c3fff0fcd9a65e52654929cacebdf6196168`
  - Expanded 1.25 GiB raw SHA-256: `5ff3b4c0f2b4bac76d4e0d32dd75b3dc1c2aa1dad1757e2a2058c6045a93e97d`
  - State UUID: `85f161fa-1ba2-46db-9da2-e6760fed9f44` (write window `[26218496, 26742784)` 512 B sectors)
  - Fixture SHA-256: `0dd80ad1833fb6786b5f949fe286bc696d8b65d61ffe86440c7b6a3a34db933a`
  - Dedicated device SSH host public key: pinned locally in `production_known_hosts` (redacted from public docs)

## 3. Physical Boot 0 + B1–B3 Cold-Boot Verification Summary (`SM-G988N`)

All 4 `R11` cold boots authenticated autonomously over macOS Wi-Fi (`en0` → `fe80::53:47ff:fe98:8010:2222`, `UID=10001`) using **only** pre-pinned `production_known_hosts` (`StrictHostKeyChecking=yes`) with **zero USB credential injection**:

| Boot | Kernel | Transport / USB State | `uptime_seconds` | `BOOT_COUNT` | Distinct `BOOT_ID` | Power / Battery | Overlay / Fixture / `ramcheck` |
|---|---|---|---|---|---|---|---|
| **Boot 0** | `6.18.0-spiral-g988n-r11` | **Autonomous Wi-Fi `en0`** (`USB_LINK=configured`) | **15 s** | **`1`** | `af4005f0-a554-42a0-8438-50cd85241b53` | `100%`, `4.335 V`, `max77705` `online=1`, `Full` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B1** | `6.18.0-spiral-g988n-r11` | **Autonomous Wi-Fi `en0`** (`USB_LINK=configured`) | **16 s** | **`2`** | `dd86e390-0e2b-47b5-865e-6aa3be78994d` | `100%`, `4.335 V`, `max77705` `online=1`, `Full` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B2** | `6.18.0-spiral-g988n-r11` | **Autonomous Wi-Fi `en0`** (`USB_LINK=configured`) | **14 s** | **`3`** | `72c20206-c7b9-47ac-921e-fc7e8e59c256` | `100%`, `4.335 V`, `max77705` `online=1`, `Full` | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |
| **B3** | `6.18.0-spiral-g988n-r11` | **Autonomous Wi-Fi `en0`, ZERO HOST USB** (`USB_LINK=not attached`) | **14 s** | **`4`** | `ae5ed57b-9747-4f0b-b437-961baca6a77b` | `99%`, `4.337 V`, `max77705` `DCP` (`BC_STATUS 0x83`, no host data) | `DISK_OVERLAY`, `SPIRAL_DEBIAN_OK`, fixture exact, `RAM_RW_CLEANUP_OK` |

### Common Hardware Telemetry Verified Across Boot 0 and B1–B3
- `simple-framebuffer 9c000000.framebuffer: [drm] fb0: simpledrmdrmfb frame buffer device`
- `max77705 0-0066: accepting untested MAX77705 rev 0x2 (PASS2)` and `max77705-usbc 0-0025: MAX77705 USBC hw 0x1a fw 61.18`
- `qcom-pcie 1c00000.pcie: PCI host bridge to bus 0000:00` → `pci 0000:01:00.0: [14e4:4475] type 00 class 0x028000 PCIe Endpoint`
- `ufshcd-qcom 1d84000.ufshc` → `scsi host0: ufshcd` (`sda` 256 GB, 4 KiB logical blocks, `sda37` `userdata`)
- `MemTotal: 11817096 kB` (`Node 0, zone DMA: present 497920`, `Node 0, zone Normal: present 2621440`)
- `WLAN_operstate=up`, `WLAN_carrier=1`, `WLAN_rx_errors=0`, `WLAN_tx_errors=0`
- `spiral-arm64-smoke`: `mode="hardware"`, `model="SM-G988N"`, `arch="aarch64"`, `kernel="6.18.0-spiral-g988n-r11"`
- Local raw evidence logs archived offline outside Git (`host-only/g988n-build/evidence/{boot0-r11,b1,b2,b3}.txt`).

---

## 4. `r13-sctp` Server Upgrade, 3-Phone Multi-SoC Cluster & Live Inter-Phone 3GPP NGAP/GTP-U Verification (2026-12-26)

Upgraded physical `SM-G988N` to mainline **`6.18.0-spiral-g988n-r13-sctp`** (`boot-r13-sctp.img`, `59,473,936 B`, `7,634,928 B` headroom under 64 MiB `BOOT`, SHA-256 `6a70c7c7fe21397de1ac6354fa33f6c5b685257ebd2e8852846aec2b9459863f`) with the `8 GiB` bounded write window (`[26218496, 42995712)`) and native kernel **SCTP**, **GTP-U**, **WireGuard**, and **Podman/nftables** server primitives:

- **Boot 0 Auto-Expansion & Readiness**: Autonomous Wi-Fi boot (`BCM4375/5` FW `18.41.117`) into Debian 12 `:2223` with seamless `256 MiB → 7.5 GiB` ext4 overlay expansion, `11,539 MiB` total RAM (`11,164 MiB` free after full cluster services), `checksctp` → `SCTP supported`, `gtp: GTP module loaded`, `wireguard: WireGuard 1.0.0 loaded`, `nftables v1.0.6`.
- **Snapdragon 865 (`SM8250`) Crypto Benchmark**: OpenSSL SHA-256 (`16 KiB`, 8 threads) measured **`4,347.6 MB/s` (`4.35 GB/s`)** directly on physical silicon.
- **Live 3-Phone Multi-SoC Hardware Cluster (`SM-G955N` + `SM-G991N` + `SM-G988N`)**: Joined encrypted full-mesh WireGuard `wg0` as `10.77.0.3/24` alongside Galaxy S8+ (`10.77.0.1`, Exynos 8895) and Galaxy S21 (`10.77.0.2`, Exynos 2100) with `0%` packet loss (`5.1 ms` min RTT to S21, `7.9 ms` min RTT to S8+), 9/9 round-robin Caddy `:8089/cluster` balancing across all three phones' Podman OCI containers, and live 3-node Prometheus `:9100/metrics` federation.
- **Live Inter-Phone 3GPP N2 NGAP & N3 GTP-U Exchange**: Executed real 3GPP TS 29.281 **GTPv1-U `Echo Request → Echo Response`** (`10.77.0.3 → 10.77.0.2:2152` `open5gs-upfd`) and 3GPP TS 38.413 **NGAP `NGSetupRequest → NGSetupResponse`** over native kernel SCTP (`PPID=60`, `10.77.0.3 → 10.77.0.2:38412` `open5gs-amfd`, `amfName=spiral-amf0`, `PLMN=001-01`, `TAC=7`, `SST=1`, live Prometheus `gnb 1`) verified in `tshark` on `wg0`. See [`docs/OPEN5GS-SDR-BASEBAND-LAB.md`](OPEN5GS-SDR-BASEBAND-LAB.md).

---

## 5. `r14c-usb3-otg`: RF-Less 5G SA RAN Qualification & Safe USB 3.2 Gen 2 Dual-Role OTG (2026-12-26)

Upgraded physical `SM-G988N` to mainline **`6.18.0-spiral-g988n-r14c-usb3-otg`** (`boot-r14c-usb3-otg.img`, `59,756,560 B`, `7,352,304 B` headroom under 64 MiB `BOOT`, SHA-256 `9a2a69aff68f36766fe8f5c90373f6b56688bcf55ecfdf88510fdff3f55303e7`) with full **USB 3.2 Gen 2 (10 Gbps) Dual-Role OTG**, **MAX77705 CC/PD orientation & role policy**, and **fail-safe Wi-Fi dead-man's-switch recovery guard**:

- **Live RF-Less End-to-End 5G SA RAN (`OCUDU gNB dd68007` + `srsUE a5ed6e7`)**: Built native ARM64 (`cortex-a77+crypto`, `FFTW_ESTIMATE`, ZMQ + UHD plugins) container and attached live to physical Galaxy S21 (`10.77.0.2`) Open5GS 5GC over `wg0` (`Band n3`, `10 MHz FDD`, `52 PRBs`, `11.52 Msps`): full 3GPP TS 38.413 NGAP + 5G-AKA + PDU Session attach in **`762 ms`** (`4.18 s` total cold start), UPF `ping` **`20/20` (`0%` loss, avg `42.51 ms`)**, LAN gateway NAT `ping` **`5/5` (`0%` loss, avg `41.47 ms`)**, TCP **`5.04 Mbps` DL / `2.13 Mbps` UL**, **`0` late/underflow/overflow**, `gnb` `182% CPU / 2.68 GiB RSS`, battery **`30.8 °C`** constant.
- **Root Cause Fixed During Bring-Up (`r14 → r14b → r14c`)**: Isolating `phy-qcom-qmp-combo`, `dwc3-qcom-legacy`, and `max77705_usbc` as runtime modules on `r14b` captured an exact kernel Oops (`96000007`) at `drivers/usb/dwc3/core.c:1495` (`DWC3_LLUCTL(0)` at `0x0a60d024`): upstream `sm8250.dtsi` maps `usb@a600000` to only `0xcd00` bytes. Expanding `reg = <0x0 0x0a600000 0x0 0xe000>;` and removing the `maximum-speed` cap in `sm8250-samsung-z3q.dts` (alongside fixing `USBC_REG_MAX=0x7f`, non-blocking `max77705_usbc_probe()`, and `vreg_l18a_0p9 = 912 mV`) unlocked clean cold boot into **`super-speed-plus` (10 Gbps)**.
- **Live USB 3.2 Gen 2 Dual-Role & Charging Verification**:
  - Cold boot defaults safely to `role_policy=peripheral` with `a600000.usb` `state=configured`, **`current_speed=super-speed-plus` (`bcdUSB=0x0320`, `Device Speed=4`)**, keeping `usb0` recovery SSH active.
  - Running `spiral-usb-role host --lease 25` over Wi-Fi SSH brought up `xhci-hcd.2.auto` live with **Bus 01 (`480M`)** and **Bus 02 (`10000M` USB 3.1 Enhanced SuperSpeed)** while `max77705-charger` remained **`online=1` (`Full`, `+12.2 mA`)** (Power Role Sink decoupled from Data Role Host).
  - After `25.06 s`, the dead-man's-switch watchdog automatically tore down `xhci-hcd` and restored `peripheral` (`super-speed-plus`, `configured`, `usb0` `0%` loss) with zero reboot. See [`docs/OPEN5GS-SDR-BASEBAND-LAB.md`](OPEN5GS-SDR-BASEBAND-LAB.md#7-live-rf-less-end-to-end-5g-sa-verification-physical-galaxy-s20-ultra-gnb--srsue--galaxy-s21-open5gs-vs-x86_64-vm-baseline) for full tables and SDR PD-hub wiring instructions.
