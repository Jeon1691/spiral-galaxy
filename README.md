<p align="center">
  <img src="docs/assets/spiral-galaxy-logo.png" alt="SpiralGalaxy" width="560" />
</p>

<h1 align="center">SpiralGalaxy</h1>

<p align="center">
  <strong>Self-healing physical multi-phone, multi-SoC Linux ARM64 server clusters — no Android userland, fail-closed storage guard, autonomous outage recovery.</strong>
</p>

**SpiralGalaxy** turns retired smartphones into ARM64 Linux servers. In a three-phone trial the surviving peers answered all sampled probes while the Galaxy S20 Ultra rebooted. The returning phone automatically rejoined WireGuard and the Podman load balancer. The project provides [20 ARM64 rootfs build profiles](docs/MULTI-OS-ROOTFS.md). Hardware results are scoped to the device, OS and workload in each qualification report.

---

## Live Physical 3-Phone Self-Healing Cluster (Verified on Real Silicon)

Three physical smartphones spanning **three distinct SoC generations** run mainline Linux simultaneously over an encrypted full-mesh kernel WireGuard overlay (`wg0`, `10.77.0.1–3`), symmetric Caddy `:8089/cluster` round-robin across Podman OCI containers, bidirectional Prometheus `:9100` scraping, and a live 12-container Open5GS 5G SA Core:

```mermaid
flowchart LR
    REQ["Client Traffic (:8089/cluster)"] --> S8["Galaxy S8+ (Exynos 8895 · 10.77.0.1)"]
    REQ --> S21["Galaxy S21 (Exynos 2100 · 10.77.0.2 · Open5GS 5GC)"]
    REQ --> S20["Galaxy S20 Ultra (Snapdragon 865 · 10.77.0.3 · SCTP/RAN)"]
    S8 <-->|"Encrypted wg0"| S21
    S21 <-->|"wg0 + 3GPP NGAP/GTP-U"| S20
    S8 <-->|"Encrypted wg0"| S20
    S20 -.->|"Reboot / Wi-Fi disconnect"| FAIL["Each peer reachable in 14/14 reboot samples"]
    FAIL -.->|"44 s after reboot command / Wi-Fi carrier ≤ 1 s"| HEAL["Mesh and load balancer rejoined"]
```

| Physical Node | SoC / Mainline Kernel | Live Cluster Role | Wall Power & Thermal (81 Live Samples) |
|---|---|---|---|
| **Samsung Galaxy S8+** (`SM-G955N`) | Exynos 8895 · `6.18 r31` (Slot B) | `10.77.0.1` · HA Gateway, Podman OCI, Prometheus | `0.00 mA` buck-bypass (`0x14↔0x15` verified) · SoC `50–51 °C` |
| **Samsung Galaxy S21 5G** (`SM-G991N`) | Exynos 2100 · `7.3-rc5 r3` (SCTP/GTP) | `10.77.0.2` · **12-container Open5GS 2.7.2 5GC**, HA Gateway, Podman | `ICL 900 mA` · Bat `34.5 °C` · SoC `64–65 °C` · `4.39 GB/s` SHA-256 |
| **Samsung Galaxy S20 Ultra** (`SM-G988N`) | Snapdragon 865 · `6.18 r13-sctp` | `10.77.0.3` · 5G RAN/SCTP Compute, HA Gateway, Podman | `ICL 525 mA` · Bat `30.8 °C` · SoC `39.5–41.8 °C` · `4.35 GB/s` SHA-256 |

### Real-Hardware Outage, Failover & Zero-Touch Rejoin Results

| Real Fault Test on Physical Silicon | Surviving Cluster Behavior | Returning Node Auto-Heal | Persistent Data Integrity |
|---|---|---|---|
| **Planned reboot of S20 Ultra** | S8+ and S21 each responded to 14/14 probes. The collector observed 13 containers on S21. | First recovery sample **44 s after the command**, 37 s after the first missed probe. New boot ID, 4/4 services and 6/6 load-balanced requests. | The report records matching canary hashes on all three phones. |
| **12 s 802.11 Wi-Fi Blackout (6× `iw disconnect` on S20 Ultra)** | S8+ `:8089/cluster` served **`HTTP 200` (4/4)** throughout outage | `wpa_supplicant` restored carrier in **`≤ 1 s`**, renewed both `wg0` handshakes, resumed **6/6** 3-node LB with zero manual commands | **`canary_intact=true`** (`SHA-256` unchanged) |
| **Battery-only cold boot (B3, host USB unplugged)** | Device boot qualification | Autonomous Wi-Fi boot with pre-pinned host keys on S8+, S20 Ultra, S21 and Pixel 10 | Sealed `SPGROOT1` and bounded overlay fixture checked |
| **Inter-Phone 3GPP 5G SA Signaling (S20 Ultra ↔ S21)** | Full-mesh encrypted `wg0` (`5.1 ms` min RTT, `0%` loss) | Real **`NGSetupRequest → NGSetupResponse`** (`amfName=spiral-amf0`, `gnb 1`) over kernel SCTP `:38412` + **`GTP-U Echo`** `:2152` decoded in `tshark` | Subscriber `001010000000001` persisted in MongoDB 7 |

> These samples describe a planned reboot and a Wi-Fi interruption. They do not establish continuous uptime, sudden power-loss recovery or integrity of every application file.
>
> **Full Evidence Reports**: [3-Phone Wall-Power, Thermal & Outage-Recovery Report](docs/HOMELAB-RESILIENCE-REPORT-20261226.md) · [S21 Qualification & HA Cluster](docs/G991N-QUALIFICATION-20261225.md) · [Open5GS 5GC + SDR/Baseband Lab](docs/OPEN5GS-SDR-BASEBAND-LAB.md) · [20-Distro Multi-OS Guide](docs/MULTI-OS-ROOTFS.md)
>
> The [nrwave lab](profiles/nrwave-lab/README.md) runs a Rust UE and srsUE against simulated cells and Open5GS. The [integration report](docs/NRWAVE-INTEGRATION.md) covers the Galaxy S20 Ultra, concurrent UEs, virtual handover, Prometheus and recorded signal replay on an ESP32-S3.
>
> **Website & Artifacts**: **[spiral-galaxy.develicit.dev](https://spiral-galaxy.develicit.dev)** · **[English GitHub Wiki](https://github.com/Jeon1691/spiral-galaxy/wiki)** · `docker pull ghcr.io/jeon1691/spiral-galaxy-builder:latest`

---

## Long-Term Vision & Goals

Millions of capable ARM64 smartphones and tablets become e-waste every year when vendor OS updates end. SpiralGalaxy aims to give retired mobile silicon a second life as reliable, low-power, self-hosted Linux servers without compromising hardware safety or maintainability:

1. **Vendor- & SoC-Agnostic Core**: Keep shared Rust tooling, hardened early-userspace runtime (`runtime/initramfs-common/`), and static C cryptographic verifiers completely free of per-vendor or per-model branching.
2. **Declarative Multi-Device Ports**: Onboard new models (Exynos, Qualcomm, MediaTek, and beyond) strictly through declarative per-device definitions under `devices/<manufacturer>/<model>/port.json` and pinned kernel patch manifests — with zero edits to shared runtime code.
3. **Fail-Closed Hardware Safety**: Never risk bricking protected partitions (`BOOTLOADER`, `EFS`, `MODEM`, `RECOVERY`, `SYSTEM`). Require exact Device Tree identity matching, read-only storage by default, deterministic kernel SCSI write-window generation, and offline stock recovery preconditions.
4. **Cryptographic Integrity & Least Privilege**: Verify sealed root filesystems, SSH host keys, and network profiles with offline Ed25519 signatures and streaming SHA-256 before mounting or bringing up services, and expose remote administration exclusively through non-root, key-only, forced-command SSH.
5. **Evidence-Gated Maturity**: Keep catalog discovery, external reports, VM validation, and physical hardware qualification strictly separated (`catalog-only` → `external-report` → `vm-verified` → `hardware-verified`). Unverified variants always fail closed.

> **Hardware Safety Notice**
> Never flash boot or partition images built for one hardware model/revision onto another. No proprietary vendor firmware, bootloaders, wireless blobs, or private keys are distributed in this repository.

---

## Live Telemetry & Native Touch UI (`v0.3.0`)

<p align="center">
  <img src="docs/assets/s8plus-r29-telemetry.png" alt="Physical Samsung Galaxy S8+ R29 Live Telemetry and Multi-SoC Matrix" width="880" />
</p>

<p align="center">
  <img src="docs/assets/spiral-drm-ui-showcase.png" alt="spiral-drm-ui 3-panel showcase: STATUS, Sticky Summary Header, and 24/7 Power & OLED Guard" width="880" />
</p>

<details>
<summary><b>Watch interactive <code>spiral-drm-ui</code> scroll, sticky header, log filter, and tab animation (GIF)</b></summary>
<p align="center">
  <img src="docs/assets/spiral-drm-ui-demo.gif" alt="spiral-drm-ui animated demo" width="360" />
</p>
</details>

---

## Boot & Security Architecture

Every supported port follows the same profile-driven, fail-closed boot pipeline driven by `/etc/spiral-device.conf` (rendered from `port.json`) and `spiral-write-window.h` (generated deterministically by `spiralctl`):

```mermaid
flowchart TD
    BL["Stock Device Bootloader (unmodified)"] --> STAGE["Stage-2 Loader or GKI v4 Boot Images"]
    STAGE --> KERN["Mainline or Open-Source GKI Linux Kernel"]
    KERN --> GUARD["SCSI/UFS Read-Only Default + Write-Window Guard"]
    GUARD --> INIT["Hardened Early Userspace (runtime/initramfs-common)"]
    INIT --> DT{"Exact DeviceTree Model + Compatible?"}
    DT -- No --> FAIL["Fail-Closed Fallback (No Storage Mount)"]
    DT -- Yes --> VERIFY["Verify SPGROOT1 Ed25519 + Streaming SHA-256"]
    VERIFY --> OVERLAY["Enable Bounded Write Window + Mount Overlayfs"]
    OVERLAY --> NET["Autonomous Wi-Fi / USB + Key-Only Non-Root SSH"]
    OVERLAY --> UI["Optional DRM/fbdev Touch UI + Battery Guard"]
```

---

## Multi-Device Extensible Architecture

SpiralGalaxy strictly separates **manufacturer-agnostic shared components** from **declarative per-device ports**:

| Path | Role |
|---|---|
| [`catalog/ports/`](catalog/ports/) | Read-only per-manufacturer device inventory (`catalog-only`, `external-report`, `hardware-verified`) |
| [`crates/spiral-catalog/`](crates/spiral-catalog/) | Vendor-agnostic Rust catalog & `PortProfile` schema validator + `spiral-write-window.h` / `spiral-device.conf` generator |
| [`crates/spiral-cli/`](crates/spiral-cli/) | `spiralctl` CLI (`catalog list/lookup`, `port validate/render/generate-header/render-conf`) |
| [`crates/spiral-arm64-smoke/`](crates/spiral-arm64-smoke/) | Generic ARM64 hardware/VM identity smoke probe (reads `/etc/spiral-device.conf` or CLI target flags) |
| [`runtime/initramfs-common/`](runtime/initramfs-common/) | Shared hardened early-userspace init, partition audit, sealed rootfs mount, bounded overlay with seamless auto-resize, Debian server bootstrap (`spiral-debian-server`, `spiral-udhcpc.script`, `spiral-service`, `/etc/spiral/autostart.d`), GKI boot-option module loader (`spiral-load-mod-opts`), 24/7 battery guard (`spiral-battery-guard`), and SSH supervisor driven by `/etc/spiral-device.conf` |
| [`runtime/drm-ui/`](runtime/drm-ui/) | Optional zero-dependency Linux DRM/KMS & `fbdev` 5-tab touch dashboard (`STATUS`, `SVCS`, `LOGS`, `NET`, `POWER`), live sparklines, AMOLED software dimmer, 120-line console, sticky summary header, and OLED burn-in sleep (`spiral-drm-ui` v2) |
| [`profiles/os/`](profiles/os/) · [`profiles/server/`](profiles/server/) · [`profiles/cluster/`](profiles/cluster/) · [`profiles/ran-5g/`](profiles/ran-5g/) | **20 built-in ARM64 Linux OS profiles across 8 package managers** (`apt`, `apk`, `dnf`, `zypper`, `pacman`, `xbps`, `portage`, `nix`; [`tools/build_rootfs.py`](tools/build_rootfs.py), [`docs/MULTI-OS-ROOTFS.md`](docs/MULTI-OS-ROOTFS.md)), hardened 24/7 micro-server units (`spiral-battery-guard`, Prometheus `node_exporter`, [`tools/homelab_telemetry_collector.py`](tools/homelab_telemetry_collector.py), [Resilience Report](docs/HOMELAB-RESILIENCE-REPORT-20261226.md), Podman OCI, WireGuard mesh, Grafana), multi-node cluster generator (`tools/gen_cluster_mesh.py`), and **Open5GS 5G SA Core + SDR gNB + Phone Baseband Test Lab** (`tools/gen_5g_lab.py`, [`docs/OPEN5GS-SDR-BASEBAND-LAB.md`](docs/OPEN5GS-SDR-BASEBAND-LAB.md)) |
| [`verifiers/`](verifiers/) | Static C Ed25519/SHA-256 verifiers (`SPGROOT1`, `SPGSSH01`, `SPGWIFI1`, `SPGRFS01`), kernel write-window toggle, `spiral-powerctl` (`reboot`/`poweroff`), and atomic A/B OTA slot state machine (`spiral-ota-slot`) |
| [`devices/<manufacturer>/<model>/`](devices/) | Declarative `port.json`, pinned upstream patch manifest, board patches, and kernel config fragments (start from [`devices/_template/`](devices/_template/)) |
| [`tools/`](tools/) · [`docker/`](docker/) | Profile-driven host tools (`build_release.py`, `run_qemu_scaffold.py`, `gen_cluster_mesh.py`, `fetch_upstream_patches.py`, `sboot_sparse.py`, `aosp_sparse.py`, `pack_boot.py`, `pack_gki_v4.py`, `collect-physical-boot.sh`, `model_gate.py`) and reproducible Debian 12 builder container (`docker/Dockerfile.builder`) |
| [`tests/`](tests/) | Automated Python unit and schema-conformance tests |
| [`docs/`](docs/) | Architecture records, preflight decision cards, and hardware qualification reports |

To add a new device port without touching shared Rust, C, or initramfs code, follow [`devices/_template/README.md`](devices/_template/README.md) and [`docs/DEVICE-PORT-STRUCTURE.md`](docs/DEVICE-PORT-STRUCTURE.md).

---

## Device Port Matrix

| Manufacturer | Model | Market | SoC | Status | Port & Evidence |
|---|---|---|---|---|---|
| `samsung` | `SM-G955N` | `KR` | `exynos8895` | `hardware-verified` | [Port README](devices/samsung/sm-g955n/README.md) · [R25 Baseline](docs/G955N-R25-QUALIFICATION-20261224.md) · [R27–R30 Server](docs/G955N-R27-SERVER-QUALIFICATION-20261225.md) · [R31 OTA/ACPM/Benchmark](docs/G955N-POWER-THERMAL-BENCHMARK-20261225.md) |
| `samsung` | `SM-G950N` | `KR` | `exynos8895` | `HOLD` (`external-report`) | [Status](devices/samsung/sm-g950n/README.md) |
| `samsung` | `SM-G988N` | `KR` | `sm8250` | `hardware-verified` | [Port README](devices/samsung/sm-g988n/README.md) · [Qualification & 3-Phone 5G Lab](docs/G988N-QUALIFICATION-20261224.md) |
| `samsung` | `SM-G991N` | `KR` | `exynos2100` | `hardware-verified` | [Port README](devices/samsung/sm-g991n/README.md) · [Preflight](docs/G991N-PREFLIGHT.md) · [Qualification, Cluster & Open5GS 5GC](docs/G991N-QUALIFICATION-20261225.md) |
| `samsung` | `SM-S911N` | `KR` | `sm8550` | `HOLD` (`catalog-only` · QEMU scaffold) | [Port README](devices/samsung/sm-s911n/README.md) · [One UI 9.0 / BIT 8 Preflight](docs/S911N-PREFLIGHT.md) |
| `google` | `PIXEL-10` | `GLOBAL` | `tensor-g5` | `hardware-verified` | [Port README](devices/google/pixel-10/README.md) · [Qualification](docs/PIXEL10-QUALIFICATION-20261225.md) |
| `qemu` | `ARM64-VIRT` | `GLOBAL` | `virt-arm64` | `vm-verified` | [Zero-Hardware Reference Scaffold](devices/qemu/arm64-virt/README.md) · [QEMU Qualification](docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md) |
| `lenovo` | `TB350FU` | `GLOBAL` | `mt6789` | `catalog-only` (`draft` QEMU scaffold) | [MediaTek Preflight Target](devices/lenovo/tb350fu/README.md) · [QEMU Qualification](docs/QEMU-ARM64-SCAFFOLD-QUALIFICATION-20261225.md) |
| *Your device* | *Any ARM64 model* | *Exact* | *Any SoC* | *Contributions welcome* | [Port Template](devices/_template/README.md) |

---

## Quick Verification (No Hardware Required)

The checks below run without a connected phone. Install a current stable Rust toolchain, Python 3.10+, a C compiler and OpenSSL with development headers. Run `cargo fetch --locked` once to cache dependencies for offline use. The Python release planner calls the Rust renderer via offline Cargo or a matching prebuilt `SPIRALCTL` executable.

**Existing ports** must declare `storage.state_length_bytes`. Review the [storage layout and migration notes](runtime/README.md) before regenerating any deployment. The S8+ and S21 profiles reserve 8 GiB for state and a separate 1 GiB for slot B. The current [OTA policy](docs/OTA-AB-ARCHITECTURE.md) keeps slot A immutable and rejects further in-place updates after B is confirmed.

```bash
# 1. Rust formatting & workspace tests (spiral-catalog + spiral-cli + spiral-arm64-smoke)
cargo fmt --all -- --check
cargo test --locked --workspace

# 2. List catalog and validate every registered device port profile via spiralctl
cargo run --locked -p spiral-cli -- catalog list
for port in devices/*/*/port.json devices/*/*/port.qemu-scaffold.json; do
  cargo run --locked -p spiral-cli -- port validate "$port"
done

# 3. Python unit tests
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v

# 4. Per-device kernel C host unit tests
for test_c in devices/*/*/kernel/tests/*.c; do
  bin="/tmp/$(basename "$test_c" .c)"
  cc -O2 -Wall -Wextra -Werror "$test_c" -o "$bin" && "$bin" && rm -f "$bin"
done
```

For runtime and verifier build instructions, see [`runtime/README.md`](runtime/README.md), [`verifiers/Makefile`](verifiers/Makefile), and individual port READMEs under [`devices/`](devices/).

---

## Security & Responsible Use

- Read [`SECURITY.md`](SECURITY.md) before modifying boot or partition tooling.
- Generate your own offline Ed25519 signing keys (`verifiers/release-pub.h` is git-ignored) and unique state partition UUID before building deployment images.
- Keep verified stock recovery firmware and partition table backups offline before flashing any partition, and never bypass partition size or identity checks.

---

## License, Changelog & Credits

This repository is licensed under the **GNU General Public License v2.0 only (`GPL-2.0-only`)** — see [`LICENSE`](LICENSE).
Release notes are tracked in [`CHANGELOG.md`](CHANGELOG.md), and upstream projects, kernel authors, and references are credited in [`CREDITS.md`](CREDITS.md).
