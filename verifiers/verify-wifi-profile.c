/* SPDX-License-Identifier: GPL-2.0-only */
#include "verify-profile.h"

int main(int argc, char **argv)
{
    return verify_profile(argc, argv, "SPGWIFI1", 130u);
}
