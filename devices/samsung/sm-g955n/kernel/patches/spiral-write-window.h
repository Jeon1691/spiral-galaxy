/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SPIRAL_WRITE_WINDOW_H
#define SPIRAL_WRITE_WINDOW_H
/* Linux block request positions are 512-byte sectors, including on 4K UFS. */
#define SPIRAL_DATA_FIRST 12053504ULL
#define SPIRAL_DATA_LIMIT 28830720ULL
static inline int spiral_data_window(unsigned long long pos,
                                     unsigned long long nr)
{
    return nr && pos >= SPIRAL_DATA_FIRST && pos < SPIRAL_DATA_LIMIT &&
           nr <= SPIRAL_DATA_LIMIT - pos;
}
#endif
