/* SPDX-License-Identifier: GPL-2.0-only */
/* Host unit test for qemu/GLOBAL/ARM64-VIRT 8 GiB bounded write-window boundaries. */
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include "../patches/spiral-write-window.h"

int main(void)
{
    /* Exact 8 GiB window on 4K-sector virtio-blk GPT disk: [2099200, 18876416) */
    assert(SPIRAL_DATA_FIRST == 2099200ULL);
    assert(SPIRAL_DATA_LIMIT == 18876416ULL);
    assert(SPIRAL_DATA_LIMIT - SPIRAL_DATA_FIRST == 16777216ULL); /* 8 GiB in 512B sectors */

    /* Inside bounds */
    assert(spiral_data_window(SPIRAL_DATA_FIRST, 8) == 1);
    assert(spiral_data_window(SPIRAL_DATA_LIMIT - 8, 8) == 1);
    assert(spiral_data_window(SPIRAL_DATA_FIRST, 16777216ULL) == 1);

    /* Protected GPT header, sealed 768 MiB rootfs, and gap before 1 GiB */
    assert(spiral_data_window(0, 8) == 0);
    assert(spiral_data_window(2048, 8) == 0);
    assert(spiral_data_window(SPIRAL_DATA_FIRST - 8, 8) == 0);
    assert(spiral_data_window(SPIRAL_DATA_FIRST - 1, 8) == 0);

    /* Out-of-bounds right after 8 GiB window and backup GPT */
    assert(spiral_data_window(SPIRAL_DATA_LIMIT, 1) == 0);
    assert(spiral_data_window(SPIRAL_DATA_LIMIT - 8, 16) == 0);

    /* Zero-length and u64 wrap-around */
    assert(spiral_data_window(SPIRAL_DATA_FIRST, 0) == 0);
    assert(spiral_data_window(SPIRAL_DATA_FIRST, ULLONG_MAX) == 0);
    assert(spiral_data_window(ULLONG_MAX - 4, 8) == 0);

    puts("QEMU_ARM64_VIRT_WRITE_WINDOW_UNIT_TESTS_OK");
    return 0;
}
