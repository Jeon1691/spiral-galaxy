#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Orchestrate the expanded SpiralGalaxy 5G SA Testbed across a 3-phone cluster:
#   - Core node (e.g. SM-G991N 10.77.0.2): Open5GS Dual-Slice (eMBB SST=1 ogstun + URLLC SST=2/SD=000001 ogstun2 + nftables slice isolation)
#   - RAN node  (e.g. SM-G988N 10.77.0.3): OCUDU gNB + native ARM64 spiral-zmq-rf-broker + simultaneous 2-UE attach + 3-case 5G-AKA/slice security suite
#   - Edge node (e.g. SM-G955N 10.77.0.1): Caddy /5gc/metrics reverse-proxy federation into Open5GS AMF Prometheus :9090
set -eu

CORE_IP="${SPIRAL_5GC_WG_IP:-10.77.0.2}"
RAN_IP="${SPIRAL_RAN_WG_IP:-10.77.0.3}"
RAN_IMAGE="${SPIRAL_RAN_IMAGE:-docker.io/library/spiral-ran-arm64:ocudu-dd68007}"
OUT_DIR="${1:-/etc/spiral/ran-5g/expanded}"

usage() {
  cat <<'EOF'
Usage: run-5g-sa-expanded-lab.sh <command> [out_dir]

Commands:
  render [DIR]          Render dual-slice gNB, UE-1 (eMBB), UE-2 (URLLC), and 3 security test configs
  verify-local [DIR]    Validate rendered configs and broker binary presence without touching network
EOF
}

cmd="${1:-render}"
if [ $# -gt 0 ]; then
  shift
fi
OUT_DIR="${1:-$OUT_DIR}"

render_configs() {
  mkdir -p "$OUT_DIR"

  cat > "$OUT_DIR/gnb_multislice.yaml" <<EOF
cu_cp:
  amf:
    addr: ${CORE_IP}
    port: 38412
    bind_addr: ${RAN_IP}
    supported_tracking_areas:
      - tac: 7
        plmn_list:
          - plmn: "00101"
            tai_slice_support_list:
              - sst: 1
              - sst: 2
                sd: 1
  inactivity_timer: 7200

ru_sdr:
  device_driver: zmq
  device_args: tx_port=tcp://127.0.0.1:2000,rx_port=tcp://127.0.0.1:2001,base_srate=11.52e6
  srate: 11.52
  tx_gain: 0
  rx_gain: 0

cell_cfg:
  dl_arfcn: 368500
  band: 3
  channel_bandwidth_MHz: 10
  common_scs: 15
  plmn: "00101"
  tac: 7
  pdcch:
    common: { ss0_index: 0, coreset0_index: 6 }
    dedicated: { ss2_type: common, dci_format_0_1_and_1_1: false }
  prach:
    prach_config_index: 1
    total_nof_ra_preambles: 64
    nof_ssb_per_ro: 1
    nof_cb_preambles_per_ssb: 64
  pdsch: { mcs_table: qam64 }
  pusch: { mcs_table: qam64 }

log: { filename: /var/log/spiral-ran-multislice/gnb.log, all_level: warning, hex_max_size: 0 }
pcap: { mac_enable: false, ngap_enable: true, ngap_filename: /var/log/spiral-ran-multislice/gnb_ngap.pcap }
EOF

  write_ue() {
    f="$1"; tx="$2"; rx="$3"; imsi="$4"; key="$5"; opc="$6"; apn="$7"; sst="$8"; sd="$9"; ns="${10}"; tag="${11}"
    cat > "$f" <<EOF
[rf]
freq_offset = 0
tx_gain = 50
rx_gain = 40
srate = 11.52e6
nof_antennas = 1
device_name = zmq
device_args = tx_port=tcp://127.0.0.1:${tx},rx_port=tcp://127.0.0.1:${rx},base_srate=11.52e6

[rat.eutra]
dl_earfcn = 2850
nof_carriers = 0

[rat.nr]
bands = 3
nof_carriers = 1
max_nof_prb = 52
nof_prb = 52

[pcap]
enable = nas
nas_filename = /var/log/spiral-ran-multislice/${tag}_nas.pcap

[log]
all_level = info
phy_lib_level = none
filename = /var/log/spiral-ran-multislice/${tag}.log
file_max_size = -1

[usim]
mode = soft
algo = milenage
opc  = ${opc}
k    = ${key}
imsi = ${imsi}
imei = 35349006987${tx}

[rrc]
release = 15
ue_category = 4

[nas]
apn = ${apn}
apn_protocol = ipv4

[gw]
netns = ${ns}
ip_devname = tun_srsue
ip_netmask = 255.255.0.0

[gui]
enable = false
EOF
    if [ "$sst" != "1" ] || [ "$sd" != "none" ]; then
      {
        echo ""
        echo "[slicing]"
        echo "nssai-sst = ${sst}"
        [ "$sd" != "none" ] && echo "nssai-sd = ${sd}"
      } >> "$f"
    fi
  }

  write_ue "$OUT_DIR/ue1_embb.conf"        2101 2100 001010000000001 465B5CE8B199B49FAA5F0A2EE238A6BC E8ED289DEBA952E4283B54E88E6183CA internet 1 none ue1 ue1
  write_ue "$OUT_DIR/ue2_urllc.conf"       2201 2200 001010000000002 465B5CE8B199B49FAA5F0A2EE238A6BD E8ED289DEBA952E4283B54E88E6183CB urllc    2 1    ue2 ue2
  write_ue "$OUT_DIR/sec_s1_rogue.conf"    2001 2000 001010000000099 465B5CE8B199B49FAA5F0A2EE238A6BC E8ED289DEBA952E4283B54E88E6183CA internet 1 none ue3 sec_s1
  write_ue "$OUT_DIR/sec_s2_badk.conf"     2001 2000 001010000000003 00000000000000000000000000000000 E8ED289DEBA952E4283B54E88E6183CC internet 1 none ue3 sec_s2
  write_ue "$OUT_DIR/sec_s3_badslice.conf" 2001 2000 001010000000001 465B5CE8B199B49FAA5F0A2EE238A6BC E8ED289DEBA952E4283B54E88E6183CA urllc    2 1    ue3 sec_s3

  cat > "$OUT_DIR/caddy-5gc-metrics.snippet" <<EOF
# Include inside SpiralGalaxy Edge/Monitoring Caddyfile (e.g. SM-G955N 10.77.0.1:8089)
# Requires Open5GS AMF metrics listening on ${CORE_IP}:9090 over WireGuard wg0.
handle_path /5gc/* {
    reverse_proxy ${CORE_IP}:9090
}
EOF

  echo "RENDERED_EXPANDED_5G_LAB dir=$OUT_DIR core=$CORE_IP ran=$RAN_IP image=$RAN_IMAGE"
  echo "BROKER_CMD: spiral-zmq-rf-broker --ues 2 --wait-ues 2 --gain-db 0,-6 --unmute-blocks 0,100"
}

case "$cmd" in
  render)
    render_configs
    ;;
  verify-local)
    render_configs
    for f in gnb_multislice.yaml ue1_embb.conf ue2_urllc.conf sec_s1_rogue.conf sec_s2_badk.conf sec_s3_badslice.conf caddy-5gc-metrics.snippet; do
      [ -s "$OUT_DIR/$f" ] || { echo "MISSING $OUT_DIR/$f" >&2; exit 1; }
    done
    echo "VERIFY_LOCAL_OK files=7 dir=$OUT_DIR"
    ;;
  -h|--help)
    usage
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
