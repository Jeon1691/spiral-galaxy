#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Measure one pinned newmodem CLI run in the loopback-only RAN namespace."""

import configparser
import json
import re
import resource
import signal
import sys
import subprocess
import tempfile
import time
from pathlib import Path

COMMAND = [
    "/nr-ue", "ping", "--gnb", "127.0.0.1:4556", "--listen", "127.0.0.1:4557",
    "--arfcn", "497800", "--ssb-arfcn", "497770", "--zmq-hz", "7680000",
]


def observe(row, line, elapsed_ms):
    # The upstream clock counts simulated slots. Use wall time for both UEs.
    if line.startswith("SIB1 after "):
        row["error"] = "connect"
    elif line.startswith("connected after "):
        row["error"] = "registration"
    elif "Network(Registered)" in line:
        row.update(registered=True, error="ip")
    elif row["registered"] and "Network(Online([10, 45," in line:
        row.update(ip_assigned=True, attach_ms=elapsed_ms, error="ping")
    elif row["ip_assigned"] and (counts := re.fullmatch(r"([0-5]) of 5 pings came back", line)):
        # The CLI prints the fixed five-probe budget even on an early release.
        # Never count that budget as sent on an incomplete connection.
        if row["error"] != "exit":
            received = int(counts[1])
            row.update(ping_sent=5, ping_received=received, error=None if received == 5 else "ping")
    elif line.endswith((" Lost", " Released")):
        row["error"] = "exit"


def expired(*_):
    raise TimeoutError


def trial(sim, gateway):
    row = {
        "ue": "newmodem", "profile": "n53-tdd", "registered": False, "ip_assigned": False,
        "ping_sent": 0, "ping_received": 0, "attach_ms": None, "error": "sib1",
    }
    signal.signal(signal.SIGALRM, expired)
    start = time.monotonic()
    # Only one child is launched by this fresh container process.
    with subprocess.Popen([*COMMAND, "--to", gateway, "--sim", sim], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as ue:
        signal.alarm(30)
        try:
            for line in ue.stdout:
                observe(row, line.strip(), (time.monotonic() - start) * 1000)
            if ue.wait() and not row["error"]:
                row["error"] = "exit"
        except TimeoutError:
            ue.kill()
            row["error"] = "timeout"
        finally:
            signal.alarm(0)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    row.update(elapsed_ms=(time.monotonic() - start) * 1000,
               cpu_ms=(usage.ru_utime + usage.ru_stime) * 1000, peak_rss_kib=usage.ru_maxrss)
    return row


if __name__ == "__main__":
    # Both UEs use the same checked-in synthetic subscriber. No personal SIM input.
    config = configparser.ConfigParser(interpolation=None)
    config.read(Path(__file__).parent / "reference/ue.conf")
    with tempfile.NamedTemporaryFile(mode="w") as card:
        print(*(config["usim"][key] for key in ("imsi", "k", "opc")), file=card, flush=True)
        print(json.dumps(trial(card.name, sys.argv[1])))
