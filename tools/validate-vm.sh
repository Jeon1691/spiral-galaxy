#!/bin/bash
# Operates only on our loopback-bound QEMU guest. It never uses USB or a real device.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
RUN="evidence/run-$(date -u +%Y%m%dT%H%M%SZ)-vm-01"
mkdir "$RUN"
log="$PWD/$RUN/results.tsv"
printf 'check\tresult\tdetail\n' >"$log"
pass() {
  local check="$1" detail="$2"
  printf '%s\tPASS\t%s\n' "$check" "$detail" | tee -a "$log"
}
vm_up=0
canary_pid=
cleanup() {
  if [[ $vm_up == 1 ]]; then ./stop-vm.sh >/dev/null 2>&1 || true; fi
  if [[ -n $canary_pid ]]; then kill "$canary_pid" 2>/dev/null || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ready() {
  for _ in {1..60}; do
    if ./ssh-vm.sh 'true' >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}
start() {
  ./start-vm.sh
  vm_up=1
  local pid
  pid=$(cat vm/debian-lab.pid)
  [[ -n "$pid" ]]
  lsof -nP -a -p "$pid" -iTCP:22295 -sTCP:LISTEN | grep -q '127.0.0.1:22295'
  ready
}
stopped() {
  for _ in {1..35}; do
    if ! lsof -nP -iTCP:22295 -sTCP:LISTEN -t >/dev/null; then
      vm_up=0
      return 0
    fi
    sleep 1
  done
  return 1
}
stop() { ./stop-vm.sh || true; stopped; }
sum_file() {
  local file="$1"
  shasum -a 256 -- "$file" | awk '{print $1}'
}
sum_text() { shasum -a 256 | awk '{print $1}'; }
served_sum() {
  ./ssh-vm.sh 'python3 -c "import urllib.request,sys; sys.stdout.buffer.write(urllib.request.urlopen(\"http://127.0.0.1:8080/status.json\",timeout=3).read())"' | sum_text
}
deploy() {
  local f=$1 h=$2
  [[ "$h" =~ ^[0-9a-f]{64}$ ]] || return 2
  ./ssh-vm.sh "set -eu; d=\$(mktemp); trap 'rm -f -- \"\$d\"' EXIT; cat > \"\$d\"; echo '$h  '\"\$d\" | sha256sum -c --status || exit 42; sudo install -m 0644 \"\$d\" /srv/g950n-lab/status.json.pending; sudo mv -f /srv/g950n-lab/status.json.pending /srv/g950n-lab/status.json" <"$f"
}
mark_sum() { ./ssh-vm.sh 'sha256sum "$HOME/.spiralgalaxy-synthetic-v1"' | awk '{print $1}'; }
cd vm && shasum -a 512 -c debian-12-genericcloud-arm64.qcow2.sha512 >"../$RUN/base-sha512.txt"
cd ..
{
  printf 'provenance=observed-vm\nphysical_device=none\n'
  qemu-system-aarch64 --version | sed -n '1p'
} >"$RUN/environment.txt"
start
./ssh-vm.sh '. /etc/os-release; printf "%s\n" "$PRETTY_NAME"; uname -m; uname -r; cloud-init status --wait' >>"$RUN/environment.txt"
sshcfg=$(./ssh-vm.sh 'sudo /usr/sbin/sshd -T' | grep -E '^(passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication) ')
printf '%s\n' "$sshcfg" >"$RUN/ssh-effective.txt"
grep -qx 'passwordauthentication no' "$RUN/ssh-effective.txt"
grep -qx 'kbdinteractiveauthentication no' "$RUN/ssh-effective.txt"
grep -qx 'pubkeyauthentication yes' "$RUN/ssh-effective.txt"
pass ssh 'key login; effective password and interactive auth disabled; localhost only'
./ssh-vm.sh 'umask 077; cat > "$HOME/.spiralgalaxy-synthetic-v1"; sync' <fixtures/persistence.txt
data=$(sum_file fixtures/persistence.txt)
h1=$(sum_file fixtures/status-v1.json); h2=$(sum_file fixtures/status-v2.json)
deploy fixtures/status-v1.json "$h1"; [[ "$(served_sum)" == "$h1" ]]
deploy fixtures/status-v2.json "$h2"; [[ "$(served_sum)" == "$h2" ]]
if deploy fixtures/status-v1.json "$h2"; then echo 'Unexpected acceptance of wrong digest' >&2; exit 1; else [[ "$?" -eq 42 ]]; fi
[[ "$(served_sum)" == "$h2" ]]
deploy fixtures/status-v1.json "$h1"; [[ "$(served_sum)" == "$h1" ]]
[[ "$(mark_sum)" == "$data" ]]
pass deployment 'v1 > v2 > v1; wrong digest refused; synthetic dataset unchanged'
pid0=$(./ssh-vm.sh 'systemctl show --value -p MainPID g950n-lab-health.service')
[[ "$pid0" =~ ^[1-9][0-9]*$ ]]
./ssh-vm.sh 'sudo systemctl kill --kill-who=main --signal=SIGKILL g950n-lab-health.service'
last=0
for _ in {1..20}; do
  last=$(./ssh-vm.sh 'systemctl show --value -p MainPID g950n-lab-health.service')
  if [[ "$last" != 0 && "$last" != "$pid0" ]] && [[ "$(served_sum 2>/dev/null || true)" == "$h1" ]]; then break; fi
  sleep 1
done
[[ "$last" != 0 && "$last" != "$pid0" && "$(served_sum)" == "$h1" ]]
pass service_recovery 'isolated fixture symptom: new service PID and original response after process stop'
python3 - "$PWD/$RUN/canary-port" <<'PY' &
import http.server
import sys
from pathlib import Path
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"SPIRAL_LOCAL_CANARY")
    def log_message(self, *args):
        pass
with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
    Path(sys.argv[1]).write_text(str(server.server_port), encoding="utf-8")
    server.serve_forever()
PY
canary_pid=$!
for _ in {1..30}; do [[ -s "$RUN/canary-port" ]] && break; sleep .2; done
port=$(cat "$RUN/canary-port"); [[ "$port" =~ ^[1-9][0-9]*$ ]]
[[ "$(curl -fsS --max-time 3 "http://127.0.0.1:$port/")" == SPIRAL_LOCAL_CANARY ]]
probe=$(./ssh-vm.sh "python3 - $port" <<'PYPROBE'
import errno
import socket
import sys

try:
    with socket.create_connection(("10.0.2.2", int(sys.argv[1])), 2):
        print("UNEXPECTED_CONNECTION")
except TimeoutError:
    print("BLOCKED_TIMEOUT")
except OSError as exc:
    if exc.errno not in {errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH}:
        raise
    print(f"BLOCKED_ERRNO={exc.errno}")
PYPROBE
)
case "$probe" in
  BLOCKED_TIMEOUT|BLOCKED_ERRNO=*) printf '%s\n' "$probe" >"$RUN/isolation.txt" ;;
  *) echo "Unexpected guest canary result: $probe" >&2; exit 1 ;;
esac
kill "$canary_pid"; wait "$canary_pid" 2>/dev/null || true; canary_pid=
[[ "$(served_sum)" == "$h1" ]]
pass isolation 'local host canary reachable on Mac, blocked through guest NAT; SSH and service still work'
boot=$(./ssh-vm.sh 'cat /proc/sys/kernel/random/boot_id')
printf 'cycle\tssh_ready_seconds\tnew_boot_id\tfile_hash\tservice\n' >"$RUN/coldboot.tsv"
for n in 1 2 3; do
  stop
  start_sec=$(date +%s)
  start
  elapsed=$(( $(date +%s) - start_sec ))
  next=$(./ssh-vm.sh 'cat /proc/sys/kernel/random/boot_id')
  [[ "$boot" != "$next" ]]
  [[ "$(mark_sum)" == "$data" ]]
  [[ "$(served_sum)" == "$h1" ]]
  printf '%s\t%s\tyes\tmatch\tactive\n' "$n" "$elapsed" >>"$RUN/coldboot.tsv"
  boot=$next
done
pass power_cycles '3/3 full QEMU poweroff and restart; SSH, bytes and HTTP persisted'
stop
pass closed 'VM powered off and host SSH listener closed'
rm -f "$RUN/canary-port"
(cd "$RUN"; shasum -a 256 -- *.txt *.tsv >SHA256SUMS; shasum -a 256 -c SHA256SUMS)
printf 'Evidence: %s\n' "$RUN"
