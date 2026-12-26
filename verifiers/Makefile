# SPDX-License-Identifier: GPL-2.0-only
CROSS_COMPILE ?= aarch64-linux-gnu-
CC := $(CROSS_COMPILE)gcc
STRIP := $(CROSS_COMPILE)strip
CFLAGS := -O2 -Wall -Wextra -Werror
STATIC_CRYPTO_LIBS ?= -lcrypto

BINS := \
	spiral-verify-storage-root \
	spiral-verify-hostkey \
	spiral-verify-wifi \
	spiral-verify-release \
	spiral-data-toggle \
	spiral-powerctl \
	spiral-ota-slot

.PHONY: all clean

all: release-pub.h $(BINS)

release-pub.h:
	@echo "ERROR: verifiers/release-pub.h not found." >&2
	@echo "Generate your Ed25519 public key header from release-pub.h.example first." >&2
	@exit 1

spiral-verify-storage-root: verify-sealed-root.c release-pub.h
	$(CC) $(CFLAGS) -static $< -o $@ $(STATIC_CRYPTO_LIBS)
	$(STRIP) $@

spiral-verify-hostkey: verify-hostkey-profile.c verify-profile.h release-pub.h
	$(CC) $(CFLAGS) -static $< -o $@ $(STATIC_CRYPTO_LIBS)
	$(STRIP) $@

spiral-verify-wifi: verify-wifi-profile.c verify-profile.h release-pub.h
	$(CC) $(CFLAGS) -static $< -o $@ $(STATIC_CRYPTO_LIBS)
	$(STRIP) $@

spiral-verify-release: verify-release.c verify-profile.h release-pub.h
	$(CC) $(CFLAGS) -static $< -o $@ $(STATIC_CRYPTO_LIBS)
	$(STRIP) $@

spiral-data-toggle: spiral-data-toggle.c
	$(CC) $(CFLAGS) -static $< -o $@
	$(STRIP) $@

spiral-powerctl: spiral-powerctl.c
	$(CC) $(CFLAGS) -static $< -o $@
	$(STRIP) $@

spiral-ota-slot: spiral-ota-slot.c
	$(CC) $(CFLAGS) -static $< -o $@
	$(STRIP) $@

clean:
	rm -f $(BINS)
