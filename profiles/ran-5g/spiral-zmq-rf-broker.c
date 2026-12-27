/* SPDX-License-Identifier: GPL-2.0-only
 *
 * spiral-zmq-rf-broker.c - Lightweight multi-UE ZeroMQ complex<float> RF channel
 * summing broker for OCUDU / srsRAN Project 5G SA gNB + multiple srsUE instances.
 *
 * Replaces heavy GNU Radio Python flowgraphs on ARM64 smartphones (Galaxy S20 Ultra)
 * with a native lockstep C broker supporting:
 *   - Downlink fan-out (gNB TX -> N UEs RX) with per-UE programmable path-loss (dB)
 *   - Uplink coherent complex-float summing (sum of N UEs TX -> gNB RX)
 *   - Dynamic UE join/leave via ZMQ poll timeouts (no deadlock when a UE stops or
 *     is rejected during negative 5G-AKA / unauthorized-slice security tests)
 *
 * Port convention (for --ues N, default N=2):
 *   gNB TX (ZMQ_REP in gNB) -> broker connects REQ to tcp://127.0.0.1:<gnb_tx_port> (2000)
 *   gNB RX (ZMQ_REQ in gNB) -> broker binds    REP on tcp://127.0.0.1:<gnb_rx_port> (2001)
 *   UE k RX (ZMQ_REQ in UE) -> broker binds    REP on tcp://127.0.0.1:<base + k*100>     (2100, 2200, ...)
 *   UE k TX (ZMQ_REP in UE) -> broker connects REQ to tcp://127.0.0.1:<base + k*100 + 1> (2101, 2201, ...)
 */

#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <zmq.h>

#define MAX_UES 8
#define MAX_BLOCK_SAMPLES 65536
#define RING_CAP_SAMPLES 131072
#define DEFAULT_BLOCK_SAMPLES 11520 /* 1 ms @ 11.52 Msps */

struct broker_cfg {
    int num_ues;
    int wait_ues;
    int gnb_tx_port;
    int gnb_rx_port;
    int ue_base_port;
    int ue_port_stride;
    int block_samples;
    float dl_gain[MAX_UES];
    float ul_gain[MAX_UES];
    int unmute_blocks[MAX_UES];
};

static struct broker_cfg g_cfg;
static void *g_ctx = NULL;
static atomic_int g_stop = 0;
static atomic_int g_ue_active[MAX_UES];
static atomic_int g_first_ue_joined = 0;
static atomic_int g_dl_block_samples = DEFAULT_BLOCK_SAMPLES;
static atomic_uint_fast64_t g_dl_blocks = 0;
static atomic_uint_fast64_t g_ul_blocks = 0;

struct cf_ring {
    float data[RING_CAP_SAMPLES * 2];
    size_t head; /* in complex samples */
    size_t len;  /* in complex samples */
};

static void ring_reset(struct cf_ring *r)
{
    r->head = 0;
    r->len = 0;
}

static void ring_push(struct cf_ring *r, const float *src, size_t nsamples)
{
    if (nsamples == 0)
        return;
    if (nsamples > RING_CAP_SAMPLES) {
        src += (nsamples - RING_CAP_SAMPLES) * 2;
        nsamples = RING_CAP_SAMPLES;
        ring_reset(r);
    }
    if (r->len > RING_CAP_SAMPLES)
        ring_reset(r);
    if (r->len + nsamples > RING_CAP_SAMPLES) {
        size_t drop = (r->len + nsamples) - RING_CAP_SAMPLES;
        r->head = (r->head + drop) % RING_CAP_SAMPLES;
        r->len -= drop;
    }
    size_t tail = (r->head + r->len) % RING_CAP_SAMPLES;
    size_t first = RING_CAP_SAMPLES - tail;
    if (first > nsamples)
        first = nsamples;
    for (size_t i = 0; i < first * 2; i++)
        r->data[tail * 2 + i] = src[i];
    if (nsamples > first) {
        size_t rem = (nsamples - first) * 2;
        for (size_t i = 0; i < rem; i++)
            r->data[i] = src[first * 2 + i];
    }
    r->len += nsamples;
}

static void ring_pop_add(struct cf_ring *r, float *dst, size_t nsamples, float gain)
{
    size_t avail = r->len < nsamples ? r->len : nsamples;
    size_t first = RING_CAP_SAMPLES - r->head;
    if (first > avail)
        first = avail;

    const float *p1 = &r->data[r->head * 2];
    for (size_t i = 0; i < first * 2; i++)
        dst[i] += p1[i] * gain;

    if (avail > first) {
        const float *p2 = &r->data[0];
        size_t rem = (avail - first) * 2;
        float *d2 = dst + first * 2;
        for (size_t i = 0; i < rem; i++)
            d2[i] += p2[i] * gain;
    }

    r->head = (r->head + avail) % RING_CAP_SAMPLES;
    r->len -= avail;
}

static void handle_sig(int sig)
{
    (void)sig;
    atomic_store(&g_stop, 1);
}

static void *make_req_sock(const char *endpoint, int rcv_timeout_ms)
{
    void *s = zmq_socket(g_ctx, ZMQ_REQ);
    if (!s)
        return NULL;
    int zero = 0;
    int one = 1;
    zmq_setsockopt(s, ZMQ_LINGER, &zero, sizeof(zero));
    zmq_setsockopt(s, ZMQ_RCVTIMEO, &rcv_timeout_ms, sizeof(rcv_timeout_ms));
    zmq_setsockopt(s, ZMQ_SNDTIMEO, &rcv_timeout_ms, sizeof(rcv_timeout_ms));
    zmq_setsockopt(s, ZMQ_REQ_RELAXED, &one, sizeof(one));
    zmq_setsockopt(s, ZMQ_REQ_CORRELATE, &one, sizeof(one));
    if (zmq_connect(s, endpoint) != 0) {
        zmq_close(s);
        return NULL;
    }
    return s;
}

static void *dl_thread(void *arg)
{
    (void)arg;
    char ep[64];
    snprintf(ep, sizeof(ep), "tcp://127.0.0.1:%d", g_cfg.gnb_tx_port);

    void *gnb_req = make_req_sock(ep, 200);
    if (!gnb_req) {
        fprintf(stderr, "[dl] failed to connect gNB TX %s\n", ep);
        return NULL;
    }

    void *ue_rep[MAX_UES] = {0};
    int ue_has_req[MAX_UES] = {0};
    int ue_miss[MAX_UES] = {0};

    for (int k = 0; k < g_cfg.num_ues; k++) {
        int port = g_cfg.ue_base_port + k * g_cfg.ue_port_stride;
        snprintf(ep, sizeof(ep), "tcp://127.0.0.1:%d", port);
        ue_rep[k] = zmq_socket(g_ctx, ZMQ_REP);
        if (!ue_rep[k]) {
            fprintf(stderr, "[dl] failed to create UE%d RX socket\n", k + 1);
            atomic_store(&g_stop, 1);
            goto cleanup;
        }
        int zero = 0;
        int tmo = 200;
        zmq_setsockopt(ue_rep[k], ZMQ_LINGER, &zero, sizeof(zero));
        zmq_setsockopt(ue_rep[k], ZMQ_SNDTIMEO, &tmo, sizeof(tmo));
        if (zmq_bind(ue_rep[k], ep) != 0) {
            fprintf(stderr, "[dl] failed to bind UE%d RX %s: %s\n", k + 1, ep, zmq_strerror(errno));
            atomic_store(&g_stop, 1);
            goto cleanup;
        }
        fprintf(stderr, "[dl] bound UE%d RX on %s (gain=%.3f)\n", k + 1, ep, g_cfg.dl_gain[k]);
    }

    float *dl_buf = malloc((size_t)MAX_BLOCK_SAMPLES * 2 * sizeof(float));
    float *scaled = malloc((size_t)MAX_BLOCK_SAMPLES * 2 * sizeof(float));
    if (!dl_buf || !scaled) {
        free(dl_buf);
        free(scaled);
        atomic_store(&g_stop, 1);
        goto cleanup;
    }

    uint8_t dummy = 0;
    int logged_dl_size = 0;
    int unmuted_logged[MAX_UES] = {0};
    while (!atomic_load(&g_stop)) {
        /* 1. Poll UE DL sockets until ALL active UEs (and initial wait_ues) have posted REQ */
        int any_ready = 0;
        struct timespec t_start, t_now;
        clock_gettime(CLOCK_MONOTONIC, &t_start);

        for (;;) {
            zmq_pollitem_t items[MAX_UES];
            int map[MAX_UES];
            int nitems = 0;
            int missing_active = 0;
            int ready_count = 0;

            for (int k = 0; k < g_cfg.num_ues; k++) {
                if (ue_has_req[k]) {
                    any_ready = 1;
                    ready_count++;
                    continue;
                }
                items[nitems].socket = ue_rep[k];
                items[nitems].fd = 0;
                items[nitems].events = ZMQ_POLLIN;
                items[nitems].revents = 0;
                map[nitems] = k;
                nitems++;
                if (atomic_load(&g_ue_active[k]))
                    missing_active++;
            }
            if (!atomic_load(&g_first_ue_joined) && ready_count >= g_cfg.wait_ues)
                atomic_store(&g_first_ue_joined, 1);
            if (nitems == 0)
                break;

            clock_gettime(CLOCK_MONOTONIC, &t_now);
            long elapsed_ms = (t_now.tv_sec - t_start.tv_sec) * 1000L +
                              (t_now.tv_nsec - t_start.tv_nsec) / 1000000L;

            long wait_ms;
            if (!atomic_load(&g_first_ue_joined)) {
                wait_ms = 100;
            } else if (missing_active > 0) {
                wait_ms = 250 - elapsed_ms;
                if (wait_ms <= 0)
                    break;
            } else {
                wait_ms = 0;
            }

            int rc = zmq_poll(items, nitems, wait_ms);
            if (rc > 0) {
                for (int i = 0; i < nitems; i++) {
                    if (items[i].revents & ZMQ_POLLIN) {
                        uint8_t req_byte[16];
                        int k = map[i];
                        if (zmq_recv(ue_rep[k], req_byte, sizeof(req_byte), ZMQ_DONTWAIT) >= 0) {
                            ue_has_req[k] = 1;
                            ue_miss[k] = 0;
                            ready_count++;
                            if (!atomic_load(&g_ue_active[k])) {
                                atomic_store(&g_ue_active[k], 1);
                                fprintf(stderr, "[dl] UE%d joined active RF channel\n", k + 1);
                            }
                            any_ready = 1;
                        }
                    }
                }
            }
            if (!atomic_load(&g_first_ue_joined)) {
                if (ready_count >= g_cfg.wait_ues) {
                    atomic_store(&g_first_ue_joined, 1);
                    fprintf(stderr, "[dl] lockstep barrier reached (%d/%d UEs ready)\n",
                            ready_count, g_cfg.wait_ues);
                } else {
                    break;
                }
            }
            if (missing_active == 0)
                break;
            if (rc <= 0 && missing_active > 0)
                break;
        }

        if (!atomic_load(&g_first_ue_joined))
            continue;

        /* Mark UEs inactive if they missed 2 consecutive 250ms windows (clean exit / reject) */
        for (int k = 0; k < g_cfg.num_ues; k++) {
            if (!ue_has_req[k] && atomic_load(&g_ue_active[k])) {
                if (++ue_miss[k] >= 2) {
                    atomic_store(&g_ue_active[k], 0);
                    fprintf(stderr, "[dl] UE%d left active RF channel (timeout)\n", k + 1);
                }
            }
        }

        /* 2. Pull DL IQ block from gNB TX in strict lockstep with active UEs */
        if (zmq_send(gnb_req, &dummy, 1, 0) < 0)
            continue;
        int nbytes = zmq_recv(gnb_req, dl_buf, (size_t)MAX_BLOCK_SAMPLES * 2 * sizeof(float), 0);
        if (nbytes <= 0)
            continue;

        size_t nfloats = (size_t)nbytes / sizeof(float);
        int nsamples = (int)(nfloats / 2);
        if (!logged_dl_size && nsamples > 0) {
            logged_dl_size = 1;
            atomic_store(&g_dl_block_samples, nsamples);
            fprintf(stderr, "[dl] locked gNB DL chunk = %d samples (%d bytes)\n", nsamples, nbytes);
        }
        uint64_t cur_blk = atomic_fetch_add(&g_dl_blocks, 1);

        /* 3. Fan out DL IQ samples to every UE that requested a block (with optional unmute gate) */
        if (!any_ready)
            continue;

        for (int k = 0; k < g_cfg.num_ues; k++) {
            if (!ue_has_req[k])
                continue;
            float g = g_cfg.dl_gain[k];
            if (g_cfg.unmute_blocks[k] > 0 && cur_blk < (uint64_t)g_cfg.unmute_blocks[k]) {
                memset(scaled, 0, (size_t)nbytes);
                zmq_send(ue_rep[k], scaled, (size_t)nbytes, 0);
            } else {
                if (g_cfg.unmute_blocks[k] > 0 && !unmuted_logged[k]) {
                    unmuted_logged[k] = 1;
                    fprintf(stderr, "[dl] UE%d entered cell coverage at block %llu (gain=%.3f)\n",
                            k + 1, (unsigned long long)cur_blk, g);
                }
                if (fabsf(g - 1.0f) < 1e-6f) {
                    zmq_send(ue_rep[k], dl_buf, (size_t)nbytes, 0);
                } else {
                    for (size_t i = 0; i < nfloats; i++)
                        scaled[i] = dl_buf[i] * g;
                    zmq_send(ue_rep[k], scaled, (size_t)nbytes, 0);
                }
            }
            ue_has_req[k] = 0;
        }
    }

    free(dl_buf);
    free(scaled);
cleanup:
    for (int k = 0; k < g_cfg.num_ues; k++) {
        if (ue_rep[k])
            zmq_close(ue_rep[k]);
    }
    zmq_close(gnb_req);
    return NULL;
}

static void *ul_thread(void *arg)
{
    (void)arg;
    char ep[64];
    snprintf(ep, sizeof(ep), "tcp://127.0.0.1:%d", g_cfg.gnb_rx_port);

    void *gnb_rep = zmq_socket(g_ctx, ZMQ_REP);
    if (!gnb_rep) {
        fprintf(stderr, "[ul] failed to create gNB RX socket\n");
        atomic_store(&g_stop, 1);
        return NULL;
    }
    int zero = 0;
    int tmo = 200;
    zmq_setsockopt(gnb_rep, ZMQ_LINGER, &zero, sizeof(zero));
    zmq_setsockopt(gnb_rep, ZMQ_RCVTIMEO, &tmo, sizeof(tmo));
    zmq_setsockopt(gnb_rep, ZMQ_SNDTIMEO, &tmo, sizeof(tmo));
    if (zmq_bind(gnb_rep, ep) != 0) {
        fprintf(stderr, "[ul] failed to bind gNB RX %s: %s\n", ep, zmq_strerror(errno));
        atomic_store(&g_stop, 1);
        zmq_close(gnb_rep);
        return NULL;
    }
    fprintf(stderr, "[ul] bound gNB RX on %s (block=%d samples)\n", ep, g_cfg.block_samples);

    void *ue_req[MAX_UES] = {0};
    struct cf_ring *rings = calloc((size_t)g_cfg.num_ues, sizeof(struct cf_ring));
    float *rx_tmp = malloc((size_t)MAX_BLOCK_SAMPLES * 2 * sizeof(float));
    float *ul_sum = malloc((size_t)MAX_BLOCK_SAMPLES * 2 * sizeof(float));
    if (!rings || !rx_tmp || !ul_sum) {
        free(rings);
        free(rx_tmp);
        free(ul_sum);
        zmq_close(gnb_rep);
        atomic_store(&g_stop, 1);
        return NULL;
    }

    uint8_t dummy = 0;
    uint8_t req_byte[16];
    int logged_ul_size[MAX_UES] = {0};

    /* Wait until first UE joins DL so gNB RX starts sample-aligned at t=0 */
    struct timespec wait_ts = { .tv_sec = 0, .tv_nsec = 5000000L };
    while (!atomic_load(&g_stop) && !atomic_load(&g_first_ue_joined))
        nanosleep(&wait_ts, NULL);

    while (!atomic_load(&g_stop)) {
        int r = zmq_recv(gnb_rep, req_byte, sizeof(req_byte), 0);
        if (r < 0)
            continue;

        size_t blk = (size_t)atomic_load(&g_dl_block_samples);
        if (blk < 64 || blk > (size_t)MAX_BLOCK_SAMPLES)
            blk = (size_t)g_cfg.block_samples;
        size_t blk_bytes = blk * 2 * sizeof(float);
        memset(ul_sum, 0, blk_bytes);

        for (int k = 0; k < g_cfg.num_ues; k++) {
            if (!atomic_load(&g_ue_active[k])) {
                if (ue_req[k]) {
                    zmq_close(ue_req[k]);
                    ue_req[k] = NULL;
                    ring_reset(&rings[k]);
                    logged_ul_size[k] = 0;
                }
                continue;
            }

            if (!ue_req[k]) {
                int port = g_cfg.ue_base_port + k * g_cfg.ue_port_stride + 1;
                snprintf(ep, sizeof(ep), "tcp://127.0.0.1:%d", port);
                /* Use generous 1500ms timeout so srsUE never drops UL samples during cell search */
                ue_req[k] = make_req_sock(ep, 1500);
                if (!ue_req[k])
                    continue;
                ring_reset(&rings[k]);
                fprintf(stderr, "[ul] connected UE%d TX %s (gain=%.3f)\n", k + 1, ep, g_cfg.ul_gain[k]);
            }

            int pulls = 0;
            while (rings[k].len < blk && pulls < 16 && !atomic_load(&g_stop)) {
                pulls++;
                if (zmq_send(ue_req[k], &dummy, 1, 0) < 0)
                    break;
                int nb = zmq_recv(ue_req[k], rx_tmp, (size_t)MAX_BLOCK_SAMPLES * 2 * sizeof(float), 0);
                if (nb <= 0) {
                    zmq_close(ue_req[k]);
                    ue_req[k] = NULL;
                    ring_reset(&rings[k]);
                    logged_ul_size[k] = 0;
                    break;
                }
                size_t ns = (size_t)nb / (2 * sizeof(float));
                if (!logged_ul_size[k] && ns > 0) {
                    logged_ul_size[k] = 1;
                    fprintf(stderr, "[ul] UE%d TX chunk = %zu samples (%d bytes)\n", k + 1, ns, nb);
                }
                if (ns > 0)
                    ring_push(&rings[k], rx_tmp, ns);
            }

            if (rings[k].len > 0)
                ring_pop_add(&rings[k], ul_sum, blk, g_cfg.ul_gain[k]);
        }

        zmq_send(gnb_rep, ul_sum, blk_bytes, 0);
        atomic_fetch_add(&g_ul_blocks, 1);
    }

    for (int k = 0; k < g_cfg.num_ues; k++) {
        if (ue_req[k])
            zmq_close(ue_req[k]);
    }
    free(rings);
    free(rx_tmp);
    free(ul_sum);
    zmq_close(gnb_rep);
    return NULL;
}

static int parse_int_arg(const char *s, int *out)
{
    char *end = NULL;
    errno = 0;
    long v = strtol(s, &end, 10);
    if (errno != 0 || !end || end == s || *end != '\0' || v < -2147483647L || v > 2147483647L)
        return -1;
    *out = (int)v;
    return 0;
}

static void parse_gains(const char *arg, float *dst, int n)
{
    char buf[256];
    snprintf(buf, sizeof(buf), "%s", arg);
    char *saveptr = NULL;
    char *tok = strtok_r(buf, ",", &saveptr);
    int idx = 0;
    while (tok && idx < n) {
        char *end = NULL;
        errno = 0;
        double db = strtod(tok, &end);
        if (errno == 0 && end && end != tok && *end == '\0' && isfinite(db) && db >= -120.0 && db <= 20.0)
            dst[idx] = (float)pow(10.0, db / 20.0);
        idx++;
        tok = strtok_r(NULL, ",", &saveptr);
    }
}

static void parse_int_list(const char *arg, int *dst, int n)
{
    char buf[256];
    snprintf(buf, sizeof(buf), "%s", arg);
    char *saveptr = NULL;
    char *tok = strtok_r(buf, ",", &saveptr);
    int idx = 0;
    while (tok && idx < n) {
        int val = 0;
        if (parse_int_arg(tok, &val) == 0 && val >= 0)
            dst[idx] = val;
        idx++;
        tok = strtok_r(NULL, ",", &saveptr);
    }
}

static void usage(const char *prog)
{
    fprintf(stderr,
            "Usage: %s [options]\n"
            "  --ues N               Number of UE slots (1..%d, default 2)\n"
            "  --wait-ues N          Wait for N UEs before starting gNB lockstep (default 1)\n"
            "  --gnb-tx PORT         gNB TX ZMQ_REP port (default 2000)\n"
            "  --gnb-rx PORT         gNB RX ZMQ_REQ port (default 2001)\n"
            "  --ue-base PORT        First UE RX port (default 2100; TX=base+1, next UE=+stride)\n"
            "  --ue-stride N         Port stride between UEs (default 100)\n"
            "  --block SAMPLES       UL complex-float block size (default %d)\n"
            "  --gain-db LIST        Comma-separated per-UE path-loss gain in dB (e.g. 0,-6)\n"
            "  --unmute-blocks LIST  Per-UE DL unmute block delay (e.g. 0,100 to stagger RACH)\n",
            prog, MAX_UES, DEFAULT_BLOCK_SAMPLES);
}

int main(int argc, char **argv)
{
    g_cfg.num_ues = 2;
    g_cfg.wait_ues = 1;
    g_cfg.gnb_tx_port = 2000;
    g_cfg.gnb_rx_port = 2001;
    g_cfg.ue_base_port = 2100;
    g_cfg.ue_port_stride = 100;
    g_cfg.block_samples = DEFAULT_BLOCK_SAMPLES;
    for (int k = 0; k < MAX_UES; k++) {
        g_cfg.dl_gain[k] = 1.0f;
        g_cfg.ul_gain[k] = 1.0f;
        g_cfg.unmute_blocks[k] = 0;
        atomic_init(&g_ue_active[k], 0);
    }

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--ues") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.num_ues) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--wait-ues") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.wait_ues) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--gnb-tx") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.gnb_tx_port) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--gnb-rx") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.gnb_rx_port) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--ue-base") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.ue_base_port) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--ue-stride") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.ue_port_stride) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--block") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &g_cfg.block_samples) != 0)
                return 2;
        } else if (!strcmp(argv[i], "--gain-db") && i + 1 < argc) {
            const char *garg = argv[++i];
            parse_gains(garg, g_cfg.dl_gain, MAX_UES);
            parse_gains(garg, g_cfg.ul_gain, MAX_UES);
        } else if (!strcmp(argv[i], "--unmute-blocks") && i + 1 < argc) {
            parse_int_list(argv[++i], g_cfg.unmute_blocks, MAX_UES);
        } else if (!strcmp(argv[i], "-h") || !strcmp(argv[i], "--help")) {
            usage(argv[0]);
            return 0;
        } else {
            fprintf(stderr, "Unknown argument: %s\n", argv[i]);
            usage(argv[0]);
            return 2;
        }
    }

    if (g_cfg.wait_ues < 1)
        g_cfg.wait_ues = 1;
    if (g_cfg.wait_ues > g_cfg.num_ues)
        g_cfg.wait_ues = g_cfg.num_ues;

    if (g_cfg.num_ues < 1 || g_cfg.num_ues > MAX_UES ||
        g_cfg.block_samples < 64 || g_cfg.block_samples > MAX_BLOCK_SAMPLES) {
        fprintf(stderr, "Invalid broker parameters\n");
        return 2;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = handle_sig;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    g_ctx = zmq_ctx_new();
    if (!g_ctx) {
        fprintf(stderr, "zmq_ctx_new failed\n");
        return 1;
    }

    fprintf(stderr, "SPIRAL_ZMQ_BROKER_START ues=%d gnb=%d/%d ue_base=%d stride=%d block=%d\n",
            g_cfg.num_ues, g_cfg.gnb_tx_port, g_cfg.gnb_rx_port,
            g_cfg.ue_base_port, g_cfg.ue_port_stride, g_cfg.block_samples);

    pthread_t t_dl, t_ul;
    if (pthread_create(&t_dl, NULL, dl_thread, NULL) != 0 ||
        pthread_create(&t_ul, NULL, ul_thread, NULL) != 0) {
        fprintf(stderr, "pthread_create failed\n");
        atomic_store(&g_stop, 1);
        zmq_ctx_term(g_ctx);
        return 1;
    }

    struct timespec sleep_ts = { .tv_sec = 0, .tv_nsec = 100000000L };
    while (!atomic_load(&g_stop))
        nanosleep(&sleep_ts, NULL);

    pthread_join(t_dl, NULL);
    pthread_join(t_ul, NULL);
    zmq_ctx_term(g_ctx);
    fprintf(stderr, "SPIRAL_ZMQ_BROKER_STOP dl_blocks=%llu ul_blocks=%llu\n",
            (unsigned long long)atomic_load(&g_dl_blocks),
            (unsigned long long)atomic_load(&g_ul_blocks));
    return 0;
}
