// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>

#include "z3q-pci-stubs.h"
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
