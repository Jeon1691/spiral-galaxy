# SpiralGalaxy Open5GS 5G Core, SDR gNB & Phone Baseband Test Lab Guide

This guide documents how to run a self-contained **5G Standalone (SA) private test network** across SpiralGalaxy ARM64 devices (**Galaxy S21 `SM-G991N`** / **Galaxy S8+ `SM-G955N`** / **Galaxy S20 Ultra `SM-G988N`**) with native kernel **SCTP**, **Open5GS 5GC**, **srsRAN Project SDR gNB**, and **phone baseband observability**.

> **Mandatory RF & Legal Preconditions**
> - Operate RF transmitters **only** inside a closed RF Faraday chamber or over cabled RF coax with **30–60 dB inline attenuation** (plus DC blocks on SDR ports).
> - Use **ITU-T test PLMNs (`001-01` or `999-xx`)** and **programmable test USIMs** (`sysmoISIM-SJA2` / `sysmoISIM-SJA5`). `tools/gen_5g_lab.py` refuses commercial MCCs by default unless `--allow-custom-plmn` is explicitly passed.
> - Keep testing strictly scoped to devices you own and authorize.

---

## 1. Kernel Requirements: Native SCTP, GTP-U, TUN & USB SDR

3GPP 5G SA control-plane signaling between a gNB and the Open5GS AMF uses **NGAP over SCTP (IP protocol `132`, port `38412`)**, while the user plane carries **GTP-U (UDP port `2152`)** into the UPF's `ogstun` TUN interface.

SpiralGalaxy now enables native kernel SCTP + GTP-U across its mainline server fragments (`SM-G991N` `r3`, `SM-G955N`, `SM-G988N`, `ARM64-VIRT`) and provides the standalone [`profiles/ran-5g/kernel-5g-sctp-sdr.fragment`](../profiles/ran-5g/kernel-5g-sctp-sdr.fragment):

| Kernel Symbol | Purpose |
|---|---|
| `CONFIG_IP_SCTP=y` | Native Linux SCTP transport for 3GPP N2 NGAP (`:38412`), S1AP, and XnAP |
| `CONFIG_INET_SCTP_DIAG=y` | `ss -S` / socket diagnostics for active gNB ↔ AMF SCTP associations |
| `CONFIG_SCTP_DEFAULT_COOKIE_HMAC_SHA256=y` | SHA-256 SCTP INIT-ACK cookie authentication |
| `CONFIG_NF_CT_PROTO_SCTP=y` | Netfilter / `nftables` stateful tracking for SCTP associations |
| `CONFIG_TUN=y` & `CONFIG_GTP=y` | Open5GS UPF `ogstun` virtual interface and kernel GTP-U support |
| `CONFIG_IP_ADVANCED_ROUTER=y`, `CONFIG_IP_MULTIPLE_TABLES=y`, `CONFIG_NFT_MASQ=y` | Policy routing and `nftables` NAT for UE `10.45.0.0/16` data sessions |
| `CONFIG_USB_XHCI_HCD=y`, `CONFIG_USB_ACM=y`, `CONFIG_USB_NET_CDC_NCM=y`, `CONFIG_USB_NET_QMI_WWAN=y` | Optional USB3/USB2 SDR & baseband diag host drivers on USB-host-capable nodes |

Verify live kernel readiness on any SpiralGalaxy node using the generated `verify-sctp-kernel.sh` (or `checksctp` from `lksctp-tools`):

```sh
checksctp
ls -l /dev/net/tun /proc/net/sctp/assocs
```

---

## 2. Recommended Split-Plane Topology (Zero-Risk Recovery)

| Role | Host | Notes |
|---|---|---|
| **Open5GS 5GC + MongoDB + `ogstun` NAT + Prometheus** | **Galaxy S21 (`SM-G991N`, `r3` SCTP kernel)** (`10.77.0.2/24` over `wg0`) | Exynos 2100 8-core (`4.39 GB/s` SHA-256), `5.86 GiB` RAM, `1.4 GB/s` UFS 3.1, keeps USB gadget recovery intact (`dr_mode="peripheral"`) |
| **Monitoring / Secondary Gateway / Failover** | **Galaxy S8+ (`SM-G955N`, `r31`)** (`10.77.0.1/24` over `wg0`) | Scrapes Open5GS AMF `:9090` + node metrics over `wg0` |
| **SDR-Attached gNB (`srsRAN Project`)** | **Linux USB 3.0 Host + USRP B210 / BladeRF 2.0 / LimeSDR** (`10.77.0.3/24`) | Connects to S21 AMF (`10.77.0.2:38412` SCTP) and UPF (`10.77.0.2:2152` GTP-U) over LAN or WireGuard `wg0` |
| **Phone Baseband DUT** | **Target Test Handset with `001-01` Test USIM inside RF Shield Box** | Connected over cabled coax + 30–60 dB attenuators to SDR TX/RX ports (or short-range inside closed Faraday cage) |

---

## 3. Step-by-Step Bring-Up

### Step A — Generate Lab Configs
```bash
python3 tools/gen_5g_lab.py \
  --spec profiles/ran-5g/topology.example.json \
  --out ./ran-5g-bundle
```

### Step B — Zero-RF End-to-End Sanity Check (ZeroMQ Loopback)
Before enabling any SDR RF output, validate the full **SCTP NGAP Setup → 5G-AKA Registration → PDU Session Establishment → `ogstun` ICMP/HTTP** path using `gnb-zmq.yaml` + `ue-zmq.conf` over TCP ZeroMQ:
1. Start Open5GS 5GC on the SpiralGalaxy phone (`run-open5gs-podman.sh`) and provision subscriber `001010000000001` (`provision-test-ue.sh`).
2. Start `gnb -c gnb/gnb-zmq.yaml` and confirm `NG Setup Response` in `amf.log` (`ss -S` shows `ESTAB` on port `38412`).
3. Start `srsue ue/ue-zmq.conf` and verify `10.45.0.x` IP assignment + `ping` through `ogstun`.

### Step C — Attach Physical SDR (`USRP B210` / `BladeRF` / `LimeSDR`)
1. Confirm USB 3.0 enumeration: `uhd_find_devices` (USRP) or `SoapySDRUtil --find` (LimeSDR / BladeRF / PlutoSDR).
2. Download UHD FPGA images once if using USRP: `uhd_images_downloader`.
3. For reliable COTS phone baseband attach on 5G NR (`n78` / `n7` / `n3`), verify frequency stability (USRP B210 with internal TCXO works for short tests; an external 10 MHz GPSDO with `sdr_clock: "external"` is strongly recommended for commercial handsets).
4. Start inside the closed RF shield box: `gnb -c gnb/gnb-sdr.yaml`.

### Step D — Program Test USIM & Configure Phone Baseband DUT
1. Write test subscriber credentials (`PLMN 001-01`, `IMSI`, `K`, `OPc`, `5G SUCI` / `UST` bits) onto a programmable `sysmoISIM-SJA2` or `sysmoISIM-SJA5` card using `pySim-prog.py` (exact command printed by `provision-test-ue.sh`).
2. Insert the test USIM into the DUT phone, set **5G Standalone (NR-Only)** mode (e.g., `*#*#4636#*#*` → `NR only` or Samsung Band Selection), toggle Airplane Mode off/on, and manually select `001 01` (`Spiral5G`) if automatic PLMN scan does not immediately latch.

---

## 4. Phone Baseband Capture & Protocol Analysis

Run `baseband/capture-baseband-test.sh` during attach/paging/handover/PDU-session tests to record synchronized artifacts:
1. **Network-Side Signaling (`5g-core-ngap-gtpu.pcap` + `gnb_ngap.pcap` + `gnb_mac.pcap` + `gnb_rlc.pcap`)**:
   - Inspect in Wireshark / `tshark` with filters: `ngap`, `nas-5gs`, `nr-rrc`, `mac-nr`, `gtp`.
   - `capture-baseband-test.sh` automatically exports a TSV timeline (`5g-signaling-summary.tsv`) of every NGAP/NAS-5GS/GTP message.
2. **Handset Radio Framework Telemetry (Read-Only ADB)**:
   - `adb logcat -b radio` (`RIL` / `NR_SA` registration state, RRC release causes, NAS reject cause codes)
   - `adb shell dumpsys telephony.registry` (cell identity, PCI, ARFCN, RSRP/RSRQ/SINR, PDU session IP)
3. **Modem Diagnostic Interfaces (Lab Research Reference)**:
   - **Samsung Exynos (Shannon baseband)**: `/dev/umts_dm0` (DM/SCAT protocol on rooted lab DUTs via open-source `scat -t sec`)
   - **Qualcomm Snapdragon basebands**: `/dev/diag` (QCDM via open-source `scat -t qc`)
   - Compare simultaneous modem-side OTA RRC/NAS logs against `gnb_mac.pcap` and `5g-core-ngap-gtpu.pcap` for exact end-to-end baseband state-machine correlation.

---

## 5. Live Hardware Verification on Physical Galaxy S21 (`SM-G991N` `r3`)

Verified live on physical Korean **Samsung Galaxy S21 5G (`SM-G991N`)** running mainline **`7.3.0-rc5-spiral-g991n-r3`** alongside the active `SM-G955N ↔ SM-G991N` WireGuard cluster (`wg0 10.77.0.2/24`, `r2` ACPM `S6SY792` touch intact):

| Verification Gate | Live Measurement on Physical `SM-G991N` (`r3`) |
|---|---|
| **Kernel SCTP & GTP-U** | `dmesg`: `sctp: Hash tables configured (bind 256/256)`, `gtp: GTP module loaded (pdp ctx size 128 bytes)`; `checksctp` → `SCTP supported`; `verify-sctp-kernel.sh` → `SPIRAL_5G_KERNEL_READY_OK` |
| **UPF TUN & `nftables` NAT** | `ogstun` `UP` (`10.45.0.1/16`), `table ip spiral_5gc_nat` `postrouting` `masquerade` for `10.45.0.0/16` → `wlan0` |
| **Full 5G SA Core Stack (12/12 OCI Containers `Up`)** | Podman ARM64 `docker.io/library/mongo:7` (`127.0.0.1:27017`) + all 11 `docker.io/gradiant/open5gs:2.7.2` NFs (`nrfd`, `scpd`, `ausfd`, `udmd`, `udrd`, `pcfd`, `nssfd`, `bsfd`, `amfd`, `smfd`, `upfd`) running simultaneously |
| **SBI Mesh, MongoDB & PFCP** | All SBI NFs registered in NRF (`Heartbeat:10s`), `udrd` + `pcfd` connected to `mongodb://127.0.0.1/open5gs`, `smfd` (`127.0.0.4:8805`) ↔ `upfd` (`127.0.0.7:8805`) `PFCP associated` |
| **Test USIM Provisioning** | `provision-test-ue.sh` inserted `IMSI 001010000000001` (`PLMN 001-01`, `SST 1`, `DNN internet`) into `open5gs.subscribers` (`MONGO_SUBSCRIBERS=1`) |
| **Live NGAP SCTP (`:38412`) & GTP-U (`:2152`)** | `open5gs-amfd` listening on `sctp 10.77.0.2:38412` + Prometheus `127.0.0.1:9090/metrics`; `open5gs-upfd` on `udp 10.77.0.2:2152`. Active `IPPROTO_SCTP` probe captured complete `INIT → INIT_ACK → COOKIE_ECHO → COOKIE_ACK → SHUTDOWN → SHUTDOWN_ACK → SHUTDOWN_COMPLETE` sequence via `tshark`, logged by AMF as `gNB-N2 accepted[10.77.0.2]` (`[Added] Number of gNBs is now 1`, `max_num_of_ostreams : 30`) |
| **Total Live Footprint** | `453–496 MiB` RAM used out of `5,725 MiB` total (`5,229 MiB` available) for the full 12-container 5G SA Core + Debian server + DRM UI (`amfd` RSS `26.3 MiB`) |

---

## 6. Live Inter-Phone 3GPP N2 NGAP & N3 GTP-U Verification (`SM-G988N ↔ SM-G991N ↔ SM-G955N`)

Verified live across **three physical smartphones spanning three distinct SoC generations** connected over an encrypted full-mesh WireGuard overlay (`10.77.0.1 ↔ 10.77.0.2 ↔ 10.77.0.3`, `0%` packet loss):

| Node | Physical Phone & SoC | Mainline Kernel | Live Cluster & 5G Role |
|---|---|---|---|
| `10.77.0.1` | Samsung Galaxy S8+ (`SM-G955N`, Exynos 8895) | `6.18.0-spiral-g955n-r31` | Monitoring / Prometheus federation / Caddy `:8089/cluster` / Podman OCI |
| `10.77.0.2` | Samsung Galaxy S21 5G (`SM-G991N`, Exynos 2100) | `7.3.0-rc5-spiral-g991n-r3` | **12-container Open5GS 2.7.2 5G SA Core** (`AMF SCTP :38412`, `UPF GTP-U :2152`, `ogstun`) + Caddy + Podman |
| `10.77.0.3` | Samsung Galaxy S20 Ultra 5G (`SM-G988N`, Qualcomm Snapdragon 865 `SM8250`, `11.5 GiB` RAM) | `6.18.0-spiral-g988n-r13-sctp` | **SCTP + GTP-U RAN / Compute Node** (`checksctp` supported, `7.5 GiB` auto-expanded overlay, `4.35 GB/s` SHA-256, `374 MiB` used / `11,164 MiB` free) + Caddy + Podman |

### Verified Live Cross-Phone 3GPP Protocol Exchanges (Captured via `tshark` on `wg0`)
1. **3GPP TS 29.281 N3 GTPv1-U Echo (`10.77.0.3` → `10.77.0.2:2152`)**:
   - `tshark`: `GTP Echo request` (`10.77.0.3 → 10.77.0.2`) → `GTP Echo response` (`10.77.0.2 → 10.77.0.3`, Recovery IE `0x0e00`) served live by S21's `open5gs-upfd`.
2. **3GPP TS 38.413 N2 NGAP Setup Over Kernel SCTP (`PPID=60`, `10.77.0.3` → `10.77.0.2:38412`)**:
   - Complete SCTP 4-way handshake (`INIT → INIT_ACK → COOKIE_ECHO → COOKIE_ACK`) across WireGuard `wg0` (`5.1 ms` min RTT), followed by ASN.1 APER `NGSetupRequest` (`gNB-ID=411`, `PLMN=001-01`, `TAC=7`, `SST=1`).
   - S21 `open5gs-amfd` accepted the gNB association (`gNB-N2 accepted[10.77.0.3]`, `[Added] Number of gNBs is now 1`, `max_num_of_ostreams : 30`), incremented its Prometheus metric to **`gnb 1`** (`/proc/net/sctp/assocs` showing `10.77.0.2:38412 <-> *10.77.0.3`), and returned a decoded **`NGSetupResponse`** (`amfName=spiral-amf0`, `GUAMI PLMN=001-01`, `AMFRegionID=2`, `AMFSetID=1`, `SST=1`).
3. **3-Phone Multi-SoC HA Cluster Verification**:
   - 9 consecutive requests to `:8089/cluster` balanced 3/3/3 round-robin across `SM-G991N` (Exynos 2100) → `SM-G988N` (Snapdragon 865) → `SM-G955N` (Exynos 8895), with live Prometheus `:9100/metrics` federation across all three phones.
