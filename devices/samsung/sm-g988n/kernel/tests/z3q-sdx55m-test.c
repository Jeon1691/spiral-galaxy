// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#define PCI_VENDOR_ID_QCOM 0x17cb
struct pci_dev {
	unsigned vendor, device, subsystem_vendor, subsystem_device;
	bool is_virtfn;
	const char *address;
};

static const char *board = "samsung,z3q";
static struct release_info { const char *release; } kernel = {
	"6.18.0-spiral-g988n-r14c-usb3-otg"
};

static const struct release_info *init_utsname(void) { return &kernel; }
static bool of_machine_is_compatible(const char *name) { return !strcmp(board, name); }
static const char *pci_name(const struct pci_dev *pdev) { return pdev->address; }

#include "../sdx55m/z3q-match.h"

int main(void)
{
	struct pci_dev modem = { 0x17cb, 0x0306, 0x17cb, 0x010c, false, "0002:01:00.0" };
	unsigned *ids[] = { &modem.vendor, &modem.device, &modem.subsystem_vendor,
			    &modem.subsystem_device };

	assert(z3q_select_profile(&modem, false) == Z3Q_REFUSE);
	assert(z3q_select_profile(&modem, true) == Z3Q_FLASHLESS);
	for (size_t i = 0; i < sizeof(ids) / sizeof(ids[0]); i++) {
		(*ids[i])++;
		assert(z3q_select_profile(&modem, true) == Z3Q_GENERIC);
		(*ids[i])--;
	}
	board = "qcom,sm8250";
	assert(z3q_select_profile(&modem, true) == Z3Q_GENERIC);
	board = "samsung,z3q";
	modem.is_virtfn = true;
	assert(z3q_select_profile(&modem, true) == Z3Q_REFUSE);
	modem.is_virtfn = false;
	modem.address = "0000:01:00.0";
	assert(z3q_select_profile(&modem, true) == Z3Q_REFUSE);
	modem.address = "0002:01:00.0";
	kernel.release = "6.18.0";
	assert(z3q_select_profile(&modem, true) == Z3Q_REFUSE);
	puts("SM_G988N_SDX55M_MATCH_TESTS_OK");
	return 0;
}
