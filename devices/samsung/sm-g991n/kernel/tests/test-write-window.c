// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#include "../patches/spiral-write-window.h"

int main(void) {
    /* Exact 9 GiB bounded write window [29179904, 48054272) inside SM-G991N sda34 userdata
     * (8 GiB persistent overlay [1 GiB, 9 GiB) + 1 GiB A/B OTA Slot B [9 GiB, 10 GiB)). */
    assert(SPIRAL_DATA_FIRST == 29179904ULL);
    assert(SPIRAL_DATA_LIMIT == 48054272ULL);
    assert((SPIRAL_DATA_LIMIT - SPIRAL_DATA_FIRST) * 512ULL == 9663676416ULL);

    /* Valid 4 KiB writes at start, Slot B boundary, and exact upper edge */
    assert(spiral_data_window(SPIRAL_DATA_FIRST, 8));
    assert(spiral_data_window(45957120ULL, 8));
    assert(spiral_data_window(SPIRAL_DATA_LIMIT - 8, 8));

    /* Reject zero-length, protected partitions, immutable Slot A, and out-of-window writes */
    assert(!spiral_data_window(SPIRAL_DATA_FIRST, 0));
    assert(!spiral_data_window(0, 8));
    assert(!spiral_data_window(27082752ULL, 8));
    assert(!spiral_data_window(SPIRAL_DATA_FIRST - 8, 8));
    assert(!spiral_data_window(SPIRAL_DATA_LIMIT - 8, 16));
    assert(!spiral_data_window(SPIRAL_DATA_LIMIT, 8));
    assert(!spiral_data_window(UINT64_MAX - 4, 8));

    puts("SM_G991N_WRITE_WINDOW_UNIT_TESTS_OK");
    return 0;
}
