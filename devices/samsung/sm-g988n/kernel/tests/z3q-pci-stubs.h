// SPDX-License-Identifier: GPL-2.0-only
#ifndef SPIRAL_Z3Q_PCI_STUBS_H
#define SPIRAL_Z3Q_PCI_STUBS_H

#include <stdbool.h>
#include <string.h>

/* Minimal Linux interfaces used by the host-side selection test. */
#define PCI_VENDOR_ID_QCOM 0x17cb
struct pci_dev {
	unsigned vendor;
	unsigned device;
	unsigned subsystem_vendor;
	unsigned subsystem_device;
	bool is_virtfn;
	const char *address;
};

static const char *board = "samsung,z3q";
struct release_info { const char *release; };
static struct release_info kernel = {
	"6.18.0-spiral-g988n-r14c-usb3-otg"
};

static const struct release_info *init_utsname(void) { return &kernel; }
static bool of_machine_is_compatible(const char *name) { return !strcmp(board, name); }
static const char *pci_name(const struct pci_dev *pdev) { return pdev->address; }

#endif
