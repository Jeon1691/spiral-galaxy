# SpiralGalaxy 24/7 Micro-Server Workload Profiles

These reference units and scripts turn a SpiralGalaxy-qualified ARM64 handset into a safe, low-power, always-on headless Debian micro-server while preserving SpiralGalaxy's core fail-closed guarantees:

- **Sealed read-only rootfs**: Workloads never modify the verified Debian lower image.
- **Bounded writable state (8 GiB)**: Logs and state are actively monitored so the overlay never fills up in 24/7 operation.
- **Battery longevity protection**: Continuous wall power accelerates lithium-ion cell wear at 100% SoC; `spiral-battery-guard` holds the cell in a cool 45–60% window with thermal cutoff.
- **Least-privilege remote access**: Telemetry and tunnels bind strictly to loopback or WireGuard interfaces, never exposing unauthenticated ports to the open LAN.

## Included Profiles

| File | Purpose |
|---|---|
| [`spiral-battery-guard.service`](spiral-battery-guard.service) | Hardened systemd unit running `spiral-battery-guard --daemon` (45–60% SoC hysteresis + 42 °C thermal pause) |
| [`spiral-node-exporter.service`](spiral-node-exporter.service) | Non-root (`UID 10001`) Prometheus `node_exporter` bound strictly to `[::1]:9100` (scrape via SSH tunnel or WireGuard) |
| [`spiral-prom-metrics.sh`](spiral-prom-metrics.sh) | Prometheus `node_exporter` textfile collector exporting SpiralGalaxy battery/charge-guard state, multi-channel SoC TMU temperatures, A/B OTA slot state, autostart services, Podman containers, PMIC regulators, and WireGuard `wg0` status into `/var/lib/prometheus/node-exporter/spiral.prom` |
| [`spiral-wireguard.conf.example`](spiral-wireguard.conf.example) | Sanitized WireGuard `wg0` mesh-node template (generate real keys offline; never commit private keys) |
| [`spiral-health-watchdog.sh`](spiral-health-watchdog.sh) | Periodic overlay headroom & health watchdog that trims old diagnostic logs if bounded state usage exceeds 80% |

## Deployment Notes

1. Install `spiral-battery-guard` from `runtime/initramfs-common/usr/bin/spiral-battery-guard` to `/usr/bin/spiral-battery-guard` (`0755`).
2. Copy desired units to `/etc/systemd/system/` inside your Debian rootfs build (before sealing `SPGROOT1`) or bounded overlay `/etc/systemd/system/`.
3. Never bake live WireGuard private keys or production credentials into public Git trees — inject them only via your signed offline profile workflow.
