// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#include "../patches/spiral-write-window.h"

int main(void) {
    /* Exact 8 GiB bounded write window [26218496, 42995712) inside SM-G988N sda37 userdata */
    assert(SPIRAL_DATA_FIRST == 26218496ULL);
    assert(SPIRAL_DATA_LIMIT == 42995712ULL);
    assert((SPIRAL_DATA_LIMIT - SPIRAL_DATA_FIRST) * 512ULL == 8589934592ULL);

    /* Valid 4 KiB writes at start, middle, and exact upper edge */
    assert(spiral_data_window(SPIRAL_DATA_FIRST, 8));
    assert(spiral_data_window(SPIRAL_DATA_FIRST + 4096, 64));
    assert(spiral_data_window(SPIRAL_DATA_LIMIT - 8, 8));

    /* Reject zero-length writes and out-of-window writes */
    assert(!spiral_data_window(SPIRAL_DATA_FIRST, 0));
    assert(!spiral_data_window(0, 8));
    assert(!spiral_data_window(24121344ULL, 8));
    assert(!spiral_data_window(SPIRAL_DATA_FIRST - 8, 8));
    assert(!spiral_data_window(SPIRAL_DATA_LIMIT - 8, 16));
    assert(!spiral_data_window(SPIRAL_DATA_LIMIT, 8));
    assert(!spiral_data_window(UINT64_MAX - 4, 8));

    puts("SM_G988N_WRITE_WINDOW_UNIT_TESTS_OK");
    return 0;
}
