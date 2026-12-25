// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#include "../patches/spiral-write-window.h"

int main(void) {
    /* Exact start and end of [38881072, 39405360) (256 MiB inside Pixel 10 sda35 userdata) */
    assert(SPIRAL_DATA_FIRST == 38881072ULL);
    assert(SPIRAL_DATA_LIMIT == 39405360ULL);
    assert((SPIRAL_DATA_LIMIT - SPIRAL_DATA_FIRST) * 512ULL == 268435456ULL);

    /* Valid 4 KiB (8-sector) writes at start, middle, and exact end */
    assert(spiral_data_window(SPIRAL_DATA_FIRST, 8));
    assert(spiral_data_window(SPIRAL_DATA_FIRST + 1024, 64));
    assert(spiral_data_window(SPIRAL_DATA_LIMIT - 8, 8));
    assert(spiral_data_window(SPIRAL_DATA_FIRST, SPIRAL_DATA_LIMIT - SPIRAL_DATA_FIRST));

    /* Reject zero-length writes */
    assert(!spiral_data_window(SPIRAL_DATA_FIRST, 0));

    /* Reject writes below window (boot/efs/sealed Debian rootfs/SPGROOT1 seal) */
    assert(!spiral_data_window(0, 8));
    assert(!spiral_data_window(36783920ULL, 8));
    assert(!spiral_data_window(SPIRAL_DATA_FIRST - 8, 8));
    assert(!spiral_data_window(SPIRAL_DATA_FIRST - 1, 8));

    /* Reject writes crossing or exceeding upper bound */
    assert(!spiral_data_window(SPIRAL_DATA_LIMIT - 8, 16));
    assert(!spiral_data_window(SPIRAL_DATA_LIMIT, 8));
    assert(!spiral_data_window(249176056ULL, 8));

    /* Reject u64 arithmetic wraparound */
    assert(!spiral_data_window(SPIRAL_DATA_FIRST, UINT32_MAX));
    assert(!spiral_data_window(UINT64_MAX - 4, 8));

    puts("PIXEL10_WRITE_WINDOW_UNIT_TESTS_OK");
    return 0;
}
