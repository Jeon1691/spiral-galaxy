// SPDX-License-Identifier: GPL-2.0-only
/*
 * spiral-drm-ui: Minimal, zero-dependency DRM/KMS console & status dashboard
 * for SpiralGalaxy native Debian ARM64 devices (e.g., Pixel 10 vs_drm / simpledrm).
 *
 * Uses double-buffered DRM dumb buffers with an initial SETCRTC followed by
 * PAGE_FLIP (DRM_MODE_PAGE_FLIP_EVENT + poll) so command-mode MIPI-DSI OLED
 * panels flush every update reliably without Android userland.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/klog.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

#include <drm/drm.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_mode.h>

#include "font8x16.h"

struct dumb_fb {
    uint32_t handle;
    uint32_t fb_id;
    uint32_t pitch;
    uint64_t size;
    uint32_t *map;
};

struct spiral_drm {
    int fd;
    uint32_t conn_id;
    uint32_t crtc_id;
    uint32_t width;
    uint32_t height;
    uint32_t format;
    bool bgr_order;
    struct drm_mode_modeinfo mode;
    struct dumb_fb fbs[2];
    int cur;
    bool initialized;
};

static volatile sig_atomic_t g_stop = 0;
static FILE *g_log = NULL;

static void on_sig(int sig) {
    (void)sig;
    g_stop = 1;
}

static void log_msg(const char *fmt, ...) {
    if (!g_log) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_log, fmt, ap);
    fprintf(g_log, "\n");
    fflush(g_log);
    va_end(ap);
}

static int xioctl(int fd, unsigned long req, void *arg) {
    int r;
    do {
        r = ioctl(fd, req, arg);
    } while (r == -1 && errno == EINTR);
    return r;
}

static uint32_t pack_rgb(const struct spiral_drm *ctx, uint8_t r, uint8_t g, uint8_t b) {
    if (ctx->bgr_order) {
        return 0xff000000u | ((uint32_t)b << 16) | ((uint32_t)g << 8) | (uint32_t)r;
    }
    return 0xff000000u | ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
}

static uint32_t hex_color(const struct spiral_drm *ctx, uint32_t rgb) {
    return pack_rgb(ctx, (rgb >> 16) & 0xff, (rgb >> 8) & 0xff, rgb & 0xff);
}

static void fill_rect(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                      int x, int y, int w, int h, uint32_t col) {
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > (int)ctx->width) w = (int)ctx->width - x;
    if (y + h > (int)ctx->height) h = (int)ctx->height - y;
    if (w <= 0 || h <= 0) return;
    for (int row = y; row < y + h; row++) {
        uint32_t *dst = buf + (size_t)row * pitch_px + x;
        for (int i = 0; i < w; i++) dst[i] = col;
    }
}

static void draw_glyph(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                       int x, int y, int scale, unsigned char ch, uint32_t fg) {
    if (ch >= 128) ch = '?';
    const unsigned char *glyph = font8x16_ascii[ch];
    for (int gy = 0; gy < 16; gy++) {
        unsigned char bits = glyph[gy];
        if (!bits) continue;
        for (int gx = 0; gx < 8; gx++) {
            if (bits & (0x80u >> gx)) {
                int px = x + gx * scale;
                int py = y + gy * scale;
                for (int sy = 0; sy < scale; sy++) {
                    int ry = py + sy;
                    if (ry < 0 || ry >= (int)ctx->height) continue;
                    uint32_t *row = buf + (size_t)ry * pitch_px;
                    for (int sx = 0; sx < scale; sx++) {
                        int rx = px + sx;
                        if (rx >= 0 && rx < (int)ctx->width) row[rx] = fg;
                    }
                }
            }
        }
    }
}

static void draw_text(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                      int x, int y, int scale, int max_chars, const char *s, uint32_t fg) {
    int adv = 8 * scale;
    for (int i = 0; s[i] && i < max_chars; i++) {
        if (x + adv > (int)ctx->width) break;
        draw_glyph(ctx, buf, pitch_px, x, y, scale, (unsigned char)s[i], fg);
        x += adv;
    }
}

static bool read_first_line(const char *path, char *out, size_t cap) {
    out[0] = '\0';
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    ssize_t n = read(fd, out, cap - 1);
    close(fd);
    if (n <= 0) return false;
    out[n] = '\0';
    for (ssize_t i = 0; i < n; i++) {
        if (out[i] == '\n' || out[i] == '\r' || out[i] == '\0') {
            out[i] = '\0';
            break;
        }
    }
    return out[0] != '\0';
}

static void ensure_backlight(void) {
    const char *roots[] = { "/run/spiral-usb-control/sys/class/backlight", "/sys/class/backlight" };
    for (size_t r = 0; r < 2; r++) {
        DIR *d = opendir(roots[r]);
        if (!d) continue;
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (de->d_name[0] == '.') continue;
            char max_p[512], cur_p[512], max_s[64], cur_s[64];
            snprintf(max_p, sizeof(max_p), "%s/%s/max_brightness", roots[r], de->d_name);
            snprintf(cur_p, sizeof(cur_p), "%s/%s/brightness", roots[r], de->d_name);
            if (!read_first_line(max_p, max_s, sizeof(max_s))) continue;
            long max_v = strtol(max_s, NULL, 10);
            long cur_v = 0;
            if (read_first_line(cur_p, cur_s, sizeof(cur_s)))
                cur_v = strtol(cur_s, NULL, 10);
            if (max_v > 0 && cur_v <= max_v / 10) {
                long target = (max_v * 45) / 100;
                if (target < 1) target = 1;
                int fd = open(cur_p, O_WRONLY | O_CLOEXEC);
                if (fd >= 0) {
                    char buf[32];
                    int len = snprintf(buf, sizeof(buf), "%ld\n", target);
                    ssize_t w = write(fd, buf, (size_t)len);
                    (void)w;
                    close(fd);
                    log_msg("BACKLIGHT %s: %ld -> %ld (max=%ld)", de->d_name, cur_v, target, max_v);
                }
            }
        }
        closedir(d);
        return;
    }
}

static bool create_dumb_fb(struct spiral_drm *ctx, struct dumb_fb *fb) {
    struct drm_mode_create_dumb creq;
    memset(&creq, 0, sizeof(creq));
    creq.width = ctx->width;
    creq.height = ctx->height;
    creq.bpp = 32;
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_CREATE_DUMB, &creq) < 0) {
        log_msg("CREATE_DUMB failed: %s", strerror(errno));
        return false;
    }
    fb->handle = creq.handle;
    fb->pitch = creq.pitch;
    fb->size = creq.size;

    const uint32_t fmts[] = {
        DRM_FORMAT_XRGB8888,
        DRM_FORMAT_ARGB8888,
        DRM_FORMAT_XBGR8888,
        DRM_FORMAT_ABGR8888,
    };
    bool ok = false;
    for (size_t i = 0; i < sizeof(fmts) / sizeof(fmts[0]); i++) {
        struct drm_mode_fb_cmd2 fcmd;
        memset(&fcmd, 0, sizeof(fcmd));
        fcmd.width = ctx->width;
        fcmd.height = ctx->height;
        fcmd.pixel_format = fmts[i];
        fcmd.handles[0] = fb->handle;
        fcmd.pitches[0] = fb->pitch;
        if (xioctl(ctx->fd, DRM_IOCTL_MODE_ADDFB2, &fcmd) == 0) {
            fb->fb_id = fcmd.fb_id;
            ctx->format = fmts[i];
            ctx->bgr_order = (fmts[i] == DRM_FORMAT_XBGR8888 || fmts[i] == DRM_FORMAT_ABGR8888);
            ok = true;
            break;
        }
    }
    if (!ok) {
        struct drm_mode_fb_cmd legacy;
        memset(&legacy, 0, sizeof(legacy));
        legacy.width = ctx->width;
        legacy.height = ctx->height;
        legacy.pitch = fb->pitch;
        legacy.bpp = 32;
        legacy.depth = 24;
        legacy.handle = fb->handle;
        if (xioctl(ctx->fd, DRM_IOCTL_MODE_ADDFB, &legacy) == 0) {
            fb->fb_id = legacy.fb_id;
            ctx->format = DRM_FORMAT_XRGB8888;
            ctx->bgr_order = false;
            ok = true;
        } else {
            log_msg("ADDFB2/ADDFB failed: %s", strerror(errno));
            return false;
        }
    }

    struct drm_mode_map_dumb mreq;
    memset(&mreq, 0, sizeof(mreq));
    mreq.handle = fb->handle;
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_MAP_DUMB, &mreq) < 0) {
        log_msg("MAP_DUMB failed: %s", strerror(errno));
        return false;
    }
    void *ptr = mmap(NULL, (size_t)fb->size, PROT_READ | PROT_WRITE, MAP_SHARED, ctx->fd, (off_t)mreq.offset);
    if (ptr == MAP_FAILED) {
        log_msg("mmap failed: %s", strerror(errno));
        return false;
    }
    fb->map = (uint32_t *)ptr;
    return true;
}

static bool drm_init(struct spiral_drm *ctx) {
    memset(ctx, 0, sizeof(*ctx));
    ctx->fd = -1;

    for (int i = 0; i < 60 && !g_stop; i++) {
        ctx->fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
        if (ctx->fd >= 0) break;
        usleep(500000);
    }
    if (ctx->fd < 0) {
        log_msg("OPEN /dev/dri/card0 failed: %s", strerror(errno));
        return false;
    }
    (void)xioctl(ctx->fd, DRM_IOCTL_SET_MASTER, NULL);

    struct drm_mode_card_res res;
    memset(&res, 0, sizeof(res));
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) {
        log_msg("GETRESOURCES(1) failed: %s", strerror(errno));
        return false;
    }
    uint32_t fbs[32] = {0}, crtcs[32] = {0}, conns[32] = {0}, encs[32] = {0};
    if (res.count_fbs > 32) res.count_fbs = 32;
    if (res.count_crtcs > 32) res.count_crtcs = 32;
    if (res.count_connectors > 32) res.count_connectors = 32;
    if (res.count_encoders > 32) res.count_encoders = 32;
    res.fb_id_ptr = (uint64_t)(uintptr_t)fbs;
    res.crtc_id_ptr = (uint64_t)(uintptr_t)crtcs;
    res.connector_id_ptr = (uint64_t)(uintptr_t)conns;
    res.encoder_id_ptr = (uint64_t)(uintptr_t)encs;
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) {
        log_msg("GETRESOURCES(2) failed: %s", strerror(errno));
        return false;
    }
    log_msg("DRM_RES conns=%u crtcs=%u encs=%u", res.count_connectors, res.count_crtcs, res.count_encoders);

    bool found = false;
    for (uint32_t i = 0; i < res.count_connectors; i++) {
        struct drm_mode_get_connector conn;
        memset(&conn, 0, sizeof(conn));
        conn.connector_id = conns[i];
        if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0) continue;
        if (conn.connection != 1 || conn.count_modes == 0) continue; /* 1 = DRM_MODE_CONNECTED */

        struct drm_mode_modeinfo modes[64];
        uint32_t c_encs[16];
        uint32_t props[64];
        uint64_t prop_vals[64];
        uint32_t n_modes = conn.count_modes < 64 ? conn.count_modes : 64;
        uint32_t n_encs = conn.count_encoders < 16 ? conn.count_encoders : 16;
        uint32_t n_props = conn.count_props < 64 ? conn.count_props : 64;
        conn.count_modes = n_modes;
        conn.count_encoders = n_encs;
        conn.count_props = n_props;
        conn.modes_ptr = (uint64_t)(uintptr_t)modes;
        conn.encoders_ptr = (uint64_t)(uintptr_t)c_encs;
        conn.props_ptr = (uint64_t)(uintptr_t)props;
        conn.prop_values_ptr = (uint64_t)(uintptr_t)prop_vals;
        if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0) continue;

        /* Pick preferred mode or first mode */
        struct drm_mode_modeinfo chosen = modes[0];
        for (uint32_t m = 0; m < conn.count_modes; m++) {
            if (modes[m].type & DRM_MODE_TYPE_PREFERRED) {
                chosen = modes[m];
                break;
            }
        }

        uint32_t crtc_id = 0;
        if (conn.encoder_id) {
            struct drm_mode_get_encoder enc;
            memset(&enc, 0, sizeof(enc));
            enc.encoder_id = conn.encoder_id;
            if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETENCODER, &enc) == 0) {
                crtc_id = enc.crtc_id;
                if (!crtc_id) {
                    for (uint32_t c = 0; c < res.count_crtcs; c++) {
                        if (enc.possible_crtcs & (1u << c)) { crtc_id = crtcs[c]; break; }
                    }
                }
            }
        }
        if (!crtc_id) {
            for (uint32_t e = 0; e < conn.count_encoders && !crtc_id; e++) {
                struct drm_mode_get_encoder enc;
                memset(&enc, 0, sizeof(enc));
                enc.encoder_id = c_encs[e];
                if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETENCODER, &enc) == 0) {
                    for (uint32_t c = 0; c < res.count_crtcs; c++) {
                        if (enc.possible_crtcs & (1u << c)) { crtc_id = crtcs[c]; break; }
                    }
                }
            }
        }
        if (!crtc_id && res.count_crtcs > 0) crtc_id = crtcs[0];
        if (!crtc_id) continue;

        ctx->conn_id = conn.connector_id;
        ctx->crtc_id = crtc_id;
        ctx->mode = chosen;
        ctx->width = chosen.hdisplay;
        ctx->height = chosen.vdisplay;
        found = true;
        log_msg("DRM_CONN id=%u type=%u crtc=%u mode=%ux%u@%u",
                ctx->conn_id, conn.connector_type, ctx->crtc_id,
                ctx->width, ctx->height, chosen.vrefresh);
        /* Prefer DSI internal display (type 16) */
        if (conn.connector_type == DRM_MODE_CONNECTOR_DSI) break;
    }

    if (!found) {
        log_msg("NO connected DRM connector found");
        return false;
    }

    if (!create_dumb_fb(ctx, &ctx->fbs[0]) || !create_dumb_fb(ctx, &ctx->fbs[1])) {
        return false;
    }
    log_msg("DRM_UI_READY %ux%u pitch=%u fmt=0x%08x fb0=%u fb1=%u",
            ctx->width, ctx->height, ctx->fbs[0].pitch, ctx->format,
            ctx->fbs[0].fb_id, ctx->fbs[1].fb_id);
    ctx->initialized = true;
    return true;
}

static void drm_present(struct spiral_drm *ctx) {
    struct dumb_fb *fb = &ctx->fbs[ctx->cur];
    __sync_synchronize();

    static bool crtc_enabled = false;
    if (!crtc_enabled) {
        struct drm_mode_crtc crtc;
        memset(&crtc, 0, sizeof(crtc));
        crtc.set_connectors_ptr = (uint64_t)(uintptr_t)&ctx->conn_id;
        crtc.count_connectors = 1;
        crtc.crtc_id = ctx->crtc_id;
        crtc.fb_id = fb->fb_id;
        crtc.mode_valid = 1;
        crtc.mode = ctx->mode;

        log_msg("SETCRTC_CALL crtc=%u conn=%u fb=%u", ctx->crtc_id, ctx->conn_id, fb->fb_id);
        int rc = xioctl(ctx->fd, DRM_IOCTL_MODE_SETCRTC, &crtc);
        log_msg("SETCRTC_DONE rc=%d errno=%d (%s)", rc, rc < 0 ? errno : 0, rc < 0 ? strerror(errno) : "OK");
        if (rc == 0) {
            crtc_enabled = true;
            ensure_backlight();
        }
    } else {
        struct drm_mode_crtc_page_flip flip;
        memset(&flip, 0, sizeof(flip));
        flip.crtc_id = ctx->crtc_id;
        flip.fb_id = fb->fb_id;
        flip.flags = DRM_MODE_PAGE_FLIP_EVENT;
        flip.user_data = (uint64_t)fb->fb_id;

        int rc = xioctl(ctx->fd, DRM_IOCTL_MODE_PAGE_FLIP, &flip);
        if (rc == 0) {
            struct pollfd pfd = { .fd = ctx->fd, .events = POLLIN, .revents = 0 };
            if (poll(&pfd, 1, 2000) > 0 && (pfd.revents & POLLIN)) {
                char evbuf[256];
                ssize_t n = read(ctx->fd, evbuf, sizeof(evbuf));
                (void)n;
            }
        } else {
            static bool logged_flip_err = false;
            if (!logged_flip_err) {
                log_msg("PAGE_FLIP_ERR rc=%d errno=%d (%s)", rc, errno, strerror(errno));
                logged_flip_err = true;
            }
        }
    }

    ctx->cur = 1 - ctx->cur;
}

static void read_conf_val(const char *key, char *out, size_t cap) {
    out[0] = '\0';
    FILE *f = fopen("/etc/spiral-device.conf", "r");
    if (!f) return;
    char line[256];
    size_t klen = strlen(key);
    while (fgets(line, sizeof(line), f)) {
        if (strncmp(line, key, klen) == 0 && line[klen] == '=') {
            char *v = line + klen + 1;
            size_t len = strlen(v);
            while (len > 0 && (v[len - 1] == '\n' || v[len - 1] == '\r')) v[--len] = '\0';
            if (len >= 2 && v[0] == '\'' && v[len - 1] == '\'') {
                v[len - 1] = '\0';
                v++;
            }
            snprintf(out, cap, "%s", v);
            break;
        }
    }
    fclose(f);
}

static void render_frame(struct spiral_drm *ctx, unsigned tick) {
    struct dumb_fb *fb = &ctx->fbs[ctx->cur];
    uint32_t *buf = fb->map;
    uint32_t pitch_px = fb->pitch / 4;

    uint32_t c_bg      = hex_color(ctx, 0x070B14);
    uint32_t c_card    = hex_color(ctx, 0x0F172A);
    uint32_t c_border  = hex_color(ctx, 0x1E293B);
    uint32_t c_cyan    = hex_color(ctx, 0x38BDF8);
    uint32_t c_white   = hex_color(ctx, 0xF8FAFC);
    uint32_t c_muted   = hex_color(ctx, 0x94A3B8);
    uint32_t c_green   = hex_color(ctx, 0x22C55E);
    uint32_t c_amber   = hex_color(ctx, 0xF59E0B);
    uint32_t c_console = hex_color(ctx, 0xCBD5E1);

    /* Clear screen */
    fill_rect(ctx, buf, pitch_px, 0, 0, (int)ctx->width, (int)ctx->height, c_bg);

    int scale = (ctx->width >= 900) ? 2 : 1;
    int title_scale = (ctx->width >= 900) ? 3 : 2;
    int log_scale = (ctx->width >= 1000) ? 2 : 1;
    int lh = 16 * scale + 8;
    int margin = (ctx->width >= 900) ? 32 : 16;
    int top = (ctx->height >= 2000) ? 110 : 32;
    int cw = (int)ctx->width - margin * 2;
    int max_cols = (cw - 32) / (8 * scale);

    /* Read live system telemetry */
    struct utsname uts;
    memset(&uts, 0, sizeof(uts));
    uname(&uts);

    char model[64] = "ARM64", dt_model[96] = "", wifi_ip[64] = "", usb_ip[64] = "", ssh_port[16] = "2222", part_dev[32] = "";
    read_conf_val("SPIRAL_DEVICE_MODEL", model, sizeof(model));
    read_conf_val("SPIRAL_WIFI_IPV6", wifi_ip, sizeof(wifi_ip));
    read_conf_val("SPIRAL_USB_IPV6", usb_ip, sizeof(usb_ip));
    read_conf_val("SPIRAL_SSH_PORT", ssh_port, sizeof(ssh_port));
    read_conf_val("SPIRAL_PART_DEV", part_dev, sizeof(part_dev));
    read_first_line("/sys/firmware/devicetree/base/model", dt_model, sizeof(dt_model));

    char boot_mode[64] = "BOOTING", boot_cnt[32] = "0", boot_id[64] = "PENDING";
    char autostart[128] = "INITIALIZING", health[64] = "PENDING", fixture[96] = "PENDING";
    char wifi_st[128] = "WAITING", usb_st[128] = "PENDING";
    read_first_line("/run/spiral-diag/boot-mode", boot_mode, sizeof(boot_mode));
    read_first_line("/run/spiral-diag/boot-count", boot_cnt, sizeof(boot_cnt));
    read_first_line("/proc/sys/kernel/random/boot_id", boot_id, sizeof(boot_id));
    read_first_line("/run/spiral-diag/autostart", autostart, sizeof(autostart));
    read_first_line("/run/spiral-loopback-content/health.txt", health, sizeof(health));
    read_first_line("/run/spiral-diag/fixture-sha256", fixture, sizeof(fixture));
    read_first_line("/run/spiral-diag/wifi", wifi_st, sizeof(wifi_st));
    read_first_line("/run/spiral-usb.status", usb_st, sizeof(usb_st));

    char up_raw[64] = "0.0";
    read_first_line("/proc/uptime", up_raw, sizeof(up_raw));
    long up_s = strtol(up_raw, NULL, 10);

    char bat_cap[16] = "?", bat_st[32] = "?", bat_v[32] = "0", bat_t[32] = "0";
    read_first_line("/sys/class/power_supply/battery/capacity", bat_cap, sizeof(bat_cap));
    read_first_line("/sys/class/power_supply/battery/status", bat_st, sizeof(bat_st));
    read_first_line("/sys/class/power_supply/battery/voltage_now", bat_v, sizeof(bat_v));
    read_first_line("/sys/class/power_supply/battery/temp", bat_t, sizeof(bat_t));
    long mv = strtol(bat_v, NULL, 10) / 1000;
    long t10 = strtol(bat_t, NULL, 10);

    char rx_pkts[32] = "0", tx_pkts[32] = "0", rx_err[16] = "0", tx_err[16] = "0", wlan_op[32] = "down";
    read_first_line("/sys/class/net/wlan0/operstate", wlan_op, sizeof(wlan_op));
    read_first_line("/sys/class/net/wlan0/statistics/rx_packets", rx_pkts, sizeof(rx_pkts));
    read_first_line("/sys/class/net/wlan0/statistics/tx_packets", tx_pkts, sizeof(tx_pkts));
    read_first_line("/sys/class/net/wlan0/statistics/rx_errors", rx_err, sizeof(rx_err));
    read_first_line("/sys/class/net/wlan0/statistics/tx_errors", tx_err, sizeof(tx_err));

    long mem_tot_kb = 0, mem_av_kb = 0;
    FILE *mf = fopen("/proc/meminfo", "r");
    if (mf) {
        char ml[128];
        while (fgets(ml, sizeof(ml), mf)) {
            if (strncmp(ml, "MemTotal:", 9) == 0) mem_tot_kb = strtol(ml + 9, NULL, 10);
            else if (strncmp(ml, "MemAvailable:", 13) == 0) mem_av_kb = strtol(ml + 13, NULL, 10);
        }
        fclose(mf);
    }

    bool overlay_ok = (strcmp(boot_mode, "DISK_OVERLAY") == 0);
    bool wifi_ok = (strncmp(wifi_st, "WIFI_CONNECTED", 14) == 0);

    /* Header Card */
    int hdr_h = 16 * title_scale + lh * 2 + 44;
    fill_rect(ctx, buf, pitch_px, margin, top, cw, hdr_h, c_card);
    fill_rect(ctx, buf, pitch_px, margin, top, cw, 6, c_cyan);
    int y = top + 20;
    draw_text(ctx, buf, pitch_px, margin + 20, y, title_scale, 36, "SPIRALGALAXY", c_cyan);
    const char *pulse = (tick & 1) ? "[LIVE]" : "[ OK ]";
    draw_text(ctx, buf, pitch_px, margin + cw - 20 - 6 * 8 * scale, y + 8, scale, 8,
              overlay_ok ? pulse : "[BOOT]", overlay_ok ? c_green : c_amber);
    y += 16 * title_scale + 12;

    char line[256];
    snprintf(line, sizeof(line), "NATIVE DEBIAN 12 ARM64  //  %s (%s)", model, dt_model[0] ? dt_model : uts.machine);
    draw_text(ctx, buf, pitch_px, margin + 20, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "KERNEL %s   UP %02ld:%02ld:%02ld",
             uts.release, up_s / 3600, (up_s % 3600) / 60, up_s % 60);
    draw_text(ctx, buf, pitch_px, margin + 20, y, scale, max_cols, line, c_muted);

    /* Section 1: Boot & Storage Integrity */
    int s1_y = top + hdr_h + 22;
    int s1_h = lh * 7 + 30;
    fill_rect(ctx, buf, pitch_px, margin, s1_y, cw, s1_h, c_card);
    fill_rect(ctx, buf, pitch_px, margin, s1_y, 6, s1_h, overlay_ok ? c_green : c_amber);
    y = s1_y + 14;
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, "BOOT & INTEGRITY", c_cyan);
    y += lh;
    snprintf(line, sizeof(line), "MODE     : %s   (BOOT_COUNT=%s)", boot_mode, boot_cnt);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, overlay_ok ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "HEALTH   : %s   (UID 10001 non-root)", health);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line,
              strcmp(health, "SPIRAL_DEBIAN_OK") == 0 ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "STATE    : %s", autostart);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "BOOT_ID  : %s", boot_id);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_muted);
    y += lh;
    snprintf(line, sizeof(line), "FIXTURE  : %.32s...", fixture);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_muted);
    y += lh;
    snprintf(line, sizeof(line), "STORAGE  : %s UFS guarded-sd (768M RO + 256M RW)", part_dev[0] ? part_dev : "/dev/sda35");
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_white);

    /* Section 2: Network & SSH */
    int s2_y = s1_y + s1_h + 20;
    int s2_h = lh * 5 + 30;
    fill_rect(ctx, buf, pitch_px, margin, s2_y, cw, s2_h, c_card);
    fill_rect(ctx, buf, pitch_px, margin, s2_y, 6, s2_h, wifi_ok ? c_green : c_amber);
    y = s2_y + 14;
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, "NETWORK & SSH (KEY-ONLY)", c_cyan);
    y += lh;
    snprintf(line, sizeof(line), "WIFI     : %s", wifi_st);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, wifi_ok ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "SSH WIFI : [%s]:%s (wlan0 %s)", wifi_ip, ssh_port, wlan_op);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "TRAFFIC  : RX %s (%s err) | TX %s (%s err)", rx_pkts, rx_err, tx_pkts, tx_err);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_muted);
    y += lh;
    snprintf(line, sizeof(line), "SSH USB  : [%s]:%s | %.28s", usb_ip, ssh_port, usb_st);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_muted);

    /* Section 3: Power & Memory */
    int s3_y = s2_y + s2_h + 20;
    int s3_h = lh * 3 + 26;
    fill_rect(ctx, buf, pitch_px, margin, s3_y, cw, s3_h, c_card);
    fill_rect(ctx, buf, pitch_px, margin, s3_y, 6, s3_h, c_cyan);
    y = s3_y + 14;
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, "POWER & MEMORY", c_cyan);
    y += lh;
    snprintf(line, sizeof(line), "BATTERY  : %s%%  %s  %ld.%03ld V  %ld.%ld C",
             bat_cap, bat_st, mv / 1000, mv % 1000, t10 / 10, labs(t10 % 10));
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "MEMORY   : %ld MiB available / %ld MiB total",
             mem_av_kb / 1024, mem_tot_kb / 1024);
    draw_text(ctx, buf, pitch_px, margin + 22, y, scale, max_cols, line, c_muted);

    /* Section 4: Live Console / Kernel Log Tail */
    int s4_y = s3_y + s3_h + 20;
    int s4_h = (int)ctx->height - s4_y - 48;
    if (s4_h > 120) {
        fill_rect(ctx, buf, pitch_px, margin, s4_y, cw, s4_h, c_card);
        fill_rect(ctx, buf, pitch_px, margin, s4_y, cw, 3, c_border);
        y = s4_y + 14;
        draw_text(ctx, buf, pitch_px, margin + 20, y, scale, max_cols, "CONSOLE & KERNEL LOG", c_cyan);
        y += lh;

        int log_lh = 16 * log_scale + 4;
        int log_cols = (cw - 40) / (8 * log_scale);
        int max_lines = (s4_y + s4_h - 14 - y) / log_lh;
        if (max_lines > 40) max_lines = 40;

        char kbuf[16384];
        int kn = klogctl(3 /* SYSLOG_ACTION_READ_ALL */, kbuf, (int)sizeof(kbuf) - 1);
        if (kn > 0) {
            kbuf[kn] = '\0';
            /* Collect last N lines */
            char *lines[64];
            int nlines = 0;
            char *p = kbuf;
            while (*p) {
                char *nl = strchr(p, '\n');
                if (nl) *nl = '\0';
                /* Strip syslog <N> prefix */
                char *s = p;
                if (s[0] == '<') {
                    char *gt = strchr(s, '>');
                    if (gt) s = gt + 1;
                }
                while (*s == ' ') s++;
                if (*s) {
                    if (nlines < 64) {
                        lines[nlines++] = s;
                    } else {
                        memmove(lines, lines + 1, sizeof(lines[0]) * 63);
                        lines[63] = s;
                    }
                }
                if (!nl) break;
                p = nl + 1;
            }
            int start = (nlines > max_lines) ? (nlines - max_lines) : 0;
            for (int i = start; i < nlines && y + 16 * log_scale < s4_y + s4_h - 8; i++) {
                draw_text(ctx, buf, pitch_px, margin + 20, y, log_scale, log_cols, lines[i], c_console);
                y += log_lh;
            }
        }
    }

    drm_present(ctx);
}

int main(void) {
    signal(SIGTERM, on_sig);
    signal(SIGINT, on_sig);

    g_log = fopen("/run/spiral-diag/drm-ui.log", "w");
    if (g_log) chmod("/run/spiral-diag/drm-ui.log", 0644);
    log_msg("SPIRAL_DRM_UI_START pid=%d", (int)getpid());

    struct spiral_drm ctx;
    if (!drm_init(&ctx)) {
        log_msg("SPIRAL_DRM_UI_EXIT_NO_DRM");
        if (g_log) fclose(g_log);
        return 1;
    }
    ensure_backlight();

    unsigned tick = 0;
    while (!g_stop) {
        render_frame(&ctx, tick++);
        sleep(2);
    }

    if (g_log) fclose(g_log);
    return 0;
}
