# Samsung Galaxy S8 (`SM-G950N` / `KR` / `dreamlte`)

**Status: `HOLD` (`external-report` in catalog — NOT hardware-verified)**

Do **not** flash `SM-G955N` (`dream2lteks`) images onto `SM-G950N` (`dreamlte`). Although both devices use Exynos 8895, panel geometry, board revisions, PIT/GPT partition offsets, and charging/peripheral wiring must be independently audited on physical `SM-G950N` hardware with verified stock recovery assets first.

## Prerequisites Before Adding `port.json`

1. Complete [`docs/G950N-DECISION-CARD.md`](../../../docs/G950N-DECISION-CARD.md) and [`docs/G950N-PREFLIGHT.md`](../../../docs/G950N-PREFLIGHT.md) with audited stock recovery firmware and PIT/GPT offsets.
2. Copy [`devices/_template/port.example.json`](../../_template/port.example.json) to `devices/samsung/sm-g950n/port.json` with `"status": "draft"` and verified `SM-G950N` geometry.
3. Validate with `cargo run -p spiral-cli -- port validate devices/samsung/sm-g950n/port.json`.
4. Qualify in QEMU (`vm-verified`) before any separately authorized physical hardware test.
