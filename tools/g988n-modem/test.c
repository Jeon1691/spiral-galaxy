// SPDX-License-Identifier: GPL-2.0-only
// Synthetic messages only. This test does not open sockets.
#include <assert.h>
#include "wire.h"

#define RESULT 2, 4, 0, 0, 0, 0, 0
#define RESPONSE(msg, len) 2, 1, 0, msg, 0, len, 0, RESULT
#define FEED(q, a, data) consume(q, a, data, sizeof(data))

static void directory_test(void)
{
    struct directory d = {0};
    assert(add_server(&d, 1, 8, 5)); // unrelated service
    assert(add_server(&d, 2, 7, 10));
    assert(add_server(&d, 3, 7, 11));
    assert(add_server(&d, 11, 7, 12));
    assert(!complete(&d));
    struct directory original = d;
    assert(!add_server(&d, 36, 8, 13)); // mixed modems
    assert(!add_server(&d, 36, 7, 12)); // reused endpoint
    d = original;
    assert(add_server(&d, 36, 7, 13));
    assert(complete(&d) && d.count == 5 && d.port[PLATFORM] == d.port[SOFTWARE]);
    assert(!add_server(&d, 2, 7, 14)); // duplicate service
    assert(!add_server(&d, 36, 7, 13));
}

static void request_test(void)
{
    const uint8_t expected[][21] = {
        {0, 1, 0, 0x2d, 0, 0, 0}, {0, 1, 0, 0x24, 0, 0, 0},
        {0, 1, 0, 0x2f, 0, 0, 0},
        {0, 1, 0, 0x22, 0, 14, 0, 1, 4, 0, 0, 0, 0, 0, 16, 4, 0, 43, 0, 0, 0},
        {0, 1, 0, 0x22, 0, 14, 0, 1, 4, 0, 1, 0, 0, 0, 16, 4, 0, 44, 0, 0, 0},
    };
    for (int q = 0; q < QUERY_COUNT; ++q) {
        uint8_t buf[21];
        size_t n = request(q, buf);
        assert(n == (q < PLATFORM ? 7u : 21u));
        assert(!memcmp(buf, expected[q], n));
    }
}

static void status_test(void)
{
    struct answer a = {0};
    uint8_t mode[] = {RESPONSE(0x2d, 11), 1, 1, 0, 3};
    for (size_t n = 0; n < sizeof(mode); ++n)
        assert(consume(MODE, &a, mode, n) == INVALID);
    assert(FEED(MODE, &a, mode) == READY && !strcmp(a.state, "offline"));
    assert(FEED(MODE, &a, mode) == INVALID);
    mode[sizeof(mode) - 1] = 0xff;
    a = (struct answer){0};
    assert(FEED(MODE, &a, mode) == READY && !strcmp(a.state, "unknown"));
    mode[sizeof(mode) - 1] = 0xfe;
    assert(FEED(MODE, &(struct answer){0}, mode) == INVALID);
    mode[sizeof(mode) - 1] = 3;
    mode[1] = 2;
    assert(FEED(MODE, &(struct answer){0}, mode) == INVALID);
    mode[1] = 1;
    mode[10] = 1;
    assert(FEED(MODE, &(struct answer){0}, mode) == INVALID);

    uint8_t missing[] = {RESPONSE(0x2d, 7)};
    uint8_t duplicate[] = {RESPONSE(0x2d, 15), 1, 1, 0, 3, 1, 1, 0, 0};
    uint8_t tail[] = {RESPONSE(0x2d, 12), 1, 1, 0, 3, 0};
    uint8_t overrun[] = {RESPONSE(0x2d, 11), 1, 2, 0, 3};
    assert(FEED(MODE, &(struct answer){0}, missing) == INVALID);
    assert(FEED(MODE, &(struct answer){0}, duplicate) == INVALID);
    assert(FEED(MODE, &(struct answer){0}, tail) == INVALID);
    assert(FEED(MODE, &(struct answer){0}, overrun) == INVALID);

    uint8_t nas[] = {RESPONSE(0x24, 16), 1, 6, 0, 0, 2, 2, 0, 1, 0};
    a = (struct answer){0};
    assert(FEED(REGISTRATION, &a, nas) == READY && !strcmp(a.state, "not-registered"));
    nas[21] = 2; // radio count exceeds payload
    assert(FEED(REGISTRATION, &(struct answer){0}, nas) == INVALID);
    uint8_t uim[] = {RESPONSE(0x2f, 25), 16, 15, 0, 0,0,0,0,0,0,0,0, 1, 2,0,0,0,3,0};
    a = (struct answer){0};
    assert(FEED(SLOT, &a, uim) == READY && !strcmp(a.state, "card-error"));
    uim[sizeof(uim) - 1] = 1; // missing application record
    assert(FEED(SLOT, &(struct answer){0}, uim) == INVALID);
    uint8_t card[] = {RESPONSE(0x2f, 40), 16, 30, 0, 0,0,0,0,0,0,0,0, 1, 1,0,0,0,0,1,
                      0,0,0,0,0,0, 1,'X', 0,0,0,0,0,0,0};
    a = (struct answer){0};
    assert(FEED(SLOT, &a, card) == READY && !strcmp(a.state, "present"));
}

static void pdc_test(void)
{
    uint8_t ack[] = {RESPONSE(0x22, 7)};
    uint8_t tagged[] = {RESPONSE(0x22, 14), 16, 4, 0, 43, 0, 0, 0};
    uint8_t short_ack[] = {RESPONSE(0x22, 12), 16, 2, 0, 43, 0};
    uint8_t ind[] = {4, 0, 0, 0x22, 0, 19, 0, 1, 2, 0, 0, 0,
                     16, 4, 0, 43, 0, 0, 0, 17, 4, 0, 3, 'X', 'Y', 'Z'};
    struct answer a = {0};
    assert(FEED(PLATFORM, &a, ack) == MORE);
    assert(FEED(PLATFORM, &a, ind) == READY && !strcmp(a.state, "active=yes pending=no"));
    assert(FEED(SOFTWARE, &(struct answer){0}, ind) == INVALID);
    a = (struct answer){0};
    assert(FEED(PLATFORM, &a, tagged) == MORE);
    assert(FEED(PLATFORM, &a, ind) == READY);
    assert(FEED(PLATFORM, &(struct answer){0}, short_ack) == INVALID);
    assert(FEED(SOFTWARE, &(struct answer){0}, tagged) == INVALID);
    tagged[sizeof(tagged) - 1] = 1; // high token bytes must also match
    a = (struct answer){0};
    assert(FEED(PLATFORM, &a, ind) == MORE);
    assert(FEED(PLATFORM, &a, tagged) == INVALID && !a.ack);
    a = (struct answer){0};
    ind[15] = 44;
    assert(FEED(SOFTWARE, &a, ind) == MORE);
    assert(FEED(SOFTWARE, &a, ack) == READY);
    a = (struct answer){0};
    assert(FEED(SOFTWARE, &a, ack) == MORE);
    assert(FEED(SOFTWARE, &a, ack) == INVALID);
    ind[22] = 4; // ID length does not fit its TLV
    assert(FEED(SOFTWARE, &(struct answer){0}, ind) == INVALID);
    ind[22] = 3;
    ind[12] = 0x20; // missing token
    assert(FEED(SOFTWARE, &(struct answer){0}, ind) == INVALID);
}

int main(void)
{
    directory_test();
    request_test();
    status_test();
    pdc_test();
}
