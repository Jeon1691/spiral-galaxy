<!-- SPDX-License-Identifier: GPL-2.0-only -->
# SM-G988N PCIe2 and GIC MSI routing

This offline lab reproduces the interrupt routing and board wiring tested on
the Korean Galaxy S20 Ultra (`z3q`, revision 15). The r14c experiment reached
PCIe enumeration and MHI mission mode. Subsequent link loss leaves sustained
operation unqualified. The normal [board DTS](../patches/sm8250-samsung-z3q.dts)
and port configuration remain unchanged.

## Input gates

Use the original, unmodified r14c board DTB and its matching Linux build
directory. Keep both in a trusted workspace. The original tree has no
`__symbols__` table. This [overlay](z3q-sdx55.dtso) therefore uses explicit
node paths and the original external phandles. The helper rejects different
handles even on a rebuild of the same source.

- The model must be `Samsung Galaxy S20 Ultra 5G (SM-G988N)` with
  `samsung,z3q`, `qcom,sm8250` in order. Confirm the board revision from the
  build provenance. The DT model alone cannot identify the revision.
- The GIC, PCIe domain 2, two-lane controller, modem PHY, TLMM state and
  LDO5/LDO9 supplies must match the r14c topology. Both controller and PHY
  must start disabled, with no previous modem pin states or MSI overrides.
- `include/config/kernel.release` must contain
  `6.18.0-spiral-g988n-r14c-usb3-otg`. The matching `.config` must have
  `ARM_GIC_V3`, `PCI_MSI`, `PCIE_QCOM`, `PHY_QCOM_QMP_PCIE`, `PINCTRL_SM8250`,
  `REGULATOR_QCOM_RPMH` and `ARM_SMMU` built in. The optional session
  overlay also requires `CONFIG_OF_OVERLAY=y`.

## Offline build and checks

Install Python 3 and the Device Tree tools (`dtc`, `fdtget`, `fdtput` and
`fdtoverlay`, packaged as `device-tree-compiler` on Debian and Ubuntu).
From the repository root set `BASE_DTB` and `KERNEL_BUILD` to the inputs
above. Each invocation requires a fresh output directory.

```sh
lab=devices/samsung/sm-g988n/kernel/pcie2
work=$(mktemp -d)
python3 -IB "$lab/build.py" --base "$BASE_DTB" --kernel-build "$KERNEL_BUILD" \
    --out "$work/routing"
python3 -IB "$lab/build.py" --base "$BASE_DTB" --kernel-build "$KERNEL_BUILD" \
    --out "$work/checked" --with-overlay
cmp "$work/routing/z3q-mbi.dtb" "$work/checked/z3q-mbi.dtb"
python3 -B -m unittest discover -s tests -p 'test_g988n_pcie2.py' -v
```

Both commands write `z3q-mbi.dtb` with PCIe2 and its PHY **disabled**.
Only four properties change. The GIC gains `msi-controller`, an MBI alias
at `0x17a10000` and 32 interrupts starting at 864. PCIe2 gains an
`msi-map` routing 4096 requester IDs to that GIC. Linux
[initializes MBI early](https://github.com/torvalds/linux/blob/v6.18/drivers/irqchip/irq-gic-v3-mbi.c#L218-L259).
The [DesignWare host](https://github.com/torvalds/linux/blob/v6.18/drivers/pci/controller/dwc/pcie-designware-host.c#L592-L600)
uses the external MSI mapping. PCIe0 Wi-Fi keeps its existing routing.

The second command additionally writes `z3q-sdx55.dtbo` and checks a
temporary merged tree with the PHY supplies and AP/modem pin states.
It discards that preview. The session overlay assumes the prepared
interrupt routing and the exact board handles checked by the helper.
The built-in controller has no tested hot-unbind path. This lab provides
no live loader, boot image packaging, firmware or deployment commands.
