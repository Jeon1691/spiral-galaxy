# SpiralGalaxy Reproducible Builder Container

Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) Debian 12 builder images are published automatically to GitHub Container Registry (GHCR) by [`.github/workflows/ghcr-builder.yml`](../.github/workflows/ghcr-builder.yml).

## Pull Prebuilt Image (Recommended)

```bash
docker pull ghcr.io/jeon1691/spiral-galaxy-builder:latest

docker run --rm -it -v "$PWD:/workspace" \
  ghcr.io/jeon1691/spiral-galaxy-builder:latest \
  bash -lc "cargo test --locked --workspace && python3 -m unittest discover -s tests -v"
```

## Build Locally

```bash
docker build -f docker/Dockerfile.builder -t spiral-galaxy-builder .

# Run full offline CI + C verifier compile check + DRM UI self-test
docker run --rm -v "$PWD:/workspace" spiral-galaxy-builder bash -lc '
  cargo fmt --all -- --check &&
  cargo test --locked --workspace &&
  python3 -m unittest discover -s tests -v &&
  make -C runtime/drm-ui && ./runtime/drm-ui/spiral-drm-ui --self-test
'
```
