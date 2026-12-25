# SPDX-License-Identifier: GPL-2.0-only
# Reproducible Debian 12 builder image for SpiralGalaxy kernels, static C verifiers,
# Rust catalog/CLI tooling, native DRM UI, and offline QEMU qualification.
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    bc \
    bison \
    build-essential \
    ca-certificates \
    clang \
    cpio \
    curl \
    device-tree-compiler \
    e2fsprogs \
    flex \
    gcc-aarch64-linux-gnu \
    git \
    gzip \
    kmod \
    libelf-dev \
    libssl-dev \
    linux-libc-dev \
    lld \
    llvm \
    lz4 \
    make \
    openssl \
    python3 \
    qemu-system-arm \
    rsync \
    xz-utils \
    && rm -rf /var/lib/apt/lists/*

# Install Rust stable toolchain (rustfmt + clippy) for spiral-catalog / spiralctl
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --component rustfmt,clippy
ENV PATH="/root/.cargo/bin:${PATH}"

WORKDIR /workspace
CMD ["/bin/bash"]
