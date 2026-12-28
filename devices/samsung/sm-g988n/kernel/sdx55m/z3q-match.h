// SPDX-License-Identifier: GPL-2.0-only
#ifndef SPIRAL_Z3Q_MATCH_H
#define SPIRAL_Z3Q_MATCH_H

/* The subsystem ID is shared with an unrelated, non-flashless modem. */
enum z3q_profile {
	Z3Q_GENERIC,
	Z3Q_REFUSE,
	Z3Q_FLASHLESS,
};

static inline enum z3q_profile z3q_select_profile(const struct pci_dev *pdev,
						 bool enabled)
{
	if (pdev->vendor != PCI_VENDOR_ID_QCOM || pdev->device != 0x0306 ||
	    pdev->subsystem_vendor != PCI_VENDOR_ID_QCOM ||
	    pdev->subsystem_device != 0x010c ||
	    !of_machine_is_compatible("samsung,z3q"))
		return Z3Q_GENERIC;

	/* Never let the stock Foxconn entry drive the on-board modem. */
	if (!enabled || pdev->is_virtfn || strcmp(pci_name(pdev), "0002:01:00.0") ||
	    strcmp(init_utsname()->release, "6.18.0-spiral-g988n-r14c-usb3-otg"))
		return Z3Q_REFUSE;

	return Z3Q_FLASHLESS;
}

#endif
