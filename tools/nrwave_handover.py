#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise a command-driven n53 handover across two virtual OCUDU gNBs."""

from __future__ import annotations

import argparse
import configparser
import json
import re
import signal
import subprocess
import tempfile
from pathlib import Path

try:
    from tools import run_nrwave_lab as lab
except ImportError:
    import run_nrwave_lab as lab


MOVE_EXECUTABLE = "/nr-move"
STAGES = (
    ("registered", r"Network\(Registered\)"),
    ("online", r"Network\(Online\(\[10, 45, 0, 2\]\)\)"),
    ("trigger", r'moved; the base station says Ok\(.*trigger_handover.*'),
    ("moving", r"Moving\(2\)"),
    ("moved", r"Moved \{.*\}"),
)


def cell_config(pci):
    """Derive both cells from the measured profile, never the general RF lab."""
    if pci not in (1, 2):
        raise ValueError("Expected test cell 1 or 2")
    other = 3 - pci
    # The 36-bit NR cell identity has a 22-bit gNB ID and a 14-bit sector.
    local_id = ((410 + pci) << 14) | pci
    remote_id = ((410 + other) << 14) | other
    config = (lab.LAB / "gnb.yaml").read_text(encoding="utf-8")
    changes = {
        "cu_cp:": f"""gnb_id: {410 + pci}
gnb_id_bit_length: 22
remote_control:
  enabled: true
  bind_addr: 127.0.0.1
  port: {8000 + pci}
cu_cp:
  mobility:
    cells:
      - nr_cell_id: {local_id}
      - nr_cell_id: {remote_id}
        gnb_id_bit_length: 22
        pci: {other}
        plmn: "00101"
        tac: 7
        band: 53
        ssb_arfcn: 497770
        ssb_scs: 15
        ssb_period: 10
        ssb_offset: 0
        ssb_duration: 5""",
        "bind_addr: 127.0.0.100": f"bind_addr: 127.0.0.{99 + pci}",
        "pci: 1\n  dl_arfcn": f"pci: {pci}\n  sector_id: {pci}\n  dl_arfcn",
        "127.0.0.1:4556": f"127.0.0.1:{4546 + pci * 10}",
        "127.0.0.1:4557": f"127.0.0.1:{4547 + pci * 10}",
        "all_level: warning": "all_level: info",
    }
    for key, value in changes.items():
        if config.count(key) != 1:
            raise ValueError("Unexpected n53 profile layout")
        config = config.replace(key, value)
    return config


def check_ngap(log, expected):
    messages = []
    for line in log.splitlines():
        if not re.search(r"\[NGAP +\]", line):
            continue
        head, _, message = line.rpartition(": ")
        direction = re.search(r"\b(Tx|Rx) PDU\b", head)
        if direction and re.fullmatch(r"Handover\w+", message):
            messages.append((direction[1], message))
    if messages != expected:
        raise ValueError("Missing or unexpected NGAP handover sequence")
    return [message for _, message in messages]


def timed_events(trace):
    previous = -1
    for raw in trace.splitlines():
        fields = raw.split(maxsplit=2)
        if len(fields) != 3 or fields[1] != "ms" or not fields[0].isdecimal():
            continue
        slot = int(fields[0])
        if slot < previous:
            raise ValueError("Out-of-order UE trace")
        previous = slot
        yield slot, fields[2].rstrip()


def record_stage(events, slot, event):
    if event in ("Released", "Lost"):
        raise ValueError("Lost UE session")
    for name, pattern in STAGES:
        if re.fullmatch(pattern, event):
            if name in events or name != STAGES[len(events)][0]:
                raise ValueError("Unexpected UE transition")
            events[name] = slot
            return
    if event.startswith(("Network(", "Moving", "Moved", "moved;")):
        raise ValueError("Unexpected UE state or IP assignment")


def record_probe(events, sent, slot, probe):
    index, pci = int(probe[1]), int(probe[2])
    expected_pci = 2 if "moved" in events else 1
    if index != len(sent) or "online" not in events or pci != expected_pci:
        raise ValueError("Unexpected sending cell or probe index")
    sent[index] = (slot, pci)


def read_traffic(trace):
    events, sent, replies = {}, {}, {}
    for slot, event in timed_events(trace):
        if probe := re.fullmatch(r"sent (\d+) on pci ([12])", event):
            record_probe(events, sent, slot, probe)
        elif pong := re.fullmatch(r"ping (\d+) came back after (\d+) ms", event):
            index = int(pong[1])
            if index in replies or index not in sent or slot - sent[index][0] != int(pong[2]):
                raise ValueError("Duplicate, unknown or mistimed response")
            replies[index] = slot
        else:
            record_stage(events, slot, event)
    if len(events) != len(STAGES):
        raise ValueError("Missing UE handover")
    if re.findall(r"^(\d+) pings sent;", trace, re.M) != [str(len(sent))]:
        raise ValueError("Incomplete ping trace")
    return events, sent, replies


def evaluate(trace, source, target, delta):
    """Corroborate the UE's move with the N2 exchange on both gNBs."""
    finals = [line for line in trace.splitlines() if line.startswith("final ")]
    if (delta != 1 or not trace.startswith("cell 1\n") or finals != ["final pci 2 same_ip true"]
            or not trace.rstrip().endswith(finals[0])):
        raise ValueError("Expected a single registration, PCI 1 to 2 and stable IP")
    ngap = {
        "source": check_ngap(source, [("Tx", "HandoverRequired"), ("Rx", "HandoverCommand")]),
        "target": check_ngap(target, [("Rx", "HandoverRequest"), ("Tx", "HandoverRequestAcknowledge"),
                                      ("Tx", "HandoverNotify")]),
    }
    events, sent, replies = read_traffic(trace)
    pre = [t for i, t in replies.items() if sent[i][1] == 1 and t < events["trigger"]]
    post = [t for i, t in replies.items() if sent[i][1] == 2]
    if not pre or not post:
        raise ValueError("Need confirmed traffic before and after the move")
    drains = re.findall(r"^uplink drain samples (\d+)$", trace, re.M)
    return {
        "profile": "n53-tdd", "source_pci": 1, "target_pci": 2, "same_ip": True,
        "drained_samples": sum(map(int, drains)), "amf_registrations": delta, "ngap": ngap,
        "ue_slot_ms": events, "ping_sent": len(sent), "ping_received": len(replies),
        "before_trigger": len(pre), "sent_and_received_on_target": len(post),
        "in_flight": len(replies) - len(pre) - len(post), "first_target_reply_slot_ms": min(post),
    }


def exchange(name, build, work):
    # Reuse only the lab subscriber. The card and raw gNB logs are ephemeral.
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(lab.LAB / "reference/ue.conf")
    card = work / "test.sim"
    with card.open("x", encoding="utf-8") as f:
        print(*(cfg["usim"][key] for key in ("imsi", "k", "opc")), file=f)
    ue = lab.docker("create", "--pull=never", "--cap-drop", "ALL", "--read-only",
                    "--ulimit", "core=0", "--network", f"container:{name}",
                    *lab.binary(build / "nr-move", MOVE_EXECUTABLE), *lab.binary(card, "/test.sim"),
                    "--entrypoint", MOVE_EXECUTABLE, lab.IMAGE, "move",
                    "127.0.0.1:4556", "127.0.0.1:4557", "127.0.0.1:4566", "127.0.0.1:4567",
                    "-10", "2489000000", "/test.sim", lab.GATEWAY, "127.0.0.1:8001")
    try:
        return lab.docker("start", "-a", ue, timeout=110)
    finally:
        lab.docker("rm", "-fv", ue)


def handover(build):
    with tempfile.TemporaryDirectory(prefix="nrwave-move-") as tmp, lab.core() as name:
        work = Path(tmp)
        for pci in (1, 2):
            (work / f"{pci}.yaml").write_text(cell_config(pci), encoding="utf-8")
        before = lab.registrations(name)
        with lab.station(name, [], False, config=work / "1.yaml") as source, \
                lab.station(name, [], False, config=work / "2.yaml") as target:
            trace = exchange(name, build, work)
            delta = lab.registrations(name) - before
            logs = [lab.docker("exec", cell, "grep", "Handover", lab.GNB_LOG)
                    for cell in (source, target)]
            result = evaluate(trace, *logs, delta)
            # Only keep the normalized UE milestones understood by the observatory.
            allowed = (r"\d+ ms +(?:Secure|Network\(Registered\)|Bearer|Network\(Online\(\[10, 45, 0, 2\]\)\)"
                       r"|Moving\(2\)|Moved \{ offset_hz: -?\d+, advance: \d+ \}"
                       r"|ping \d+ came back after \d+ ms)")
            lines = [s.strip() for s in trace.splitlines() if re.fullmatch(allowed, s.strip())]
            return result, lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New results directory")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lab.interrupt)
    try:
        build = lab.sanitize_cli_path(args.build, must_exist=True)
        lab.binary(build / "nr-move", MOVE_EXECUTABLE)
        out = lab.sanitize_cli_path(args.out)
        out.mkdir(parents=True, mode=0o700, exist_ok=False)
        result, lines = handover(build)
        with (out / "ue.log").open("x", encoding="utf-8") as stream:
            print(*lines, sep="\n", file=stream)
        with (out / "handover.json").open("x", encoding="utf-8") as stream:
            print(json.dumps(result, indent=2), file=stream)
        print(json.dumps(result))
        if result["ping_received"] != result["ping_sent"]:
            parser.exit(1, "Handover completed with missing replies\n")
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted\n")
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Handover failed: {exc}\n")


if __name__ == "__main__":
    main()
