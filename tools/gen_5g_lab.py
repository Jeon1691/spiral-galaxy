#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Generate sanitized Open5GS 5G SA Core, SDR srsRAN Project gNB, and Phone Baseband
Test Lab bundles for SpiralGalaxy ARM64 devices.

Enforces fail-closed lab safety:
  - Defaults strictly to ITU-T test PLMNs (MCC 001 / 999) so unshielded carrier
    impersonation cannot happen accidentally. Pass `--allow-custom-plmn` only when
    operating inside an authorized shielded RF enclosure or licensed test band.
  - Validates 15-digit IMSIs, 32-hex Milenage K/OPc keys, IPv4 addressing, SDR
    backend parameters, and strict path containment via `tools._path_guard`.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path

TEST_MCCS = {"001", "999"}
HEX32_RE = re.compile(r"^[0-9A-Fa-f]{32}$")
HEX4_RE = re.compile(r"^[0-9A-Fa-f]{4}$")
HEX12_RE = re.compile(r"^[0-9A-Fa-f]{12}$")
IMSI_RE = re.compile(r"^\d{15}$", re.ASCII)
LAB_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
IFACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,15}$")
DNN_RE = re.compile(r"^[A-Za-z0-9.-]{1,32}$")
ALLOWED_SDR_DRIVERS = {"uhd", "bladerf", "soapy", "zmq"}
ALLOWED_BANDS = {1, 3, 7, 28, 41, 77, 78}
ALLOWED_BW_MHZ = {10, 15, 20, 40, 50}
SRATE_BY_BW = {10: 11.52, 15: 23.04, 20: 23.04, 40: 46.08, 50: 61.44}


def validate_5g_spec(spec: dict[str, Any], *, allow_custom_plmn: bool = False) -> dict[str, Any]:
    if spec.get("schema") != 1:
        raise ValueError(f"Unsupported 5G lab schema: {spec.get('schema')!r}")

    lab_name = spec.get("lab_name", "")
    if not isinstance(lab_name, str) or not LAB_NAME_RE.fullmatch(lab_name):
        raise ValueError(f"Invalid lab_name: {lab_name!r}")

    if spec.get("rf_safety_ack") != "SHIELDED_RF_CHAMBER_OR_COAX_ATTENUATED_ONLY":
        raise ValueError(
            "rf_safety_ack must be set to 'SHIELDED_RF_CHAMBER_OR_COAX_ATTENUATED_ONLY'"
        )

    plmn = _validate_plmn(spec.get("plmn"), allow_custom_plmn)
    core = _validate_core(spec.get("core"))
    gnb = _validate_gnb(spec.get("gnb"))
    subscribers = _validate_subscribers(spec.get("subscribers"), plmn["mcc"] + plmn["mnc"])
    return {"lab_name": lab_name, "plmn": plmn, "core": core, "gnb": gnb, "subscribers": subscribers}


def _validate_plmn(plmn: object, allow_custom_plmn: bool) -> dict[str, Any]:
    if not isinstance(plmn, dict):
        raise ValueError("Missing plmn object")
    mcc = str(plmn.get("mcc", ""))
    mnc = str(plmn.get("mnc", ""))
    if not re.fullmatch(r"\d{3}", mcc) or not re.fullmatch(r"\d{2,3}", mnc):
        raise ValueError(f"Invalid PLMN MCC/MNC: {mcc}/{mnc}")
    if not allow_custom_plmn and mcc not in TEST_MCCS:
        raise ValueError(
            f"Refusing non-test MCC {mcc!r} (only {sorted(TEST_MCCS)} allowed without --allow-custom-plmn)"
        )
    tac = int(plmn.get("tac", 0))
    sst = int(plmn.get("sst", 0))
    dnn = str(plmn.get("dnn", ""))
    if not (1 <= tac <= 16777215) or not (1 <= sst <= 255) or not DNN_RE.fullmatch(dnn):
        raise ValueError(f"Invalid TAC/SST/DNN: tac={tac}, sst={sst}, dnn={dnn!r}")
    return {"mcc": mcc, "mnc": mnc, "tac": tac, "sst": sst, "dnn": dnn}


def _ue_dns(core: dict[str, Any]) -> str:
    # Use the checked-in lab topology as the default when the caller omits DNS.
    if "ue_dns_ip" not in core:
        example = Path(__file__).resolve().parents[1] / "profiles/ran-5g/topology.example.json"
        core = json.loads(example.read_text(encoding="utf-8"))["core"]
    return str(ipaddress.IPv4Address(core["ue_dns_ip"]))


def _validate_core(core: object) -> dict[str, Any]:
    if not isinstance(core, dict):
        raise ValueError("Missing core object")
    amf_ip = str(ipaddress.IPv4Address(core["amf_ngap_ip"]))
    upf_ip = str(ipaddress.IPv4Address(core["upf_gtpu_ip"]))
    sbi_ip = str(ipaddress.IPv4Address(core.get("sbi_bind_ip", "127.0.0.10")))
    ue_net = ipaddress.IPv4Network(core["ue_subnet_cidr"], strict=True)
    ue_gw = ipaddress.IPv4Address(core["ue_gateway_ip"])
    if ue_gw not in ue_net or ue_gw in (ue_net.network_address, ue_net.broadcast_address):
        raise ValueError(f"ue_gateway_ip {ue_gw} outside usable range of {ue_net}")
    ue_dns = _ue_dns(core)
    wan_iface = str(core.get("wan_iface", "wlan0"))
    if not IFACE_RE.fullmatch(wan_iface):
        raise ValueError(f"Invalid wan_iface: {wan_iface!r}")
    amf_port = int(core.get("amf_ngap_port", 38412))
    upf_port = int(core.get("upf_gtpu_port", 2152))
    if not (1 <= amf_port <= 65535) or not (1 <= upf_port <= 65535):
        raise ValueError("Invalid AMF/UPF port")

    return {
        "host_model": str(core.get("host_model", "SM-G991N")),
        "amf_ngap_ip": amf_ip,
        "amf_ngap_port": amf_port,
        "upf_gtpu_ip": upf_ip,
        "upf_gtpu_port": upf_port,
        "ue_subnet_cidr": str(ue_net),
        "ue_gateway_ip": str(ue_gw),
        "ue_prefix_len": ue_net.prefixlen,
        "ue_dns_ip": ue_dns,
        "wan_iface": wan_iface,
        "sbi_bind_ip": sbi_ip,
    }


def _validate_gnb(gnb: object) -> dict[str, Any]:
    if not isinstance(gnb, dict):
        raise ValueError("Missing gnb object")
    gnb_ip = str(ipaddress.IPv4Address(gnb["bind_ip"]))
    gnb_id = int(gnb.get("gnb_id", 411))
    pci = int(gnb.get("pci", 1))
    band = int(gnb["band"])
    dl_arfcn = int(gnb["dl_arfcn"])
    scs = int(gnb.get("common_scs_khz", 30))
    bw = int(gnb.get("bandwidth_mhz", 20))
    driver = str(gnb.get("sdr_driver", "uhd"))
    if band not in ALLOWED_BANDS:
        raise ValueError(f"Unsupported 5G NR band {band}; supported: {sorted(ALLOWED_BANDS)}")
    if bw not in ALLOWED_BW_MHZ:
        raise ValueError(f"Unsupported bandwidth_mhz {bw}; supported: {sorted(ALLOWED_BW_MHZ)}")
    if scs not in (15, 30):
        raise ValueError(f"Unsupported common_scs_khz {scs}")
    if driver not in ALLOWED_SDR_DRIVERS:
        raise ValueError(f"Unsupported sdr_driver {driver!r}; supported: {sorted(ALLOWED_SDR_DRIVERS)}")
    if not (0 <= pci <= 1007) or not (1 <= gnb_id <= 0xFFFFFFFF):
        raise ValueError(f"Invalid gNB ID / PCI: gnb_id={gnb_id}, pci={pci}")

    return {
        "bind_ip": gnb_ip,
        "gnb_id": gnb_id,
        "pci": pci,
        "band": band,
        "dl_arfcn": dl_arfcn,
        "common_scs_khz": scs,
        "bandwidth_mhz": bw,
        "srate_mhz": SRATE_BY_BW[bw],
        "sdr_driver": driver,
        "sdr_device_args": str(gnb.get("sdr_device_args", "type=b200,num_recv_frames=64,num_send_frames=64")),
        "sdr_clock": str(gnb.get("sdr_clock", "internal")),
        "tx_gain_db": int(gnb.get("tx_gain_db", 50)),
        "rx_gain_db": int(gnb.get("rx_gain_db", 40)),
    }


def _validate_subscriber(
    sub: object, idx: int, plmn_prefix: str, seen_imsi: set[str]
) -> dict[str, str]:
    if not isinstance(sub, dict):
        raise ValueError(f"subscribers[{idx}] must be an object")
    sname = str(sub.get("name", ""))
    imsi = str(sub.get("imsi", ""))
    key_k = str(sub.get("k", "")).upper()
    opc = str(sub.get("opc", "")).upper()
    amf = str(sub.get("amf", "8000")).upper()
    sqn = str(sub.get("sqn", "000000000022")).upper()
    if not LAB_NAME_RE.fullmatch(sname):
        raise ValueError(f"subscribers[{idx}].name invalid: {sname!r}")
    if not IMSI_RE.fullmatch(imsi) or not imsi.startswith(plmn_prefix):
        raise ValueError(f"subscribers[{idx}].imsi must be 15 digits starting with {plmn_prefix}")
    if imsi in seen_imsi:
        raise ValueError(f"Duplicate IMSI: {imsi}")
    seen_imsi.add(imsi)
    if not HEX32_RE.fullmatch(key_k) or not HEX32_RE.fullmatch(opc):
        raise ValueError(f"subscribers[{idx}] K and OPc must be 32-hex Milenage keys")
    if not HEX4_RE.fullmatch(amf) or not HEX12_RE.fullmatch(sqn):
        raise ValueError(f"subscribers[{idx}] AMF/SQN format invalid")
    return {"name": sname, "imsi": imsi, "k": key_k, "opc": opc, "amf": amf, "sqn": sqn}


def _validate_subscribers(subs: object, plmn_prefix: str) -> list[dict[str, str]]:
    if not isinstance(subs, list) or not subs:
        raise ValueError("subscribers must be a non-empty list")
    seen_imsi: set[str] = set()
    norm_subs: list[dict[str, str]] = []
    for idx, sub in enumerate(subs):
        norm_subs.append(_validate_subscriber(sub, idx, plmn_prefix, seen_imsi))
    return norm_subs


def _render_open5gs_amf(cfg: dict[str, Any]) -> str:
    p = cfg["plmn"]
    c = cfg["core"]
    return f"""# Open5GS AMF configuration for SpiralGalaxy {cfg['lab_name']} ({c['host_model']})
logger:
  file:
    path: /var/log/open5gs/amf.log
  level: info

global:
  max:
    ue: 64

amf:
  sbi:
    server:
      - address: {c['sbi_bind_ip']}
        port: 7777
    client:
      scp:
        - uri: http://{c['sbi_bind_ip']}:7770
  ngap:
    server:
      - address: {c['amf_ngap_ip']}
        port: {c['amf_ngap_port']}
  metrics:
    server:
      - address: 127.0.0.1
        port: 9090
  guami:
    - plmn_id:
        mcc: {p['mcc']}
        mnc: {p['mnc']}
      amf_id:
        region: 2
        set: 1
  tai:
    - plmn_id:
        mcc: {p['mcc']}
        mnc: {p['mnc']}
      tac: {p['tac']}
  plmn_support:
    - plmn_id:
        mcc: {p['mcc']}
        mnc: {p['mnc']}
      s_nssai:
        - sst: {p['sst']}
  security:
    integrity_order: [ NIA2, NIA1, NIA0 ]
    ciphering_order: [ NEA0, NEA1, NEA2 ]
  network_name:
    full: SpiralGalaxy-5G-Lab
    short: Spiral5G
  amf_name: spiral-amf0
  time:
    t3512:
      value: 540
"""


def _render_open5gs_smf(cfg: dict[str, Any]) -> str:
    p = cfg["plmn"]
    c = cfg["core"]
    return f"""# Open5GS SMF configuration for SpiralGalaxy {cfg['lab_name']}
logger:
  file:
    path: /var/log/open5gs/smf.log
  level: info

global:
  max:
    ue: 64

smf:
  sbi:
    server:
      - address: {c['sbi_bind_ip']}
        port: 7774
    client:
      scp:
        - uri: http://{c['sbi_bind_ip']}:7770
  pfcp:
    server:
      - address: 127.0.0.4
    client:
      upf:
        - address: 127.0.0.7
  gtpc:
    server:
      - address: 127.0.0.4
  gtpu:
    server:
      - address: 127.0.0.4
  session:
    - subnet: {c['ue_subnet_cidr']}
      gateway: {c['ue_gateway_ip']}
      dnn: {p['dnn']}
  dns:
    - {c['ue_dns_ip']}
  mtu: 1400
  ctf:
    enabled: no
"""


def _render_open5gs_upf(cfg: dict[str, Any]) -> str:
    p = cfg["plmn"]
    c = cfg["core"]
    return f"""# Open5GS UPF configuration for SpiralGalaxy {cfg['lab_name']}
logger:
  file:
    path: /var/log/open5gs/upf.log
  level: info

global:
  max:
    ue: 64

upf:
  pfcp:
    server:
      - address: 127.0.0.7
  gtpu:
    server:
      - address: {c['upf_gtpu_ip']}
        port: {c['upf_gtpu_port']}
  session:
    - subnet: {c['ue_subnet_cidr']}
      gateway: {c['ue_gateway_ip']}
      dnn: {p['dnn']}
      dev: ogstun
"""


def _render_open5gs_simple_nf(
    nf: str,
    port: int,
    cfg: dict[str, Any],
    *,
    with_db: bool = False,
) -> str:
    sbi_ip = cfg["core"]["sbi_bind_ip"]
    p = cfg["plmn"]
    db_line = "db_uri: mongodb://127.0.0.1/open5gs\n" if with_db else ""
    extra_block = ""
    if nf == "nrf":
        extra_block = (
            "  serving:\n"
            "    - plmn_id:\n"
            f"        mcc: {p['mcc']}\n"
            f"        mnc: {p['mnc']}\n"
        )
    elif nf == "udm":
        extra_block = (
            "  hnet:\n"
            "    - id: 1\n"
            "      scheme: 1\n"
            "      key: /opt/open5gs/etc/open5gs/hnet/curve25519-1.key\n"
            "    - id: 2\n"
            "      scheme: 2\n"
            "      key: /opt/open5gs/etc/open5gs/hnet/secp256r1-2.key\n"
        )

    if nf == "scp":
        client_block = f"    client:\n      nrf:\n        - uri: http://{sbi_ip}:7771\n"
    elif nf == "nrf":
        client_block = ""
    elif nf == "nssf":
        client_block = (
            "    client:\n"
            "      scp:\n"
            f"        - uri: http://{sbi_ip}:7770\n"
            "      nsi:\n"
            f"        - uri: http://{sbi_ip}:7771\n"
            "          s_nssai:\n"
            f"            sst: {p['sst']}\n"
        )
    else:
        client_block = f"    client:\n      scp:\n        - uri: http://{sbi_ip}:7770\n"

    return f"""# Open5GS {nf.upper()} configuration for SpiralGalaxy 5G SA Lab
logger:
  file:
    path: /var/log/open5gs/{nf}.log
  level: info

global:
  max:
    ue: 64

{db_line}{nf}:
{extra_block}  sbi:
    server:
      - address: {sbi_ip}
        port: {port}
{client_block}"""


def _render_gnb_yaml(cfg: dict[str, Any], *, zmq_mode: bool = False) -> str:
    p = cfg["plmn"]
    c = cfg["core"]
    g = cfg["gnb"]
    plmn_str = p["mcc"] + p["mnc"]
    if zmq_mode:
        ru_block = f"""ru_sdr:
  device_driver: zmq
  device_args: tx_port=tcp://127.0.0.1:2000,rx_port=tcp://127.0.0.1:2001,base_srate={g['srate_mhz']}e6
  srate: {g['srate_mhz']}
  tx_gain: 75
  rx_gain: 75"""
    else:
        ru_block = f"""ru_sdr:
  device_driver: {g['sdr_driver']}
  device_args: {g['sdr_device_args']}
  clock: {g['sdr_clock']}
  srate: {g['srate_mhz']}
  tx_gain: {g['tx_gain_db']}
  rx_gain: {g['rx_gain_db']}"""

    return f"""# srsRAN Project 5G SA gNB config for SpiralGalaxy {cfg['lab_name']}
# RF SAFETY: Operate strictly inside a shielded RF chamber or via cabled coax + attenuators!
amf:
  addr: {c['amf_ngap_ip']}
  bind_addr: {g['bind_ip'] if not zmq_mode else c['amf_ngap_ip']}
  port: {c['amf_ngap_port']}
  supported_tracking_areas:
    - tac: {p['tac']}
      plmn_list:
        - plmn: "{plmn_str}"
          tai_slice_support_list:
            - sst: {p['sst']}

{ru_block}

cell_cfg:
  dl_arfcn: {g['dl_arfcn']}
  band: {g['band']}
  channel_bandwidth_MHz: {g['bandwidth_mhz']}
  common_scs: {g['common_scs_khz']}
  plmn: "{plmn_str}"
  tac: {p['tac']}
  pci: {g['pci']}
  nof_antennas_dl: 1
  nof_antennas_ul: 1

gnb_id: {g['gnb_id']}

log:
  filename: /var/log/srsran/gnb.log
  all_level: info

pcap:
  ngap_enable: true
  ngap_filename: /var/log/srsran/gnb_ngap.pcap
  mac_enable: true
  mac_filename: /var/log/srsran/gnb_mac.pcap
  rlc_enable: true
  rlc_filename: /var/log/srsran/gnb_rlc.pcap
"""


def _render_ue_zmq_conf(cfg: dict[str, Any]) -> str:
    g = cfg["gnb"]
    sub = cfg["subscribers"][0]
    return f"""# srsUE ZeroMQ software UE config for zero-RF end-to-end NGAP/NAS/GTP-U self-test
[rf]
freq_offset = 0
tx_gain = 80
rx_gain = 40
srate = {g['srate_mhz']}e6
device_name = zmq
device_args = tx_port=tcp://127.0.0.1:2001,rx_port=tcp://127.0.0.1:2000,base_srate={g['srate_mhz']}e6

[rat.nr]
bands = {g['band']}
nof_carriers = 1
max_nof_prb = 106
nof_prb = 106

[usim]
mode = soft
algo = milenage
opc  = {sub['opc']}
k    = {sub['k']}
imsi = {sub['imsi']}
imei = 353490069873310

[nas]
apn = {cfg['plmn']['dnn']}
apn_protocol = ipv4

[pcap]
enable = mac,nas
mac_filename = /var/log/srsran/ue_mac.pcap
nas_filename = /var/log/srsran/ue_nas.pcap
"""


def _render_ogstun_script(cfg: dict[str, Any]) -> str:
    c = cfg["core"]
    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Configure Open5GS UPF TUN interface (ogstun), IPv4 forwarding, and nftables NAT.
set -eu

UE_GW="{c['ue_gateway_ip']}/{c['ue_prefix_len']}"
UE_SUBNET="{c['ue_subnet_cidr']}"
WAN_IFACE="${{SPIRAL_WAN_IFACE:-{c['wan_iface']}}}"

if ! ip link show ogstun >/dev/null 2>&1; then
    ip tuntap add name ogstun mode tun
fi
ip addr replace "$UE_GW" dev ogstun
ip link set ogstun up

sysctl -w net.ipv4.ip_forward=1 >/dev/null

if command -v nft >/dev/null 2>&1; then
    nft add table ip spiral_5gc_nat 2>/dev/null || true
    nft add chain ip spiral_5gc_nat postrouting '{{ type nat hook postrouting priority srcnat; policy accept; }}' 2>/dev/null || true
    nft flush chain ip spiral_5gc_nat postrouting
    nft add rule ip spiral_5gc_nat postrouting ip saddr "$UE_SUBNET" oifname "$WAN_IFACE" masquerade
    echo "OGSTUN_NFT_NAT_OK dev=ogstun gw=$UE_GW wan=$WAN_IFACE"
else
    echo "OGSTUN_READY_NO_NFT dev=ogstun gw=$UE_GW"
fi
"""


def _render_provision_script(cfg: dict[str, Any]) -> str:
    sst = cfg["plmn"]["sst"]
    dnn = cfg["plmn"]["dnn"]
    mcc = cfg["plmn"]["mcc"]
    mnc = cfg["plmn"]["mnc"]
    lines = [
        "#!/bin/sh",
        "# SPDX-License-Identifier: GPL-2.0-only",
        "# Provision test USIM subscribers into Open5GS MongoDB and display pySim programming commands.",
        "# Supports open5gs-dbctl, host mongosh, or Podman docker.io/library/mongo:7 mongosh automatically.",
        "set -eu",
        "",
        "DB_URI=\"${OPEN5GS_DB_URI:-mongodb://127.0.0.1:27017/open5gs}\"",
        "DBCTL=\"${OPEN5GS_DBCTL:-open5gs-dbctl}\"",
        "MONGO_IMG=\"${OPEN5GS_MONGO_IMAGE:-docker.io/library/mongo:7}\"",
        "",
        "run_mongosh() {",
        "    if command -v mongosh >/dev/null 2>&1; then",
        "        mongosh \"$DB_URI\" --quiet --eval \"$1\"",
        "    elif command -v podman >/dev/null 2>&1; then",
        "        podman run --rm --network host \"$MONGO_IMG\" mongosh \"$DB_URI\" --quiet --eval \"$1\"",
        "    else",
        "        echo \"Neither open5gs-dbctl, mongosh, nor podman is available.\" >&2",
        "        exit 1",
        "    fi",
        "}",
        "",
    ]
    for sub in cfg["subscribers"]:
        doc_js = (
            f"db.subscribers.deleteMany({{imsi:\"{sub['imsi']}\"}});"
            "db.subscribers.insertOne({"
            "schema_version:NumberInt(1),"
            f"imsi:\"{sub['imsi']}\","
            "msisdn:[],imeisv:[],mme_host:[],mm_realm:[],purge_flag:[],"
            f"slice:[{{sst:NumberInt({sst}),default_indicator:true,"
            f"session:[{{name:\"{dnn}\",type:NumberInt(3),"
            "qos:{index:NumberInt(9),arp:{priority_level:NumberInt(8),pre_emption_capability:NumberInt(1),pre_emption_vulnerability:NumberInt(2)}},"
            "ambr:{downlink:{value:NumberInt(1000000000),unit:NumberInt(0)},uplink:{value:NumberInt(1000000000),unit:NumberInt(0)}},"
            "pcc_rule:[]}]}],"
            f"security:{{k:\"{sub['k']}\",op:null,opc:\"{sub['opc']}\",amf:\"{sub['amf']}\"}},"
            "ambr:{downlink:{value:NumberInt(1000000000),unit:NumberInt(0)},uplink:{value:NumberInt(1000000000),unit:NumberInt(0)}},"
            "access_restriction_data:32,network_access_mode:0,subscriber_status:0,"
            "operator_determined_barring:0,subscribed_rau_tau_timer:12,__v:0"
            "});"
            f"print(\"SUBSCRIBER_READY imsi={sub['imsi']} count=\" + db.subscribers.countDocuments({{imsi:\"{sub['imsi']}\"}}));"
        )
        lines.extend(
            [
                f"echo \"Provisioning {sub['name']} (IMSI={sub['imsi']}) ...\"",
                "if command -v \"$DBCTL\" >/dev/null 2>&1; then",
                f"    \"$DBCTL\" --db_uri=\"$DB_URI\" remove \"{sub['imsi']}\" >/dev/null 2>&1 || true",
                f"    \"$DBCTL\" --db_uri=\"$DB_URI\" add \"{sub['imsi']}\" \"{sub['k']}\" \"{sub['opc']}\"",
                "else",
                f"    run_mongosh '{doc_js}'",
                "fi",
                "echo \"pySim-prog reference (sysmoISIM-SJA2/SJA5):\"",
                f"echo \"  pySim-prog.py -p 0 -t sysmoISIM-SJA2 -x {mcc} -y {mnc} -i {sub['imsi']} -k {sub['k']} -o {sub['opc']} -a <ADM1_PIN>\"",
                "",
            ]
        )
    lines.append("echo \"OPEN5GS_SUBSCRIBERS_PROVISIONED_OK\"")
    return "\n".join(lines) + "\n"


def _render_verify_sctp_script(cfg: dict[str, Any]) -> str:
    c = cfg["core"]
    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Verify native Linux kernel SCTP (IPPROTO_SCTP=132), TUN (/dev/net/tun), and GTP/NAT
# readiness on a SpiralGalaxy ARM64 phone before launching Open5GS / srsRAN gNB.
set -eu

echo "=== SpiralGalaxy 5G Kernel Readiness ({c['host_model']}) ==="
uname -a

if [ -e /dev/net/tun ]; then
    echo "TUN_OK /dev/net/tun"
else
    echo "TUN_MISSING /dev/net/tun" >&2
    exit 1
fi

if [ -d /proc/net/sctp ]; then
    echo "PROC_SCTP_OK /proc/net/sctp"
else
    echo "PROC_SCTP_MISSING (rebuild kernel with CONFIG_IP_SCTP=y)" >&2
    exit 2
fi

if command -v checksctp >/dev/null 2>&1; then
    checksctp
elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import socket; s = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_SCTP); s.bind(("127.0.0.1", 0)); s.listen(1); print("SCTP_SOCKET_BIND_OK port=" + str(s.getsockname()[1])); s.close()'
else
    echo "SCTP_PROC_PRESENT_NO_USERTOOL (install lksctp-tools or python3 for active socket check)"
fi

if command -v nft >/dev/null 2>&1; then
    echo "NFT_OK $(nft --version)"
fi
echo "SPIRAL_5G_KERNEL_READY_OK"
"""


def _render_baseband_capture_script(cfg: dict[str, Any]) -> str:
    c = cfg["core"]
    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Capture 5G SA control/user plane (NGAP SCTP:{c['amf_ngap_port']}, GTP-U UDP:{c['upf_gtpu_port']}, ogstun)
# and collect non-destructive Android baseband radio telemetry via ADB during shielded lab tests.
set -eu

OUT_DIR="${{1:-./baseband-capture-$(date +%Y%m%d-%H%M%S)}}"
DURATION_SEC="${{2:-30}}"
mkdir -p "$OUT_DIR"

echo "=== Starting 5G NGAP/GTP-U/ogstun capture for ${{DURATION_SEC}}s -> $OUT_DIR ==="
if command -v tcpdump >/dev/null 2>&1; then
    timeout "$DURATION_SEC" tcpdump -i any -s 0 -w "$OUT_DIR/5g-core-ngap-gtpu.pcap" \
        "sctp port {c['amf_ngap_port']} or udp port {c['upf_gtpu_port']} or icmp" \
        >/dev/null 2>&1 || true
    echo "PCAP_SAVED $OUT_DIR/5g-core-ngap-gtpu.pcap"
else
    echo "WARN: tcpdump not installed; skipping packet capture" >&2
fi

if command -v tshark >/dev/null 2>&1 && [ -s "$OUT_DIR/5g-core-ngap-gtpu.pcap" ]; then
    tshark -r "$OUT_DIR/5g-core-ngap-gtpu.pcap" -Y "ngap or nas-5gs or gtp" \
        -T fields -e frame.number -e frame.time_relative -e ip.src -e ip.dst -e _ws.col.Protocol -e _ws.col.Info \
        > "$OUT_DIR/5g-signaling-summary.tsv" 2>/dev/null || true
    echo "TSHARK_SUMMARY_LINES=$(wc -l < "$OUT_DIR/5g-signaling-summary.tsv")"
fi

if command -v adb >/dev/null 2>&1 && adb get-state >/dev/null 2>&1; then
    adb logcat -b radio -d -t 500 > "$OUT_DIR/adb-radio-logcat.txt" 2>/dev/null || true
    adb shell dumpsys telephony.registry > "$OUT_DIR/adb-telephony-registry.txt" 2>/dev/null || true
    echo "ADB_BASEBAND_TELEMETRY_SAVED"
else
    echo "ADB_NOT_CONNECTED (connect DUT phone over USB if capturing Android radio logs)"
fi

echo "BASEBAND_CAPTURE_DONE out=$OUT_DIR"
"""


def _render_podman_open5gs_script(cfg: dict[str, Any]) -> str:
    return f"""#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Launch Open5GS 5G SA Core functions (+ MongoDB 7) on a SpiralGalaxy ARM64 phone via Podman OCI.
# Prerequisites: kernel CONFIG_IP_SCTP=y, /dev/net/tun, and ARM64 container images
# (defaults to multi-arch `docker.io/gradiant/open5gs:2.7.2` + `docker.io/library/mongo:7`,
# or override OPEN5GS_IMAGE with locally built `localhost/spiral-open5gs:arm64`).
set -eu

CONF_DIR="${{1:-/etc/spiral/ran-5g/open5gs}}"
IMG="${{OPEN5GS_IMAGE:-docker.io/gradiant/open5gs:2.7.2}}"
MONGO_IMG="${{OPEN5GS_MONGO_IMAGE:-docker.io/library/mongo:7}}"
MONGO_DATA="${{OPEN5GS_MONGO_DATA:-/var/lib/spiral-open5gs-mongo}}"
LOG_DIR="${{OPEN5GS_LOG_DIR:-/var/log/open5gs}}"

mkdir -p "$LOG_DIR" "$MONGO_DATA"
chown 999:999 "$LOG_DIR" 2>/dev/null || true
chmod 0750 "$LOG_DIR"
sh "$CONF_DIR/ogstun-setup.sh"

# Start MongoDB 7 on 127.0.0.1:27017 for UDR/PCF subscriber store
podman rm -f spiral-5gc-mongo >/dev/null 2>&1 || true
podman run -d --name spiral-5gc-mongo --network host \
    -v "$MONGO_DATA:/data/db:rw" \
    "$MONGO_IMG" mongod --bind_ip 127.0.0.1 --port 27017 --quiet >/dev/null
echo "STARTED spiral-5gc-mongo (127.0.0.1:27017)"
i=0
while [ "$i" -lt 15 ]; do
    if ss -tln 2>/dev/null | grep -qF '127.0.0.1:27017'; then
        break
    fi
    sleep 1
    i=$((i + 1))
done

for nf in nrfd scpd ausfd udmd udrd pcfd nssfd bsfd amfd smfd upfd; do
    cname="spiral-5gc-$nf"
    cfg_name="${{nf%d}}.yaml"
    podman rm -f "$cname" >/dev/null 2>&1 || true
    EXTRA=""
    if [ "$nf" = "upfd" ]; then
        EXTRA="--user 0 --device /dev/net/tun --cap-add NET_ADMIN"
    fi
    # shellcheck disable=SC2086
    podman run -d --name "$cname" --network host --ulimit nofile=65536:65536 \
        -e "DB_URI=mongodb://127.0.0.1/open5gs" $EXTRA \
        --entrypoint "/opt/open5gs/bin/open5gs-$nf" \
        -v "$CONF_DIR:/etc/open5gs:ro" \
        -v "$LOG_DIR:/var/log/open5gs:rw" \
        "$IMG" -c "/etc/open5gs/$cfg_name" >/dev/null
    echo "STARTED $cname ($cfg_name)"
    if [ "$nf" = "nrfd" ] || [ "$nf" = "scpd" ]; then
        sleep 1
    fi
done
echo "OPEN5GS_5GC_STACK_UP lab={cfg['lab_name']}"
"""


def generate_5g_lab_bundle(
    spec_path: Path,
    out_dir: Path,
    *,
    allow_custom_plmn: bool = False,
) -> dict[str, Any]:
    safe_spec = sanitize_cli_path(spec_path, must_exist=True)
    safe_out = sanitize_cli_path(out_dir)
    raw_spec = json.loads(safe_spec.read_text(encoding="utf-8"))
    cfg = validate_5g_spec(raw_spec, allow_custom_plmn=allow_custom_plmn)

    open5gs_dir = ensure_child_path(safe_out, "open5gs")
    gnb_dir = ensure_child_path(safe_out, "gnb")
    ue_dir = ensure_child_path(safe_out, "ue")
    bb_dir = ensure_child_path(safe_out, "baseband")
    ctr_dir = ensure_child_path(safe_out, "containers")
    for d in (open5gs_dir, gnb_dir, ue_dir, bb_dir, ctr_dir):
        d.mkdir(parents=True, exist_ok=True)

    written: list[str] = []

    def write_file(directory: Path, name: str, content: str, *, executable: bool = False) -> None:
        p = ensure_child_path(directory, name)
        p.write_text(content, encoding="utf-8")
        if executable:
            p.chmod(0o755)
        written.append(str(p))

    write_file(open5gs_dir, "amf.yaml", _render_open5gs_amf(cfg))
    write_file(open5gs_dir, "smf.yaml", _render_open5gs_smf(cfg))
    write_file(open5gs_dir, "upf.yaml", _render_open5gs_upf(cfg))
    for nf, port, with_db in (
        ("scp", 7770, False),
        ("nrf", 7771, False),
        ("ausf", 7772, False),
        ("udm", 7773, False),
        ("udr", 7775, True),
        ("pcf", 7776, True),
        ("nssf", 7778, False),
        ("bsf", 7779, False),
    ):
        write_file(open5gs_dir, f"{nf}.yaml", _render_open5gs_simple_nf(nf, port, cfg, with_db=with_db))

    write_file(open5gs_dir, "ogstun-setup.sh", _render_ogstun_script(cfg), executable=True)
    write_file(open5gs_dir, "provision-test-ue.sh", _render_provision_script(cfg), executable=True)
    write_file(gnb_dir, "gnb-sdr.yaml", _render_gnb_yaml(cfg, zmq_mode=False))
    write_file(gnb_dir, "gnb-zmq.yaml", _render_gnb_yaml(cfg, zmq_mode=True))
    write_file(ue_dir, "ue-zmq.conf", _render_ue_zmq_conf(cfg))
    write_file(bb_dir, "verify-sctp-kernel.sh", _render_verify_sctp_script(cfg), executable=True)
    write_file(bb_dir, "capture-baseband-test.sh", _render_baseband_capture_script(cfg), executable=True)
    write_file(ctr_dir, "run-open5gs-podman.sh", _render_podman_open5gs_script(cfg), executable=True)

    return {
        "lab_name": cfg["lab_name"],
        "plmn": f"{cfg['plmn']['mcc']}-{cfg['plmn']['mnc']}",
        "amf_ngap": f"{cfg['core']['amf_ngap_ip']}:{cfg['core']['amf_ngap_port']}",
        "sdr_driver": cfg["gnb"]["sdr_driver"],
        "band": f"n{cfg['gnb']['band']}",
        "subscriber_count": len(cfg["subscribers"]),
        "files": written,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate SpiralGalaxy Open5GS + SDR gNB + Baseband Test Lab bundle")
    ap.add_argument("--spec", type=Path, required=True, help="5G lab topology JSON (see profiles/ran-5g/topology.example.json)")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for generated 5G lab configs and scripts")
    ap.add_argument(
        "--allow-custom-plmn",
        action="store_true",
        help="Allow non-test MCC outside ITU-T 001/999 (authorized shielded RF enclosure / licensed spectrum only)",
    )
    args = ap.parse_args(argv)
    summary = generate_5g_lab_bundle(args.spec, args.out, allow_custom_plmn=args.allow_custom_plmn)
    print(
        f"RAN_5G_LAB_OK lab={summary['lab_name']} plmn={summary['plmn']} "
        f"amf={summary['amf_ngap']} sdr={summary['sdr_driver']} band={summary['band']} "
        f"files={len(summary['files'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
