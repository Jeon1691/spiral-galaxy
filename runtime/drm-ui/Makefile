# SPDX-License-Identifier: GPL-2.0-only
CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -Werror -I.

all: spiral-drm-ui

spiral-drm-ui: spiral-drm-ui.c font8x16.h
	$(CC) $(CFLAGS) -o $@ spiral-drm-ui.c

clean:
	rm -f spiral-drm-ui

.PHONY: all clean
