# SpiralGalaxy 24/7 Micro-Server Workload Profiles

These reference units and scripts turn a SpiralGalaxy-qualified ARM64 handset into a safe, low-power, always-on headless Debian micro-server while preserving SpiralGalaxy's core fail-closed guarantees:

- **Sealed read-only rootfs**: Workloads never modify the verified Debian lower image.
- **Bounded writable state (8 GiB)**: Schedule the overlay watchdog to monitor usage and trim oversized SpiralGalaxy logs.
- **Battery longevity protection**: Continuous wall power accelerates lithium-ion cell wear at 100% SoC; `spiral-battery-guard` holds the cell in a cool 45–60% window with thermal cutoff.
- **Least-privilege remote access**: Telemetry and tunnels bind strictly to loopback or WireGuard interfaces, never exposing unauthenticated ports to the open LAN.

## Included Profiles

| File | Purpose |
|---|---|
| [`spiral-battery-guard.service`](spiral-battery-guard.service) | Hardened systemd unit running `spiral-battery-guard --daemon` (45–60% SoC hysteresis + 42 °C thermal pause) |
| [`spiral-node-exporter.service`](spiral-node-exporter.service) | Non-root (`UID 10001`) Prometheus `node_exporter` bound strictly to `[::1]:9100` (scrape via SSH tunnel or WireGuard) |
| [`spiral-prom-metrics.sh`](spiral-prom-metrics.sh) | Prometheus `node_exporter` textfile collector exporting SpiralGalaxy battery/charge-guard state, multi-channel SoC TMU temperatures, A/B OTA slot state, autostart services, Podman containers, PMIC regulators, and WireGuard `wg0` status into `/var/lib/prometheus/node-exporter/spiral.prom` |
| [`spiral-wireguard.conf.example`](spiral-wireguard.conf.example) | Sanitized WireGuard `wg0` mesh-node template (generate real keys offline; never commit private keys) |
| [`spiral-health-watchdog.sh`](spiral-health-watchdog.sh) | One-shot overlay usage check with log trimming at 80% usage by default |

## Monitoring the overlay

Run `spiral-health-watchdog.sh` periodically from the server chroot. It requires a `DISK_OVERLAY` boot diagnostic and measures the chroot root filesystem, or `/run/spiral-private/persist-root` from early userspace. It writes to `/run/spiral-watchdog` because `/run/spiral-diag` is read-only inside the server. Missing measurements and report write failures return `UNKNOWN` and a nonzero exit code.

At the configured threshold, the watchdog keeps the last 200 lines of regular `/var/log/spiral-*.log` files on the measured mount. It skips logs that grow during the snapshot or lack enough complete lines within the last 1 MiB. It rewrites each eligible log in place so append writers keep their file descriptor, owner and mode. A write during the final copy can still be lost. Use application-managed rotation for continuously written logs or logs that need lossless retention.

Use `--log-dir` only for a dedicated directory where all regular `*.log` files are eligible. The `--state-mount`, `--report`, `--warn-pct` and `--trim-lines` options override their respective defaults.

## Deployment Notes

1. Install `spiral-battery-guard` from `runtime/initramfs-common/usr/bin/spiral-battery-guard` to `/usr/bin/spiral-battery-guard` (`0755`).
2. Copy desired units to `/etc/systemd/system/` inside your Debian rootfs build (before sealing `SPGROOT1`) or bounded overlay `/etc/systemd/system/`.
3. Never bake live WireGuard private keys or production credentials into public Git trees — inject them only via your signed offline profile workflow.
