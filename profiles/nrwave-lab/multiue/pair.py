#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exchange IQ with two newmodem processes inside the isolated RAN namespace."""

import configparser
import ctypes as ct
import errno
import json
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import ExitStack
from pathlib import Path

BYTES_PER_MS = 7680 * 8  # complex<float> at 7.68 MS/s
REQ, REP = 3, 4
LINGER, RCVTIMEO, SNDTIMEO = 17, 27, 28
MILESTONE = re.compile(
    r"(?:SIB1|connected) after \d+ ms|"
    r"\d+ ms +(?:Secure|Network\(Registered\)|Bearer|Lost|Released|"
    r"Network\(Online\(\[10, 45, \d{1,3}, \d{1,3}\]\)\)|ping [0-4] came back after \d+ ms)"
)


class Channel:
    """Use the RAN image's libzmq and plain REQ frames supported by nrwave."""

    def __init__(self, stack, api, context, port, *, listen=False):
        self.api = api
        self.handle = ct.c_void_p(api.zmq_socket(context, REP if listen else REQ))
        if not self.handle:
            raise RuntimeError("Cannot create ZeroMQ socket")
        stack.callback(api.zmq_close, self.handle)
        for option, value in ((LINGER, 0), (RCVTIMEO, 250), (SNDTIMEO, 2000)):
            if api.zmq_setsockopt(self.handle, option, ct.byref(ct.c_int(value)), ct.c_size_t(4)):
                raise RuntimeError("Cannot set ZeroMQ timeout")
        connect = api.zmq_bind if listen else api.zmq_connect
        if connect(self.handle, f"tcp://127.0.0.1:{port}".encode()):
            raise RuntimeError("Cannot open loopback IQ endpoint")
        self.buffer = ct.create_string_buffer(BYTES_PER_MS * 4)

    def send(self, payload=b"\0"):
        if self.api.zmq_send(self.handle, payload, ct.c_size_t(len(payload)), 0) != len(payload):
            raise RuntimeError("Cannot send samples")

    def receive(self, active):
        while active():
            size = self.api.zmq_recv(self.handle, self.buffer, ct.c_size_t(len(self.buffer)), 0)
            if size > len(self.buffer):
                raise ValueError("IQ block overflow")
            if size >= 0:
                return self.buffer[:size]
            if self.api.zmq_errno() not in (errno.EAGAIN, errno.EINTR):
                raise RuntimeError("Cannot receive samples")
        return None


def downlink(station, radios, active):
    offset = 0
    while active():
        ready = [radio for radio in radios if radio.down.receive(radio.running) is not None]
        if not ready:
            return
        station.send()
        samples = station.receive(active)
        if samples is None:
            return
        if not samples or len(samples) % 8:
            raise ValueError("Invalid downlink IQ block")
        for radio in ready:
            muted = min(len(samples), max(0, radio.muted_bytes - offset))
            radio.down.send(bytes(muted) + radio.attenuate(samples[muted:]))
        offset += len(samples)


def combine(a, b):
    """Sum matching complex samples. Silence is common in TDD."""
    if len(a) != len(b) or len(a) % 8:
        raise ValueError("Unaligned IQ blocks")
    if a == bytes(len(a)):
        return b
    if b == bytes(len(b)):
        return a
    mixed = bytearray(a)
    floats = memoryview(mixed).cast("f")
    for index, value in enumerate(memoryview(b).cast("f")):
        floats[index] += value
    return bytes(mixed)


def uplink(station, radios, active):
    while station.receive(active) is not None:
        for radio in radios:
            radio.fill()
        # OCUDU and nrwave emit variable-length bursts. Forward only the common
        # prefix and carry the rest into the next request without losing sync.
        take = min((len(r.buffer) for r in radios if r.buffer), default=BYTES_PER_MS)
        station.send(combine(*(radio.samples(take) for radio in radios)))


class Radio:
    def __init__(self, channel, port, mute_ms, loss_db=0):
        self.port = port
        self.muted_bytes = mute_ms * BYTES_PER_MS
        self.gain = 10 ** (-loss_db / 20)
        self.down = channel(port, listen=True)
        self.up = channel(port + 1)
        self.buffer = bytearray()
        self.process = None

    def running(self):
        return self.process is not None and self.process.poll() is None

    def attenuate(self, samples):
        if self.gain == 1 or samples == bytes(len(samples)):
            return samples
        scaled = bytearray(samples)
        floats = memoryview(scaled).cast("f")
        for index, value in enumerate(floats):
            floats[index] = value * self.gain
        return bytes(scaled)

    def fill(self):
        if self.buffer or not self.running():
            return
        self.up.send()
        chunk = self.up.receive(self.running)
        if chunk is None:
            return
        if not chunk or len(chunk) % 8:
            raise ValueError("Invalid uplink IQ block")
        self.buffer.extend(chunk)

    def samples(self, take):
        data = bytes(self.buffer[:take])
        del self.buffer[:take]
        # A UE which already exited contributes silence to the surviving UE.
        return self.attenuate(data.ljust(take, b"\0"))

    def start(self, sim, gateway):
        args = ["/nr-ue", "ping", "--gnb", f"127.0.0.1:{self.port}", "--listen",
                f"127.0.0.1:{self.port + 1}", "--arfcn", "497800", "--ssb-arfcn", "497770",
                "--zmq-hz", "7680000", "--to", gateway, "--sim", str(sim)]
        self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def observe(self, start):
        row = {
            "pci": None, "registered": False, "ipv4": None, "online_ms": None, "trace": [],
            "last_reply_ms": None, "ping_ids": [], "complete": False, "released": False,
        }
        with self.process.stdout as stream:
            for line in stream:
                observe(row, line.strip(), (time.monotonic_ns() - start) // 1_000_000)
        row["exit"] = self.process.wait()
        return row


def observe(row, line, elapsed):
    if match := re.match(r"cell (\d+) frame ", line):
        row["pci"] = int(match[1])
        return
    if line == "5 of 5 pings came back":
        row["complete"] = len(row["ping_ids"]) == 5
        return
    if not MILESTONE.fullmatch(line):
        return
    row["trace"].append(line)
    if line.endswith(" Network(Registered)"):
        row["registered"] = True
    elif row["registered"] and (match := re.search(r"Network\(Online\(\[10, 45, (\d+), (\d+)\]\)\)", line)):
        row.update(ipv4=f"10.45.{match[1]}.{match[2]}", online_ms=elapsed)
    elif row["ipv4"] and (match := re.search(r"ping ([0-4]) came back after", line)):
        row["ping_ids"].append(int(match[1]))
        row["last_reply_ms"] = elapsed
    elif line.endswith((" Lost", " Released")):
        row["released"] = True


def run(channel, loss_db, gateway):
    config = configparser.ConfigParser(interpolation=None)
    config.read("/lab/reference/ue.conf")
    fixture = config["usim"]
    radios = [Radio(channel, 4600, 0), Radio(channel, 4700, 100, loss_db)]
    tx, rx = channel(4556), channel(4557, listen=True)

    def active():
        return any(radio.running() for radio in radios)

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=4) as pool:
        try:
            start = time.monotonic_ns()
            for index, radio in enumerate(radios):
                sim = Path(tmp) / f"{index}.sim"
                sim.write_text(f"{int(fixture['imsi']) + index:015d} {fixture['k']} {fixture['opc']}\n")
                radio.start(sim, gateway)
            observers = [pool.submit(radio.observe, start) for radio in radios]
            jobs = [*observers, pool.submit(downlink, tx, radios, active), pool.submit(uplink, rx, radios, active)]
            finished, pending = wait(jobs, timeout=35, return_when=FIRST_EXCEPTION)
            for job in finished:
                job.result()
            if pending:
                raise TimeoutError("No completed pair within 35 seconds")
            return [observer.result() for observer in observers]
        finally:
            for radio in radios:
                if radio.running():
                    radio.process.kill()
                    radio.process.wait()


def main():
    api = ct.CDLL("libzmq.so.5")
    api.zmq_ctx_new.restype = api.zmq_socket.restype = ct.c_void_p
    context = ct.c_void_p(api.zmq_ctx_new())
    if not context:
        raise RuntimeError("Cannot initialize ZeroMQ")
    with ExitStack() as stack:
        stack.callback(api.zmq_ctx_term, context)

        def channel(port, *, listen=False):
            return Channel(stack, api, context, port, listen=listen)

        print(json.dumps(run(channel, int(sys.argv[1]), sys.argv[2])))


if __name__ == "__main__":
    main()
