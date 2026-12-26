# SPDX-License-Identifier: GPL-2.0-only
# Reproducible Debian 12 builder image for SpiralGalaxy kernels, static C verifiers,
# Rust catalog/CLI tooling, native DRM UI, and offline QEMU qualification.
FROM rust:1.90-bookworm AS rust-toolchain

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
    dropbear-bin \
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

# Copy verified Rust stable toolchain (rustc, cargo, rustfmt, clippy) from official rust image
COPY --from=rust-toolchain /usr/local/rustup /usr/local/rustup
COPY --from=rust-toolchain /usr/local/cargo /usr/local/cargo
ENV RUSTUP_HOME="/usr/local/rustup" \
    CARGO_HOME="/usr/local/cargo" \
    PATH="/usr/local/cargo/bin:${PATH}"

# Drop root privileges for safer default container execution
RUN useradd --create-home --shell /bin/bash builder \
    && mkdir -p /workspace \
    && chown -R builder:builder /workspace /usr/local/cargo /usr/local/rustup

WORKDIR /workspace
USER builder
CMD ["/bin/bash"]
