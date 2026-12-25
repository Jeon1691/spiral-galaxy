# Samsung Galaxy S21 5G (`SM-G991N`) Qualification & Live Physical 2-Phone Cluster Report

- **Date**: 2026-12-25
- **Target Port**: `samsung/KR/SM-G991N` (`o1s` / `o1sksx`, `SKC`, Exynos 2100, 8 GiB LPDDR5, 256 GB UFS 3.1)
- **Kernel**: Mainline Linux `7.3.0-rc5-spiral-g991n-r1` (Gates 0–3, B0–B3 & cluster) → `7.3.0-rc5-spiral-g991n-r2` (`+` live ACPM `S2MPS23 LDO27` / `S2MPS24 LDO21` `S6SY792` touchscreen) → `7.3.0-rc5-spiral-g991n-r3` (`+` native kernel SCTP/GTP-U & live 12-container Open5GS 2.7.2 5G SA Core)
- **Userland**: Sealed Debian 12 (`bookworm`) ARM64 (`SPGROOT1` 768 MiB Ed25519 + streaming SHA-256) + `8 GiB` bounded ext4 overlay + `1 GiB` Slot B A/B OTA bay
- **Cluster Peer**: Physical Samsung Galaxy S8+ (`samsung/KR/SM-G955N`, Exynos 8895, `6.18.0-spiral-g955n-r31`, Slot B `CONFIRMED`, `wg0 10.77.0.1/24`)
- **Result**: **`PASS` — Promoted to `hardware-verified` + Live Physical 2-Phone Cluster Verified Across HA Failover & B1–B3 Cold-Boot Auto-Heal**

---

## 1. Executive Summary

Physical bring-up of the Korean Samsung Galaxy S21 5G (`SM-G991N`) succeeded on the first boot of every gate:

1. **Gate 0–1 (RAM-Only Mainline Linux `7.3.0-rc5` + UFS Audit)**: Flashed `BOOT` (`/dev/sda13`) only. Booted straight into `7.3.0-rc5-spiral-g991n-r1` with `USERDATA_AUDIT_OK DEVICE=sda34 START_512B=27082752 SIZE_512B=472694784 UFS_READ_ONLY`, `5.86 GiB` RAM, `simpledrm` `1080×2400`, `s6e3fab-bl` backlight, `MAX77705` charger/`max17042` fuel gauge, 7-channel ACPM TMU, hardware keys, and USB ECM SSH.
2. **Gate 2 (`BCM4375B1` PCIe Wi-Fi)**: `brcmfmac` (`14e4:4475`, FW `18.41.117`) associated autonomously in 7 s (`WIFI_CONNECTED LINK_LOCAL_ONLY fe80::53:47ff:fe99:1010`), `0` RX/TX errors.
3. **Gate 3 (Sealed Debian 12 + Live Write-Guard Proof + B0–B3 Cold Boots)**: Flashed `USERDATA` (`/dev/sda34`, AOSP `28x12` sparse, `805,515,580 B`, `simg2img`-verified). All four consecutive cold boots (Boot 0 + B1 + B2 + **B3 host-USB-unplugged battery-only**) authenticated autonomously over Wi-Fi using pre-pinned host keys (`StrictHostKeyChecking=yes`, zero USB credentials).
4. **Live Kernel Write-Window Enforcement Proof**: Direct I/O write attempt to `/dev/sda1` (`sector 8192`, outside `[29179904, 48054272)`) was immediately rejected inside the kernel SCSI `sd` driver (`critical target error, dev sda, sector 8192` → `Remote I/O error`).
5. **Hardware Touch Bring-Up (`r2`)**: Added real ACPM PMIC regulators for `SM-G991N`'s `o1s`-specific touch rails — master `S2MPS23 LDO27` (`0x5F`, `pmic-chan=0`, `0x2C → 0xEC`, `1.80 V`) and slave `S2MPS24 LDO21` (`0x54`, `pmic-chan=1`, `0x28 → 0xF0`, `3.00 V`) — plus `-EPROBE_DEFER` propagation in `sec_common_fn.c` / `slsi_core.c` ([`o1s-touch-acpm-rails.patch`](../devices/samsung/sm-g991n/kernel/patches/o1s-touch-acpm-rails.patch)). Verified live `S6SY792` (`TOUCH DEVICE ID: 53 45 37 92 00`, `nTX:16 nRX:35`, `1080×2400`) bound directly to `spiral-drm-ui` v2 (`/dev/input/event3`).
6. **Physical Multi-Phone Hardware Cluster (`SM-G955N ↔ SM-G991N`)**: Formed a live, autonomous two-phone cluster over direct phone-to-phone encrypted kernel WireGuard `wg0` (`10.77.0.1/24 ↔ 10.77.0.2/24`, `3.85–4.90 ms` RTT, `0%` loss), bidirectional Prometheus `node_exporter` scraping, symmetric Caddy `:8089/cluster` round-robin load balancing across Podman OCI containers on both phones, verified live HA failover during S21 reboot, and confirmed zero-touch cluster auto-heal across B1, B2, battery-only B3, and `r2`.

---

## 2. Production Artifact Provenance

| Artifact | Size | SHA-256 | Notes |
|---|---|---|---|
| `SM-G991N-USERDATA.simg` (`aosp-28x12`) | `805,515,580 B` | `b4365310a2e28538bee0a5d55e630f6d562522408c7d38678e6c511d2917a540` | `simg2img` round-trip verified against raw SHA-256 `22dbf037d4ca67ccb214abcaf53e4de295b900abd16ae8918e7bd7815ad89c98` |
| Sealed Debian 12 `rootfs.ext4` (`768 MiB`) | `805,306,368 B` | `05872260a80f72d648962ff6207fa7e7741757aa6244cf86e46422f40fe29a00` | Signed offline with `SPGROOT1` Ed25519 seal |
| Initial `state.ext4` (`256 MiB` → auto-expanded `8192 MiB`) | `268,435,456 B` | `8201a80b60c5e193fd3edf8ce7b5be3dee75afa7d09d2c86811018fdca02d63d` | `STATE_UUID=9910e210-5a21-4f88-9b34-01552100a001`, `FIXTURE_SHA256=cdbcb0f05ca166f911c5b538477235cb9285b98d26106b40c44b99ba1b9142cf` |
| `boot-g991n-r1.img` (`7.3.0-rc5-spiral-g991n-r1`) | `67,108,864 B` | `fd4d74653e5faa6e47ffa54f84c4398d89625192fda2559e106dbe36fbf52404` | Gate 1–3, B0–B3 & cluster baseline |
| `boot-g991n-r2.img` (`7.3.0-rc5-spiral-g991n-r2`) | `67,108,864 B` | `39dd84e579fff455932f2eddc9a009712db875fa06cd09bdce73dcb2301ca4de` | Adds real ACPM `S2MPS23 LDO27` + `S2MPS24 LDO21` touch rails & `-EPROBE_DEFER` fix |
| `boot-g991n-r3.img` (`7.3.0-rc5-spiral-g991n-r3`) | `67,108,864 B` | `5e1b60de660c26dc89befe3628277024db69fe43e40505a785284fbff63824a0` | Adds native kernel `CONFIG_IP_SCTP=y`, `CONFIG_INET_SCTP_DIAG=y`, `CONFIG_NF_CT_PROTO_SCTP=y`, `CONFIG_GTP=y` while preserving `r2` ACPM touch |

---

## 3. Boot 0 + B1–B3 Physical Cold-Boot & `r2` Verification Matrix

All sessions authenticated over Wi-Fi (`fe80::53:47ff:fe99:1010:2222`, `StrictHostKeyChecking=yes` with pre-pinned host key) with `FIXTURE_SHA256=cdbcb0f05ca166f911c5b538477235cb9285b98d26106b40c44b99ba1b9142cf` and `OVERLAY_HEALTH=SPIRAL_DEBIAN_OK`:

| Boot | Kernel | `BOOT_COUNT` | `BOOT_ID` | Power / USB State | Overlay & Services | Cluster Auto-Heal (`wg0` RTT / LB) |
|---|---|---|---|---|---|---|
| **Boot 0** | `r1` | `1` | `bed96702-4539-44a2-9286-30364882abcd` | USB `configured`, `100%`, `4.321 V`, `34.5 °C` | `OVERLAY_EXPANDED 65536->2097152 (8192 MiB)`, `DEBIAN_SSHD_READY :2223` | Baseline + live `/dev/sda1` write-guard rejection proved |
| **B1** | `r1` | `2` | `7e8f81a5-dbf7-4741-b3b1-22db78fef2e8` | USB `configured`, `100%`, `4.328 V`, `34.5 °C` | `8192 MiB`, `8/8` autostart services `OK` | HA failover to `SM-G955N` during reboot; auto-healed `4.26 ms` RTT, 0% loss, 4/4 `SM-G991N ↔ SM-G955N` |
| **B2** | `r1` | `3` | `d2210e29-9fae-4149-9866-624b4101c27d` | USB `configured`, `100%`, `4.325 V`, `34.5 °C` | `8192 MiB`, `8/8` autostart services `OK` | Auto-healed `4.20 ms` RTT, 0% loss, 4/4 `SM-G991N ↔ SM-G955N` |
| **B3 (Battery-Only)** | `r1` | `4` | `576ca0f7-bf2d-4302-9f7d-82de2c0a5eb9` | **`USB_LINK=not attached`**, `charger_online=0`, `Discharging 99%`, `4.233 V`, `-823 mA`, `34.5 °C` | `8192 MiB`, `8/8` autostart services `OK` | Auto-healed `4.58 ms` RTT, 0% loss, 4/4 `SM-G991N ↔ SM-G955N` |
| **`r2` Touch Boot** | `r2` | `8` | `2a8498b6-1036-481e-94d4-445adaa14733` | USB `configured`, `100%`, `4.315 V`, `34.5 °C` | `8192 MiB`, `8/8` `OK`, `S6SY792` touch live on `event3` (`spiral-drm-ui`) | Auto-healed `4.22 ms` min RTT, 0% loss, 4/4 `SM-G991N ↔ SM-G955N` |

*(Note: `BOOT_COUNT` incremented cleanly across intermediate `r2` verification cycle; `FIXTURE_SHA256` and all 8 persistent `/etc/spiral/autostart.d/*` services remained intact with zero storage corruption.)*

---

## 4. Live ACPM PMIC Touch Rail Bring-Up (`r2`)

Booting `7.3.0-rc5-spiral-g991n-r2` proved why `o1s` differs from `t2s` (where `S2DOS05` sits on `hsi2c_1`): on `SM-G991N`, the bootloader leaves both ACPM touch rails disabled (`bits[7:6] = 00`), causing `hsi2c_8` SDA/SCL pull-ups to remain unpowered until the kernel explicitly enables both LDOs over ACPM IPC:

```text
[    0.473253] t2s_s2mps23_ldo25 power-management:tsp-io: ACPM PMIC(chan=0) LDO tsp_io ctrl=0x5f pre=0x2c post=0xec enabled=1
[    0.473529] tsp_avdd: Bringing 2800000uV into 3000000-3000000uV
[    0.481235] t2s_s2mps23_ldo25 power-management:tsp-avdd: ACPM PMIC(chan=1) LDO tsp_avdd ctrl=0x54 pre=0x28 post=0xf0 enabled=1
[    0.482683] input: sec_touchscreen as /devices/platform/105d00c0.usi/105d0000.i2c/i2c-2/2-0048/input/input3
[    0.589415] slsi_ts 2-0048: [sec_input] slsi_ts_hw_init: power enable
[    0.589580] slsi_ts 2-0048: [sec_input] slsi_ts_hw_init: TOUCH DEVICE ID : 53, 45, 37, 92, 00
[    0.602627] slsi_ts 2-0048: [sec_input] slsi_ts_hw_init: TOUCH STATUS : 20 || 00, 03, 01, 00
[    0.783451] slsi_ts 2-0048: [sec_input] slsi_ts_hw_init: nTX:16, nRX:35,  rX:4095, rY:4095, dX:1079, dY:2399
```

- `regulator.3`: `name=tsp_io state=enabled uV=1800000` (`S2MPS23 LDO27`, master `chan=0`)
- `regulator.4`: `name=tsp_avdd state=enabled uV=3000000` (`S2MPS24 LDO21`, slave `chan=1`)
- `spiral-drm-ui` v2 opened `/dev/dri/card0`, `/dev/input/event0` (Vol keys), `/dev/input/event2` (Power key), `/dev/input/event3` (`sec_touchscreen`), and `/dev/input/event4` (`sec_touchpad`).

---

## 5. Physical Silicon Performance Benchmark (Exynos 2100 + UFS 3.1)

Measured directly on physical `SM-G991N` running all 8 persistent micro-server services:

| Benchmark | Measured Result | Thermal / Comparison |
|---|---|---|
| UFS 3.1 (`G4 L2`) Direct-I/O Sequential Read (`512 MiB`) | **`1.4 GB/s`** (`0.380 s`) | `SAMSUNG KLUEG8UHDC-B0E1` via `13100000.ufs` |
| OpenSSL SHA-256 (16 KiB, 1 thread) | **`448.1 MB/s`** | `62 °C` peak (`big_thermal`) |
| OpenSSL SHA-256 (16 KiB, 4 threads) | **`2,195.8 MB/s`** (`4.90×`) | `65 °C` peak (`big_thermal`) |
| OpenSSL SHA-256 (16 KiB, 8 threads) | **`4,394.3 MB/s` (`4.39 GB/s`, `9.8×` scaling)** | **`66 °C` peak** (`~10×` S8+ Exynos 8895's `430.8 MiB/s`) |

---

## 6. Live Physical 2-Phone Hardware Cluster (`SM-G955N ↔ SM-G991N`)

Both phones run 24/7 native Debian 12 ARM64 simultaneously and form a symmetric, encrypted peer-to-peer cluster directly over Wi-Fi with zero host mediation:

| Node | Device / SoC | Kernel | WireGuard `wg0` | Autostart Services | Workloads |
|---|---|---|---|---|---|
| **Node 1** | Samsung Galaxy S8+ (`SM-G955N`, Exynos 8895) | `6.18.0-spiral-g955n-r31` (Slot B `CONFIRMED`) | `10.77.0.1/24` (`:51820`) | `6/6` `OK` | Nginx, Cron, `prometheus-node-exporter :9100`, Caddy `:8089`, Podman `busybox:musl :8090`, WireGuard `wg0` |
| **Node 2** | Samsung Galaxy S21 5G (`SM-G991N`, Exynos 2100) | `7.3.0-rc5-spiral-g991n-r2` | `10.77.0.2/24` (`:51820`) | `8/8` `OK` | `spiral-drm-ui` v2, `spiral-battery-guard`, Nginx `:8088`, Cron, `prometheus-node-exporter :9100`, Caddy `:8089`, Podman `busybox:musl :8090`, WireGuard `wg0` |

### Verified Cluster Properties
- **Direct Phone-to-Phone Encrypted WireGuard Mesh**: `3.85–5.90 ms` steady-state RTT, `0%` packet loss, `persistent keepalive: 25 s`.
- **Bidirectional Prometheus Metrics Federation**: S8+ scrapes `http://10.77.0.2:9100/metrics` (`SM-G991N`, `7.3.0-rc5-spiral-g991n-*`) and S21 scrapes `http://10.77.0.1:9100/metrics` (`SM-G955N`, `6.18.0-spiral-g955n-r31`, 24 custom `spiral_*` gauges) over `wg0`.
- **Symmetric Round-Robin OCI Load Balancing (`:8089/cluster`)**: Both Caddy gateways distribute HTTP requests across `10.77.0.1:8090` (S8+ Podman) and `10.77.0.2:8090` (S21 Podman), verified `SM-G991N ↔ SM-G955N` alternating 6/6 from S8+ and 4/4 from S21.
- **Live High-Availability Failover & Zero-Touch Auto-Heal**:
  - While S21 rebooted during B1, S8+ Caddy automatically detected `10.77.0.2:8090` unhealthy and served `100%` of requests from local `SM-G955N` with zero dropped responses.
  - Across **B1, B2, battery-only B3, and `r2`**, within seconds of S21 booting back onto Wi-Fi, `60-wireguard.sh` re-established the encrypted `wg0` tunnel and both gateways automatically resumed `SM-G991N ↔ SM-G955N` round-robin load balancing with zero manual intervention.

---

## 7. Live 5G SA Core (`Open5GS 2.7.2`) & Native SCTP/GTP-U Verification (`r3`)

Flashing `boot-g991n-r3.img` (`BOOT` only, zero `USERDATA` wipe) added built-in Linux kernel **SCTP (`IPPROTO_SCTP=132`)** and **GTP-U (`CONFIG_GTP=y`)** while keeping `r2` ACPM `S6SY792` touch and the `SM-G955N ↔ SM-G991N` WireGuard mesh intact:

- **Kernel & Data Plane**: `checksctp` → `SCTP supported`, `/proc/net/sctp` active, `gtp: GTP module loaded`, `ogstun` (`10.45.0.1/16`) configured with `nftables` `spiral_5gc_nat` `masquerade` out `wlan0`.
- **12/12 Live ARM64 OCI Containers (`Podman`)**: `spiral-5gc-mongo` (`mongo:7` on `127.0.0.1:27017`) plus all 11 `gradiant/open5gs:2.7.2` 5G SA NFs (`nrfd`, `scpd`, `ausfd`, `udmd`, `udrd`, `pcfd`, `nssfd`, `bsfd`, `amfd`, `smfd`, `upfd`) running simultaneously using only **`453–496 MiB` / `5,725 MiB`** total system RAM.
- **Verified Signaling & Subscriber Readiness**: All SBI NFs registered in NRF (`Heartbeat:10s`), `smfd ↔ upfd` `PFCP associated` (`127.0.0.4:8805 ↔ 127.0.0.7:8805`), test USIM subscriber `001010000000001` (`PLMN 001-01`) provisioned (`MONGO_SUBSCRIBERS=1`), `open5gs-upfd` bound to `udp 10.77.0.2:2152`, and `open5gs-amfd` bound to `sctp 10.77.0.2:38412` (verified via live `IPPROTO_SCTP` 4-way handshake `INIT`/`INIT_ACK`/`COOKIE_ECHO`/`COOKIE_ACK` captured in `tshark` and accepted in `amf.log` as `gNB-N2 accepted[10.77.0.2]`, `Number of gNBs is now 1`). See [`docs/OPEN5GS-SDR-BASEBAND-LAB.md`](OPEN5GS-SDR-BASEBAND-LAB.md) for the full SDR gNB & phone baseband lab workflow.
