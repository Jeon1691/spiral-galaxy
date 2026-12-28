<!-- SPDX-License-Identifier: GPL-2.0-only -->
# SM-G988N flashless SDX55M host profile

Linux 6.18 assigns the handset's `17cb:0306` / `17cb:010c` combination
to a Foxconn modem. This opt-in patch keeps the stock PCI ID table and
selects a separate MHI channel layout on the tested Samsung board.
It is independent of the default server build.

## Scope and prerequisites

- On `samsung,z3q` with those four IDs the patched probe declines the
  device unless the read-only load parameter `z3q_sdx55m` is true, the
  release is `6.18.0-spiral-g988n-r14c-usb3-otg` and the physical
  endpoint is `0002:01:00.0`. Other boards and IDs keep their normal
  driver selection.
- The profile requires eight MSI vectors. Each power-up checks
  for the primary bootloader. Failed recovery stops before an automatic
  PCI function reset. Use the [PCIe2 routing checks](../pcie2/README.md) to review
  the earlier board prerequisites. The profile uses 32-bit DMA, leaves
  the existing SMMU configuration unchanged and avoids runtime
  autosuspend. It adds no diagnostic,
  emergency download or raw memory channel.
- The [config fragment](modem.fragment) lists additional settings for a
  matching r14c build. It does not supply a full kernel configuration or
  enable PCIe2 at boot.

| Channel pair | Client | Event rings |
| --- | --- | --- |
| 2, 3 | SAHARA in SBL | 1 |
| 10, 11 | SAHARA_EFS in AMSS | 1 |
| 14, 15 | QMI | 1, 2 |
| 20, 21 | IPCR for QRTR | 2 |
| 100, 101 | IP_HW0 | 4, 5 |

Booting the modem also needs device-local signed firmware, a compatible
Sahara client and runtime synchronization support. The public profile
defines the host transport only. It does not provide those files, install
a module, change a radio mode or write a partition.

## Offline build check

On an ARM64 Linux build host, set `LINUX_SRC` to the Linux 6.18 source
tree and `KERNEL_BUILD` to the matching built r14c output including
`Module.symvers`. Run from the project root. The staged module is for
compilation checks only. The stock and patched drivers share a PCI table.

```sh
set -eu
lab="$PWD/devices/samsung/sm-g988n/kernel/sdx55m"
work=$(mktemp -d)
src=drivers/bus/mhi/host
mkdir -p "$work/$src"
cp "$LINUX_SRC/$src/pci_generic.c" "$work/$src/"
cp "$lab/z3q-match.h" "$work/$src/"
(
    cd "$work"
    sha=431c7a91b322f077f066a33d69149cc960fd0108c5123c22e7120fe506c84ed7
    printf '%s  %s\n' "$sha" "$src/pci_generic.c" | sha256sum -c -
    git apply --check --whitespace=error-all "$lab/z3q-sdx55m.patch"
    git apply --whitespace=error-all "$lab/z3q-sdx55m.patch"
)
printf 'obj-m := pci_generic.o\n' > "$work/$src/Makefile"
make -C "$KERNEL_BUILD" M="$work/$src" W=1 modules
modinfo -F vermagic "$work/$src/pci_generic.ko"
cc -O2 -Wall -Wextra -Werror "$lab/../tests/z3q-sdx55m-test.c" -o "$work/match"
"$work/match"
```

The host test covers the selection guard. The module was compiled against
the r14c build in an ARM64 VM. The [physical control-path observations](../../../../../docs/G988N-MODEM.md)
came from an earlier board-specific module. The integrated patch still
needs physical testing, including recovery and system suspend.

The channel layout follows [Dawid Wróbel's SDX55M RFC](https://lore.kernel.org/r/20261211-work-sdx55m-rfc-b4-v1-2-760486466777@dawidwrobel.com)
with the reduced channel set used for the SM-G988N session.
