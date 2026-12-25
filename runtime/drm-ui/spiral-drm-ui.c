// SPDX-License-Identifier: GPL-2.0-only
/*
 * spiral-drm-ui: Minimal, zero-dependency DRM/KMS console & status dashboard
 * with native Linux evdev touch & volume-key scrolling for SpiralGalaxy ARM64.
 *
 * Renders into a cached CPU shadow buffer, copies to the off-screen DRM dumb
 * buffer, and presents with a single initial SETCRTC followed by double-buffered
 * PAGE_FLIP (DRM_MODE_PAGE_FLIP_EVENT + poll until DRM_EVENT_FLIP_COMPLETE)
 * so command-mode MIPI-DSI OLED panels update cleanly with zero flicker.
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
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
#include <linux/input.h>

#include "font8x16.h"

#define MAX_INPUT_DEVS 16
#define MAX_KLOG_LINES 120
#define KLOG_BUF_BYTES 65536

struct dumb_fb {
    uint32_t handle;
    uint32_t fb_id;
    uint32_t pitch;
    uint64_t size;
    uint32_t *map;
};

struct input_dev {
    int fd;
    bool is_touch;
    bool is_mt;
    bool has_vol_keys;
    int abs_min_y;
    int abs_max_y;
    int cur_slot;
    bool active;
    int raw_y;
    bool have_last_y;
    int last_screen_y;
    char path[64];
    char name[96];
};

struct sys_telemetry {
    struct utsname uts;
    char model[64];
    char dt_model[96];
    char wifi_ip[64];
    char usb_ip[64];
    char ssh_port[16];
    char part_dev[32];
    char boot_mode[64];
    char boot_cnt[32];
    char boot_id[64];
    char autostart[128];
    char health[64];
    char fixture[96];
    char wifi_st[128];
    char usb_st[128];
    long up_s;
    int bat_pct;
    char bat_st[32];
    long mv;
    long t10;
    char wlan_op[32];
    char rx_pkts[32];
    char tx_pkts[32];
    char rx_err[16];
    char tx_err[16];
    long mem_used_mb;
    long mem_tot_mb;
    int mem_pct;
    int loaded_mods;
    int klog_count;
    char klog_lines[MAX_KLOG_LINES][128];
};

struct spiral_drm {
    int fd;
    uint32_t conn_id;
    uint32_t crtc_id;
    uint32_t width;
    uint32_t height;
    uint32_t vrefresh;
    uint32_t format;
    bool bgr_order;
    struct drm_mode_modeinfo mode;
    struct dumb_fb fbs[2];
    uint32_t *shadow;
    uint32_t *prev_frame;
    size_t frame_bytes;
    int cur;
    bool crtc_enabled;
    bool flip_logged_ok;
    bool flip_logged_err;
    bool initialized;

    /* Safe-area viewport clipping */
    int clip_top;
    int clip_bot;

    /* Scroll & touch state */
    int scroll_y;
    int max_scroll_y;
    int velocity_y;
    bool dragging;
    uint64_t last_scroll_ms;

    /* Input devices */
    struct input_dev inputs[MAX_INPUT_DEVS];
    int num_inputs;
    bool has_touch;
    char touch_name[96];
    uint64_t last_input_scan_ms;
    uint64_t touch_events_seen;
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

static uint64_t monotonic_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)(ts.tv_nsec / 1000000L);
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

static void fill_rect_raw(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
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

static void fill_rect(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                      int x, int y, int w, int h, uint32_t col) {
    if (x < 0) { w += x; x = 0; }
    if (y < ctx->clip_top) { h -= (ctx->clip_top - y); y = ctx->clip_top; }
    if (x + w > (int)ctx->width) w = (int)ctx->width - x;
    if (y + h > ctx->clip_bot) h = ctx->clip_bot - y;
    if (w <= 0 || h <= 0) return;
    for (int row = y; row < y + h; row++) {
        uint32_t *dst = buf + (size_t)row * pitch_px + x;
        for (int i = 0; i < w; i++) dst[i] = col;
    }
}

static void draw_card(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                      int x, int y, int w, int h, uint32_t bg, uint32_t border,
                      uint32_t accent, bool top_accent) {
    if (y + h <= ctx->clip_top || y >= ctx->clip_bot) return;
    fill_rect(ctx, buf, pitch_px, x, y, w, h, bg);
    fill_rect(ctx, buf, pitch_px, x, y, w, 2, border);
    fill_rect(ctx, buf, pitch_px, x, y + h - 2, w, 2, border);
    fill_rect(ctx, buf, pitch_px, x, y, 2, h, border);
    fill_rect(ctx, buf, pitch_px, x + w - 2, y, 2, h, border);
    if (top_accent) {
        fill_rect(ctx, buf, pitch_px, x, y, w, 6, accent);
    } else {
        fill_rect(ctx, buf, pitch_px, x, y, 6, h, accent);
    }
}

static void draw_bar(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                     int x, int y, int w, int h, int pct, uint32_t track, uint32_t fill) {
    if (y + h <= ctx->clip_top || y >= ctx->clip_bot) return;
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    fill_rect(ctx, buf, pitch_px, x, y, w, h, track);
    int fw = (w * pct) / 100;
    if (fw > 0) fill_rect(ctx, buf, pitch_px, x, y, fw, h, fill);
}

static void draw_glyph(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                       int x, int y, int scale, unsigned char ch, uint32_t fg) {
    if (y + 16 * scale <= ctx->clip_top || y >= ctx->clip_bot) return;
    if (ch >= 128) ch = '?';
    const unsigned char *glyph = font8x16_ascii[ch];
    for (int gy = 0; gy < 16; gy++) {
        unsigned char bits = glyph[gy];
        if (!bits) continue;
        int py = y + gy * scale;
        if (py + scale <= ctx->clip_top || py >= ctx->clip_bot) continue;
        for (int gx = 0; gx < 8; gx++) {
            if (bits & (0x80u >> gx)) {
                int px = x + gx * scale;
                for (int sy = 0; sy < scale; sy++) {
                    int ry = py + sy;
                    if (ry < ctx->clip_top || ry >= ctx->clip_bot) continue;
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
    if (y + 16 * scale <= ctx->clip_top || y >= ctx->clip_bot) return;
    int adv = 8 * scale;
    for (int i = 0; s[i] && i < max_chars; i++) {
        if (x + adv > (int)ctx->width) break;
        draw_glyph(ctx, buf, pitch_px, x, y, scale, (unsigned char)s[i], fg);
        x += adv;
    }
}

static bool test_bit(const unsigned char *bits, int bit) {
    return (bits[bit / 8] & (1u << (bit % 8))) != 0;
}

static bool input_path_open(const struct spiral_drm *ctx, const char *path) {
    for (int i = 0; i < ctx->num_inputs; i++) {
        if (strcmp(ctx->inputs[i].path, path) == 0) return true;
    }
    return false;
}

static void scan_input_devices(struct spiral_drm *ctx) {
    ctx->last_input_scan_ms = monotonic_ms();
    for (int idx = 0; idx < 32 && ctx->num_inputs < MAX_INPUT_DEVS; idx++) {
        char path[64];
        snprintf(path, sizeof(path), "/dev/input/event%d", idx);
        if (input_path_open(ctx, path)) continue;

        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) continue;

        unsigned char ev_bits[(EV_MAX + 7) / 8];
        unsigned char abs_bits[(ABS_MAX + 7) / 8];
        unsigned char key_bits[(KEY_MAX + 7) / 8];
        memset(ev_bits, 0, sizeof(ev_bits));
        memset(abs_bits, 0, sizeof(abs_bits));
        memset(key_bits, 0, sizeof(key_bits));

        bool is_touch = false;
        bool is_mt = false;
        bool has_vol = false;
        int min_y = 0, max_y = (int)ctx->height;

        if (ioctl(fd, EVIOCGBIT(0, sizeof(ev_bits)), ev_bits) >= 0) {
            if (test_bit(ev_bits, EV_ABS) &&
                ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs_bits)), abs_bits) >= 0) {
                struct input_absinfo abs_y;
                memset(&abs_y, 0, sizeof(abs_y));
                if (test_bit(abs_bits, ABS_MT_POSITION_Y)) {
                    is_touch = true;
                    is_mt = true;
                    if (ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &abs_y) == 0 &&
                        abs_y.maximum > abs_y.minimum) {
                        min_y = abs_y.minimum;
                        max_y = abs_y.maximum;
                    }
                } else if (test_bit(abs_bits, ABS_Y)) {
                    is_touch = true;
                    is_mt = false;
                    if (ioctl(fd, EVIOCGABS(ABS_Y), &abs_y) == 0 &&
                        abs_y.maximum > abs_y.minimum) {
                        min_y = abs_y.minimum;
                        max_y = abs_y.maximum;
                    }
                }
            }
            if (test_bit(ev_bits, EV_KEY) &&
                ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(key_bits)), key_bits) >= 0) {
                if (test_bit(key_bits, KEY_VOLUMEUP) || test_bit(key_bits, KEY_VOLUMEDOWN)) {
                    has_vol = true;
                }
            }
        }

        if (!is_touch && !has_vol) {
            close(fd);
            continue;
        }

        struct input_dev *dev = &ctx->inputs[ctx->num_inputs++];
        memset(dev, 0, sizeof(*dev));
        dev->fd = fd;
        dev->is_touch = is_touch;
        dev->is_mt = is_mt;
        dev->has_vol_keys = has_vol;
        dev->abs_min_y = min_y;
        dev->abs_max_y = max_y;
        snprintf(dev->path, sizeof(dev->path), "%s", path);
        if (ioctl(fd, EVIOCGNAME(sizeof(dev->name) - 1), dev->name) < 0) {
            snprintf(dev->name, sizeof(dev->name), "input%d", idx);
        }

        if (is_touch && !ctx->has_touch) {
            ctx->has_touch = true;
            snprintf(ctx->touch_name, sizeof(ctx->touch_name), "%s", dev->name);
        }
        log_msg("INPUT_ATTACH %s name='%s' touch=%d mt=%d vol=%d y=[%d..%d]",
                dev->path, dev->name, (int)is_touch, (int)is_mt, (int)has_vol,
                dev->abs_min_y, dev->abs_max_y);
    }
}

static void clamp_scroll(struct spiral_drm *ctx) {
    if (ctx->scroll_y < 0) {
        ctx->scroll_y = 0;
        if (!ctx->dragging) ctx->velocity_y = 0;
    } else if (ctx->scroll_y > ctx->max_scroll_y) {
        ctx->scroll_y = ctx->max_scroll_y;
        if (!ctx->dragging) ctx->velocity_y = 0;
    }
}

static bool drain_input_dev(struct spiral_drm *ctx, struct input_dev *dev) {
    struct input_event evs[64];
    bool changed = false;
    int span = dev->abs_max_y - dev->abs_min_y;
    if (span <= 0) span = (int)ctx->height;

    for (;;) {
        ssize_t n = read(dev->fd, evs, sizeof(evs));
        if (n <= 0) break;
        size_t cnt = (size_t)n / sizeof(evs[0]);
        for (size_t i = 0; i < cnt; i++) {
            const struct input_event *e = &evs[i];
            if (dev->is_touch) {
                if (e->type == EV_ABS) {
                    if (dev->is_mt) {
                        if (e->code == ABS_MT_SLOT) {
                            dev->cur_slot = e->value;
                        } else if (dev->cur_slot == 0) {
                            if (e->code == ABS_MT_TRACKING_ID) {
                                if (e->value >= 0) {
                                    dev->active = true;
                                    dev->have_last_y = false;
                                    ctx->dragging = true;
                                    ctx->velocity_y = 0;
                                    ctx->touch_events_seen++;
                                } else {
                                    dev->active = false;
                                    dev->have_last_y = false;
                                    ctx->dragging = false;
                                }
                            } else if (e->code == ABS_MT_POSITION_Y) {
                                dev->raw_y = e->value;
                            }
                        }
                    } else if (e->code == ABS_Y) {
                        dev->raw_y = e->value;
                    }
                } else if (!dev->is_mt && e->type == EV_KEY && e->code == BTN_TOUCH) {
                    if (e->value) {
                        dev->active = true;
                        dev->have_last_y = false;
                        ctx->dragging = true;
                        ctx->velocity_y = 0;
                        ctx->touch_events_seen++;
                    } else {
                        dev->active = false;
                        dev->have_last_y = false;
                        ctx->dragging = false;
                    }
                } else if (e->type == EV_SYN && e->code == SYN_REPORT && dev->active) {
                    int sy = (int)(((int64_t)(dev->raw_y - dev->abs_min_y) * (int64_t)ctx->height) / span);
                    if (!dev->have_last_y) {
                        dev->last_screen_y = sy;
                        dev->have_last_y = true;
                    } else {
                        int dy = sy - dev->last_screen_y;
                        if (dy != 0) {
                            int delta = -dy; /* Finger up -> scroll down */
                            ctx->scroll_y += delta;
                            clamp_scroll(ctx);
                            if (delta > 120) delta = 120;
                            if (delta < -120) delta = -120;
                            ctx->velocity_y = (ctx->velocity_y + delta * 2) / 3;
                            ctx->last_scroll_ms = monotonic_ms();
                            dev->last_screen_y = sy;
                            changed = true;
                        }
                    }
                }
            }
            if (dev->has_vol_keys && e->type == EV_KEY && (e->value == 1 || e->value == 2)) {
                int step = (ctx->height >= 2000) ? 240 : 120;
                if (e->code == KEY_VOLUMEDOWN) {
                    ctx->scroll_y += step;
                    ctx->velocity_y = 0;
                    clamp_scroll(ctx);
                    ctx->last_scroll_ms = monotonic_ms();
                    changed = true;
                } else if (e->code == KEY_VOLUMEUP) {
                    ctx->scroll_y -= step;
                    ctx->velocity_y = 0;
                    clamp_scroll(ctx);
                    ctx->last_scroll_ms = monotonic_ms();
                    changed = true;
                }
            }
        }
    }
    return changed;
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
    memset(ptr, 0, (size_t)fb->size);
    fb->map = (uint32_t *)ptr;
    return true;
}

static void disable_non_main_crtcs(struct spiral_drm *ctx, const uint32_t *crtcs, uint32_t count) {
    for (uint32_t i = 0; i < count; i++) {
        if (crtcs[i] == 0 || crtcs[i] == ctx->crtc_id) continue;
        struct drm_mode_crtc c;
        memset(&c, 0, sizeof(c));
        c.crtc_id = crtcs[i];
        if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETCRTC, &c) == 0 && c.mode_valid) {
            struct drm_mode_crtc off;
            memset(&off, 0, sizeof(off));
            off.crtc_id = crtcs[i];
            (void)xioctl(ctx->fd, DRM_IOCTL_MODE_SETCRTC, &off);
        }
    }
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
        if (conn.connection != 1 || conn.count_modes == 0) continue;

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

        struct drm_mode_modeinfo chosen = modes[0];
        bool has_pref = false;
        for (uint32_t m = 0; m < conn.count_modes; m++) {
            log_msg("DRM_MODE[%u] %ux%u@%u type=0x%x name=%s",
                    m, modes[m].hdisplay, modes[m].vdisplay, modes[m].vrefresh,
                    modes[m].type, modes[m].name);
            if (!has_pref && (modes[m].type & DRM_MODE_TYPE_PREFERRED)) {
                chosen = modes[m];
                has_pref = true;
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
        ctx->vrefresh = chosen.vrefresh;
        found = true;
        log_msg("DRM_CONN id=%u type=%u crtc=%u mode=%ux%u@%u name=%s",
                ctx->conn_id, conn.connector_type, ctx->crtc_id,
                ctx->width, ctx->height, ctx->vrefresh, chosen.name);
        if (conn.connector_type == DRM_MODE_CONNECTOR_DSI) break;
    }

    if (!found) {
        log_msg("NO connected DRM connector found");
        return false;
    }

    disable_non_main_crtcs(ctx, crtcs, res.count_crtcs);

    if (!create_dumb_fb(ctx, &ctx->fbs[0]) || !create_dumb_fb(ctx, &ctx->fbs[1])) {
        return false;
    }

    ctx->frame_bytes = (size_t)ctx->fbs[0].pitch * (size_t)ctx->height;
    ctx->shadow = (uint32_t *)calloc(1, ctx->frame_bytes);
    ctx->prev_frame = (uint32_t *)calloc(1, ctx->frame_bytes);
    if (!ctx->shadow || !ctx->prev_frame) {
        log_msg("OOM allocating shadow buffers (%zu bytes)", ctx->frame_bytes);
        return false;
    }

    log_msg("DRM_UI_READY %ux%u pitch=%u fmt=0x%08x fb0=%u fb1=%u",
            ctx->width, ctx->height, ctx->fbs[0].pitch, ctx->format,
            ctx->fbs[0].fb_id, ctx->fbs[1].fb_id);
    ctx->initialized = true;
    return true;
}

static bool wait_for_flip_event(int fd, uint64_t timeout_ms) {
    uint64_t deadline = monotonic_ms() + timeout_ms;
    for (;;) {
        uint64_t now = monotonic_ms();
        int rem = (now < deadline) ? (int)(deadline - now) : 0;
        if (rem <= 0) return false;
        struct pollfd pfd = { .fd = fd, .events = POLLIN, .revents = 0 };
        int pr = poll(&pfd, 1, rem);
        if (pr < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (pr == 0) return false;
        if (!(pfd.revents & POLLIN)) return false;

        unsigned char evbuf[512];
        ssize_t n = read(fd, evbuf, sizeof(evbuf));
        if (n <= 0) {
            if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            return false;
        }
        ssize_t pos = 0;
        while (pos + (ssize_t)sizeof(struct drm_event) <= n) {
            struct drm_event ev;
            memcpy(&ev, evbuf + pos, sizeof(ev));
            if (ev.length == 0 || pos + (ssize_t)ev.length > n) break;
            if (ev.type == DRM_EVENT_FLIP_COMPLETE) return true;
            pos += (ssize_t)ev.length;
        }
    }
}

static void drm_present(struct spiral_drm *ctx) {
    if (ctx->crtc_enabled && memcmp(ctx->shadow, ctx->prev_frame, ctx->frame_bytes) == 0) {
        return;
    }

    struct dumb_fb *fb = &ctx->fbs[ctx->cur];
    memcpy(fb->map, ctx->shadow, ctx->frame_bytes);
    __sync_synchronize();

    if (!ctx->crtc_enabled) {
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
            ctx->crtc_enabled = true;
            memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
            ctx->cur = 1 - ctx->cur;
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
            bool got_ev = wait_for_flip_event(ctx->fd, 1500);
            if (!ctx->flip_logged_ok) {
                log_msg("PAGE_FLIP_OK fb=%u event=%s", fb->fb_id, got_ev ? "COMPLETE" : "TIMEOUT");
                ctx->flip_logged_ok = true;
            }
            memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
            ctx->cur = 1 - ctx->cur;
        } else if (!ctx->flip_logged_err) {
            log_msg("PAGE_FLIP_ERR rc=%d errno=%d (%s)", rc, errno, strerror(errno));
            ctx->flip_logged_err = true;
        }
    }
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

static void format_klog_line(char *raw, char *out, size_t cap) {
    char *s = raw;
    if (s[0] == '<') {
        char *gt = strchr(s, '>');
        if (gt) s = gt + 1;
    }
    while (*s == ' ') s++;
    if (s[0] == '[') {
        char *end1 = strchr(s, ']');
        if (end1) {
            char ts[32];
            size_t tlen = (size_t)(end1 - s - 1);
            if (tlen >= sizeof(ts)) tlen = sizeof(ts) - 1;
            memcpy(ts, s + 1, tlen);
            ts[tlen] = '\0';
            char *t = ts;
            while (*t == ' ') t++;
            double sec = strtod(t, NULL);
            char *msg = end1 + 1;
            if (msg[0] == '[') {
                char *end2 = strchr(msg, ']');
                if (end2) msg = end2 + 1;
            }
            while (*msg == ' ') msg++;
            snprintf(out, cap, "[%4.1fs] %s", sec, msg);
            return;
        }
    }
    snprintf(out, cap, "%s", s);
}

static void refresh_telemetry(struct sys_telemetry *t, char *kbuf) {
    memset(&t->uts, 0, sizeof(t->uts));
    uname(&t->uts);

    snprintf(t->model, sizeof(t->model), "ARM64");
    t->dt_model[0] = '\0';
    t->wifi_ip[0] = '\0';
    t->usb_ip[0] = '\0';
    snprintf(t->ssh_port, sizeof(t->ssh_port), "2222");
    t->part_dev[0] = '\0';
    read_conf_val("SPIRAL_DEVICE_MODEL", t->model, sizeof(t->model));
    read_conf_val("SPIRAL_WIFI_IPV6", t->wifi_ip, sizeof(t->wifi_ip));
    read_conf_val("SPIRAL_USB_IPV6", t->usb_ip, sizeof(t->usb_ip));
    read_conf_val("SPIRAL_SSH_PORT", t->ssh_port, sizeof(t->ssh_port));
    read_conf_val("SPIRAL_PART_DEV", t->part_dev, sizeof(t->part_dev));
    read_first_line("/sys/firmware/devicetree/base/model", t->dt_model, sizeof(t->dt_model));

    snprintf(t->boot_mode, sizeof(t->boot_mode), "BOOTING");
    snprintf(t->boot_cnt, sizeof(t->boot_cnt), "0");
    snprintf(t->boot_id, sizeof(t->boot_id), "PENDING");
    snprintf(t->autostart, sizeof(t->autostart), "INITIALIZING");
    snprintf(t->health, sizeof(t->health), "PENDING");
    snprintf(t->fixture, sizeof(t->fixture), "PENDING");
    snprintf(t->wifi_st, sizeof(t->wifi_st), "WAITING");
    snprintf(t->usb_st, sizeof(t->usb_st), "PENDING");
    read_first_line("/run/spiral-diag/boot-mode", t->boot_mode, sizeof(t->boot_mode));
    read_first_line("/run/spiral-diag/boot-count", t->boot_cnt, sizeof(t->boot_cnt));
    read_first_line("/proc/sys/kernel/random/boot_id", t->boot_id, sizeof(t->boot_id));
    read_first_line("/run/spiral-diag/autostart", t->autostart, sizeof(t->autostart));
    read_first_line("/run/spiral-loopback-content/health.txt", t->health, sizeof(t->health));
    read_first_line("/run/spiral-diag/fixture-sha256", t->fixture, sizeof(t->fixture));
    read_first_line("/run/spiral-diag/wifi", t->wifi_st, sizeof(t->wifi_st));
    read_first_line("/run/spiral-usb.status", t->usb_st, sizeof(t->usb_st));

    char up_raw[64] = "0.0";
    read_first_line("/proc/uptime", up_raw, sizeof(up_raw));
    t->up_s = strtol(up_raw, NULL, 10);

    char bat_cap[16] = "0", bat_v[32] = "0", bat_t[32] = "0";
    snprintf(t->bat_st, sizeof(t->bat_st), "?");
    read_first_line("/sys/class/power_supply/battery/capacity", bat_cap, sizeof(bat_cap));
    read_first_line("/sys/class/power_supply/battery/status", t->bat_st, sizeof(t->bat_st));
    read_first_line("/sys/class/power_supply/battery/voltage_now", bat_v, sizeof(bat_v));
    read_first_line("/sys/class/power_supply/battery/temp", bat_t, sizeof(bat_t));
    t->bat_pct = (int)strtol(bat_cap, NULL, 10);
    t->mv = strtol(bat_v, NULL, 10) / 1000;
    t->t10 = strtol(bat_t, NULL, 10);

    snprintf(t->wlan_op, sizeof(t->wlan_op), "down");
    snprintf(t->rx_pkts, sizeof(t->rx_pkts), "0");
    snprintf(t->tx_pkts, sizeof(t->tx_pkts), "0");
    snprintf(t->rx_err, sizeof(t->rx_err), "0");
    snprintf(t->tx_err, sizeof(t->tx_err), "0");
    read_first_line("/sys/class/net/wlan0/operstate", t->wlan_op, sizeof(t->wlan_op));
    read_first_line("/sys/class/net/wlan0/statistics/rx_packets", t->rx_pkts, sizeof(t->rx_pkts));
    read_first_line("/sys/class/net/wlan0/statistics/tx_packets", t->tx_pkts, sizeof(t->tx_pkts));
    read_first_line("/sys/class/net/wlan0/statistics/rx_errors", t->rx_err, sizeof(t->rx_err));
    read_first_line("/sys/class/net/wlan0/statistics/tx_errors", t->tx_err, sizeof(t->tx_err));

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
    t->mem_used_mb = (mem_tot_kb > mem_av_kb) ? (mem_tot_kb - mem_av_kb) / 1024 : 0;
    t->mem_tot_mb  = mem_tot_kb / 1024;
    t->mem_pct     = (mem_tot_kb > 0) ? (int)(((mem_tot_kb - mem_av_kb) * 100) / mem_tot_kb) : 0;

    int mods = 0;
    FILE *pm = fopen("/proc/modules", "r");
    if (pm) {
        char ml[256];
        while (fgets(ml, sizeof(ml), pm)) mods++;
        fclose(pm);
    }
    t->loaded_mods = mods;

    t->klog_count = 0;
    int kn = klogctl(3 /* SYSLOG_ACTION_READ_ALL */, kbuf, KLOG_BUF_BYTES - 1);
    if (kn > 0) {
        kbuf[kn] = '\0';
        char *raw_lines[MAX_KLOG_LINES];
        int nlines = 0;
        char *p = kbuf;
        while (*p) {
            char *nl = strchr(p, '\n');
            if (nl) *nl = '\0';
            char *s = p;
            while (*s == ' ') s++;
            if (*s) {
                if (nlines < MAX_KLOG_LINES) {
                    raw_lines[nlines++] = s;
                } else {
                    memmove(raw_lines, raw_lines + 1, sizeof(raw_lines[0]) * (MAX_KLOG_LINES - 1));
                    raw_lines[MAX_KLOG_LINES - 1] = s;
                }
            }
            if (!nl) break;
            p = nl + 1;
        }
        for (int i = 0; i < nlines; i++) {
            format_klog_line(raw_lines[i], t->klog_lines[i], sizeof(t->klog_lines[i]));
        }
        t->klog_count = nlines;
    }
}

static void render_frame(struct spiral_drm *ctx, const struct sys_telemetry *t) {
    uint32_t *buf = ctx->shadow;
    uint32_t pitch_px = ctx->fbs[0].pitch / 4;

    uint32_t c_bg      = hex_color(ctx, 0x050810);
    uint32_t c_card    = hex_color(ctx, 0x0D1526);
    uint32_t c_border  = hex_color(ctx, 0x1E2D45);
    uint32_t c_track   = hex_color(ctx, 0x1A253A);
    uint32_t c_cyan    = hex_color(ctx, 0x38BDF8);
    uint32_t c_white   = hex_color(ctx, 0xF8FAFC);
    uint32_t c_muted   = hex_color(ctx, 0x94A3B8);
    uint32_t c_green   = hex_color(ctx, 0x22C55E);
    uint32_t c_amber   = hex_color(ctx, 0xF59E0B);
    uint32_t c_console = hex_color(ctx, 0xCBD5E1);

    /* Clear full framebuffer (keeps top/bottom safe-area margins pure dark OLED) */
    fill_rect_raw(ctx, buf, pitch_px, 0, 0, (int)ctx->width, (int)ctx->height, c_bg);

    int scale       = (ctx->width >= 900) ? 2 : 1;
    int title_scale = (ctx->width >= 900) ? 3 : 2;
    int log_scale   = (ctx->width >= 1000) ? 2 : 1;
    int lh          = 16 * scale + 10;
    int margin      = (ctx->width >= 900) ? (int)((ctx->width * 45) / 1000) : 16;
    int top_inset   = (ctx->height >= 2000) ? (int)((ctx->height * 75) / 1000) : 28;
    int bot_inset   = (ctx->height >= 2000) ? (int)((ctx->height * 60) / 1000) : 24;
    int gap         = (ctx->height >= 2000) ? 20 : 12;
    int pad_x       = (ctx->width >= 900) ? 24 : 14;
    int cw          = (int)ctx->width - margin * 2;
    int max_cols    = (cw - pad_x * 2) / (8 * scale);

    ctx->clip_top = top_inset;
    ctx->clip_bot = (int)ctx->height - bot_inset;
    int view_h    = ctx->clip_bot - ctx->clip_top;

    /* Pre-calculate virtual content height so scroll bounds are always exact */
    int hdr_h  = 22 + 16 * title_scale + 14 + lh * 2 + 16;
    int s1_h   = 16 + lh * 7 + 14;
    int s2_h   = 16 + lh * 5 + 14;
    int bar_h  = (scale >= 2) ? 14 : 8;
    int bar_w  = cw - pad_x * 2;
    int s3_h   = 16 + lh * 3 + (bar_h + 14) * 2 + 12;
    int s4_h   = 16 + lh * 3 + 14;
    int log_lh = 16 * log_scale + 6;
    int log_n  = t->klog_count > 0 ? t->klog_count : 1;
    int s5_h   = 16 + lh + 10 + log_n * log_lh + 18;
    int total_h = hdr_h + gap + s1_h + gap + s2_h + gap + s3_h + gap + s4_h + gap + s5_h;

    ctx->max_scroll_y = (total_h > view_h) ? (total_h - view_h) : 0;
    clamp_scroll(ctx);

    bool overlay_ok = (strcmp(t->boot_mode, "DISK_OVERLAY") == 0);
    bool health_ok  = (strcmp(t->health, "SPIRAL_DEBIAN_OK") == 0);
    bool wifi_ok    = (strncmp(t->wifi_st, "WIFI_CONNECTED", 14) == 0);

    int vy = top_inset - ctx->scroll_y;
    char line[256];

    /* Card 0: Header */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, hdr_h, c_card, c_border, c_cyan, true);
    int y = vy + 22;
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, title_scale, 24, "SPIRALGALAXY", c_cyan);
    const char *badge = (overlay_ok && health_ok) ? "[READY]" : "[BOOT ]";
    int badge_w = 7 * 8 * scale;
    draw_text(ctx, buf, pitch_px, margin + cw - pad_x - badge_w, y + 6, scale, 8,
              badge, (overlay_ok && health_ok) ? c_green : c_amber);
    y += 16 * title_scale + 14;
    snprintf(line, sizeof(line), "DEBIAN 12 ARM64 // %s (%s)",
             t->model, t->dt_model[0] ? t->dt_model : t->uts.machine);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "KERNEL %s | UP %02ld:%02ld:%02ld | %ux%u@%uHz",
             t->uts.release, t->up_s / 3600, (t->up_s % 3600) / 60, t->up_s % 60,
             ctx->width, ctx->height, ctx->vrefresh);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    vy += hdr_h + gap;

    /* Card 1: Boot & Storage Integrity */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, s1_h, c_card, c_border,
              overlay_ok ? c_green : c_amber, false);
    y = vy + 16;
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "BOOT & STORAGE INTEGRITY", c_cyan);
    y += lh;
    snprintf(line, sizeof(line), "MODE    : %s  (BOOT_COUNT=%s)", t->boot_mode, t->boot_cnt);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, overlay_ok ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "HEALTH  : %s  (UID 10001)", t->health);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, health_ok ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "STATE   : %s", t->autostart);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "BOOT_ID : %s", t->boot_id);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    y += lh;
    snprintf(line, sizeof(line), "FIXTURE : %.32s...", t->fixture);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    y += lh;
    snprintf(line, sizeof(line), "STORAGE : %s guarded-sd (768M RO + 256M RW)",
             t->part_dev[0] ? t->part_dev : "/dev/sda35");
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
    vy += s1_h + gap;

    /* Card 2: Network & SSH */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, s2_h, c_card, c_border,
              wifi_ok ? c_green : c_amber, false);
    y = vy + 16;
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "NETWORK & SSH (KEY-ONLY)", c_cyan);
    y += lh;
    snprintf(line, sizeof(line), "WIFI    : %s", t->wifi_st);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, wifi_ok ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "SSH LAN : [%s]:%s (%s)", t->wifi_ip, t->ssh_port, t->wlan_op);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "PACKETS : RX %s (%s err) | TX %s (%s err)",
             t->rx_pkts, t->rx_err, t->tx_pkts, t->tx_err);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    y += lh;
    snprintf(line, sizeof(line), "SSH USB : [%s]:%s | %.24s", t->usb_ip, t->ssh_port, t->usb_st);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    vy += s2_h + gap;

    /* Card 3: Power & Memory */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, s3_h, c_card, c_border, c_cyan, false);
    y = vy + 16;
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "POWER & MEMORY", c_cyan);
    y += lh;
    snprintf(line, sizeof(line), "BATTERY : %d%%  %s  %ld.%03ldV  %ld.%ldC",
             t->bat_pct, t->bat_st, t->mv / 1000, t->mv % 1000, t->t10 / 10, labs(t->t10 % 10));
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
    y += lh - 4;
    draw_bar(ctx, buf, pitch_px, margin + pad_x, y, bar_w, bar_h, t->bat_pct, c_track,
             (t->bat_pct >= 20) ? c_green : c_amber);
    y += bar_h + 16;
    snprintf(line, sizeof(line), "MEMORY  : %ld / %ld MiB used (%d%%)",
             t->mem_used_mb, t->mem_tot_mb, t->mem_pct);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    y += lh - 4;
    draw_bar(ctx, buf, pitch_px, margin + pad_x, y, bar_w, bar_h, t->mem_pct, c_track, c_cyan);
    vy += s3_h + gap;

    /* Card 4: Input & Hardware */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, s4_h, c_card, c_border,
              ctx->has_touch ? c_green : c_amber, false);
    y = vy + 16;
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "INPUT & HARDWARE", c_cyan);
    y += lh;
    if (ctx->has_touch) {
        snprintf(line, sizeof(line), "TOUCH   : READY (%s) - swipe to scroll", ctx->touch_name);
    } else {
        snprintf(line, sizeof(line), "TOUCH   : WAITING (volume keys scroll)");
    }
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line,
              ctx->has_touch ? c_green : c_amber);
    y += lh;
    snprintf(line, sizeof(line), "MODULES : %d loaded | SCROLL %d/%d px",
             t->loaded_mods, ctx->scroll_y, ctx->max_scroll_y);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    vy += s4_h + gap;

    /* Card 5: Scrollable Kernel Log */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, s5_h, c_card, c_border, c_border, true);
    y = vy + 16;
    snprintf(line, sizeof(line), "CONSOLE & KERNEL LOG (%d lines - swipe)", t->klog_count);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_cyan);
    y += lh;
    fill_rect(ctx, buf, pitch_px, margin + pad_x, y - 4, cw - pad_x * 2, 2, c_border);
    y += 6;

    int log_cols = (cw - pad_x * 2) / (8 * log_scale);
    for (int i = 0; i < t->klog_count; i++) {
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols,
                  t->klog_lines[i], c_console);
        y += log_lh;
    }

    /* Draw right-edge scrollbar & sticky compact summary header when scrolled down */
    int sticky_vis = 0;
    if (ctx->scroll_y > 40) {
        int slh = 16 * scale + 6;
        int sticky_h = 14 + slh * 2 + 12;
        sticky_vis = ctx->scroll_y - 40;
        if (sticky_vis > sticky_h) sticky_vis = sticky_h;

        int bar_y = top_inset - sticky_h + sticky_vis;
        /* Clip sticky header cleanly inside safe top area */
        ctx->clip_top = top_inset;
        ctx->clip_bot = top_inset + sticky_vis + 8;

        /* Drop-shadow separator directly under sticky header */
        fill_rect(ctx, buf, pitch_px, margin, bar_y + sticky_h, cw, 8, c_bg);

        /* Elevated sticky header card */
        fill_rect(ctx, buf, pitch_px, margin, bar_y, cw, sticky_h, hex_color(ctx, 0x0B1528));
        fill_rect(ctx, buf, pitch_px, margin, bar_y, cw, 4, c_cyan);
        fill_rect(ctx, buf, pitch_px, margin, bar_y, 2, sticky_h, c_border);
        fill_rect(ctx, buf, pitch_px, margin + cw - 2, bar_y, 2, sticky_h, c_border);

        /* Bottom scroll progress bar embedded along sticky header lower edge */
        int prog_pct = (ctx->max_scroll_y > 0) ? (int)(((int64_t)ctx->scroll_y * 100) / ctx->max_scroll_y) : 0;
        draw_bar(ctx, buf, pitch_px, margin, bar_y + sticky_h - 4, cw, 4, prog_pct, c_track, c_cyan);

        /* Row 1: Brand + Device Model (left) | Uptime + Ready Badge (right) */
        int sy1 = bar_y + 12;
        int adv = 8 * scale;
        draw_text(ctx, buf, pitch_px, margin + pad_x, sy1, scale, 14, "SPIRALGALAXY", c_cyan);
        snprintf(line, sizeof(line), " %s", t->model);
        draw_text(ctx, buf, pitch_px, margin + pad_x + 12 * adv, sy1, scale, 18, line, c_white);

        char up_txt[32];
        snprintf(up_txt, sizeof(up_txt), "UP %02ld:%02ld:%02ld ",
                 t->up_s / 3600, (t->up_s % 3600) / 60, t->up_s % 60);
        int up_w = (int)strlen(up_txt) * adv;
        int right_x = margin + cw - pad_x - badge_w;
        draw_text(ctx, buf, pitch_px, right_x, sy1, scale, 8, badge,
                  (overlay_ok && health_ok) ? c_green : c_amber);
        draw_text(ctx, buf, pitch_px, right_x - up_w, sy1, scale, 16, up_txt, c_muted);

        /* Row 2: Color-coded live status summary */
        int sy2 = sy1 + slh;
        int sx = margin + pad_x;
        int sx_max = margin + cw - pad_x;
        const char *st_mode = overlay_ok ? "OVERLAY" : "BOOTING";
        const char *st_wifi = wifi_ok ? "WIFI UP" : "WIFI --";
        char seg_bat[32], seg_ram[24], seg_pct[16];
        snprintf(seg_bat, sizeof(seg_bat), "BAT %d%% %ld.%ldC",
                 t->bat_pct, t->t10 / 10, labs(t->t10 % 10));
        snprintf(seg_ram, sizeof(seg_ram), "RAM %d%%", t->mem_pct);
        snprintf(seg_pct, sizeof(seg_pct), "%d%%", prog_pct);

        uint32_t c_sep = hex_color(ctx, 0x475569);
        struct { const char *txt; uint32_t col; } segs[] = {
            { st_mode, overlay_ok ? c_green : c_amber },
            { " | ", c_sep },
            { st_wifi, wifi_ok ? c_green : c_amber },
            { " | ", c_sep },
            { seg_bat, (t->bat_pct >= 20) ? c_white : c_amber },
            { " | ", c_sep },
            { seg_ram, c_cyan },
            { " | ", c_sep },
            { seg_pct, c_muted },
        };
        for (size_t i = 0; i < sizeof(segs) / sizeof(segs[0]); i++) {
            int slen = (int)strlen(segs[i].txt);
            if (sx + slen * adv > sx_max) break;
            draw_text(ctx, buf, pitch_px, sx, sy2, scale, slen, segs[i].txt, segs[i].col);
            sx += slen * adv;
        }

        /* Restore viewport clip for scrollbar */
        ctx->clip_top = top_inset;
        ctx->clip_bot = (int)ctx->height - bot_inset;
    }

    /* Right-edge scrollbar indicator inside safe viewport (below sticky header if visible) */
    if (ctx->max_scroll_y > 0) {
        int sb_w = (ctx->width >= 900) ? 8 : 4;
        int sb_x = (int)ctx->width - (margin / 2) - (sb_w / 2);
        int track_y = ctx->clip_top + sticky_vis + 10;
        int track_h = ctx->clip_bot - track_y - 8;
        if (track_h > 80) {
            int thumb_h = (int)(((int64_t)track_h * view_h) / total_h);
            if (thumb_h < 64) thumb_h = 64;
            if (thumb_h > track_h) thumb_h = track_h;
            int thumb_y = track_y + (int)(((int64_t)(track_h - thumb_h) * ctx->scroll_y) / ctx->max_scroll_y);
            bool active_sb = ctx->dragging || ctx->velocity_y != 0 ||
                             (monotonic_ms() - ctx->last_scroll_ms) < 1200;
            fill_rect(ctx, buf, pitch_px, sb_x, track_y, sb_w, track_h, c_track);
            fill_rect(ctx, buf, pitch_px, sb_x, thumb_y, sb_w, thumb_h, active_sb ? c_cyan : c_muted);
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
    scan_input_devices(&ctx);

    struct sys_telemetry *telem = (struct sys_telemetry *)calloc(1, sizeof(*telem));
    char *kbuf = (char *)malloc(KLOG_BUF_BYTES);
    if (!telem || !kbuf) {
        log_msg("OOM allocating telemetry buffers");
        free(telem);
        free(kbuf);
        free(ctx.shadow);
        free(ctx.prev_frame);
        if (g_log) fclose(g_log);
        return 1;
    }

    uint64_t last_telem_ms = 0;
    bool need_render = true;

    while (!g_stop) {
        uint64_t now = monotonic_ms();

        /* Periodically re-scan input devices if touchscreen hasn't probed yet */
        if (!ctx.has_touch && (now - ctx.last_input_scan_ms) >= 3000) {
            scan_input_devices(&ctx);
            if (ctx.has_touch) need_render = true;
        }

        /* Refresh /proc, /sys, and kernel log every 2 seconds (never mid-drag) */
        if (!ctx.dragging && (last_telem_ms == 0 || (now - last_telem_ms) >= 2000)) {
            refresh_telemetry(telem, kbuf);
            last_telem_ms = now;
            need_render = true;
        }

        /* Apply smooth inertia coasting after finger lift */
        if (!ctx.dragging && ctx.velocity_y != 0) {
            int prev_y = ctx.scroll_y;
            ctx.scroll_y += ctx.velocity_y;
            clamp_scroll(&ctx);
            ctx.velocity_y = (ctx.velocity_y * 82) / 100;
            if (ctx.velocity_y > -2 && ctx.velocity_y < 2) ctx.velocity_y = 0;
            if (ctx.scroll_y != prev_y) {
                ctx.last_scroll_ms = now;
                need_render = true;
            }
        }

        if (need_render) {
            render_frame(&ctx, telem);
            need_render = false;
        }

        /* Wait for touch/key input or next frame/telemetry tick */
        int timeout_ms = 2000;
        if (ctx.dragging || ctx.velocity_y != 0) {
            timeout_ms = 16; /* ~60 FPS while scrolling / coasting */
        } else {
            uint64_t since_telem = monotonic_ms() - last_telem_ms;
            if (since_telem < 2000) timeout_ms = (int)(2000 - since_telem);
            else timeout_ms = 50;
            /* Fade scrollbar back to muted cleanly after 1.2s */
            uint64_t since_scroll = monotonic_ms() - ctx.last_scroll_ms;
            if (ctx.last_scroll_ms != 0 && since_scroll < 1250) {
                int rem_sb = (int)(1250 - since_scroll);
                if (rem_sb < timeout_ms) timeout_ms = rem_sb;
            }
        }

        struct pollfd pfds[MAX_INPUT_DEVS];
        for (int i = 0; i < ctx.num_inputs; i++) {
            pfds[i].fd = ctx.inputs[i].fd;
            pfds[i].events = POLLIN;
            pfds[i].revents = 0;
        }

        int pr = (ctx.num_inputs > 0) ? poll(pfds, (nfds_t)ctx.num_inputs, timeout_ms)
                                      : poll(NULL, 0, timeout_ms);
        if (pr > 0) {
            for (int i = 0; i < ctx.num_inputs; i++) {
                if (pfds[i].revents & POLLIN) {
                    if (drain_input_dev(&ctx, &ctx.inputs[i])) {
                        need_render = true;
                    }
                }
            }
        }
    }

    for (int i = 0; i < ctx.num_inputs; i++) close(ctx.inputs[i].fd);
    free(telem);
    free(kbuf);
    free(ctx.shadow);
    free(ctx.prev_frame);
    if (g_log) fclose(g_log);
    return 0;
}
