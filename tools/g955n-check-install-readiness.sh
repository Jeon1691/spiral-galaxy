#!/bin/bash
# Read-only verification on the MacBook with the SM-G955N R16 diagnostics running.
# This script never captures credentials, enters Download Mode, or writes to the phone.
set -euo pipefail
root="$HOME/Downloads/SpiralGalaxy-G955N-Debian/native-preflight"
stock="$HOME/Downloads/SM-G955N-SKC-stock-recovery-20261216"
iface=${1:-en0}
case "$iface" in en[0-9]|en[0-9][0-9]) ;; *) echo "Expected a macOS en interface" >&2; exit 64;; esac
checks=$(cd "$root" && shasum -a 256 -c userdata-persistence-r19/trial-restore-sha256.txt)
printf '%s\n' "$checks"
(
    cd "$stock"
    cmp -s device-pit.txt bundled-pit.txt
    echo STOCK_AND_DEVICE_PIT_MATCH
    shasum -a 256 -c firmware-sha256.txt
)
cd "$root"
python3 userdata-preflight-r16/host-wifi-power.py userdata-audit |
    python3 userdata-autostart-r17/validate-install-target.py
ssh_status=$(python3 userdata-preflight-r16/host-wifi-power.py wifi-check --interface "$iface")
printf '%s\n' "$ssh_status"
if [[ "$ssh_status" != *POWER_wired_status=Charging* ]]; then
    echo WIRED_CHARGE_NOT_VERIFIED
fi
echo READONLY_PREFLIGHT_COMPLETE_NOT_INSTALL_AUTHORIZATION
