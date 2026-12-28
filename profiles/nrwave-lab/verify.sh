#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Run the virtual lab, including both UE implementations, without any USB device.
set -eu
[ "$#" -eq 1 ] || { echo "usage: $0 BUILD_DIR" >&2; exit 2; }
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd -P)
build=$(CDPATH='' cd -- "$1" && pwd -P)
for exe in iq-test nr-ue nr-move; do
    [ -x "$build/$exe" ] || { echo "Rebuild the ARM64 lab with build-ue.sh" >&2; exit 2; }
done
cd "$root"
umask 077
out=$(mktemp -d "${TMPDIR:-/tmp}/nrwave-validation.XXXXXXXX")
echo "Reports: $out"
python3 -B tools/run_nrwave_lab.py --build "$build" --out "$out/smoke"
for db in 0 3 6 12; do
    python3 -B tools/nrwave_multiue.py --build "$build" --out "$out/pair-$db" --second-loss-db "$db"
done
python3 -B tools/nrwave_handover.py --build "$build" --out "$out/move"
python3 -B tools/nrwave_observatory.py --from-dir "$out/smoke/trials" --out "$out/dashboard" \
    --trace "$out/move/ue.log" --trace "$out/pair-0/ue-1.log" --trace "$out/pair-0/ue-2.log"
echo "Verified virtual lab. Dashboard: $out/dashboard/index.html"
