#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/vm"
exec ssh -o "IdentitiesOnly=yes" -o "UserKnownHostsFile=$PWD/lab_known_hosts" \
  -o StrictHostKeyChecking=accept-new -o ConnectTimeout=3 -o BatchMode=yes \
  -p 22295 -i lab_ed25519 lab@127.0.0.1 "$@"
