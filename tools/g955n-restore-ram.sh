#!/bin/bash
set -euo pipefail
usage() { printf 'Usage: %s {--check|--restore|--restore-with-wifi} [wifi-fix-r13|usb-reconnect-r14|usb-softconnect-r15|userdata-preflight-r16|production-r23]\n' "$0"; }
mode=${1:---check}
profile=${2:-usb-reconnect-r14}
case "$mode" in --check|--restore|--restore-with-wifi) ;; *) usage; exit 2;; esac
case "$profile" in wifi-fix-r13|usb-reconnect-r14|usb-softconnect-r15|userdata-preflight-r16|production-r23) ;; *) usage; exit 2;; esac
root="$HOME/Downloads/SpiralGalaxy-G955N-Debian/native-preflight"
(cd "$root" && shasum -a 256 -c "$profile/trial-restore-sha256.txt" >/dev/null)
cd "$root/$profile"
p() { python3 host-wifi-power.py "$@"; }
done_restore() {
    echo "$1"
    if [[ "$mode" == --restore-with-wifi ]]; then
        p wifi-restore
    fi
}
p usb-check
stage=$(p rootfs-state)
version=$(p release-status)
printf '%s\n%s\n' "$stage" "$version"
[[ "$mode" != --check ]] || exit 0
case "$stage" in
 ROOTFS_WAITING_FOR_APPROVED_BUNDLE) p rootfs-upload ;;
 ROOTFS_READY_RAM*|ROOTFS_UNPACKING_RAM) ;;
 *) echo 'Debian has an unexpected state; no update sent.' >&2; exit 3 ;;
esac
for _ in $(seq 1 45); do
 stage=$(p rootfs-state)
 case "$stage" in
   ROOTFS_READY_RAM*) break ;;
   ROOTFS_FAILED*) printf '%s\n' "$stage" >&2; exit 4 ;;
   *) sleep 2 ;;
 esac
done
[[ "$stage" == 'ROOTFS_READY_RAM APT_OK DPKG_AUDIT_OK' ]]
case "$version" in
 RELEASE_WAITING_FOR_SIGNED_USB_BUNDLE) p release-upload --bundle baseline-r1.signed-usb ;;
 'RELEASE_ACTIVE_RAM 1') done_restore RAM_RESTORE_ALREADY_ACTIVE; exit 0 ;;
 RELEASE_ACTIVE_RAM*) done_restore EXISTING_NEWER_RAM_RELEASE_NOT_REPLACED; exit 0 ;;
 *) echo 'Unexpected release state; no signed update sent.' >&2; exit 5 ;;
esac
for _ in $(seq 1 45); do
 version=$(p release-status)
 case "$version" in
   RELEASE_ACTIVE_RAM*) break ;;
   RELEASE_REJECTED*) printf '%s\n' "$version" >&2; exit 6 ;;
   *) sleep 2 ;;
 esac
done
[[ "$version" == 'RELEASE_ACTIVE_RAM 1' ]]
done_restore RAM_RESTORE_USB_COMPLETE
