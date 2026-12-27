#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Build the ZeroMQ CLI and recorded-cell test for an ARM64 Linux container.
set -eu

[ "$#" -eq 1 ] || { echo "usage: $0 NEW_OUTPUT_DIR" >&2; exit 2; }
case "$1" in
    ''|-*) echo "Expected a new output directory" >&2; exit 2 ;;
    *) ;;
esac
tools=$(CDPATH='' cd -- "$(dirname -- "$0")/../../tools" && pwd -P)
out=$(python3 -IB - "$tools" "$1" <<'PY'
import os
import sys
sys.path.insert(0, sys.argv[1])
from _path_guard import sanitize_cli_path

path = sys.argv[2]
if os.path.lexists(path) or "\n" in path:
    sys.exit("Expected a new output directory")
print(sanitize_cli_path(path))
PY
)

pin=68d3b533c653906fca58b8353e505f27dad5e092
target=aarch64-unknown-linux-musl
source=https://github.com/HeroesLament/newmodem.git
if [ -n "${NRWAVE_SOURCE:-}" ]; then
    source=$(CDPATH='' cd -- "$NRWAVE_SOURCE" && pwd -P)
fi

scratch=$(mktemp -d "${TMPDIR:-/tmp}/spiral-nrwave-build.XXXXXXXX")
scratch=$(CDPATH='' cd -- "$scratch" && pwd -P)
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM

# A fresh checkout keeps local changes and build artifacts out of the source tree.
git clone --quiet --no-local --no-checkout -- "$source" "$scratch/src"
git -C "$scratch/src" checkout -q --detach "$pin"
[ "$(git -C "$scratch/src" rev-parse HEAD)" = "$pin" ] || exit 1
export CARGO_TARGET_DIR="$scratch/target"
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld
(
    cd "$scratch/src"
    cargo build --frozen --release --target "$target" -p nrwave --features zmq --bin newmodem
    cargo test --frozen --target "$target" -p nrwave --features zmq --test live_cell \
        --no-run --message-format=json > "$scratch/artifacts.jsonl"
    # Only nr-move uses the lab-specific PLMN, target evidence and radio timing.
    git apply "$tools/../profiles/nrwave-lab/mobility/move.patch"
    cargo test --frozen -p nrwave --features zmq --lib --test live_cell
    cargo build --frozen --release --target "$target" -p newmodem-lab --bin newmodem-lab
)
iq=$(python3 -I - "$scratch/artifacts.jsonl" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as log:
    (binary,) = (
        event["executable"] for event in map(json.loads, log)
        if event["reason"] == "compiler-artifact" and event["target"]["name"] == "live_cell"
        and event.get("executable")
    )
print(binary)
PY
)

mkdir -- "$out"
install -m 0755 "$CARGO_TARGET_DIR/$target/release/newmodem" "$out/nr-ue"
install -m 0755 "$CARGO_TARGET_DIR/$target/release/newmodem-lab" "$out/nr-move"
install -m 0755 "$iq" "$out/iq-test"
echo "NRWAVE_BUILD_OK commit=$pin target=$target"
