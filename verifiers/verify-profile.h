/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SPIRAL_VERIFY_PROFILE_H
#define SPIRAL_VERIFY_PROFILE_H

#include <fcntl.h>
#include <inttypes.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "release-pub.h"

/* The three envelopes differ only in their magic and payload limit. */
struct profile_header {
    unsigned char data[48];
    uint32_t generation;
    uint32_t size;
};

static uint32_t read_u32_be(const unsigned char *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static FILE *open_profile(const char *path, struct stat *st)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return NULL;
    if (fstat(fd, st) || !S_ISREG(st->st_mode)) {
        close(fd);
        return NULL;
    }
    FILE *in = fdopen(fd, "rb");
    if (!in)
        close(fd);
    return in;
}

static bool verify_header(FILE *in, off_t extent, const char *magic, uint32_t limit,
                          struct profile_header *header)
{
    unsigned char sig[64];
    if (fread(header->data, 1, sizeof header->data, in) != sizeof header->data ||
        memcmp(header->data, magic, 8) || fread(sig, 1, sizeof sig, in) != sizeof sig)
        return false;

    header->generation = read_u32_be(header->data + 8);
    header->size = read_u32_be(header->data + 12);
    if (!header->generation || header->generation > 999999999u ||
        !header->size || header->size > limit ||
        extent != (off_t)(sizeof header->data + sizeof sig + header->size))
        return false;

    EVP_PKEY *key = EVP_PKEY_new_raw_public_key(EVP_PKEY_ED25519, NULL, release_pub,
                                                sizeof release_pub);
    EVP_MD_CTX *sign = EVP_MD_CTX_new();
    bool valid = key && sign && EVP_DigestVerifyInit(sign, NULL, NULL, NULL, key) == 1 &&
                 EVP_DigestVerify(sign, sig, sizeof sig, header->data, sizeof header->data) == 1;
    EVP_MD_CTX_free(sign);
    EVP_PKEY_free(key);
    return valid;
}

static bool copy_payload(FILE *in, FILE *out, EVP_MD_CTX *hash, const struct profile_header *header)
{
    unsigned char buf[65536];
    unsigned char digest[32];
    unsigned int got = 0;
    size_t remaining = header->size;
    while (remaining) {
        size_t bytes = remaining > sizeof buf ? sizeof buf : remaining;
        if (fread(buf, 1, bytes, in) != bytes || EVP_DigestUpdate(hash, buf, bytes) != 1 ||
            fwrite(buf, 1, bytes, out) != bytes)
            return false;
        remaining -= bytes;
    }
    return fgetc(in) == EOF && !ferror(in) && EVP_DigestFinal_ex(hash, digest, &got) == 1 &&
           got == sizeof digest && CRYPTO_memcmp(digest, header->data + 16, sizeof digest) == 0;
}

static bool extract_payload(FILE *in, const char *path, EVP_MD_CTX *hash,
                            const struct profile_header *header)
{
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0)
        return false;

    FILE *out = fdopen(fd, "wb");
    if (!out) {
        close(fd);
        unlink(path);
        return false;
    }
    bool valid = copy_payload(in, out, hash, header);
    if (fclose(out) != 0 || !valid) {
        unlink(path);
        return false;
    }
    return true;
}

static int verify_profile(int argc, char **argv, const char *magic, uint32_t limit)
{
    struct stat st;
    struct profile_header header;
    if (argc != 3)
        return 64;

    FILE *in = open_profile(argv[1], &st);
    if (!in)
        return 1;
    if (!verify_header(in, st.st_size, magic, limit, &header)) {
        fclose(in);
        return 1;
    }

    EVP_MD_CTX *hash = EVP_MD_CTX_new();
    bool valid = hash && EVP_DigestInit_ex(hash, EVP_sha256(), NULL) == 1 &&
                 extract_payload(in, argv[2], hash, &header);
    EVP_MD_CTX_free(hash);
    fclose(in);
    if (!valid)
        return 1;
    printf("%" PRIu32 "\n", header.generation);
    return 0;
}

#endif
