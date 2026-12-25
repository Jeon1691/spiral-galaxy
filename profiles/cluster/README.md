# SpiralGalaxy Multi-Node ARM64 Phone Cluster (`profiles/cluster/`)

Combine multiple hardware-verified SpiralGalaxy phones across different SoC vendors (for example, Exynos 8895 `SM-G955N` + Qualcomm SM8250 `SM-G988N` + Google Tensor G5 `PIXEL-10` — **28 GiB total RAM, 24+ ARM64 cores, built-in UPS batteries**) into a private, encrypted WireGuard mesh with centralized Prometheus observability.

## Generate Per-Node Mesh & Monitoring Configs

```bash
python3 tools/gen_cluster_mesh.py \
  --spec profiles/cluster/cluster.example.json \
  --out /tmp/spiral-cluster-out
```

Generated artifacts (never commit populated private keys to Git):
- `<node>/wg0.conf`: Full-mesh WireGuard configuration (`MTU 1420`, `PersistentKeepalive 25`) with explicit `<REPLACE_WITH_*>` placeholders for offline key injection.
- `hosts.cluster`: Internal `/etc/hosts` mapping (`<node>.<cluster>.internal`).
- `prometheus.yml`: Prometheus scrape config polling each node's WireGuard-only `node_exporter` (`:9100`) labeled by `cluster`, `node`, `model`, and `role`.

## Deploying on Each Node

1. Generate an offline WireGuard keypair on each node (`umask 077 && wg genkey | tee /etc/wireguard/private.key | wg pubkey`).
2. Populate the peer public keys and LAN endpoints into each node's `/etc/wireguard/wg0.conf` (`chmod 600`).
3. Enable WireGuard, [`spiral-prom-metrics.sh`](../server/spiral-prom-metrics.sh) (via cron), and `prometheus-node-exporter` (`--collector.textfile.directory=/var/lib/prometheus/node-exporter`) via `/etc/spiral/autostart.d/` and `spiral-service enable`.
4. Import [`grafana-spiral-dashboard.json`](grafana-spiral-dashboard.json) into Grafana and select your Prometheus datasource to monitor fleet battery hysteresis, 9-channel SoC TMU thermals, A/B OTA slots, autostart services, Podman containers, and WireGuard mesh throughput.
