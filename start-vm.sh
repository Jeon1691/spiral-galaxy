#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/vm"
BASE=debian-12-genericcloud-arm64.qcow2
SHARE="$(brew --prefix qemu)/share/qemu"
PORT=22295
[[ -r "$BASE" ]]
[[ -r cidata.iso ]]
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null; then
  echo "Port $PORT is already in use; no processes were changed." >&2
  exit 1
fi
if [[ ! -e debian-lab-overlay.qcow2 ]]; then
  qemu-img create -q -f qcow2 -F qcow2 -b "$BASE" debian-lab-overlay.qcow2 12G
fi
qemu-system-aarch64 \
  -machine virt,accel=hvf -cpu host -smp 4 -m 2048 \
  -bios "$SHARE/edk2-aarch64-code.fd" \
  -display none -serial file:debian-lab-console.log -monitor none \
  -drive if=none,id=os,file=debian-lab-overlay.qcow2,format=qcow2 \
  -device virtio-blk-pci,drive=os \
  -drive if=none,id=seed,file=cidata.iso,format=raw,readonly=on \
  -device virtio-blk-pci,drive=seed \
  -nic "user,model=virtio-net-pci,restrict=on,hostfwd=tcp:127.0.0.1:$PORT-:22" \
  -daemonize -pidfile debian-lab.pid
echo "Debian ARM64 VM started; SSH bound to 127.0.0.1:$PORT only."
