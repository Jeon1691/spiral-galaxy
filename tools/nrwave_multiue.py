#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify two concurrent newmodem UEs on one isolated n53 cell."""

import argparse
import ipaddress
import json
import re
import signal
import subprocess
from pathlib import Path

try:
    from tools import run_nrwave_lab as lab
except ImportError:
    import run_nrwave_lab as lab

# The disposable core starts with exactly one published test vector.
SECOND_SUBSCRIBER = """
const ue = db.subscribers.findOne({imsi:'001010000000001'}, {_id: 0});
ue.imsi = '001010000000002';
db.subscribers.insertOne(ue);
"""


def pair(name, build, loss_db):
    ue = lab.docker("create", *lab.BASE[1:], "--network", f"container:{name}", "--read-only",
                    *lab.UE_SCRATCH, *lab.binary(build / "nr-ue", "/nr-ue"), *lab.MOUNT,
                    "--entrypoint", "python3", lab.IMAGE, "-B", "/lab/multiue/pair.py", str(loss_db), lab.GATEWAY)
    try:
        return json.loads(lab.docker("start", "-a", ue, timeout=45))
    finally:
        lab.docker("rm", "-fv", ue)


def session_ips(log):
    """Use the fresh SMF session log only in memory. Reject ambiguous mappings."""
    result = {}
    for index, ip in re.findall(r"SUPI\[imsi-00101000000000([12])\] DNN\[internet\] IPv4\[([\d.]+)\]", log):
        address = ipaddress.IPv4Address(ip)
        pool = lab.UPF.network
        if address not in pool or address in {pool.network_address, lab.UPF.ip, pool.broadcast_address}:
            raise ValueError("Invalid SMF session address")
        if result.setdefault(int(index), ip) != ip:
            raise ValueError("Multiple SMF addresses for one UE")
    return result


def evaluate(rows, before, after, log):
    if len(rows) != 2:
        raise ValueError("Expected exactly two UE traces")
    ips = session_ips(log)
    for index, row in enumerate(rows, 1):
        row["ue"] = index
        row["smf_confirmed"] = index in ips and row["ipv4"] == ips[index]
    checked = all(row["exit"] == 0 and row["pci"] == 1 and row["registered"]
                  and row["smf_confirmed"] and not row["released"] and row["complete"]
                  and sorted(row["ping_ids"]) == list(range(5)) for row in rows)
    overlap = 0
    if checked:
        overlap = max(0, min(row["last_reply_ms"] for row in rows) - max(row["online_ms"] for row in rows))
    passed = after - before == 2 and len(set(ips.values())) == 2 and overlap > 0
    return {
        "profile": "n53-tdd", "cells": 1, "amf_before": before, "amf_after": after,
        "overlap_ms": overlap, "ues": rows, "passed": passed,
    }


def run(build, out, loss_db=0):
    if loss_db not in (0, 3, 6, 12):
        raise ValueError("Choose 0, 3, 6 or 12 dB of path loss")
    build = lab.sanitize_cli_path(build, must_exist=True)
    out = lab.sanitize_cli_path(out)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with lab.core() as name:
        lab.docker("exec", name + "-db", "mongosh", "--norc", "--quiet",
                   "mongodb://127.0.0.1/open5gs", "--eval", SECOND_SUBSCRIBER)
        before = lab.registrations(name)
        with lab.station(name, [], False):
            rows = pair(name, build, loss_db)
            after = lab.registrations(name)
            log = lab.docker("exec", name, "cat", "/opt/open5gs/var/log/open5gs/smf.log")
            report = evaluate(rows, before, after, log)
    report["second_loss_db"] = loss_db
    for row in report["ues"]:
        with (out / f"ue-{row['ue']}.log").open("x", encoding="utf-8") as stream:
            for line in row.pop("trace"):
                print(line, file=stream)
    with (out / "multiue.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report))
    if not report["passed"]:
        raise RuntimeError("Concurrent two-UE verification failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, type=Path, help="Output from build-ue.sh")
    parser.add_argument("--out", required=True, type=Path, help="New report directory")
    parser.add_argument("--second-loss-db", type=int, choices=(0, 3, 6, 12), default=0,
                        help="Attenuate the second UE's uplink and downlink by this many dB")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lab.interrupt)
    try:
        run(args.build, args.out, args.second_loss_db)
    except KeyboardInterrupt:
        parser.exit(130, "Lab interrupted\n")
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Lab failed: {exc}\n")


if __name__ == "__main__":
    main()
