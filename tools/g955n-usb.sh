#!/bin/bash
set -euo pipefail
d="$HOME/Downloads/SpiralGalaxy-G955N-Debian/native-preflight/consolidated-r9"
case "${1:-status}" in
  status|power|ramcheck) exec python3 "$d/host-batch-ssh.py" "${1:-status}" ;;
  ufs) exec python3 "$d/host-ufs.py" ;;
  console) exec python3 "$d/host-status.py" /dev/cu.usbmodemSPIRAL_LAB_R91 ;;
  full) python3 "$d/host-status.py" /dev/cu.usbmodemSPIRAL_LAB_R91; python3 "$d/host-ufs.py"; exec python3 "$d/host-batch-ssh.py" ;;
  *) echo 'Usage: g955n-usb.sh [status|power|ramcheck|ufs|console|full]' >&2; exit 2 ;;
esac
