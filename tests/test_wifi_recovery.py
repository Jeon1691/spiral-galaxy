# SPDX-License-Identifier: GPL-2.0-only
"""Exercise boot-time recovery with fake network commands and a private test tree."""
import subprocess
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "runtime/initramfs-common/usr/bin"


class WifiRecoveryTests(unittest.TestCase):
    def test_late_ap_reuses_one_supplicant_and_starts_server_once(self):
        src = (BIN / "spiral-ram-supervisor").read_text()
        wifi = src[src.index("supplicant_running()"):src.index("setup_rootfs()")]
        startup = src[src.index("# Local services must"):src.index("while :; do\n    wifi_step")]
        script = r"""
set -eu
umask 077
private=./private
inbox=./inbox
SPIRAL_WLAN_MODULES=""
SPIRAL_WIFI_IPV6=fe80::1
SPIRAL_SSH_PORT=2222
report() { printf '%s %s\n' "$tick" "$2" >> events; }
sleep() { exit 99; }
busybox() {
  case "$1" in
    grep|mkdir|rm|mv) "$@" ;;
    ip) echo "fe80::1/64" ;;
    *) exit 98 ;;
  esac
}
wpa_supplicant() {
  echo start >> supplicant
  echo 42 > "$private/wpa.pid"
  echo wpa_supplicant > /proc/42/comm
}
wpa_cli() {
  echo "$tick" >> polls
  if [ "$tick" -ge 80 ]; then echo wpa_state=COMPLETED; else echo wpa_state=SCANNING; fi
}
dropbear() {
  echo "$tick" >> ssh
  echo 43 > "$private/dropbear-wlan.pid"
}
""" + wifi + startup + r"""
tick=0
while [ "$tick" -lt 100 ]; do
  wifi_step
  if [ "$tick" = 60 ]; then
    [ -s "$private/verified-disk-profile/wifi" ]
    [ -s "$private/wpa.conf" ]
    [ ! -e ssh ]
  fi
  tick=$((tick+1))
done
wait
"""
        for path in ("/proc/", "/sys/", "/run/", "/usr/bin/"):
            script = script.replace(path, "." + path)
        script = script.replace('kill "$wpa_pid"', 'exit 97')
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for path in ("private/verified-disk-profile", "inbox", "proc/42", "sys/class/net/wlan0", "run", "usr/bin"):
                (d / path).mkdir(parents=True)
            (d / "private/persistence-ready").write_text("OK\n")
            (d / "run/host-ed25519").write_text("dummy\n")
            profile = d / "private/verified-disk-profile/wifi"
            profile.write_text("00\n" + "0" * 64 + "\n")
            server = d / "usr/bin/spiral-linux-server"
            server.write_text("#!/bin/sh\necho start >> server\n")
            server.chmod(0o755)
            r = subprocess.run(["sh", "-c", script], cwd=td, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((d / "polls").read_text().split(), "0 1 3 7 15 31 61 91".split())
            self.assertIn("91 WIFI_CONNECTED", (d / "events").read_text())
            self.assertEqual((d / "ssh").read_text(), "91\n")
            for name in ("server", "supplicant"):
                self.assertEqual((d / name).read_text(), "start\n")
            self.assertFalse(profile.exists())
            self.assertFalse((d / "private/wpa.conf").exists())

    def test_queued_ram_profile_preempts_backoff_and_preserves_disk_on_failure(self):
        src = (BIN / "spiral-ram-supervisor").read_text()
        wifi = src[src.index("supplicant_running()"):src.index("setup_rootfs()")]
        server = (BIN / "spiral-debian-server").read_text()
        worker = server[server.index("network_worker()"):server.index("network_worker &")]
        worker = worker.replace("/usr/bin/spiral-udhcpc.script", "./callback")
        script = r"""
set -eu
umask 077
private=./private
priv=$private
inbox=./inbox
SPIRAL_WLAN_MODULES=""
SPIRAL_WIFI_IPV6=fe80::1
SPIRAL_SSH_PORT=2222
report() { echo "$2" >> events; }
network_ready() { echo ready >> states; }
sleep() { if [ "${poll_dhcp:-0}" = 1 ]; then exit 88; fi; }
busybox() {
  case "$1" in
    grep|mkdir|rm|mv) "$@" ;;
    ip) echo "fe80::1/64" ;;
    udhcpc) tail -n 1 starts >> leases ;;
    *) exit 98 ;;
  esac
}
wpa_supplicant() {
  [ ! -f /proc/42/comm ] || exit 97
  grep '^ssid=' "$private/wpa.conf" >> starts
  echo 42 > "$private/wpa.pid"
  echo wpa_supplicant > /proc/42/comm
}
wpa_cli() {
  if grep -qx "ssid=$available" "$private/wpa.conf"; then
    echo wpa_state=COMPLETED
  else
    echo wpa_state=SCANNING
  fi
}
dropbear() {
  [ ! -f block-ssh ] || return 1
  echo start >> ssh
  echo 43 > "$private/dropbear-wlan.pid"
}
""" + wifi + worker + r"""
available=none
wifi_step
wifi_step
[ "$wifi_wait" -gt 0 ]
# The retained supplicant joins the disk AP during backoff. The DHCP
# worker must keep waiting, because the next tick may choose a RAM AP.
available=aa
echo 1 > /sys/class/net/wlan0/carrier
wpa_cli | grep -qx 'wpa_state=COMPLETED'
rc=0
(poll_dhcp=1; network_worker) || rc=$?
[ "$rc" -eq 88 ] && [ ! -e leases ] || exit 95
available="$1"
touch block-ssh
printf 'bb\n%064d\n' 0 > "$inbox/wifi.request"
wifi_step
[ ! -e "$inbox/wifi.request" ]
if [ "$available" = aa ]; then
  [ -s "$verified" ] && [ ! -e ssh ] || exit 96
  wifi_step
fi
# An accepted association gets DHCP even if Dropbear needs a retry.
[ ! -e ssh ]
(poll_dhcp=1; network_worker)
rm block-ssh
wifi_step
"""
        for path in ("/proc/", "/sys/", "/run/"):
            script = script.replace(path, "." + path)
        script = script.replace('kill "$wpa_pid"', 'rm -f "./proc/$wpa_pid/comm"')
        for available, starts in (("bb", ["aa", "bb"]), ("aa", ["aa", "bb", "aa"])):
            with self.subTest(available=available), tempfile.TemporaryDirectory() as td:
                d = Path(td)
                for path in ("private/verified-disk-profile", "inbox", "proc/42", "sys/class/net/wlan0", "run"):
                    (d / path).mkdir(parents=True)
                (d / "run/host-ed25519").write_text("dummy\n")
                (d / "callback").touch(mode=0o755)
                profile = d / "private/verified-disk-profile/wifi"
                profile.write_text("aa\n" + "0" * 64 + "\n")
                r = subprocess.run(["sh", "-c", script, "sh", available], cwd=d, capture_output=True, text=True, timeout=10)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((d / "starts").read_text().split(), ["ssid=" + s for s in starts])
                self.assertEqual((d / "leases").read_text(), f"ssid={available}\n")
                self.assertEqual((d / "states").read_text(), "ready\n")
                self.assertIn("WIFI_UNAVAILABLE_STAGE_79", (d / "events").read_text())
                self.assertEqual((d / "ssh").read_text(), "start\n")
                self.assertFalse(profile.exists())
                self.assertFalse((d / "private/wifi.request").exists())
                self.assertFalse((d / "private/wpa.conf").exists())

    def test_delayed_dhcp_retries_failed_services_after_network_ready(self):
        src = (BIN / "spiral-debian-server").read_text()
        services = src[src.index("svc_log="):src.index("# 7. Background telemetry")]
        services = services.replace("/sys/class/net/wlan0/carrier", "./carrier")
        services = services.replace("/usr/bin/spiral-udhcpc.script", "./callback")
        services = services.replace("/run/spiral-diag/", "./diag/")
        script = r"""
set -u
priv=./private
overlay=./overlay
log=./server.log
sync_clock() { echo sync >> clocks; }
report_ready() { echo ready >> states; }
sleep() {
  if [ "$1" = 1 ]; then
    # Let the initial services finish before the simulated link comes up.
    if [ -f "$priv/server-started/initial-done" ]; then
      echo 1 > carrier
      : > "$priv/wifi-associated"
    fi
    /bin/sleep 0.01
  else
    echo "$1" >> backoff
    if [ "$1" = 2 ]; then
      while [ ! -f waiting-for-lease ]; do /bin/sleep 0.01; done
    fi
  fi
}
busybox() {
  case "$1" in
    mkdir|basename|chmod|rm|grep) "$@" ;;
    chroot)
      case "$7" in
        */10-local) echo start >> local-starts ;;
        */20-network)
          echo start >> net-starts
          [ -f "$priv/server-started/initial-done" ] || return 1
          # This service cannot finish its IPv6 retry before IPv4 arrives.
          # DHCP must remain independent, with no concurrent service starts.
          echo waiting > waiting-for-lease
          n=0
          while [ ! -f lease ] && [ "$n" -lt 100 ]; do
            /bin/sleep 0.01
            n=$((n + 1))
          done
          [ -f lease ] || echo blocked > timeout
          [ -f lease ] ;;
        *) exit 97 ;;
      esac ;;
    udhcpc)
      echo try >> dhcp
      [ -f local-starts ] || exit 96
      [ "$(wc -l < dhcp)" -ge 3 ] || return 1
      echo leased > lease ;;
    *) exit 95 ;;
  esac
}
""" + services + "\nwait\n"
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for path in ("diag", "private/server-started", "overlay/var/log", "overlay/etc/spiral/autostart.d"):
                (d / path).mkdir(parents=True)
            for path in ("callback", "overlay/etc/spiral/autostart.d/10-local", "overlay/etc/spiral/autostart.d/20-network"):
                f = d / path
                f.touch()
                f.chmod(0o755)
            r = subprocess.run(["sh", "-c", script], cwd=td, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((d / "local-starts").read_text(), "start\n")
            self.assertFalse((d / "timeout").exists(), "service blocked DHCP retries")
            self.assertEqual((d / "net-starts").read_text().split(), ["start"] * 2)
            self.assertEqual((d / "backoff").read_text().split(), ["2", "4"])
            self.assertEqual((d / "clocks").read_text().split(), ["sync"] * 2)
            self.assertIn("20-network:FAIL", (d / "server.log").read_text())
            self.assertIn("10-local:OK 20-network:OK", (d / "diag/services").read_text())
