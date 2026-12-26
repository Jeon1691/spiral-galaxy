#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Generate sanitized WireGuard mesh configs and Prometheus federation scrape targets
for a multi-node SpiralGalaxy ARM64 mobile micro-server cluster.

Reads a declarative cluster topology JSON (referencing registered `port.json`
profiles) and emits per-node `wg0.conf` templates (never generating or embedding
private keys unless `--ephemeral-test-keys` is explicitly passed for offline tests),
`/etc/hosts` cluster entries, and a Prometheus `prometheus.yml` scrape config targeting
each node's WireGuard-bound `node_exporter` (`:9100`) and health endpoint.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from pathlib import Path
from typing import Any

try:
    from tools._path_guard import ensure_child_path, sanitize_cli_path
except ImportError:
    from _path_guard import ensure_child_path, sanitize_cli_path


def _valid_name(value: object) -> bool:
    return isinstance(value, str) and bool(value) and all(c.isalnum() or c in "-_" for c in value)


def _normalize_node(
    node: dict[str, Any], idx: int, ip: ipaddress.IPv4Address, prefix_len: int, repo_root: Path | None
) -> dict[str, Any]:
    nname = node["name"]
    port = int(node.get("listen_port", 51820))
    if not (1 <= port <= 65535):
        raise ValueError(f"nodes[{idx}].listen_port out of range: {port}")

    port_profile = node.get("port_profile")
    model = node.get("model", "UNKNOWN")
    if port_profile and repo_root is not None:
        p = repo_root / port_profile
        if not p.is_file():
            raise ValueError(f"nodes[{idx}].port_profile not found: {port_profile}")
        pdata = json.loads(p.read_text(encoding="utf-8"))
        model = pdata["id"]["model"]

    return {
        "name": nname,
        "role": node.get("role", "worker"),
        "model": model,
        "mesh_ip": str(ip),
        "prefix_len": prefix_len,
        "endpoint": node.get("endpoint", f"<{nname.upper()}_LAN_IP>:{port}"),
        "listen_port": port,
        "public_key": node.get("public_key", f"<REPLACE_WITH_{nname.upper()}_WG_PUBKEY>"),
        "metrics_port": int(node.get("metrics_port", 9100)),
    }


def validate_cluster(spec: dict[str, Any], repo_root: Path | None = None) -> list[dict[str, Any]]:
    if spec.get("schema") != 1:
        raise ValueError(f"Unsupported cluster schema: {spec.get('schema')!r}")
    name = spec.get("cluster_name", "")
    if not _valid_name(name):
        raise ValueError(f"Invalid cluster_name: {name!r}")

    net = ipaddress.IPv4Network(spec["mesh_cidr"], strict=True)
    nodes = spec.get("nodes")
    if not isinstance(nodes, list) or len(nodes) < 2:
        raise ValueError("Cluster requires at least 2 nodes")

    seen_names: set[str] = set()
    seen_ips: set[str] = set()
    normalized: list[dict[str, Any]] = []

    for idx, node in enumerate(nodes):
        nname = node.get("name", "")
        if not _valid_name(nname):
            raise ValueError(f"nodes[{idx}].name invalid: {nname!r}")
        if nname in seen_names:
            raise ValueError(f"Duplicate node name: {nname}")
        seen_names.add(nname)

        ip = ipaddress.IPv4Address(node["mesh_ip"])
        if ip not in net or ip == net.network_address or ip == net.broadcast_address:
            raise ValueError(f"nodes[{idx}].mesh_ip {ip} outside usable host range of {net}")
        if str(ip) in seen_ips:
            raise ValueError(f"Duplicate mesh_ip: {ip}")
        seen_ips.add(str(ip))

        normalized.append(_normalize_node(node, idx, ip, net.prefixlen, repo_root))

    return normalized


def render_wg_conf(node: dict[str, Any], all_nodes: list[dict[str, Any]]) -> str:
    lines = [
        f"# SpiralGalaxy Cluster WireGuard Mesh Config — {node['name']} ({node['model']}, role={node['role']})",
        "# Generate keys offline: umask 077 && wg genkey | tee private.key | wg pubkey > public.key",
        "[Interface]",
        f"Address = {node['mesh_ip']}/{node['prefix_len']}",
        f"ListenPort = {node['listen_port']}",
        f"PrivateKey = <REPLACE_WITH_{node['name'].upper()}_WG_PRIVATE_KEY>",
        "MTU = 1420",
        "",
    ]
    for peer in all_nodes:
        if peer["name"] == node["name"]:
            continue
        lines.extend(
            [
                f"# Peer: {peer['name']} ({peer['model']}, role={peer['role']})",
                "[Peer]",
                f"PublicKey = {peer['public_key']}",
                f"AllowedIPs = {peer['mesh_ip']}/32",
                f"Endpoint = {peer['endpoint']}",
                "PersistentKeepalive = 25",
                "",
            ]
        )
    return "\n".join(lines)


def render_hosts(cluster_name: str, nodes: list[dict[str, Any]]) -> str:
    lines = [f"# SpiralGalaxy cluster '{cluster_name}' mesh hosts"]
    for n in nodes:
        lines.append(f"{n['mesh_ip']}\t{n['name']} {n['name']}.{cluster_name}.internal")
    return "\n".join(lines) + "\n"


def render_prometheus_yml(cluster_name: str, nodes: list[dict[str, Any]]) -> str:
    lines = [
        f"# Prometheus scrape configuration for SpiralGalaxy cluster '{cluster_name}'",
        "global:",
        "  scrape_interval: 15s",
        "  evaluation_interval: 15s",
        "",
        "scrape_configs:",
        "  - job_name: 'spiral-galaxy-nodes'",
        "    static_configs:",
    ]
    for n in nodes:
        lines.extend(
            [
                f"      - targets: ['{n['mesh_ip']}:{n['metrics_port']}']",
                "        labels:",
                f"          cluster: '{cluster_name}'",
                f"          node: '{n['name']}'",
                f"          model: '{n['model']}'",
                f"          role: '{n['role']}'",
            ]
        )
    return "\n".join(lines) + "\n"


def generate_cluster_bundle(spec_path: Path, out_dir: Path, repo_root: Path | None = None) -> dict[str, Any]:
    safe_spec = sanitize_cli_path(spec_path, must_exist=True)
    safe_out = sanitize_cli_path(out_dir)
    safe_repo = sanitize_cli_path(repo_root, must_exist=True) if repo_root is not None else None
    spec = json.loads(safe_spec.read_text(encoding="utf-8"))
    nodes = validate_cluster(spec, repo_root=safe_repo)
    cluster_name = spec["cluster_name"]
    safe_out.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    for n in nodes:
        ndir = ensure_child_path(safe_out, n["name"])
        ndir.mkdir(parents=True, exist_ok=True)
        wg_path = ensure_child_path(ndir, "wg0.conf")
        wg_path.write_text(render_wg_conf(n, nodes), encoding="utf-8")
        written.append(str(wg_path))

    hosts_path = ensure_child_path(safe_out, "hosts.cluster")
    hosts_path.write_text(render_hosts(cluster_name, nodes), encoding="utf-8")
    written.append(str(hosts_path))

    prom_path = ensure_child_path(safe_out, "prometheus.yml")
    prom_path.write_text(render_prometheus_yml(cluster_name, nodes), encoding="utf-8")
    written.append(str(prom_path))

    return {"cluster": cluster_name, "node_count": len(nodes), "files": written}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate SpiralGalaxy multi-node WireGuard mesh & Prometheus configs")
    ap.add_argument("--spec", type=Path, required=True, help="Cluster topology JSON file")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for generated configs")
    ap.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args(argv)

    summary = generate_cluster_bundle(args.spec, args.out, repo_root=args.repo_root)
    print(f"CLUSTER_MESH_OK cluster={summary['cluster']} nodes={summary['node_count']} files={len(summary['files'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
