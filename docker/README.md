# Reproducible SpiralGalaxy Builder Container (`docker/`)

Build a self-contained Debian 12 Bookworm container with every toolchain needed for SpiralGalaxy (Rust `spiralctl`, `aarch64-linux-gnu-gcc`, Clang/LLVM for GKI 6.12, OpenSSL, `e2fsprogs`, `dtc`, `lz4`, and `qemu-system-aarch64`):

```bash
docker build -f docker/Dockerfile.builder -t spiral-galaxy-builder .

# Run full offline validation & build-plan generation inside the container
docker run --rm -v "$PWD:/workspace" spiral-galaxy-builder bash -c '
  cargo test --locked --workspace &&
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v &&
  python3 tools/build_release.py plan \
    --port devices/samsung/sm-g955n/port.json \
    --out /tmp/spiral-build-out
'
```
