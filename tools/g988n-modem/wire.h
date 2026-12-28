// SPDX-License-Identifier: GPL-2.0-only
// Socket-independent QRTR service selection and QMI status messages.
#ifndef G988N_WIRE_H
#define G988N_WIRE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum query { MODE, REGISTRATION, SLOT, PLATFORM, SOFTWARE, QUERY_COUNT };
static const struct {
    const char *label;
    uint8_t service;
    uint8_t message;
} queries[] = {
    [MODE]         = {"DMS mode",         2, 0x2d},
    [REGISTRATION] = {"NAS registration", 3, 0x24},
    [SLOT]         = {"UIM first slot",  11, 0x2f},
    [PLATFORM]     = {"PDC platform",    36, 0x22},
    [SOFTWARE]     = {"PDC software",    36, 0x22},
};

struct directory {
    unsigned count;
    uint32_t node;
    uint32_t port[QUERY_COUNT];
};

// Reject ambiguous or split routes before sending anything to a remote node.
static bool add_server(struct directory *d, uint32_t service, uint32_t node, uint32_t port)
{
    if (!service || node == UINT32_MAX || !port || port >= UINT32_MAX - 1)
        return false;
    d->count++;
    for (int i = 0; i < QUERY_COUNT; ++i) {
        if (service != queries[i].service)
            continue;
        if (d->port[i])
            return false;
        for (int j = 0; j < QUERY_COUNT; ++j)
            if (d->port[j] && (d->node != node ||
                (d->port[j] == port && queries[j].service != service)))
                return false;
        d->node = node;
        d->port[i] = port;
    }
    return true;
}

static bool complete(const struct directory *d)
{
    for (int i = 0; i < QUERY_COUNT; ++i)
        if (!d->port[i])
            return false;
    return true;
}

// One fresh socket per query. PDC Get Selected Config echoes a separate token.
static size_t request(enum query q, uint8_t out[21])
{
    const uint8_t get[] = {0, 1, 0, queries[q].message, 0, 0, 0};
    memcpy(out, get, sizeof(get));
    if (q < PLATFORM)
        return sizeof(get);
    const uint8_t params[] = {1, 4, 0, q - PLATFORM, 0, 0, 0,
                              0x10, 4, 0, 43 + q - PLATFORM, 0, 0, 0};
    out[5] = sizeof(params);
    memcpy(out + sizeof(get), params, sizeof(params));
    return sizeof(get) + sizeof(params);
}

static unsigned word(const uint8_t *p)
{
    return p[0] | (unsigned)p[1] << 8;
}

struct tlv {
    const uint8_t *data;
    size_t len;
};

static bool fields(const uint8_t *p, size_t n, struct tlv t[256])
{
    while (n) {
        if (n < 3)
            return false;
        unsigned tag = p[0];
        unsigned len = word(p + 1);
        if (len > n - 3 || t[tag].data)
            return false;
        t[tag] = (struct tlv){p + 3, len};
        n -= 3 + len;
        p += 3 + len;
    }
    return true;
}

// Validate the card/application records without retaining application IDs.
static bool cards(struct tlv t)
{
    if (t.len < 9 || !t.data[8])
        return false;
    size_t pos = 9;
    for (unsigned i = 0; i < t.data[8]; ++i) {
        if (t.len - pos < 6 || t.data[pos] > 2)
            return false;
        unsigned apps = t.data[pos + 5];
        pos += 6;
        while (apps--) {
            if (t.len - pos < 14 || t.data[pos + 6] > t.len - pos - 14)
                return false;
            pos += 14 + t.data[pos + 6];
        }
    }
    return pos == t.len;
}

struct answer {
    bool ack;
    const char *state; // Only pointers to fixed, public labels.
};

enum progress { INVALID, MORE, READY };

static bool token_matches(enum query q, struct tlv token)
{
    return token.len == 4 && word(token.data) == 43u + q - PLATFORM &&
           word(token.data + 2) == 0;
}

static enum progress selected(enum query q, struct answer *a, const struct tlv t[256])
{
    static const char *const flags[] = {
        "active=no pending=no", "active=yes pending=no",
        "active=no pending=yes", "active=yes pending=yes"
    };
    if (a->state || t[1].len != 2 || word(t[1].data) ||
        !token_matches(q, t[16]))
        return INVALID;
    for (int i = 17; i <= 18; ++i)
        if (t[i].data && (t[i].len < 2 || t[i].data[0] != t[i].len - 1))
            return INVALID;
    a->state = flags[(t[17].data ? 1 : 0) | (t[18].data ? 2 : 0)];
    return a->ack ? READY : MORE;
}

static enum progress consume(enum query q, struct answer *a, const uint8_t *buf, size_t n)
{
    static const char *const modes[] = {
        "online", "low-power", "factory", "offline", "reset", "shutdown",
        "persistent-low-power", "mode-only-low-power"
    };
    static const char *const registration[] = {
        "not-registered", "registered", "searching", "denied", "unknown"
    };
    static const char *const card[] = {"absent", "present", "card-error"};
    struct tlv t[256] = {0};

    if (n < 7 || word(buf + 3) != queries[q].message || word(buf + 5) != n - 7 ||
        !fields(buf + 7, n - 7, t))
        return INVALID;
    if (q >= PLATFORM && buf[0] == 4)
        return selected(q, a, t);
    if (buf[0] != 2 || word(buf + 1) != 1 || a->ack || t[2].len != 4 ||
        word(t[2].data) || word(t[2].data + 2))
        return INVALID;
    // A PDC acknowledgement may omit the token. An indication may not.
    if (q >= PLATFORM && t[16].data && !token_matches(q, t[16]))
        return INVALID;
    a->ack = true;
    if (q >= PLATFORM)
        return a->state ? READY : MORE;

    const uint8_t *v = t[1].data;
    if (q == MODE && t[1].len == 1 && v[0] < sizeof(modes) / sizeof(modes[0]))
        a->state = modes[v[0]];
    else if (q == MODE && t[1].len == 1 && v[0] == 0xff)
        a->state = "unknown";
    else if (q == REGISTRATION && t[1].len >= 5 && t[1].len == 5u + v[4] &&
             v[0] < sizeof(registration) / sizeof(registration[0]))
        a->state = registration[v[0]];
    else if (q == SLOT && cards(t[16]))
        a->state = card[t[16].data[9]];
    else
        return INVALID;
    return READY;
}
#endif
