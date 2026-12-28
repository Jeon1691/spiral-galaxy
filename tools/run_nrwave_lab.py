#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the offline ARM64 IQ check or compare isolated ZeroMQ UE profiles."""

from __future__ import annotations

import argparse
import ipaddress
import json
import secrets
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

try:
    from tools._path_guard import sanitize_cli_path
    from tools.nrwave_benchmark import MIN_TRIALS, analyze_directory, validate_trial
except ImportError:
    from _path_guard import sanitize_cli_path
    from nrwave_benchmark import MIN_TRIALS, analyze_directory, validate_trial

LAB = Path(__file__).resolve().parents[1] / "profiles/nrwave-lab"


def lab_gateway(cidr: str) -> ipaddress.IPv4Interface:
    """Keep the Open5GS pool and UE address checks on the same fixed network."""
    upf = ipaddress.IPv4Interface(cidr)
    if (not str(upf.ip).startswith("10.45.") or upf.network.prefixlen != 16 or
            upf.ip != upf.network[1]):
        raise ValueError("Expected the first host of the Open5GS 10.45/16 pool")
    return upf


UPF = lab_gateway((LAB / "core/ue-gateway.cidr").read_text(encoding="ascii").strip())
GATEWAY = str(UPF.ip)
IMAGE = "spiral-ran-arm64:ocudu-dd68007"
# Use a dedicated non-root scratch mount for transient synthetic SIM data.
UE_SCRATCH = ["--user", "1000:1000", "--env", "TMPDIR=/run/nrwave",
              "--tmpfs", "/run/nrwave:mode=0700,uid=1000,gid=1000,size=1m,noexec,nosuid,nodev"]
GNB_LOG = "/run/nrwave/gnb.log"
BASE = ["run", "--pull=never", "--cap-drop", "ALL", "--ulimit", "core=0"]
MOUNT = ["--mount", f"type=bind,src={LAB},dst=/lab,readonly"]


def docker(*args, timeout=20):
    # Do not relay raw cell logs to the report or to a shared terminal.
    result = subprocess.run(
        ["docker", *args], check=True, text=True, timeout=timeout,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE if args[0] == "logs" else None,
    )
    return result.stdout.strip()


def binary(path, dest):
    if not path.is_file() or path.is_symlink() or "," in str(path):
        raise ValueError(f"Expected regular lab executable: {path}")
    return ["--mount", f"type=bind,src={path},dst={dest},readonly"]


def offline(build):
    args = binary(build / "iq-test", "/iq-test")
    result = docker(*BASE, "--rm", "--read-only", "--network", "none", *args,
                    "--entrypoint", "/iq-test", IMAGE, "--test-threads=1")
    if "test result: ok. 3 passed; 0 failed; 0 ignored" not in result:
        raise RuntimeError("Expected the three recorded-cell tests")
    print(result, flush=True)


@contextmanager
def core():
    name = "nrwave-" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="nrwave-core-") as tmp:
        try:
            subprocess.run(["sh", LAB / "core/start.sh", name, tmp], check=True)
            yield name
        finally:
            subprocess.run(["sh", LAB / "core/stop.sh", name], check=True)


def registrations(name):
    metrics = docker("exec", name, "curl", "-fsS", "http://127.0.0.5:9090/metrics")
    for line in metrics.splitlines():
        if line.startswith("fivegs_amffunction_rm_reginitsucc "):
            return int(line.split()[1])
    raise ValueError("Open5GS registration metric missing")


@contextmanager
def iq_socket(reference):
    if not reference:
        yield []
        return
    volume = docker("volume", "create", "--label", "org.spiralgalaxy.nrwave=iq")
    try:
        yield ["--volume", f"{volume}:/iq"]
    finally:
        docker("volume", "rm", volume)


@contextmanager
def station(name, iq, reference, *, config=None):
    cfg = "/lab/reference/gnb.yaml" if reference else "/lab/gnb.yaml"
    if config is not None:
        cfg = "/cell.yaml"
        iq = [*iq, *binary(config, cfg)]
    container = docker(*BASE, "-d", "--network", f"container:{name}", "--user", "0",
                       "--tmpfs", "/run/nrwave:mode=0700,size=64m,noexec,nosuid,nodev",
                       *MOUNT, *iq, "--entrypoint", "stdbuf", IMAGE, "-oL", "gnb", "-c", cfg)
    try:
        for _ in range(55):
            if "gNB started" in docker("logs", container):
                yield container
                return
            time.sleep(0.15)
        raise RuntimeError("OCUDU did not start")
    finally:
        docker("rm", "-fv", container)


def measure(name, build, iq, reference):
    if reference:
        # No shared IP stack with the UPF. The only path is the UE's TUN device.
        opts = ["--network", "none", "--user", "0", "--device", "/dev/net/tun",
                "--cap-add", "NET_ADMIN", "--cap-add", "NET_RAW", *iq]
        script = "/lab/reference/trial.py"
    else:
        opts = ["--network", f"container:{name}", "--read-only", *UE_SCRATCH,
                *binary(build / "nr-ue", "/nr-ue")]
        script = "/lab/trial.py"
    ue = docker("create", "--pull=never", "--cap-drop", "ALL", "--ulimit", "core=0",
                *opts, *MOUNT, "--entrypoint", "python3", IMAGE, "-B", script, GATEWAY)
    try:
        row = json.loads(docker("start", "-a", ue, timeout=45))
    finally:
        docker("rm", "-fv", ue)
    return row


def attempt(name, build, reference):
    before = registrations(name)
    with iq_socket(reference) as iq, station(name, iq, reference):
        row = measure(name, build, iq, reference)
        delta = registrations(name) - before
    validate_trial(row)
    expected = ("srsue", "n3-fdd") if reference else ("newmodem", "n53-tdd")
    if (row["ue"], row["profile"]) != expected:
        raise ValueError("Unexpected UE measurement profile")
    # The AMF can finish registration before the UE gets a PDU address.
    if delta == 1 and not row["registered"]:
        row.update(registered=True, error="ip")
    elif delta != int(row["registered"]):
        row.update(registered=False, ip_assigned=False, attach_ms=None,
                   ping_sent=0, ping_received=0, error="registration")
    return row


def run_profile(build, trials, reference, count):
    with core() as name:
        for i in range(1, count + 1):
            row = attempt(name, build, reference)
            path = trials / f"{row['ue']}-{i:03d}.json"
            with path.open("x", encoding="utf-8") as stream:
                print(json.dumps(row, allow_nan=False), file=stream)
            print(f"{path.stem} ip={row['ip_assigned']} replies={row['ping_received']}/"
                  f"{row['ping_sent']} error={row['error']}", flush=True)


def run(args):
    build = sanitize_cli_path(args.build, must_exist=True)
    offline(build)
    if args.offline:
        return
    out = sanitize_cli_path(args.out)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    trials = out / "trials"
    trials.mkdir()
    if args.ue in ("newmodem", "both"):
        run_profile(build, trials, reference=False, count=args.trials)
    if args.ue in ("srsue", "both"):
        run_profile(build, trials, reference=True, count=args.trials)
    report = analyze_directory(trials, out / "summary")
    for group in report["groups"]:
        print(json.dumps(group))
        if args.trials >= MIN_TRIALS and not group["targets_met"]:
            raise RuntimeError("One or more profiles missed the benchmark targets")
        if args.trials < MIN_TRIALS and (group["errors"] or group["ping_received"] != 5 * args.trials):
            raise RuntimeError("Incomplete UE smoke test")


def interrupt(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True, help="Output from build-ue.sh")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--offline", action="store_true", help="Only test recorded IQ")
    action.add_argument("--out", type=Path, help="New directory for trials and summary")
    parser.add_argument("--ue", choices=("both", "newmodem", "srsue"), default="both")
    parser.add_argument("--trials", type=int, default=1, help="Repetitions per profile")
    args = parser.parse_args()
    if not 1 <= args.trials <= 1000:
        parser.error("Expected 1 to 1000 trials")
    signal.signal(signal.SIGTERM, interrupt)
    try:
        run(args)
    except KeyboardInterrupt:
        parser.exit(130, "Lab interrupted\n")
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Lab failed: {exc}\n")


if __name__ == "__main__":
    main()
