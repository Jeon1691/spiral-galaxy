# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the opt-in GIC route and session overlay with a synthetic board tree."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "devices/samsung/sm-g988n/kernel/pcie2/build.py"
GIC = "/soc@0/interrupt-controller@17a00000"
RC = "/soc@0/pcie@1c10000"
PHY = "/soc@0/phy@1c16000"
TLMM = "/soc@0/pinctrl@f100000"
BOARD = """
/dts-v1/;
/ {
    model = "Samsung Galaxy S20 Ultra 5G (SM-G988N)";
    compatible = "samsung,z3q", "qcom,sm8250";
    soc@0 {
        interrupt-controller@17a00000 { compatible = "arm,gic-v3"; phandle = <1>; };
        pcie@1c00000 { status = "okay"; };
        pcie@1c10000 {
            compatible = "qcom,pcie-sm8250";
            linux,pci-domain = <2>;
            num-lanes = <2>;
            phys = <0x62>;
            pinctrl-0 = <0x63>;
            status = "disabled";
        };
        phy@1c16000 {
            compatible = "qcom,sm8250-qmp-modem-pcie-phy";
            phandle = <0x62>;
            status = "disabled";
        };
        pinctrl@f100000 {
            compatible = "qcom,sm8250-pinctrl";
            pcie2-default-state { phandle = <0x63>; };
        };
        rsc@18200000 {
            regulators-0 {
                ldo5 { phandle = <0x5e>; regulator-name = "vreg_l5a_0p88"; };
                ldo9 { phandle = <0x5f>; regulator-name = "vreg_l9a_1p2"; };
            };
        };
    };
};
"""


def get(tree, node, key, fmt="x"):
    return subprocess.check_output(["fdtget", "-t", fmt, tree, node, key], text=True).strip()


class Pcie2Tests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.base = self.root / "base.dtb"
        self.out = self.root / "out"
        self.release = self.root / "include/config/kernel.release"
        self.release.parent.mkdir(parents=True)
        self.release.write_text("6.18.0-spiral-g988n-r14c-usb3-otg\n")
        drivers = ("ARM_GIC_V3", "PCI_MSI", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE", "PINCTRL_SM8250",
                   "REGULATOR_QCOM_RPMH", "ARM_SMMU", "OF_OVERLAY")
        self.config = self.root / ".config"
        self.config.write_text("".join(f"CONFIG_{name}=y\n" for name in drivers))
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", self.base],
                       input=BOARD, text=True, check=True)

    def build(self, *options, error=None):
        before = self.base.read_bytes()
        result = subprocess.run([sys.executable, "-IB", BUILDER, "--base", self.base,
                                 "--kernel-build", self.root, "--out", self.out, *options],
                                capture_output=True, text=True)
        self.assertEqual(before, self.base.read_bytes())
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return self.out / "z3q-mbi.dtb"

    def test_default_is_routing_only(self):
        tree = self.build()
        self.assertEqual(list(self.out.iterdir()), [tree])
        self.assertEqual(get(tree, GIC, "msi-controller"), "")
        self.assertEqual(get(tree, GIC, "mbi-alias"), "0 17a10000")
        self.assertEqual(get(tree, GIC, "mbi-ranges"), "360 20")
        self.assertEqual(get(tree, RC, "msi-map"), "0 1 0 1000")
        for node in (RC, PHY):
            self.assertEqual(get(tree, node, "status", "s"), "disabled")
        self.assertEqual(get(tree, "/soc@0/pcie@1c00000", "status", "s"), "okay")
        original = tree.read_bytes()
        self.build("--with-overlay", error="new output directory")
        self.assertEqual(tree.read_bytes(), original)

    def test_opt_in_produces_only_disabled_tree_and_separate_overlay(self):
        tree = self.build("--with-overlay")
        overlay = self.out / "z3q-sdx55.dtbo"
        self.assertEqual(set(self.out.iterdir()), {tree, overlay})
        view = self.root / "preview.dtb"
        subprocess.run(["fdtoverlay", "-i", tree, "-o", view, overlay], check=True)
        for node in (RC, PHY):
            self.assertEqual(get(tree, node, "status", "s"), "disabled")
            self.assertEqual(get(view, node, "status", "s"), "okay")
        self.assertEqual(get(view, RC, "msi-map"), "0 1 0 1000")
        self.assertEqual(get(view, PHY, "vdda-phy-supply"), "5e")
        self.assertEqual(get(view, PHY, "vdda-pll-supply"), "5f")
        pins = ["63"]
        for state, signals, direction, drive in (
            ("mdm-to-ap-state", "gpio1 gpio3", "input-enable", "8"),
            ("mdm-errfatal-state", "gpio57", "output-low", "10"),
            ("mdm-status-state", "gpio56", "output-high", "10"),
        ):
            node = f"{TLMM}/{state}"
            self.assertEqual(get(view, node, "pins", "s"), signals)
            self.assertEqual(get(view, node, "function", "s"), "gpio")
            self.assertEqual(get(view, node, "drive-strength"), drive)
            self.assertEqual(get(view, node, "bias-disable"), "")
            self.assertEqual(get(view, node, direction), "")
            pins.append(get(view, node, "phandle"))
        self.assertEqual(get(view, RC, "pinctrl-0"), " ".join(pins))

    def test_rejects_kernel_and_driver_mismatch(self):
        self.config.write_text(self.config.read_text().replace("OF_OVERLAY=y", "OF_OVERLAY=m"))
        self.build("--with-overlay", error="CONFIG_OF_OVERLAY=y")
        self.config.write_text(self.config.read_text().replace("ARM_GIC_V3=y", "ARM_GIC_V3=m"))
        self.build(error="CONFIG_ARM_GIC_V3=y")
        self.release.write_text("6.18.0")
        self.build(error="kernel release")
        self.assertFalse(self.out.exists())

    def test_rejects_wrong_board_active_or_conflicting_trees(self):
        original = self.base.read_bytes()
        for node, key, value, fmt in (
            ("/", "compatible", "qcom,sm8250", "s"),
            ("/", "model", "other", "s"),
            (RC, "status", "okay", "s"),
            (PHY, "status", "okay", "s"),
            (PHY, "phandle", "80", "x"),
            (TLMM + "/pcie2-default-state", "phandle", "80", "x"),
            ("/soc@0/rsc@18200000/regulators-0/ldo5", "phandle", "80", "x"),
            (GIC, "mbi-ranges", "1", "x"),
            (RC, "msi-parent", "1", "x"),
        ):
            with self.subTest(node=node, key=key):
                self.base.write_bytes(original)
                subprocess.run(["fdtput", "-t", fmt, self.base, node, key, value], check=True)
                self.build("--with-overlay", error="Unexpected")
                self.assertFalse(self.out.exists())
