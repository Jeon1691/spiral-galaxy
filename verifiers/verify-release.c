/* SPDX-License-Identifier: GPL-2.0-only */
#include "verify-profile.h"

int main(int argc, char **argv)
{
    return verify_profile(argc, argv, "SPGRFS01", 96u * 1024u * 1024u);
}
