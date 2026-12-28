#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare SM-G988N r14c GIC MSI routing and optionally check the PCIe2 overlay offline."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "tools"))
from _path_guard import ensure_child_path, sanitize_cli_path

RELEASE = "6.18.0-spiral-g988n-r14c-usb3-otg"
GIC = "/soc@0/interrupt-controller@17a00000"
RC = "/soc@0/pcie@1c10000"
PHY = "/soc@0/phy@1c16000"
TLMM = "/soc@0/pinctrl@f100000"
REG = "/soc@0/rsc@18200000/regulators-0"
PINS = ("mdm-to-ap-state", "mdm-errfatal-state", "mdm-status-state")
MBI = (
    (GIC, "msi-controller", ""),
    (GIC, "mbi-ranges", "360 20"),
    (GIC, "mbi-alias", "0 17a10000"),
    (RC, "msi-map", "0 1 0 1000"),
)


def check_kernel(build, overlay):
    release = ensure_child_path(build, "include/config/kernel.release").read_text().strip()
    if release != RELEASE:
        raise ValueError(f"Expected kernel release {RELEASE}")
    required = {"ARM_GIC_V3", "PCI_MSI", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE",
                "PINCTRL_SM8250", "REGULATOR_QCOM_RPMH", "ARM_SMMU"}
    if overlay:
        required.add("OF_OVERLAY")
    config = ensure_child_path(build, ".config").read_text().splitlines()
    missing = sorted({f"CONFIG_{name}=y" for name in required}.difference(config))
    if missing:
        raise ValueError(f"Missing built-ins: {', '.join(missing)}")


def get(tree, node, key, fmt="x"):
    return subprocess.check_output(["fdtget", "-t", fmt, tree, node, key], text=True).rstrip("\n")


def expect(tree, node, key, value, fmt="x"):
    if get(tree, node, key, fmt) != value:
        raise ValueError(f"Unexpected {node} {key}")


def check_base(tree):
    expect(tree, "/", "model", "Samsung Galaxy S20 Ultra 5G (SM-G988N)", "s")
    expect(tree, "/", "compatible", "samsung,z3q qcom,sm8250", "s")
    for node, compat in ((GIC, "arm,gic-v3"), (RC, "qcom,pcie-sm8250"),
                         (PHY, "qcom,sm8250-qmp-modem-pcie-phy"), (TLMM, "qcom,sm8250-pinctrl")):
        expect(tree, node, "compatible", compat, "s")
    for node in (RC, PHY):
        expect(tree, node, "status", "disabled", "s")
    for node, handle in ((GIC, "1"), (REG + "/ldo5", "5e"), (REG + "/ldo9", "5f"),
                         (PHY, "62"), (TLMM + "/pcie2-default-state", "63")):
        expect(tree, node, "phandle", handle)
    expect(tree, REG + "/ldo5", "regulator-name", "vreg_l5a_0p88", "s")
    expect(tree, REG + "/ldo9", "regulator-name", "vreg_l9a_1p2", "s")
    children = subprocess.check_output(["fdtget", "-l", tree, TLMM], text=True).splitlines()
    if set(PINS).intersection(children):
        raise ValueError("Existing modem pin states")
    expect(tree, RC, "linux,pci-domain", "2")
    expect(tree, RC, "num-lanes", "2")
    expect(tree, RC, "phys", "62")
    expect(tree, RC, "pinctrl-0", "63")
    for node, conflicts in ((GIC, {"msi-controller", "mbi-ranges", "mbi-alias"}),
                            (RC, {"msi-map", "msi-map-mask", "msi-parent"}),
                            (PHY, {"vdda-phy-supply", "vdda-pll-supply"})):
        props = subprocess.check_output(["fdtget", "-p", tree, node], text=True).splitlines()
        if conflicts.intersection(props):
            raise ValueError(f"Unexpected existing routing or supplies at {node}")


def check_overlay(tree, overlay, preview):
    source = Path(__file__).with_name("z3q-sdx55.dtso")
    subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", overlay, source], check=True)
    subprocess.run(["fdtoverlay", "-i", tree, "-o", preview, overlay], check=True)
    for node in (RC, PHY):
        expect(preview, node, "status", "okay", "s")
    expect(preview, PHY, "vdda-phy-supply", "5e")
    expect(preview, PHY, "vdda-pll-supply", "5f")
    phandles = [get(preview, TLMM + "/" + pin, "phandle") for pin in PINS]
    expect(preview, RC, "pinctrl-0", " ".join(["63", *phandles]))
    for node, key, value in MBI:
        expect(preview, node, key, value)


def prepare(base, build, out, with_overlay):
    check_kernel(build, with_overlay)
    with tempfile.TemporaryDirectory(prefix="z3q-pcie2-") as scratch:
        tree = Path(scratch) / "z3q-mbi.dtb"
        overlay = Path(scratch) / "z3q-sdx55.dtbo"
        shutil.copyfile(base, tree)
        check_base(tree)
        for node, key, value in MBI:
            subprocess.run(["fdtput", "-t", "x", tree, node, key, *value.split()], check=True)
            expect(tree, node, key, value)
        for node in (RC, PHY):
            expect(tree, node, "status", "disabled", "s")
        if with_overlay:
            check_overlay(tree, overlay, Path(scratch) / "preview.dtb")
        out.mkdir(mode=0o700)
        shutil.copyfile(tree, out / tree.name)
        if with_overlay:
            shutil.copyfile(overlay, out / overlay.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Unmodified r14c board DTB")
    parser.add_argument("--kernel-build", required=True, help="Corresponding kernel build directory")
    parser.add_argument("--out", required=True, help="New output directory")
    parser.add_argument("--with-overlay", action="store_true", help="Also compile and check the session overlay")
    args = parser.parse_args()
    try:
        destination = Path(args.out)
        if destination.is_symlink() or destination.exists():
            raise ValueError("Choose a new output directory")
        prepare(sanitize_cli_path(args.base, must_exist=True),
                sanitize_cli_path(args.kernel_build, must_exist=True),
                sanitize_cli_path(destination), args.with_overlay)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
