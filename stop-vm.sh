#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec ./ssh-vm.sh sudo systemctl poweroff
