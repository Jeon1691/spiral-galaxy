#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run one srsUE trial inside the isolated Linux UE container, emitting only JSON."""

import json
import os
import re
import selectors
import signal
import sys
import subprocess
import time
from pathlib import Path

INTERFACE = "tun_srsue"


def wait_for_session(stream, start, result):
    # RRC connection alone is insufficient. A PDU address confirms NAS registration.
    deadline = start + 22
    tail = b""
    bearer_ready = False
    with selectors.DefaultSelector() as ready:
        ready.register(stream, selectors.EVENT_READ)
        while (remaining := deadline - time.monotonic()) > 0 and ready.select(remaining):
            chunk = os.read(stream.fileno(), 4096)
            if not chunk:
                return "exit"
            tail = (tail + chunk)[-4608:]
            if not result["ip_assigned"] and b"PDU Session Establishment successful. IP: 10.45." in tail:
                result.update(registered=True, ip_assigned=True, attach_ms=(time.monotonic() - start) * 1000)
            # The user-plane bearer may still be under construction at IP assignment.
            bearer_ready |= b"RRC NR reconfiguration successful." in tail
            if result["ip_assigned"] and bearer_ready:
                return None
    return "timeout"


def probe(result, gateway):
    # Refuse a local shortcut to the UPF or any route outside the UE tunnel.
    route = subprocess.run(
        ["ip", "-4", "route", "get", gateway], capture_output=True, text=True, timeout=2
    )
    if route.returncode or not route.stdout.startswith(f"{gateway} dev {INTERFACE} src 10.45."):
        return "ip"
    ping = subprocess.run(
        ["ping", "-I", INTERFACE, "-c", "5", "-i", "0.2", "-W", "2", gateway],
        capture_output=True, text=True, timeout=5, env={**os.environ, "LC_ALL": "C"},
    )
    counts = re.search(r"^(\d{1,3}) packets transmitted, (\d{1,3}) received\b", ping.stdout, re.MULTILINE)
    if counts:
        result["ping_sent"], result["ping_received"] = map(int, counts.groups())
    return None if result["ping_sent"] == result["ping_received"] == 5 else "ping"


def stop_ue(ue, result):
    # Reap this PID only. Accounting for ip or ping would inflate CPU and RSS.
    os.kill(ue.pid, signal.SIGTERM)
    # The UE is a disposable process with no persistent state. Bound shutdown
    # time so a blocked radio cannot add seconds of idle time to the sample.
    deadline = time.monotonic() + 0.1
    while True:
        pid, status, usage = os.wait4(ue.pid, os.WNOHANG)
        if pid:
            break
        if time.monotonic() >= deadline:
            os.kill(ue.pid, signal.SIGKILL)
            _, status, usage = os.wait4(ue.pid, 0)
            break
        time.sleep(0.01)
    ue.returncode = os.waitstatus_to_exitcode(status)
    result["cpu_ms"] = (usage.ru_utime + usage.ru_stime) * 1000
    result["peak_rss_kib"] = usage.ru_maxrss


def trial(gateway):
    result = {
        "ue": "srsue", "profile": "n3-fdd", "registered": False, "ip_assigned": False,
        "ping_sent": 0, "ping_received": 0, "cpu_ms": None, "peak_rss_kib": None,
        "attach_ms": None, "error": "setup",
    }
    start = time.monotonic()
    try:
        with subprocess.Popen(
            ["stdbuf", "-oL", "srsue", Path(__file__).with_name("ue.conf")],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as ue:
            try:
                result["error"] = wait_for_session(ue.stdout, start, result)
                if result["error"] is None:
                    result["error"] = probe(result, gateway)
            finally:
                stop_ue(ue, result)
    except subprocess.TimeoutExpired:
        result["error"] = "timeout"
    except OSError:
        result["error"] = "setup"
    result["elapsed_ms"] = (time.monotonic() - start) * 1000
    return result


if __name__ == "__main__":
    print(json.dumps(trial(sys.argv[1])))
