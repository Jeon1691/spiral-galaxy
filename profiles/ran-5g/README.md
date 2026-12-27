# SpiralGalaxy Open5GS 5G Core, SDR gNB & Phone Baseband Test Lab (`profiles/ran-5g/`)

> **RF & Regulatory Safety Notice (Mandatory)**
> Always operate cellular SDR transmitters strictly inside an **RF Faraday shield box** or via **cabled coaxial links with 30–60 dB inline attenuators** using ITU-T test PLMNs (`001-01` / `999-xx`) and programmable test USIMs (`sysmoISIM-SJA2` / `SJA5`). Never transmit unshielded over commercial mobile bands or impersonate commercial operators.

This profile turns your SpiralGalaxy ARM64 phone fleet (e.g., **Galaxy S21 `SM-G991N`** + **Galaxy S8+ `SM-G955N`**) plus an SDR-attached gNB host into a reproducible, fail-closed **5G Standalone (SA) Core + SDR RAN + Phone Baseband Research Lab**.

---

## Architecture

```mermaid
flowchart LR
    DUT["Phone Baseband DUT\n(Test USIM 001-01 in RF Shield Box)"] <-->|"n78 / n7 / n3 RF\n(Coax + 30–60 dB Atten.)"| SDR["SDR Frontend\n(USRP B210 / BladeRF 2.0 /\nLimeSDR / PlutoSDR)"]
    SDR <-->|"USB 3.0"| GNB["srsRAN Project gNB\n(N2 NGAP SCTP:38412 +\nN3 GTP-U UDP:2152)"]
    GNB <-->|"LAN or WireGuard wg0\n(10.77.0.3 <-> 10.77.0.2)"| CORE["SpiralGalaxy Phone (SM-G991N)\nOpen5GS 5GC + MongoDB +\nogstun TUN + nftables NAT"]
    CORE --> OBS["Baseband Observability\n(NGAP/NAS-5GS/MAC-NR PCAP,\ntshark, ADB Radio, Prometheus)"]
```

---

## Included Artifacts

| File | Purpose |
|---|---|
| [`kernel-5g-sctp-sdr.fragment`](kernel-5g-sctp-sdr.fragment) | Reusable kernel config fragment enabling native **`CONFIG_IP_SCTP=y`**, `CONFIG_INET_SCTP_DIAG=y`, `CONFIG_SCTP_DEFAULT_COOKIE_HMAC_SHA256=y`, `CONFIG_NF_CT_PROTO_SCTP=y`, **`CONFIG_GTP=y`**, **`CONFIG_TUN=y`**, policy routing, `nftables` MASQUERADE, and USB SDR/baseband-diag host drivers |
| [`topology.example.json`](topology.example.json) | Declarative 5G SA testbed topology (`PLMN 001-01`, `TAC 7`, `SST 1`, `n78` 20 MHz, USRP B200/B210 + ZeroMQ loopback, S21 Core `10.77.0.2`) |
| [`../../tools/gen_5g_lab.py`](../../tools/gen_5g_lab.py) | Fail-closed generator producing Open5GS 5GC YAMLs, `ogstun-setup.sh`, `provision-test-ue.sh` (with `pySim-prog` command), `gnb-sdr.yaml`, `gnb-zmq.yaml`, `ue-zmq.conf`, `verify-sctp-kernel.sh`, `capture-baseband-test.sh`, and `run-open5gs-podman.sh` |
| [`Dockerfile.open5gs-arm64`](Dockerfile.open5gs-arm64) | Non-root Debian 12 ARM64 container build for Open5GS `v2.7.2` |
| [`Dockerfile.srsran-gnb-arm64`](Dockerfile.srsran-gnb-arm64) | Non-root Debian 12 ARM64/x86_64 container build for `srsRAN_Project` (`UHD` + `ZeroMQ` + `SoapySDR` tools + `tshark`) |
| [`Dockerfile.ran-zmq-uhd-arm64`](Dockerfile.ran-zmq-uhd-arm64) | Non-root Debian 12 ARM64 build for **OCUDU gNB (`dd68007`) + `srsUE` (`a5ed6e7`) + `spiral-zmq-rf-broker`** tuned for Snapdragon 865 (`cortex-a77+crypto`, `FFTW_ESTIMATE` `< 1 s` init, ZMQ + UHD plugins) |
| [`spiral-zmq-rf-broker.c`](spiral-zmq-rf-broker.c) | Lightweight native C multi-UE ZeroMQ `complex<float>` RF summing broker (DL fan-out + per-UE dB path-loss + UL coherent summing + dynamic UE hot-join/disconnect without GNU Radio overhead) |
| [`run-5g-sa-expanded-lab.sh`](run-5g-sa-expanded-lab.sh) | Config renderer & verifier for dual-slice (`eMBB SST=1` + `URLLC SST=2/SD=000001`), simultaneous 2-UE attach, and 3-case 5G-AKA/slice security rejection tests |
| [`baseband-rx-observe.sh`](baseband-rx-observe.sh) | Read-only passive phone baseband RX observer wrapping [`../../tools/baseband_rx_analyze.py`](../../tools/baseband_rx_analyze.py) (ADB `telephony.registry` + `logcat -b radio` + 3GPP ARFCN/EARFCN/PLMN/EN-DC/SA analyzer + optional SCAT diag check) |
| [`spiral-usb-role.sh`](spiral-usb-role.sh) | Fail-safe USB-C dual-role controller (`peripheral` / `host` / `auto` / `confirm`) with Wi-Fi health guard & `--lease` dead-man's-switch watchdog for USB 3.0 SDR attachment on `SM-G988N` (`r14c-usb3-otg`) |

---

## Quickstart

```bash
# 1. Generate a complete Open5GS + srsRAN gNB + Baseband Capture bundle
python3 tools/gen_5g_lab.py \
  --spec profiles/ran-5g/topology.example.json \
  --out /tmp/spiral-5g-lab

# 2. Verify native kernel SCTP + TUN + nftables on your SpiralGalaxy phone (SM-G991N r3+)
sh /tmp/spiral-5g-lab/baseband/verify-sctp-kernel.sh

# 3. Build the ARM64 Open5GS container and bring up the 5G SA Core + ogstun NAT
podman build -f profiles/ran-5g/Dockerfile.open5gs-arm64 -t localhost/spiral-open5gs:arm64 .
sh /tmp/spiral-5g-lab/containers/run-open5gs-podman.sh /tmp/spiral-5g-lab/open5gs

# 4. Provision test USIM subscriber (IMSI 001010000000001) and program physical test SIM
sh /tmp/spiral-5g-lab/open5gs/provision-test-ue.sh

# 5. Start srsRAN Project gNB (ZeroMQ loopback first, then physical SDR inside RF shield)
gnb -c /tmp/spiral-5g-lab/gnb/gnb-zmq.yaml    # Zero-RF sanity test
gnb -c /tmp/spiral-5g-lab/gnb/gnb-sdr.yaml    # Physical USRP B210 / SDR inside Faraday box

# 6. Capture NGAP (SCTP:38412), GTP-U (UDP:2152), and ADB baseband radio telemetry
sh /tmp/spiral-5g-lab/baseband/capture-baseband-test.sh ./run-01 60
```

See [`docs/OPEN5GS-SDR-BASEBAND-LAB.md`](../../docs/OPEN5GS-SDR-BASEBAND-LAB.md) for full baseband testing procedures (Samsung Exynos Shannon, Qualcomm QCDM, programmable USIM setup, and Wireshark 5G NAS/NGAP/MAC-NR dissection).
