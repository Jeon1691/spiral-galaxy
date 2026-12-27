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

---

## 7. Live RF-Less End-to-End 5G SA Verification: Physical Galaxy S20 Ultra gNB + srsUE ↔ Galaxy S21 Open5GS vs x86_64 VM Baseline

Before attaching a physical USB 3.0 SDR, we validated a **complete, zero-RF 5G Standalone (SA) stack** running a real **OCUDU gNB (`dd68007`)** + **srsRAN_4G `srsUE` (`a5ed6e7`)** directly on physical **Galaxy S20 Ultra (`SM-G988N`, Snapdragon 865)** connected over encrypted WireGuard `wg0` (`10.77.0.3 ↔ 10.77.0.2`) to physical **Galaxy S21 (`SM-G991N`) Open5GS 2.7.2 5GC**, benchmarked apples-to-apples against an x86_64 reference VM (`6 vCPU Intel Core i9-10900KF`, `6 GiB RAM`, identical commits and RF parameters: `Band n3`, `10 MHz FDD`, `52 PRBs`, `11.52 Msps`, `15 kHz SCS`, `dl_arfcn=368500`, `64QAM`, ZeroMQ RF-less).

### ARM64 Build Notes ([`profiles/ran-5g/Dockerfile.ran-zmq-uhd-arm64`](../profiles/ran-5g/Dockerfile.ran-zmq-uhd-arm64))
- Compiled specifically for Snapdragon 865 (`-DMCPU=cortex-a77+crypto` for OCUDU, `-DGCC_ARCH=armv8.2-a+fp16+dotprod+crypto` for `srsRAN_4G`) with both `libsrsran_rf_zmq.so` and `libsrsran_rf_uhd.so` (UHD SDR ready).
- Patched `srsRAN_4G` cold-start FFTW planning (`FFTW_MEASURE → FFTW_ESTIMATE` in `dft_fftw.c` and `cedron_freq_estimator.c`), reducing ARM64 `srsue` PHY startup from `>180 s` (exhaustive FFTW timing sweep) to **`< 1 s`** (`2.13 s` full 5G SA attach).

### Decoded 3GPP TS 38.413 Live Inter-Phone Control & User Plane (`tshark` on `gnb_ngap.pcap`)
- Complete end-to-end 5G SA attach in **`762 ms`** across physical `SM-G988N ↔ wg0 ↔ SM-G991N`:
  `NGSetupRequest → NGSetupResponse (19.4 ms) → InitialUEMessage (Registration request) → DownlinkNASTransport (5G-AKA Authentication request) → UplinkNASTransport (Authentication response) → Security mode command/complete → InitialContextSetupRequest/Response → PDUSessionResourceSetupRequest/Response` (UE IP `10.45.0.2` / `10.45.0.3` assigned by S21 Open5GS SMF/UPF).

### Apples-to-Apples Benchmark: Physical 2-Phone 5G SA vs x86_64 VM Reference (PCAP-Off)

| Metric (Band n3, 10 MHz FDD, 52 PRBs, 11.52 Msps, ZMQ) | x86_64 VM Reference (i9-10900KF, 6 vCPU, local loopback) | Physical 2-Phone (`SM-G988N` RAN ↔ `wg0` ↔ `SM-G991N` 5GC) |
|---|---|---|
| **gNB Ready / UE Attach Time** | Cold stack `29.0 s` (`10.45.1.2`) | **`2.04 s` gNB + `2.13 s` UE = `4.18 s`** (`10.45.0.3`) |
| **UPF `ping` (20 pkts @ 0.2 s)** | `19/20` (`5%` loss), `19.53 / 30.70 / 38.84 ms` | **`20/20` (`0%` loss)**, `31.36 / 42.51 / 54.03 ms` |
| **LAN Gateway NAT `ping` (via `ogstun` masquerade)** | `3/3` (`0%` loss), avg `28.74 ms` | **`5/5` (`0%` loss)**, avg `41.47 ms` |
| **TCP Throughput (DL / UL)** | `24.59 Mbps` / `5.47 Mbps` | **`5.04 Mbps` / `2.13 Mbps`** (see note below) |
| **Real-Time RF Timing Stability** | Clean | **`0` late / `0` underflow / `0` overflow** |
| **RAN Process Load (`gnb` / `srsue`)** | `179% CPU` (`2.63 GiB`) / `84.7% CPU` (`790 MiB`) | **`182% CPU` (`2.68 GiB`)** / `175% CPU` (`790 MiB`) |
| **Thermal Telemetry on Physical Phone** | N/A | SoC `44.2 → 47.3 °C`, battery **`30.8 °C` constant** |

> **Why S20 Ultra ZMQ TCP was `5.04 / 2.13 Mbps` vs VM `24.59 / 5.47 Mbps`**:
> 1. `qcom-cpufreq-hw` is currently deferred on `SM-G988N` (no ICC paths yet), so Snapdragon 865 runs at unboosted boot clocks.
> 2. In ZeroMQ loopback, `srsue` (`175% CPU`) runs in strict sample-lockstep on the same handset alongside `gnb` (`182% CPU`), whereas a real USB 3.0 SDR + external UE removes the `srsue` load completely.
> 3. Packets traverse physical Wi-Fi + WireGuard `wg0` (~`42 ms` RTT vs loopback). Even under all three constraints, `gnb` used only `182%` of `800%` CPU with **`0` late/underflow/overflow** and **`30.8 °C`** battery temperature.

---

## 8. Safe USB 3.2 Gen 2 Dual-Role OTG + Simultaneous Charging on Galaxy S20 Ultra (`r14c-usb3-otg`)

A major risk when attaching a USB 3.0 SDR (USRP B210 / BladeRF 2.0 / LimeSDR) to a smartphone running Linux is losing the USB gadget recovery SSH port (`usb0`) or draining the battery while acting as USB Host.

### Hardware & Kernel Enablement (`6.18.0-spiral-g988n-r14c-usb3-otg`)
1. **SM8250 QMP SuperSpeed PHY (`phy@88e8000`)**: Enabled `CONFIG_PHY_QCOM_QMP_COMBO=y` and `usb_1_qmpphy` powered by `vreg_l9a_1p2` (`1.2 V`) + `vreg_l18a_0p9` (`912 mV`) with `qcom,select-utmi-as-pipe-clk` removed (stock `SM-G988N` `dtbo.img` confirms direct QMP wiring with no external USB3 redriver).
2. **Upstream `sm8250.dtsi` `DWC3_LLUCTL(0)` Bug Fixed**: Upstream `sm8250.dtsi` maps `usb@a600000` to `0xcd00` bytes, causing a kernel page fault (`Oops: 96000007` at `dwc3_core_init` → `0x0a60d024`) whenever `DWC3_LLUCTL(0)` is touched. Expanding `reg = <0x0 0x0a600000 0x0 0xe000>;` and removing the `maximum-speed` cap in [`devices/samsung/sm-g988n/kernel/patches/sm8250-samsung-z3q.dts`](../devices/samsung/sm-g988n/kernel/patches/sm8250-samsung-z3q.dts) unlocked full native **USB 3.2 Gen 2 (`super-speed-plus`, 10 Gbps)**!
3. **Fail-Safe `MAX77705` Dual-Role & PD Driver ([`max77705-usbc-dualrole-pd.patch`](../devices/samsung/sm-g988n/kernel/patches/max77705-usbc-dualrole-pd.patch))**:
   - Drives DWC3 `usb-role-switch` and QMP SuperSpeed CC1/CC2 `orientation-switch` (`typec/port0`, USB-C 1.3 / PD 3.0) with `USBC_REG_MAX = 0x7f` and non-blocking `probe()`.
   - **Boot-default `role_policy = peripheral`**: Every cold boot or crash reboot automatically restores `usb0` recovery SSH at `super-speed-plus` (10 Gbps).
   - Reads `CC_STATUS0` (`Rp` 1.5 A / 3.0 A) and `OPCODE_CURRENT_SRCCAP` (`0x30`) to keep `max77705-charger` sinking VBUS charging current even when USB Data Role switches to **Host (`DFP`)** through a USB-C PD Passthrough Hub (`support_pd_role_swap` confirmed in stock `dtbo.img` `fragment@147`).
4. **Dead-Man's-Switch Role Controller ([`profiles/ran-5g/spiral-usb-role.sh`](../profiles/ran-5g/spiral-usb-role.sh))**:
   - Refuses `host` / `auto` transitions if `wlan0` is not up with an IP (`--force-no-wifi` override required).
   - Supports `--lease <SEC>` auto-revert and a continuous background Wi-Fi health watchdog that reverts to `peripheral` if Wi-Fi drops for `> 20 s`.

### Live Physical Verification on `SM-G988N` (`6.18.0-spiral-g988n-r14c-usb3-otg`)

| Verification Gate | Live Result on Physical `SM-G988N` |
|---|---|
| **Boot Default (`peripheral`) & Link Speed** | `a600000.usb`: `state=configured`, **`current_speed=super-speed-plus` (`10 Gbps`)**; host macOS `IOUSB` confirmed `bcdUSB=0x0320`, `Device Speed=4` (SuperSpeedPlus 10 Gbps) |
| **Live Switch `peripheral → host --lease 25`** | Zero reboot: `xhci-hcd.2.auto` registered **`Bus 01` (`480M`)** + **`Bus 02` (`10000M`, `Host supports USB 3.1 Enhanced SuperSpeed`)** |
| **Simultaneous Charging in USB 3.1 Host Mode** | While `applied_role=host` (`xhci-hcd` active), `max77705-charger` remained **`online=1`, `status=Full`, `icl=525 mA`** and `max170xx_battery` measured **`+12.2 mA`** (VBUS Sink decoupled from USB Data Role Host) |
| **Dead-Man's-Switch Watchdog Auto-Revert** | After `25.06 s` lease expiry, watchdog cleanly tore down `xhci-hcd` Bus 1 & 2 and restored **`peripheral` (`super-speed-plus`, `configured`)** with `0%` packet loss (`avg 0.654 ms` ping6) and zero reboot |
| **Wi-Fi Guard Negative Check** | Running `SPIRAL_WLAN_IFACE=wlan_missing0 spiral-usb-role host` returned `exit 1` (`REFUSED`) and kept `role_policy=peripheral` |

### Wiring a USB 3.0 SDR with Simultaneous Charging
To run a physical USRP B210 / BladeRF 2.0 / LimeSDR continuously while keeping the phone charged:
1. Connect a **USB-C PD 3.0 Passthrough Hub** (with at least one USB 3.0 `5 Gbps` Type-A/C downstream port and a PD charger input) to Galaxy S20 Ultra's USB-C port.
2. Connect a USB-PD power adapter (`>= 15 W`) to the hub's PD-In port and the SDR to the hub's USB 3.0 data port.
3. Over Wi-Fi SSH, run:
   ```sh
   spiral-usb-role auto --lease 120    # or: spiral-usb-role host --lease 120
   lsusb -t                            # confirm SDR on Bus 02 at 5000M (SuperSpeed)
   spiral-usb-role status              # verify max77705-charger online=1 & icl_uA
   spiral-usb-role confirm             # once verified, keep Wi-Fi guard active without lease timeout
   ```

---

## 9. Expanded Multi-Slice 5G SA Testbed: Simultaneous 2-UE Dual-Slice (`eMBB` + `URLLC`), Cross-Slice Firewall & 3GPP Security Suite

Without purchasing an SDR or running heavy GNU Radio Python flowgraphs, the `SM-G988N ↔ SM-G991N ↔ SM-G955N` 5G SA lab extends into a **dual-slice, multi-UE, security-verified 5G testbed**:

### Architecture & Native ARM64 Multi-UE ZeroMQ RF Summing Broker
- **Open5GS Dual-Slice Core** (applied live on physical `SM-G991N` `10.77.0.2` and verified end-to-end on ARM64):
  - **Slice 1 (`eMBB`)**: `SST=1`, `DNN=internet`, `ogstun` (`10.45.0.0/16`), `5QI=9` (`ARP=8`), subscriber `001010000000001`.
  - **Slice 2 (`URLLC`)**: `SST=2`, `SD=000001`, `DNN=urllc`, `ogstun2` (`10.46.0.0/16`), `5QI=7` (`ARP=2`), subscriber `001010000000002`.
  - **Dual-Slice Subscriber**: `001010000000003` subscribed to both `SST=1` and `SST=2/SD=000001`.
  - **Cross-Slice Isolation (`nftables`)**: `table ip spiral_5gc_slice_fw` drops forwarded traffic between `10.45.0.0/16` (`ogstun`) and `10.46.0.0/16` (`ogstun2`) in both directions.
- **Native ARM64 C ZeroMQ Broker ([`profiles/ran-5g/spiral-zmq-rf-broker.c`](../profiles/ran-5g/spiral-zmq-rf-broker.c))**:
  - Compiles to a **`67 KiB`** stripped ARM64 binary (`-O3 -mcpu=cortex-a77 -Wall -Wextra -Werror`) baked into [`Dockerfile.ran-zmq-uhd-arm64`](../profiles/ran-5g/Dockerfile.ran-zmq-uhd-arm64).
  - Performs lockstep `11520`-sample (`92,160 B` @ `11.52 Msps`) DL fan-out with per-UE programmable dB path-loss (`--gain-db 0,-6`) and coherent UL `complex<float>` summing.
  - Solves two subtle 3GPP RF/ZMQ edge cases cleanly: `--wait-ues 2` synchronizes both UEs to gNB block `0` (`ta=0`), while `--unmute-blocks 0,100` mutes `UE-2` for `100` subframes (`100 ms`) so `UE-1` finishes PRACH on `tti=174` (`c-rnti=0x4601`) and `UE-2` completes cell search cleanly before transmitting PRACH on the next PRACH occasion `tti=334` (`c-rnti=0x4602`) with zero RACH contention collision.
- **Config Renderer & S8+ Prometheus Federation ([`profiles/ran-5g/run-5g-sa-expanded-lab.sh`](../profiles/ran-5g/run-5g-sa-expanded-lab.sh))**:
  - Generates `gnb_multislice.yaml`, `ue1_embb.conf`, `ue2_urllc.conf`, 3 negative-security UE profiles (`sec_s1_rogue.conf`, `sec_s2_badk.conf`, `sec_s3_badslice.conf`), and `caddy-5gc-metrics.snippet` (`handle_path /5gc/* -> reverse_proxy 10.77.0.2:9090`) so Galaxy S8+ (`10.77.0.1`) federates Open5GS AMF Prometheus metrics alongside cluster health.

### Verified ARM64 End-to-End Results (Open5GS 2.7.2 + OCUDU `dd68007` + `srsUE` `a5ed6e7` + `tshark`)

| Verification Case | Decoded 3GPP Signaling (`tshark` on `gnb_ngap.pcap`) & Measured Outcome |
|---|---|
| **Simultaneous 2-UE Dual-Slice Attach** (`--wait-ues 2 --gain-db 0,-6 --unmute-blocks 0,100`) | Both UEs attached in **`2.04 s`** (`32` NGAP/NAS frames): `UE-1` (`eMBB SST=1`, `0 dB`, `tti=174`, `C-RNTI 0x4601`, `ta=0`) → **`10.45.0.2`** (`ogstun`); `UE-2` (`URLLC SST=2/SD=000001`, `-6 dB`, `tti=334`, `C-RNTI 0x4602`, `ta=0`) → **`10.46.0.2`** (`ogstun2`). Live AMF Prometheus metrics: **`gnb 1`**, **`ran_ue 2`**, **`amf_session 2`**, **`rm_reginitsucc 2`** |
| **Simultaneous Dual-Slice User-Plane Ping** | `UE-1 → 10.45.0.1` (`ogstun`): **`5/5 (0% loss)`**, avg `86.495 ms`; `UE-2 → 10.46.0.1` (`ogstun2`): **`5/5 (0% loss)`**, avg `83.647 ms` running concurrently |
| **Cross-Slice Firewall Isolation (`nftables`)** | `UE-1 (10.45.0.2) → UE-2 (10.46.0.2)`: **`0/3 (100% packet loss)`**; `nft list table ip spiral_5gc_slice_fw` confirmed **`ip saddr 10.45.0.0/16 ip daddr 10.46.0.0/16 counter packets 3 bytes 252 drop`** |
| **Security `S1`: Rogue / Unknown IMSI (`001010000000099`)** | `InitialUEMessage (Registration request)` → **`DownlinkNASTransport, Registration reject (PLMN not allowed)`** (3GPP 5GMM Cause `#11`, `3.6 ms`) → `UEContextRelease`; Prometheus: `fivegs_amffunction_rm_reginitfail{cause="11"} 1` |
| **Security `S2`: Wrong Milenage Key `K` (`001010000000003`)** | `Authentication request` → **`UplinkNASTransport, Authentication failure (MAC failure)`** (3GPP 5GMM Cause `#20`) → **`DownlinkNASTransport, Authentication reject`** → `UEContextRelease`; Prometheus: `fivegs_amffunction_amf_authfail{cause="20"} 1`, `fivegs_amffunction_amf_authreject 1` |
| **Security `S3`: Unauthorized Slice (`001010000000001` eMBB-only requesting `URLLC SST=2/SD=1`)** | 5G-AKA passes (`Registration complete`), then AMF rejects PDU session with **`DNN Not Supported OR Not Subscribed in the Slice`**, sends zero `PDUSessionResourceSetupRequest`, and tears down RRC/UE context (`UEContextReleaseComplete`) |

---

## 10. Passive Phone Baseband RX Observation & Commercial Network Cell Signal Analysis

For legal, zero-TX cellular RF research on any unmodified Android smartphone (no SDR, no root required), SpiralGalaxy provides a strictly **read-only passive RX observer**:

- **Analyzer CLI**: [`tools/baseband_rx_analyze.py`](../tools/baseband_rx_analyze.py) (Python stdlib-only, supports both `--live-adb` and `--from-dir` offline replay).
- **One-Command Capture Wrapper**: [`profiles/ran-5g/baseband-rx-observe.sh`](../profiles/ran-5g/baseband-rx-observe.sh).

### What It Decodes (Zero RF Transmission, Zero Device Mutation)
1. **3GPP Frequency & Band Mapping**: Converts `NR-ARFCN` per **3GPP TS 38.104** (FR1 `< 3 GHz`, FR1 C-band `3–24.25 GHz` such as `n78 3.5 GHz`, FR2 mmWave `n257`/`n258`) and `E-ARFCN` per **3GPP TS 36.101** (`B1`/`B3`/`B5`/`B7`/`B8`/`B28`/`B38`/`B41`…) into exact MHz center frequencies.
2. **Carrier & Lab PLMN Decoding**: Resolves commercial carriers (e.g., Korean `450-05` SKT, `450-06` LG U+, `450-08` KT, US/JP carriers) and ITU-T test PLMNs (`001-01`, `999-xx`).
3. **5G Deployment Classification**: Automatically distinguishes **`5G-SA`**, **`5G-NSA (EN-DC)`**, **`LTE (EN-DC Ready)`**, and **`LTE-Only`** from serving/neighbor `CellInfoNr`/`CellInfoLte`, `nrState`, `isEndcAvailable`, and `getRilDataRadioTechnology`.
4. **RF Link Quality & Cell Geometry**: Grades `SS-RSRP`/`SS-RSRQ`/`SS-SINR` (`excellent`, `good`, `fair`, `cell-edge`) and computes LTE Timing Advance upper-bound distance (`TA * 78.12 m`).
5. **Baseband Signaling Timeline & Optional Modem Diag Check**: Extracts `RRC`, `NAS`, `NR_SA`, `EN-DC`, `HANDOVER`, `PAGING`, `SIB`, and `REJECT`/`CAUSE` lines from `logcat -b radio`, and performs a read-only presence check for `/dev/umts_dm0` (Samsung Shannon SCAT) or `/dev/diag` (Qualcomm QCDM SCAT) for deeper OTA RRC/NAS PCAP analysis on rooted lab devices.

### Quick Usage (Any USB-Debugging Android Handset)
```sh
# Live passive RX capture from a connected Android phone (writes report.json + report.md)
sh profiles/ran-5g/baseband-rx-observe.sh ./baseband-rx-capture

# Re-analyze an archived capture directory offline
python3 tools/baseband_rx_analyze.py --from-dir ./baseband-rx-capture --out ./baseband-rx-report
```
