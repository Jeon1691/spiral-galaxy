/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SPIRAL_WRITE_WINDOW_H
#define SPIRAL_WRITE_WINDOW_H
/* Linux block request positions are 512-byte sectors, including on 4K UFS. */
#define SPIRAL_DATA_FIRST 29179904ULL
#define SPIRAL_DATA_LIMIT 48054272ULL
static inline int spiral_data_window(unsigned long long pos,
                                     unsigned long long nr)
{
    return nr && pos >= SPIRAL_DATA_FIRST && pos < SPIRAL_DATA_LIMIT &&
           nr <= SPIRAL_DATA_LIMIT - pos;
}
#endif
