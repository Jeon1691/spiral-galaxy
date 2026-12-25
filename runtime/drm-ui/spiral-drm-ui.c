// SPDX-License-Identifier: GPL-2.0-only
/*
 * spiral-drm-ui: Minimal, zero-dependency DRM/KMS + fbdev touch-interactive
 * status dashboard & live kernel console for SpiralGalaxy ARM64 devices.
 *
 * Features:
 * - Dual backend: Linux DRM/KMS (/dev/dri/card0, single SETCRTC + double-buffered
 *   PAGE_FLIP waiting for DRM_EVENT_FLIP_COMPLETE) with automatic /dev/fb0
 *   fallback (32-bit XRGB/XBGR and 16-bit RGB565).
 * - Safe-area insets for rounded-corner / punch-hole OLED displays.
 * - Native evdev multi-touch & volume-key scrolling with 60 FPS inertia.
 * - Interactive bottom tab bar ([STATUS] [LOGS] [NET] [POWER]), tap-to-top
 *   pinned sticky summary header, and error-only kernel log filter toggle.
 * - OLED burn-in protection: configurable idle auto-sleep (backlight off +
 *   all-black OLED frame) with instant touch or power-button wake.
 * - Headless `--self-test` mode for offline CI rendering & interaction checks.
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <ctype.h>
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
#include <linux/fb.h>
#include <linux/input.h>

#include "font8x16.h"

#define MAX_INPUT_DEVS 16
#define MAX_KLOG_LINES 120
#define MAX_SVC_LINES 12
#define MAX_CTR_LINES 8
#define MAX_THERM_CH 12
#define HIST_SAMPLES 60
#define KLOG_BUF_BYTES 65536
#define DEFAULT_IDLE_SLEEP_SEC 120

enum display_backend {
    BACKEND_NONE = 0,
    BACKEND_DRM,
    BACKEND_FBDEV,
    BACKEND_HEADLESS,
};

enum ui_tab {
    TAB_STATUS = 0,
    TAB_SVCS   = 1,
    TAB_LOGS   = 2,
    TAB_NET    = 3,
    TAB_POWER  = 4,
    TAB_COUNT  = 5,
};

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
    bool has_keys;
    int abs_min_x;
    int abs_max_x;
    int abs_min_y;
    int abs_max_y;
    int cur_slot;
    bool active;
    int raw_x;
    int raw_y;
    bool have_last_pt;
    int down_screen_x;
    int down_screen_y;
    int last_screen_x;
    int last_screen_y;
    int drag_dist_px;
    char path[64];
    char name[96];
};

struct therm_chan {
    char label[24];
    long c10;
};

struct sys_telemetry {
    struct utsname uts;
    char model[64];
    char dt_model[96];
    char wifi_ip[64];
    char ipv4_addr[64];
    char wg0_state[64];
    char usb_ip[64];
    char ssh_port[16];
    char part_dev[32];
    char state_sz_label[24];
    char boot_mode[64];
    char boot_cnt[32];
    char boot_id[64];
    char autostart[128];
    char health[64];
    char os_label[64];
    char fixture[96];
    char wifi_st[128];
    char usb_st[128];
    char bat_guard[160];
    char services_sum[160];
    char ota_slot[128];
    int svc_count;
    char svc_lines[MAX_SVC_LINES][96];
    int ctr_count;
    char ctr_lines[MAX_CTR_LINES][96];
    int therm_count;
    struct therm_chan therm[MAX_THERM_CH];
    int reg_count;
    long up_s;
    int bat_pct;
    char bat_st[32];
    long mv;
    long ma;
    long t10;
    bool temp_is_soc;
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
    bool klog_is_err[MAX_KLOG_LINES];
};

struct rect_hit {
    int x, y, w, h;
};

struct spiral_drm {
    enum display_backend backend;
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

    /* fbdev fallback state */
    uint8_t *fb_map;
    size_t fb_map_size;
    uint32_t fb_line_len;
    uint32_t fb_bpp;

    /* Shadow buffers (32bpp ARGB/ABGR) */
    uint32_t shadow_pitch;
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

    /* Interactive UI state */
    enum ui_tab active_tab;
    bool log_errors_only;
    int dim_pct; /* 100, 60, or 30 for AMOLED software luminance dimming */
    int scroll_y;
    int max_scroll_y;
    int velocity_y;
    bool dragging;
    uint64_t last_scroll_ms;
    uint64_t last_activity_ms;
    uint64_t idle_sleep_ms;
    bool screen_sleeping;
    long saved_brightness;

    /* Live telemetry sparkline ring buffers */
    int hist_len;
    int hist_pos;
    int hist_bat[HIST_SAMPLES];
    int hist_t10[HIST_SAMPLES];

    /* Interactive hitboxes updated each render */
    struct rect_hit tab_rects[TAB_COUNT];
    struct rect_hit sticky_rect;
    bool sticky_visible;
    struct rect_hit log_filter_rect;
    bool log_filter_visible;
    struct rect_hit dim_btn_rect;
    bool dim_btn_visible;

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

static bool hit_test(const struct rect_hit *r, int x, int y) {
    return x >= r->x && x < (r->x + r->w) && y >= r->y && y < (r->y + r->h);
}

static uint32_t pack_rgb(const struct spiral_drm *ctx, uint8_t r, uint8_t g, uint8_t b) {
    if (ctx->dim_pct > 0 && ctx->dim_pct < 100) {
        r = (uint8_t)(((unsigned)r * (unsigned)ctx->dim_pct) / 100u);
        g = (uint8_t)(((unsigned)g * (unsigned)ctx->dim_pct) / 100u);
        b = (uint8_t)(((unsigned)b * (unsigned)ctx->dim_pct) / 100u);
    }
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

static void set_backlight_level(struct spiral_drm *ctx, bool wake_on) {
    if (ctx->backend == BACKEND_HEADLESS) return;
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
            if (max_v <= 0) continue;
            long cur_v = 0;
            if (read_first_line(cur_p, cur_s, sizeof(cur_s)))
                cur_v = strtol(cur_s, NULL, 10);

            long target = cur_v;
            if (!wake_on) {
                if (cur_v > 0) ctx->saved_brightness = cur_v;
                target = 0;
            } else {
                if (cur_v <= max_v / 10) {
                    target = (ctx->saved_brightness > max_v / 10)
                                 ? ctx->saved_brightness
                                 : (max_v * 45) / 100;
                    if (target < 1) target = 1;
                }
            }
            if (target != cur_v) {
                int fd = open(cur_p, O_WRONLY | O_CLOEXEC);
                if (fd >= 0) {
                    char buf[32];
                    int len = snprintf(buf, sizeof(buf), "%ld\n", target);
                    ssize_t w = write(fd, buf, (size_t)len);
                    (void)w;
                    close(fd);
                    log_msg("BACKLIGHT %s: %ld -> %ld (max=%ld wake=%d)",
                            de->d_name, cur_v, target, max_v, (int)wake_on);
                }
            }
        }
        closedir(d);
        return;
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
    if (ctx->backend == BACKEND_HEADLESS) return;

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
        bool has_keys = false;
        int min_x = 0, max_x = (int)ctx->width;
        int min_y = 0, max_y = (int)ctx->height;

        if (ioctl(fd, EVIOCGBIT(0, sizeof(ev_bits)), ev_bits) >= 0) {
            if (test_bit(ev_bits, EV_ABS) &&
                ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs_bits)), abs_bits) >= 0) {
                struct input_absinfo ax, ay;
                memset(&ax, 0, sizeof(ax));
                memset(&ay, 0, sizeof(ay));
                if (test_bit(abs_bits, ABS_MT_POSITION_Y)) {
                    is_touch = true;
                    is_mt = true;
                    if (ioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), &ax) == 0 && ax.maximum > ax.minimum) {
                        min_x = ax.minimum;
                        max_x = ax.maximum;
                    }
                    if (ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &ay) == 0 && ay.maximum > ay.minimum) {
                        min_y = ay.minimum;
                        max_y = ay.maximum;
                    }
                } else if (test_bit(abs_bits, ABS_Y)) {
                    is_touch = true;
                    is_mt = false;
                    if (ioctl(fd, EVIOCGABS(ABS_X), &ax) == 0 && ax.maximum > ax.minimum) {
                        min_x = ax.minimum;
                        max_x = ax.maximum;
                    }
                    if (ioctl(fd, EVIOCGABS(ABS_Y), &ay) == 0 && ay.maximum > ay.minimum) {
                        min_y = ay.minimum;
                        max_y = ay.maximum;
                    }
                }
            }
            if (test_bit(ev_bits, EV_KEY) &&
                ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(key_bits)), key_bits) >= 0) {
                if (test_bit(key_bits, KEY_VOLUMEUP) ||
                    test_bit(key_bits, KEY_VOLUMEDOWN) ||
                    test_bit(key_bits, KEY_POWER)) {
                    has_keys = true;
                }
            }
        }

        if (!is_touch && !has_keys) {
            close(fd);
            continue;
        }

        struct input_dev *dev = &ctx->inputs[ctx->num_inputs++];
        memset(dev, 0, sizeof(*dev));
        dev->fd = fd;
        dev->is_touch = is_touch;
        dev->is_mt = is_mt;
        dev->has_keys = has_keys;
        dev->abs_min_x = min_x;
        dev->abs_max_x = max_x;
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
        log_msg("INPUT_ATTACH %s name='%s' touch=%d mt=%d keys=%d x=[%d..%d] y=[%d..%d]",
                dev->path, dev->name, (int)is_touch, (int)is_mt, (int)has_keys,
                dev->abs_min_x, dev->abs_max_x, dev->abs_min_y, dev->abs_max_y);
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

static bool handle_tap(struct spiral_drm *ctx, int sx, int sy) {
    for (int t = 0; t < TAB_COUNT; t++) {
        if (hit_test(&ctx->tab_rects[t], sx, sy)) {
            if (ctx->active_tab != (enum ui_tab)t) {
                ctx->active_tab = (enum ui_tab)t;
                ctx->scroll_y = 0;
                ctx->velocity_y = 0;
                return true;
            }
            if (ctx->scroll_y > 0) {
                ctx->scroll_y = 0;
                ctx->velocity_y = 0;
                return true;
            }
            return false;
        }
    }
    if (ctx->sticky_visible && hit_test(&ctx->sticky_rect, sx, sy)) {
        ctx->scroll_y = 0;
        ctx->velocity_y = 0;
        return true;
    }
    if (ctx->log_filter_visible && hit_test(&ctx->log_filter_rect, sx, sy)) {
        ctx->log_errors_only = !ctx->log_errors_only;
        ctx->scroll_y = 0;
        ctx->velocity_y = 0;
        return true;
    }
    if (ctx->dim_btn_visible && hit_test(&ctx->dim_btn_rect, sx, sy)) {
        if (ctx->dim_pct == 0 || ctx->dim_pct >= 100) ctx->dim_pct = 60;
        else if (ctx->dim_pct >= 60) ctx->dim_pct = 30;
        else ctx->dim_pct = 100;
        log_msg("AMOLED_DIM pct=%d", ctx->dim_pct);
        return true;
    }
    return false;
}

static bool wake_screen_if_sleeping(struct spiral_drm *ctx) {
    ctx->last_activity_ms = monotonic_ms();
    if (ctx->screen_sleeping) {
        ctx->screen_sleeping = false;
        set_backlight_level(ctx, true);
        log_msg("OLED_WAKE");
        return true;
    }
    return false;
}

static bool drain_input_dev(struct spiral_drm *ctx, struct input_dev *dev) {
    struct input_event evs[64];
    bool changed = false;
    int span_x = dev->abs_max_x - dev->abs_min_x;
    int span_y = dev->abs_max_y - dev->abs_min_y;
    if (span_x <= 0) span_x = (int)ctx->width;
    if (span_y <= 0) span_y = (int)ctx->height;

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
                                    bool woke = wake_screen_if_sleeping(ctx);
                                    dev->active = !woke; /* Consume wake touch safely */
                                    dev->have_last_pt = false;
                                    dev->drag_dist_px = 0;
                                    ctx->dragging = dev->active;
                                    ctx->velocity_y = 0;
                                    ctx->touch_events_seen++;
                                    if (woke) changed = true;
                                } else {
                                    if (dev->active && dev->have_last_pt && dev->drag_dist_px < 24) {
                                        if (handle_tap(ctx, dev->down_screen_x, dev->down_screen_y)) {
                                            changed = true;
                                        }
                                    }
                                    dev->active = false;
                                    dev->have_last_pt = false;
                                    ctx->dragging = false;
                                }
                            } else if (e->code == ABS_MT_POSITION_X) {
                                dev->raw_x = e->value;
                            } else if (e->code == ABS_MT_POSITION_Y) {
                                dev->raw_y = e->value;
                            }
                        }
                    } else if (e->code == ABS_X) {
                        dev->raw_x = e->value;
                    } else if (e->code == ABS_Y) {
                        dev->raw_y = e->value;
                    }
                } else if (!dev->is_mt && e->type == EV_KEY && e->code == BTN_TOUCH) {
                    if (e->value) {
                        bool woke = wake_screen_if_sleeping(ctx);
                        dev->active = !woke;
                        dev->have_last_pt = false;
                        dev->drag_dist_px = 0;
                        ctx->dragging = dev->active;
                        ctx->velocity_y = 0;
                        ctx->touch_events_seen++;
                        if (woke) changed = true;
                    } else {
                        if (dev->active && dev->have_last_pt && dev->drag_dist_px < 24) {
                            if (handle_tap(ctx, dev->down_screen_x, dev->down_screen_y)) {
                                changed = true;
                            }
                        }
                        dev->active = false;
                        dev->have_last_pt = false;
                        ctx->dragging = false;
                    }
                } else if (e->type == EV_SYN && e->code == SYN_REPORT && dev->active) {
                    int sx = (int)(((int64_t)(dev->raw_x - dev->abs_min_x) * (int64_t)ctx->width) / span_x);
                    int sy = (int)(((int64_t)(dev->raw_y - dev->abs_min_y) * (int64_t)ctx->height) / span_y);
                    ctx->last_activity_ms = monotonic_ms();
                    if (!dev->have_last_pt) {
                        dev->down_screen_x = sx;
                        dev->down_screen_y = sy;
                        dev->last_screen_x = sx;
                        dev->last_screen_y = sy;
                        dev->have_last_pt = true;
                    } else {
                        int dx = sx - dev->last_screen_x;
                        int dy = sy - dev->last_screen_y;
                        dev->drag_dist_px += (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
                        if (dy != 0 && dev->drag_dist_px >= 12) {
                            int delta = -dy;
                            ctx->scroll_y += delta;
                            clamp_scroll(ctx);
                            if (delta > 120) delta = 120;
                            if (delta < -120) delta = -120;
                            ctx->velocity_y = (ctx->velocity_y + delta * 2) / 3;
                            ctx->last_scroll_ms = monotonic_ms();
                            changed = true;
                        }
                        dev->last_screen_x = sx;
                        dev->last_screen_y = sy;
                    }
                }
            }
            if (dev->has_keys && e->type == EV_KEY && (e->value == 1 || e->value == 2)) {
                if (e->code == KEY_POWER && e->value == 1) {
                    if (ctx->screen_sleeping) {
                        wake_screen_if_sleeping(ctx);
                    } else {
                        ctx->screen_sleeping = true;
                        set_backlight_level(ctx, false);
                        log_msg("OLED_SLEEP_POWER_KEY");
                    }
                    changed = true;
                } else if (e->code == KEY_VOLUMEDOWN || e->code == KEY_VOLUMEUP) {
                    if (wake_screen_if_sleeping(ctx)) {
                        changed = true;
                    } else {
                        int step = (ctx->height >= 2000) ? 240 : 120;
                        ctx->scroll_y += (e->code == KEY_VOLUMEDOWN) ? step : -step;
                        ctx->velocity_y = 0;
                        clamp_scroll(ctx);
                        ctx->last_scroll_ms = monotonic_ms();
                        changed = true;
                    }
                }
            }
        }
    }
    return changed;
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

static bool alloc_shadow_buffers(struct spiral_drm *ctx, uint32_t pitch_bytes) {
    ctx->shadow_pitch = pitch_bytes;
    ctx->frame_bytes = (size_t)pitch_bytes * (size_t)ctx->height;
    ctx->shadow = (uint32_t *)calloc(1, ctx->frame_bytes);
    ctx->prev_frame = (uint32_t *)calloc(1, ctx->frame_bytes);
    if (!ctx->shadow || !ctx->prev_frame) {
        log_msg("OOM allocating shadow buffers (%zu bytes)", ctx->frame_bytes);
        free(ctx->shadow);
        free(ctx->prev_frame);
        ctx->shadow = NULL;
        ctx->prev_frame = NULL;
        return false;
    }
    return true;
}

static bool try_drm_init(struct spiral_drm *ctx) {
    ctx->fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
    if (ctx->fd < 0) return false;
    (void)xioctl(ctx->fd, DRM_IOCTL_SET_MASTER, NULL);

    struct drm_mode_card_res res;
    memset(&res, 0, sizeof(res));
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) {
        close(ctx->fd);
        ctx->fd = -1;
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
        close(ctx->fd);
        ctx->fd = -1;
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
        close(ctx->fd);
        ctx->fd = -1;
        return false;
    }

    disable_non_main_crtcs(ctx, crtcs, res.count_crtcs);

    if (!create_dumb_fb(ctx, &ctx->fbs[0]) || !create_dumb_fb(ctx, &ctx->fbs[1])) {
        close(ctx->fd);
        ctx->fd = -1;
        return false;
    }
    if (!alloc_shadow_buffers(ctx, ctx->fbs[0].pitch)) {
        close(ctx->fd);
        ctx->fd = -1;
        return false;
    }

    ctx->backend = BACKEND_DRM;
    ctx->initialized = true;
    log_msg("DRM_UI_READY %ux%u pitch=%u fmt=0x%08x fb0=%u fb1=%u",
            ctx->width, ctx->height, ctx->fbs[0].pitch, ctx->format,
            ctx->fbs[0].fb_id, ctx->fbs[1].fb_id);
    return true;
}

static bool try_fbdev_init(struct spiral_drm *ctx) {
    int fd = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    if (fd < 0) return false;

    struct fb_var_screeninfo vinfo;
    struct fb_fix_screeninfo finfo;
    memset(&vinfo, 0, sizeof(vinfo));
    memset(&finfo, 0, sizeof(finfo));
    if (xioctl(fd, FBIOGET_VSCREENINFO, &vinfo) < 0 ||
        xioctl(fd, FBIOGET_FSCREENINFO, &finfo) < 0 ||
        vinfo.xres == 0 || vinfo.yres == 0 ||
        (vinfo.bits_per_pixel != 32 && vinfo.bits_per_pixel != 16)) {
        close(fd);
        return false;
    }

    size_t map_sz = (size_t)finfo.line_length * (size_t)vinfo.yres;
    void *ptr = mmap(NULL, map_sz, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (ptr == MAP_FAILED) {
        close(fd);
        return false;
    }

    ctx->fd = fd;
    ctx->fb_map = (uint8_t *)ptr;
    ctx->fb_map_size = map_sz;
    ctx->fb_line_len = finfo.line_length;
    ctx->fb_bpp = vinfo.bits_per_pixel;
    ctx->width = vinfo.xres;
    ctx->height = vinfo.yres;
    ctx->vrefresh = 60;
    ctx->bgr_order = (vinfo.bits_per_pixel == 32 && vinfo.red.offset == 0);
    if (!alloc_shadow_buffers(ctx, ctx->width * 4u)) {
        munmap(ptr, map_sz);
        close(fd);
        ctx->fd = -1;
        return false;
    }

    ctx->backend = BACKEND_FBDEV;
    ctx->initialized = true;
    log_msg("FBDEV_UI_READY %ux%u bpp=%u line_len=%u bgr=%d",
            ctx->width, ctx->height, ctx->fb_bpp, ctx->fb_line_len, (int)ctx->bgr_order);
    return true;
}

static bool display_init(struct spiral_drm *ctx) {
    ctx->fd = -1;
    struct timespec retry_delay = { 0, 500000000L };
    for (int i = 0; i < 40 && !g_stop; i++) {
        if (try_drm_init(ctx)) return true;
        if (i >= 4 && try_fbdev_init(ctx)) return true;
        nanosleep(&retry_delay, NULL);
    }
    if (try_fbdev_init(ctx)) return true;
    log_msg("OPEN /dev/dri/card0 and /dev/fb0 failed");
    return false;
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

static void present_fbdev(struct spiral_drm *ctx) {
    uint32_t pitch_px = ctx->shadow_pitch / 4;
    if (ctx->fb_bpp == 32) {
        size_t row_bytes = (size_t)ctx->width * 4u;
        for (uint32_t y = 0; y < ctx->height; y++) {
            memcpy(ctx->fb_map + (size_t)y * ctx->fb_line_len,
                   ctx->shadow + (size_t)y * pitch_px,
                   row_bytes);
        }
    } else if (ctx->fb_bpp == 16) {
        for (uint32_t y = 0; y < ctx->height; y++) {
            const uint32_t *src = ctx->shadow + (size_t)y * pitch_px;
            uint16_t *dst = (uint16_t *)(ctx->fb_map + (size_t)y * ctx->fb_line_len);
            for (uint32_t x = 0; x < ctx->width; x++) {
                uint32_t p = src[x];
                uint16_t r = (uint16_t)((p >> 19) & 0x1fu);
                uint16_t g = (uint16_t)((p >> 10) & 0x3fu);
                uint16_t b = (uint16_t)((p >> 3) & 0x1fu);
                dst[x] = (uint16_t)((r << 11) | (g << 5) | b);
            }
        }
    }
    __sync_synchronize();
    memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
}

static void drm_present(struct spiral_drm *ctx) {
    if (ctx->crtc_enabled && memcmp(ctx->shadow, ctx->prev_frame, ctx->frame_bytes) == 0) {
        return;
    }
    if (ctx->backend == BACKEND_HEADLESS) {
        ctx->crtc_enabled = true;
        memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
        return;
    }
    if (ctx->backend == BACKEND_FBDEV) {
        ctx->crtc_enabled = true;
        present_fbdev(ctx);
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
            set_backlight_level(ctx, true);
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

static bool line_looks_like_error(const char *s, int syslog_prio) {
    if (syslog_prio >= 0 && syslog_prio <= 4) return true; /* EMERG..WARN */
    char low[160];
    size_t i = 0;
    for (; s[i] && i < sizeof(low) - 1; i++) low[i] = (char)tolower((unsigned char)s[i]);
    low[i] = '\0';
    return strstr(low, "error") != NULL ||
           strstr(low, "fail") != NULL ||
           strstr(low, "warn") != NULL ||
           strstr(low, "timeout") != NULL ||
           strstr(low, "panic") != NULL ||
           strstr(low, "oops") != NULL;
}

static void format_klog_line(char *raw, char *out, size_t cap, bool *is_err) {
    char *s = raw;
    int prio = -1;
    if (s[0] == '<') {
        char *gt = strchr(s, '>');
        if (gt) {
            prio = (int)strtol(s + 1, NULL, 10) & 7;
            s = gt + 1;
        }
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
            *is_err = line_looks_like_error(msg, prio);
            return;
        }
    }
    snprintf(out, cap, "%s", s);
    *is_err = line_looks_like_error(s, prio);
}

static bool find_battery_supply_dir(char *out, size_t cap) {
    DIR *dir = opendir("/sys/class/power_supply");
    if (dir) {
        struct dirent *de;
        while ((de = readdir(dir)) != NULL) {
            if (de->d_name[0] == '.') continue;
            char tp[320], cp[320], tval[32] = "";
            snprintf(tp, sizeof(tp), "/sys/class/power_supply/%s/type", de->d_name);
            snprintf(cp, sizeof(cp), "/sys/class/power_supply/%s/capacity", de->d_name);
            if (read_first_line(tp, tval, sizeof(tval)) &&
                strcmp(tval, "Battery") == 0 &&
                access(cp, R_OK) == 0) {
                snprintf(out, cap, "/sys/class/power_supply/%s", de->d_name);
                closedir(dir);
                return true;
            }
        }
        closedir(dir);
    }
    if (access("/sys/class/power_supply/battery/capacity", R_OK) == 0) {
        snprintf(out, cap, "/sys/class/power_supply/battery");
        return true;
    }
    return false;
}

static long read_soc_thermal_c10(void) {
    DIR *dir = opendir("/sys/class/thermal");
    if (!dir) return 0;
    long max_mc = 0;
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        if (strncmp(de->d_name, "thermal_zone", 12) != 0) continue;
        char tp[320], buf[32] = "";
        snprintf(tp, sizeof(tp), "/sys/class/thermal/%s/temp", de->d_name);
        if (read_first_line(tp, buf, sizeof(buf))) {
            long mc = strtol(buf, NULL, 10);
            if (mc >= 5000 && mc <= 125000 && mc > max_mc) max_mc = mc;
        }
    }
    closedir(dir);
    return max_mc / 100;
}

static int read_lines_file(const char *path, char dst[][96], int max_lines) {
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    int cnt = 0;
    char buf[256];
    while (cnt < max_lines && fgets(buf, sizeof(buf), f)) {
        size_t len = strlen(buf);
        while (len > 0 && (buf[len - 1] == '\n' || buf[len - 1] == '\r')) buf[--len] = '\0';
        if (len == 0) continue;
        snprintf(dst[cnt], 96, "%s", buf);
        cnt++;
    }
    fclose(f);
    return cnt;
}

static void read_hwmon_thermals(struct sys_telemetry *t) {
    t->therm_count = 0;
    DIR *hdir = opendir("/sys/class/hwmon");
    if (!hdir) return;
    struct dirent *de;
    while ((de = readdir(hdir)) != NULL && t->therm_count < MAX_THERM_CH) {
        if (strncmp(de->d_name, "hwmon", 5) != 0) continue;
        for (int ch = 1; ch <= 16 && t->therm_count < MAX_THERM_CH; ch++) {
            char ip[320], lp[320], iv[32] = "", lv[32] = "";
            snprintf(ip, sizeof(ip), "/sys/class/hwmon/%s/temp%d_input", de->d_name, ch);
            if (!read_first_line(ip, iv, sizeof(iv))) continue;
            long mc = strtol(iv, NULL, 10);
            if (mc < 5000 || mc > 125000) continue;
            snprintf(lp, sizeof(lp), "/sys/class/hwmon/%s/temp%d_label", de->d_name, ch);
            if (!read_first_line(lp, lv, sizeof(lv)) || !lv[0]) {
                snprintf(lv, sizeof(lv), "temp%d", ch);
            }
            snprintf(t->therm[t->therm_count].label, sizeof(t->therm[0].label), "%s", lv);
            t->therm[t->therm_count].c10 = mc / 100;
            t->therm_count++;
        }
    }
    closedir(hdir);
}

static int count_sysfs_dir(const char *path) {
    DIR *d = opendir(path);
    if (!d) return 0;
    int n = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] != '.') n++;
    }
    closedir(d);
    return n;
}

static void record_history(struct spiral_drm *ctx, const struct sys_telemetry *t) {
    ctx->hist_bat[ctx->hist_pos] = t->bat_pct;
    ctx->hist_t10[ctx->hist_pos] = (int)t->t10;
    ctx->hist_pos = (ctx->hist_pos + 1) % HIST_SAMPLES;
    if (ctx->hist_len < HIST_SAMPLES) ctx->hist_len++;
}

static void draw_sparkline(const struct spiral_drm *ctx, uint32_t *buf, uint32_t pitch_px,
                           int x, int y, int w, int h,
                           const int *samples, int len, int head_pos,
                           int min_v, int max_v, uint32_t bg, uint32_t border, uint32_t fg) {
    fill_rect(ctx, buf, pitch_px, x, y, w, h, bg);
    fill_rect(ctx, buf, pitch_px, x, y, w, 2, border);
    fill_rect(ctx, buf, pitch_px, x, y + h - 2, w, 2, border);
    fill_rect(ctx, buf, pitch_px, x, y, 2, h, border);
    fill_rect(ctx, buf, pitch_px, x + w - 2, y, 2, h, border);
    if (len <= 0 || max_v <= min_v) return;
    int inner_w = w - 8;
    int inner_h = h - 8;
    if (inner_w <= 0 || inner_h <= 0) return;
    int start = (len < HIST_SAMPLES) ? 0 : head_pos;
    int step = inner_w / HIST_SAMPLES;
    if (step < 2) step = 2;
    int bar_w = step > 2 ? step - 1 : step;
    int x0 = x + 4 + (HIST_SAMPLES - len) * step;
    for (int i = 0; i < len; i++) {
        int val = samples[(start + i) % HIST_SAMPLES];
        if (val < min_v) val = min_v;
        if (val > max_v) val = max_v;
        int bh = (int)(((int64_t)(val - min_v) * (int64_t)inner_h) / (max_v - min_v));
        if (bh < 2) bh = 2;
        int bx = x0 + i * step;
        if (bx + bar_w <= x + w - 4) {
            fill_rect(ctx, buf, pitch_px, bx, y + h - 4 - bh, bar_w, bh, fg);
        }
    }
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
    snprintf(t->state_sz_label, sizeof(t->state_sz_label), "256M RW");
    read_conf_val("SPIRAL_DEVICE_MODEL", t->model, sizeof(t->model));
    read_conf_val("SPIRAL_WIFI_IPV6", t->wifi_ip, sizeof(t->wifi_ip));
    read_conf_val("SPIRAL_USB_IPV6", t->usb_ip, sizeof(t->usb_ip));
    read_conf_val("SPIRAL_SSH_PORT", t->ssh_port, sizeof(t->ssh_port));
    read_conf_val("SPIRAL_PART_DEV", t->part_dev, sizeof(t->part_dev));
    char state_len_raw[32] = "";
    read_conf_val("SPIRAL_STATE_LENGTH", state_len_raw, sizeof(state_len_raw));
    if (state_len_raw[0]) {
        unsigned long long bytes = strtoull(state_len_raw, NULL, 10);
        if (bytes >= (1024ULL * 1024ULL * 1024ULL) &&
            (bytes % (1024ULL * 1024ULL * 1024ULL)) == 0) {
            snprintf(t->state_sz_label, sizeof(t->state_sz_label), "%lluG RW",
                     bytes / (1024ULL * 1024ULL * 1024ULL));
        } else if (bytes >= (1024ULL * 1024ULL)) {
            snprintf(t->state_sz_label, sizeof(t->state_sz_label), "%lluM RW",
                     bytes / (1024ULL * 1024ULL));
        }
    }
    read_first_line("/sys/firmware/devicetree/base/model", t->dt_model, sizeof(t->dt_model));

    snprintf(t->boot_mode, sizeof(t->boot_mode), "BOOTING");
    snprintf(t->boot_cnt, sizeof(t->boot_cnt), "0");
    snprintf(t->boot_id, sizeof(t->boot_id), "PENDING");
    snprintf(t->autostart, sizeof(t->autostart), "INITIALIZING");
    snprintf(t->health, sizeof(t->health), "PENDING");
    snprintf(t->os_label, sizeof(t->os_label), "LINUX ARM64");
    snprintf(t->fixture, sizeof(t->fixture), "PENDING");
    snprintf(t->wifi_st, sizeof(t->wifi_st), "WAITING");
    snprintf(t->usb_st, sizeof(t->usb_st), "PENDING");
    snprintf(t->bat_guard, sizeof(t->bat_guard), "INACTIVE (run spiral-battery-guard)");
    snprintf(t->services_sum, sizeof(t->services_sum), "NONE");
    snprintf(t->ota_slot, sizeof(t->ota_slot), "SLOT=a MODE=CONFIRMED (single-slot)");
    snprintf(t->ipv4_addr, sizeof(t->ipv4_addr), "pending");
    snprintf(t->wg0_state, sizeof(t->wg0_state), "down");
    read_first_line("/run/spiral-diag/boot-mode", t->boot_mode, sizeof(t->boot_mode));
    read_first_line("/run/spiral-diag/boot-count", t->boot_cnt, sizeof(t->boot_cnt));
    read_first_line("/proc/sys/kernel/random/boot_id", t->boot_id, sizeof(t->boot_id));
    read_first_line("/run/spiral-diag/autostart", t->autostart, sizeof(t->autostart));
    read_first_line("/run/spiral-loopback-content/health.txt", t->health, sizeof(t->health));
    read_first_line("/run/spiral-diag/os-label", t->os_label, sizeof(t->os_label));
    read_first_line("/run/spiral-diag/fixture-sha256", t->fixture, sizeof(t->fixture));
    read_first_line("/run/spiral-diag/wifi", t->wifi_st, sizeof(t->wifi_st));
    read_first_line("/run/spiral-usb.status", t->usb_st, sizeof(t->usb_st));
    read_first_line("/run/spiral-diag/battery-guard", t->bat_guard, sizeof(t->bat_guard));
    read_first_line("/run/spiral-diag/services", t->services_sum, sizeof(t->services_sum));
    read_first_line("/run/spiral-diag/ota-slot", t->ota_slot, sizeof(t->ota_slot));
    read_first_line("/run/spiral-diag/ipv4", t->ipv4_addr, sizeof(t->ipv4_addr));
    if (!read_first_line("/run/spiral-diag/wg0", t->wg0_state, sizeof(t->wg0_state))) {
        read_first_line("/sys/class/net/wg0/operstate", t->wg0_state, sizeof(t->wg0_state));
    }
    t->svc_count = read_lines_file("/run/spiral-diag/services-detail", t->svc_lines, MAX_SVC_LINES);
    t->ctr_count = read_lines_file("/run/spiral-diag/containers", t->ctr_lines, MAX_CTR_LINES);
    read_hwmon_thermals(t);
    t->reg_count = count_sysfs_dir("/sys/class/regulator");

    char up_raw[64] = "0.0";
    read_first_line("/proc/uptime", up_raw, sizeof(up_raw));
    t->up_s = strtol(up_raw, NULL, 10);

    char bat_dir[320] = "", bat_cap[16] = "0", bat_v[32] = "0", bat_cur[32] = "0", bat_t[32] = "0";
    snprintf(t->bat_st, sizeof(t->bat_st), "?");
    t->temp_is_soc = false;
    if (find_battery_supply_dir(bat_dir, sizeof(bat_dir))) {
        char p[384];
        snprintf(p, sizeof(p), "%s/capacity", bat_dir);
        read_first_line(p, bat_cap, sizeof(bat_cap));
        snprintf(p, sizeof(p), "%s/status", bat_dir);
        read_first_line(p, t->bat_st, sizeof(t->bat_st));
        snprintf(p, sizeof(p), "%s/voltage_now", bat_dir);
        read_first_line(p, bat_v, sizeof(bat_v));
        snprintf(p, sizeof(p), "%s/current_now", bat_dir);
        read_first_line(p, bat_cur, sizeof(bat_cur));
        snprintf(p, sizeof(p), "%s/temp", bat_dir);
        read_first_line(p, bat_t, sizeof(bat_t));
    }
    t->bat_pct = (int)strtol(bat_cap, NULL, 10);
    t->mv = strtol(bat_v, NULL, 10) / 1000;
    t->ma = strtol(bat_cur, NULL, 10) / 1000;
    t->t10 = strtol(bat_t, NULL, 10);
    if (t->t10 <= 0) {
        long soc_t10 = read_soc_thermal_c10();
        if (soc_t10 > 0) {
            t->t10 = soc_t10;
            t->temp_is_soc = true;
        }
    }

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
            format_klog_line(raw_lines[i], t->klog_lines[i], sizeof(t->klog_lines[i]), &t->klog_is_err[i]);
        }
        t->klog_count = nlines;
    }
}

static void render_frame(struct spiral_drm *ctx, const struct sys_telemetry *t) {
    uint32_t *buf = ctx->shadow;
    uint32_t pitch_px = ctx->shadow_pitch / 4;

    if (ctx->screen_sleeping) {
        /* Pure zero black frame prevents OLED pixel wear during idle sleep */
        fill_rect_raw(ctx, buf, pitch_px, 0, 0, (int)ctx->width, (int)ctx->height,
                      hex_color(ctx, 0x000000));
        drm_present(ctx);
        return;
    }

    uint32_t c_bg      = hex_color(ctx, 0x050810);
    uint32_t c_card    = hex_color(ctx, 0x0D1526);
    uint32_t c_tab_bg  = hex_color(ctx, 0x0A1120);
    uint32_t c_tab_act = hex_color(ctx, 0x13233F);
    uint32_t c_border  = hex_color(ctx, 0x1E2D45);
    uint32_t c_sep     = hex_color(ctx, 0x475569);
    uint32_t c_track   = hex_color(ctx, 0x1A253A);
    uint32_t c_cyan    = hex_color(ctx, 0x38BDF8);
    uint32_t c_white   = hex_color(ctx, 0xF8FAFC);
    uint32_t c_muted   = hex_color(ctx, 0x94A3B8);
    uint32_t c_green   = hex_color(ctx, 0x22C55E);
    uint32_t c_amber   = hex_color(ctx, 0xF59E0B);
    uint32_t c_red     = hex_color(ctx, 0xF87171);
    uint32_t c_console = hex_color(ctx, 0xCBD5E1);

    fill_rect_raw(ctx, buf, pitch_px, 0, 0, (int)ctx->width, (int)ctx->height, c_bg);

    int scale       = (ctx->width >= 900) ? 2 : 1;
    int title_scale = (ctx->width >= 900) ? 3 : 2;
    int log_scale   = (ctx->width >= 1000) ? 2 : 1;
    int lh          = 16 * scale + 10;
    int margin      = (ctx->width >= 900) ? (int)((ctx->width * 45) / 1000) : 16;
    int top_inset   = (ctx->height >= 2000) ? (int)((ctx->height * 75) / 1000) : 24;
    int bot_inset   = (ctx->height >= 2000) ? (int)((ctx->height * 60) / 1000) : 20;
    int tab_bar_h   = (scale >= 2) ? 92 : 48;
    int gap         = (ctx->height >= 2000) ? 20 : 12;
    int pad_x       = (ctx->width >= 900) ? 24 : 14;
    int cw          = (int)ctx->width - margin * 2;
    int max_cols    = (cw - pad_x * 2) / (8 * scale);

    int tab_bar_y = (int)ctx->height - bot_inset - tab_bar_h;
    ctx->clip_top = top_inset;
    ctx->clip_bot = tab_bar_y - 12;
    int view_h    = ctx->clip_bot - ctx->clip_top;

    ctx->sticky_visible = false;
    ctx->log_filter_visible = false;
    ctx->dim_btn_visible = false;

    int hdr_h  = 22 + 16 * title_scale + 14 + lh * 2 + 16;
    int s1_h   = 16 + lh * 8 + 14;
    int s2_h   = 16 + lh * 7 + 14;
    int bar_h  = (scale >= 2) ? 14 : 8;
    int bar_w  = cw - pad_x * 2;
    int s3_h   = 16 + lh * 3 + (bar_h + 14) * 2 + 12;
    int s4_h   = 16 + lh * 3 + 14;
    int log_lh = 16 * log_scale + 6;
    int spark_h = (scale >= 2) ? 112 : 64;
    int svc_rows = (t->svc_count > 0 ? t->svc_count : 1) + (t->ctr_count > 0 ? t->ctr_count : 1);
    int svcs_h = 16 + lh * 4 + svc_rows * log_lh + 24;
    int therm_rows = t->therm_count > 0 ? t->therm_count : 1;
    int therm_h = 16 + lh + therm_rows * (lh + bar_h + 4) + 14;
    int p2_h = 16 + lh * 5 + 14;
    int p3_h = 16 + lh * 3 + (spark_h + 16) * 2 + 16;

    /* Count visible log lines according to active filter */
    int shown_logs = 0;
    for (int i = 0; i < t->klog_count; i++) {
        if (ctx->active_tab == TAB_LOGS && ctx->log_errors_only && !t->klog_is_err[i]) continue;
        shown_logs++;
    }
    int log_n = shown_logs > 0 ? shown_logs : 1;
    int s5_h  = 16 + lh + 10 + log_n * log_lh + 18;

    int total_h = 0;
    if (ctx->active_tab == TAB_STATUS) {
        total_h = hdr_h + gap + s1_h + gap + s2_h + gap + s3_h + gap + s4_h + gap + s5_h;
    } else if (ctx->active_tab == TAB_SVCS) {
        total_h = hdr_h + gap + svcs_h + gap + therm_h;
    } else if (ctx->active_tab == TAB_LOGS) {
        total_h = hdr_h + gap + s5_h;
    } else if (ctx->active_tab == TAB_NET) {
        total_h = hdr_h + gap + s2_h + gap + s4_h;
    } else {
        total_h = hdr_h + gap + s3_h + gap + p2_h + gap + p3_h;
    }

    ctx->max_scroll_y = (total_h > view_h) ? (total_h - view_h) : 0;
    clamp_scroll(ctx);

    bool overlay_ok = (strcmp(t->boot_mode, "DISK_OVERLAY") == 0);
    bool health_ok  = (strcmp(t->health, "SPIRAL_DEBIAN_OK") == 0 ||
                       strcmp(t->health, "SPIRAL_ROOTFS_OK") == 0);
    bool wifi_ok    = (strncmp(t->wifi_st, "WIFI_CONNECTED", 14) == 0);
    const char *badge = (overlay_ok && health_ok) ? "[READY]" : "[BOOT ]";
    int badge_w = 7 * 8 * scale;
    const char *be_name = (ctx->backend == BACKEND_DRM)
                              ? "DRM"
                              : ((ctx->backend == BACKEND_FBDEV) ? "FBDEV" : "HEADLESS");

    int vy = top_inset - ctx->scroll_y;
    char line[256];

    /* Shared Hero Header Card */
    draw_card(ctx, buf, pitch_px, margin, vy, cw, hdr_h, c_card, c_border, c_cyan, true);
    int y = vy + 22;
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, title_scale, 24, "SPIRALGALAXY", c_cyan);
    draw_text(ctx, buf, pitch_px, margin + cw - pad_x - badge_w, y + 6, scale, 8,
              badge, (overlay_ok && health_ok) ? c_green : c_amber);
    y += 16 * title_scale + 14;
    snprintf(line, sizeof(line), "%s // %s (%s)",
             t->os_label[0] ? t->os_label : "LINUX ARM64",
             t->model, t->dt_model[0] ? t->dt_model : t->uts.machine);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
    y += lh;
    snprintf(line, sizeof(line), "KERNEL %s | UP %02ld:%02ld:%02ld | %s %ux%u",
             t->uts.release, t->up_s / 3600, (t->up_s % 3600) / 60, t->up_s % 60,
             be_name, ctx->width, ctx->height);
    draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
    vy += hdr_h + gap;

    if (ctx->active_tab == TAB_STATUS) {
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
        snprintf(line, sizeof(line), "STORAGE : %s guarded-sd (768M RO + %s)",
                 t->part_dev[0] ? t->part_dev : "/dev/sda24",
                 t->state_sz_label[0] ? t->state_sz_label : "256M RW");
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
        y += lh;
        snprintf(line, sizeof(line), "A/B OTA : %s", t->ota_slot);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_cyan);
        vy += s1_h + gap;
    }

    if (ctx->active_tab == TAB_SVCS) {
        int log_cols = (cw - pad_x * 2) / (8 * log_scale);
        draw_card(ctx, buf, pitch_px, margin, vy, cw, svcs_h, c_card, c_border, c_green, false);
        y = vy + 16;
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "AUTOSTART SERVICES & PODMAN OCI", c_cyan);
        y += lh;
        snprintf(line, sizeof(line), "BOOT    : %s", t->services_sum);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_green);
        y += lh;
        snprintf(line, sizeof(line), "A/B OTA : %s", t->ota_slot);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
        y += lh;
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "SERVICES / CONTAINERS:", c_muted);
        y += lh;
        if (t->svc_count > 0) {
            for (int i = 0; i < t->svc_count; i++) {
                draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols, t->svc_lines[i], c_console);
                y += log_lh;
            }
        } else {
            draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols, "(waiting for spiral-service refresh)", c_muted);
            y += log_lh;
        }
        if (t->ctr_count > 0) {
            for (int i = 0; i < t->ctr_count; i++) {
                draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols, t->ctr_lines[i], c_cyan);
                y += log_lh;
            }
        } else {
            draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols, "PODMAN  : ready (no active containers)", c_muted);
        }
        vy += svcs_h + gap;

        draw_card(ctx, buf, pitch_px, margin, vy, cw, therm_h, c_card, c_border, c_cyan, false);
        y = vy + 16;
        snprintf(line, sizeof(line), "HARDWARE THERMAL SENSORS (%d channels)", t->therm_count);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_cyan);
        y += lh;
        if (t->therm_count > 0) {
            for (int i = 0; i < t->therm_count; i++) {
                long c10 = t->therm[i].c10;
                int pct = (int)((c10 * 100) / 900);
                if (pct > 100) pct = 100;
                uint32_t col = (c10 >= 700) ? c_red : ((c10 >= 550) ? c_amber : c_green);
                snprintf(line, sizeof(line), "%-14s : %ld.%ld C", t->therm[i].label, c10 / 10, labs(c10 % 10));
                draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
                y += lh - 4;
                draw_bar(ctx, buf, pitch_px, margin + pad_x, y, bar_w, bar_h, pct, c_track, col);
                y += bar_h + 8;
            }
        } else {
            draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "(no hwmon thermal channels detected)", c_muted);
        }
        vy += therm_h + gap;
    }

    if (ctx->active_tab == TAB_STATUS || ctx->active_tab == TAB_NET) {
        /* Card 2: Network & SSH */
        draw_card(ctx, buf, pitch_px, margin, vy, cw, s2_h, c_card, c_border,
                  wifi_ok ? c_green : c_amber, false);
        y = vy + 16;
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "NETWORK & SSH (KEY-ONLY)", c_cyan);
        y += lh;
        snprintf(line, sizeof(line), "WIFI    : %s", t->wifi_st);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, wifi_ok ? c_green : c_amber);
        y += lh;
        snprintf(line, sizeof(line), "LAN V4  : %s  (SSH :2223)", t->ipv4_addr);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
        y += lh;
        snprintf(line, sizeof(line), "WG0 VPN : %s", t->wg0_state);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line,
                  (strncmp(t->wg0_state, "up", 2) == 0 || strncmp(t->wg0_state, "UP", 2) == 0) ? c_green : c_muted);
        y += lh;
        snprintf(line, sizeof(line), "SSH LL6 : [%s]:%s (%s)", t->wifi_ip, t->ssh_port, t->wlan_op);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
        y += lh;
        snprintf(line, sizeof(line), "PACKETS : RX %s (%s err) | TX %s (%s err)",
                 t->rx_pkts, t->rx_err, t->tx_pkts, t->tx_err);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
        y += lh;
        snprintf(line, sizeof(line), "SSH USB : [%s]:%s | %.24s", t->usb_ip, t->ssh_port, t->usb_st);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
        vy += s2_h + gap;
    }

    if (ctx->active_tab == TAB_STATUS || ctx->active_tab == TAB_POWER) {
        /* Card 3: Power & Memory */
        draw_card(ctx, buf, pitch_px, margin, vy, cw, s3_h, c_card, c_border, c_cyan, false);
        y = vy + 16;
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "POWER & MEMORY", c_cyan);
        y += lh;
        snprintf(line, sizeof(line), "BATTERY : %d%% %s %ld.%03ldV %ldmA %ld.%ldC%s",
                 t->bat_pct, t->bat_st, t->mv / 1000, t->mv % 1000, t->ma,
                 t->t10 / 10, labs(t->t10 % 10), t->temp_is_soc ? "(SoC)" : "");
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
    }

    if (ctx->active_tab == TAB_POWER) {
        /* Card: 24/7 Longevity, AMOLED Dimmer & PMIC Status */
        draw_card(ctx, buf, pitch_px, margin, vy, cw, p2_h, c_card, c_border, c_green, false);
        y = vy + 16;
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols - 14, "24/7 POWER & OLED GUARD", c_cyan);

        int eff_dim = (ctx->dim_pct > 0 && ctx->dim_pct <= 100) ? ctx->dim_pct : 100;
        char dlbl[24];
        snprintf(dlbl, sizeof(dlbl), "[DIM:%3d%%]", eff_dim);
        int dlen = (int)strlen(dlbl);
        int dw = dlen * 8 * scale + 18;
        int dh = 16 * scale + 12;
        int dx = margin + cw - pad_x - dw;
        int dy = y - 6;
        fill_rect(ctx, buf, pitch_px, dx, dy, dw, dh, c_tab_act);
        draw_text(ctx, buf, pitch_px, dx + 9, y, scale, dlen, dlbl,
                  (eff_dim < 100) ? c_green : c_cyan);
        if (dy + dh > ctx->clip_top && dy < ctx->clip_bot) {
            ctx->dim_btn_rect.x = dx;
            ctx->dim_btn_rect.y = dy;
            ctx->dim_btn_rect.w = dw;
            ctx->dim_btn_rect.h = dh;
            ctx->dim_btn_visible = true;
        }

        y += lh;
        snprintf(line, sizeof(line), "GUARD   : %s", t->bat_guard);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_white);
        y += lh;
        if (ctx->idle_sleep_ms > 0) {
            snprintf(line, sizeof(line), "SLEEP   : AUTO OLED OFF %lus (tap/power wakes)",
                     (unsigned long)(ctx->idle_sleep_ms / 1000u));
        } else {
            snprintf(line, sizeof(line), "SLEEP   : ALWAYS ON (power key toggles OLED)");
        }
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
        y += lh;
        snprintf(line, sizeof(line), "PMIC    : %d kernel regulators | %ld mA batt", t->reg_count, t->ma);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
        y += lh;
        snprintf(line, sizeof(line), "BACKEND : %s %ux%u@%uHz | OLED LUM %d%%",
                 be_name, ctx->width, ctx->height, ctx->vrefresh, eff_dim);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_muted);
        vy += p2_h + gap;

        /* Card: Live Sparkline History Graphs */
        draw_card(ctx, buf, pitch_px, margin, vy, cw, p3_h, c_card, c_border, c_cyan, false);
        y = vy + 16;
        snprintf(line, sizeof(line), "LIVE TELEMETRY HISTORY (%d/%d samples)", ctx->hist_len, HIST_SAMPLES);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_cyan);
        y += lh;
        snprintf(line, sizeof(line), "TEMP TREND (20..80C) : now %ld.%ldC", t->t10 / 10, labs(t->t10 % 10));
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_amber);
        y += lh - 4;
        draw_sparkline(ctx, buf, pitch_px, margin + pad_x, y, bar_w, spark_h,
                       ctx->hist_t10, ctx->hist_len, ctx->hist_pos, 200, 800,
                       c_tab_bg, c_border, (t->t10 >= 650) ? c_red : c_amber);
        y += spark_h + 16;
        snprintf(line, sizeof(line), "BATTERY SOC TREND (0..100%%) : now %d%%", t->bat_pct);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, line, c_green);
        y += lh - 4;
        draw_sparkline(ctx, buf, pitch_px, margin + pad_x, y, bar_w, spark_h,
                       ctx->hist_bat, ctx->hist_len, ctx->hist_pos, 0, 100,
                       c_tab_bg, c_border, c_green);
        vy += p3_h + gap;
    }

    if (ctx->active_tab == TAB_STATUS || ctx->active_tab == TAB_NET) {
        /* Card 4: Input & Hardware */
        draw_card(ctx, buf, pitch_px, margin, vy, cw, s4_h, c_card, c_border,
                  ctx->has_touch ? c_green : c_amber, false);
        y = vy + 16;
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols, "INPUT & HARDWARE", c_cyan);
        y += lh;
        if (ctx->has_touch) {
            snprintf(line, sizeof(line), "TOUCH   : READY (%s) - swipe/tap", ctx->touch_name);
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
    }

    if (ctx->active_tab == TAB_STATUS || ctx->active_tab == TAB_LOGS) {
        /* Card 5: Scrollable Kernel Log */
        draw_card(ctx, buf, pitch_px, margin, vy, cw, s5_h, c_card, c_border, c_border, true);
        y = vy + 16;
        snprintf(line, sizeof(line), "CONSOLE & KERNEL LOG (%d lines)", shown_logs);
        draw_text(ctx, buf, pitch_px, margin + pad_x, y, scale, max_cols - 12, line, c_cyan);

        if (ctx->active_tab == TAB_LOGS) {
            const char *flbl = ctx->log_errors_only ? "[ERR ONLY]" : "[ALL LOGS]";
            int flen = (int)strlen(flbl);
            int fw = flen * 8 * scale + 20;
            int fh = 16 * scale + 12;
            int fx = margin + cw - pad_x - fw;
            int fy = y - 6;
            fill_rect(ctx, buf, pitch_px, fx, fy, fw, fh,
                      ctx->log_errors_only ? hex_color(ctx, 0x3B1822) : c_tab_act);
            draw_text(ctx, buf, pitch_px, fx + 10, y, scale, flen, flbl,
                      ctx->log_errors_only ? c_red : c_cyan);
            if (fy + fh > ctx->clip_top && fy < ctx->clip_bot) {
                ctx->log_filter_rect.x = fx;
                ctx->log_filter_rect.y = fy;
                ctx->log_filter_rect.w = fw;
                ctx->log_filter_rect.h = fh;
                ctx->log_filter_visible = true;
            }
        }

        y += lh;
        fill_rect(ctx, buf, pitch_px, margin + pad_x, y - 4, cw - pad_x * 2, 2, c_border);
        y += 6;

        int log_cols = (cw - pad_x * 2) / (8 * log_scale);
        int drawn = 0;
        for (int i = 0; i < t->klog_count; i++) {
            if (ctx->active_tab == TAB_LOGS && ctx->log_errors_only && !t->klog_is_err[i]) continue;
            uint32_t col = t->klog_is_err[i] ? c_amber : c_console;
            draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols,
                      t->klog_lines[i], col);
            y += log_lh;
            drawn++;
        }
        if (drawn == 0) {
            draw_text(ctx, buf, pitch_px, margin + pad_x, y, log_scale, log_cols,
                      "(no matching kernel log lines)", c_muted);
        }
    }

    /* Sticky Compact Summary Header when scrolled down (tap to jump to top) */
    int sticky_vis = 0;
    if (ctx->scroll_y > 40) {
        int slh = 16 * scale + 6;
        int sticky_h = 14 + slh * 2 + 12;
        sticky_vis = ctx->scroll_y - 40;
        if (sticky_vis > sticky_h) sticky_vis = sticky_h;

        int bar_y = top_inset - sticky_h + sticky_vis;
        ctx->clip_top = top_inset;
        ctx->clip_bot = top_inset + sticky_vis + 8;

        fill_rect(ctx, buf, pitch_px, margin, bar_y + sticky_h, cw, 8, c_bg);
        fill_rect(ctx, buf, pitch_px, margin, bar_y, cw, sticky_h, hex_color(ctx, 0x0B1528));
        fill_rect(ctx, buf, pitch_px, margin, bar_y, cw, 4, c_cyan);
        fill_rect(ctx, buf, pitch_px, margin, bar_y, 2, sticky_h, c_border);
        fill_rect(ctx, buf, pitch_px, margin + cw - 2, bar_y, 2, sticky_h, c_border);

        int prog_pct = (ctx->max_scroll_y > 0) ? (int)(((int64_t)ctx->scroll_y * 100) / ctx->max_scroll_y) : 0;
        draw_bar(ctx, buf, pitch_px, margin, bar_y + sticky_h - 4, cw, 4, prog_pct, c_track, c_cyan);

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

        int sy2 = sy1 + slh;
        int sx = margin + pad_x;
        int sx_max = margin + cw - pad_x;
        const char *st_mode = overlay_ok ? "OVERLAY" : "BOOTING";
        const char *st_wifi = wifi_ok ? "WIFI UP" : "WIFI --";
        char seg_bat[32], seg_ram[24], seg_pct[24];
        snprintf(seg_bat, sizeof(seg_bat), "BAT %d%% %ld.%ldC",
                 t->bat_pct, t->t10 / 10, labs(t->t10 % 10));
        snprintf(seg_ram, sizeof(seg_ram), "RAM %d%%", t->mem_pct);
        snprintf(seg_pct, sizeof(seg_pct), "%d%% ^TOP", prog_pct);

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

        ctx->sticky_rect.x = margin;
        ctx->sticky_rect.y = top_inset;
        ctx->sticky_rect.w = cw;
        ctx->sticky_rect.h = sticky_vis;
        ctx->sticky_visible = true;

        ctx->clip_top = top_inset;
        ctx->clip_bot = tab_bar_y - 12;
    }

    /* Right-edge scrollbar indicator inside safe viewport */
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

    /* Pinned Bottom Navigation Tab Bar inside bottom safe inset */
    ctx->clip_top = tab_bar_y;
    ctx->clip_bot = tab_bar_y + tab_bar_h;
    fill_rect(ctx, buf, pitch_px, margin, tab_bar_y, cw, tab_bar_h, c_tab_bg);
    fill_rect(ctx, buf, pitch_px, margin, tab_bar_y, cw, 2, c_border);
    fill_rect(ctx, buf, pitch_px, margin, tab_bar_y + tab_bar_h - 2, cw, 2, c_border);
    fill_rect(ctx, buf, pitch_px, margin, tab_bar_y, 2, tab_bar_h, c_border);
    fill_rect(ctx, buf, pitch_px, margin + cw - 2, tab_bar_y, 2, tab_bar_h, c_border);

    const char *tab_names[TAB_COUNT] = { "STATUS", "SVCS", "LOGS", "NET", "POWER" };
    int tab_w = cw / TAB_COUNT;
    for (int ti = 0; ti < TAB_COUNT; ti++) {
        int tx = margin + ti * tab_w;
        int tw = (ti == TAB_COUNT - 1) ? (margin + cw - tx) : tab_w;
        bool act = (ctx->active_tab == (enum ui_tab)ti);
        ctx->tab_rects[ti].x = tx;
        ctx->tab_rects[ti].y = tab_bar_y;
        ctx->tab_rects[ti].w = tw;
        ctx->tab_rects[ti].h = tab_bar_h;
        if (act) {
            fill_rect(ctx, buf, pitch_px, tx + 2, tab_bar_y + 2, tw - 4, tab_bar_h - 4, c_tab_act);
            fill_rect(ctx, buf, pitch_px, tx + 2, tab_bar_y + 2, tw - 4, 5, c_cyan);
        }
        if (ti > 0) {
            fill_rect(ctx, buf, pitch_px, tx, tab_bar_y + 12, 2, tab_bar_h - 24, c_border);
        }
        int llen = (int)strlen(tab_names[ti]);
        int text_w = llen * 8 * scale;
        int text_h = 16 * scale;
        int text_x = tx + (tw - text_w) / 2;
        int text_y = tab_bar_y + (tab_bar_h - text_h) / 2 + 2;
        draw_text(ctx, buf, pitch_px, text_x, text_y, scale, llen, tab_names[ti],
                  act ? c_cyan : c_muted);
    }

    drm_present(ctx);
}

static int run_self_test(void) {
    int rc = 1;
    struct spiral_drm ctx;
    struct sys_telemetry *telem = NULL;
    memset(&ctx, 0, sizeof(ctx));
    ctx.backend = BACKEND_HEADLESS;
    ctx.fd = -1;
    ctx.width = 1080;
    ctx.height = 2424;
    ctx.vrefresh = 60;
    ctx.has_touch = true;
    snprintf(ctx.touch_name, sizeof(ctx.touch_name), "virtual_ts");
    ctx.idle_sleep_ms = 60000;
    if (!alloc_shadow_buffers(&ctx, ctx.width * 4u)) goto out;

    telem = (struct sys_telemetry *)calloc(1, sizeof(*telem));
    if (!telem) goto out;
    snprintf(telem->model, sizeof(telem->model), "PIXEL-10");
    snprintf(telem->dt_model, sizeof(telem->dt_model), "HEADLESS SELF-TEST");
    snprintf(telem->uts.release, sizeof(telem->uts.release), "6.12.81-spiral-test");
    snprintf(telem->boot_mode, sizeof(telem->boot_mode), "DISK_OVERLAY");
    snprintf(telem->boot_cnt, sizeof(telem->boot_cnt), "5");
    snprintf(telem->health, sizeof(telem->health), "SPIRAL_DEBIAN_OK");
    snprintf(telem->wifi_st, sizeof(telem->wifi_st), "WIFI_CONNECTED");
    snprintf(telem->bat_guard, sizeof(telem->bat_guard), "BATTERY_GUARD cap=55%% window=45-60%%");
    telem->bat_pct = 55;
    telem->mv = 4120;
    telem->t10 = 315;
    telem->mem_used_mb = 512;
    telem->mem_tot_mb = 11239;
    telem->mem_pct = 5;
    telem->klog_count = 80;
    for (int i = 0; i < telem->klog_count; i++) {
        snprintf(telem->klog_lines[i], sizeof(telem->klog_lines[i]),
                 "[%4.1fs] spiral-selftest %s line %d",
                 (double)i * 0.2, (i % 10 == 0) ? "error sample" : "info sample", i);
        telem->klog_is_err[i] = (i % 10 == 0);
    }

    /* 1. Render STATUS top + scrolled sticky header + tap sticky header to return top */
    render_frame(&ctx, telem);
    if (ctx.max_scroll_y <= 0) {
        fprintf(stderr, "SELF_TEST_FAIL: expected scrollable STATUS content\n");
        goto out;
    }
    ctx.scroll_y = 300;
    render_frame(&ctx, telem);
    if (!ctx.sticky_visible) {
        fprintf(stderr, "SELF_TEST_FAIL: expected sticky header visible at scroll_y=300\n");
        goto out;
    }
    if (!handle_tap(&ctx, ctx.sticky_rect.x + 20, ctx.sticky_rect.y + 20) || ctx.scroll_y != 0) {
        fprintf(stderr, "SELF_TEST_FAIL: sticky header tap did not jump to top\n");
        goto out;
    }

    /* 2. Tap LOGS tab and toggle error-only filter */
    if (!handle_tap(&ctx, ctx.tab_rects[TAB_LOGS].x + 20, ctx.tab_rects[TAB_LOGS].y + 20) ||
        ctx.active_tab != TAB_LOGS) {
        fprintf(stderr, "SELF_TEST_FAIL: LOGS tab tap failed\n");
        goto out;
    }
    render_frame(&ctx, telem);
    if (!ctx.log_filter_visible) {
        fprintf(stderr, "SELF_TEST_FAIL: log filter button not visible on LOGS tab\n");
        goto out;
    }
    if (!handle_tap(&ctx, ctx.log_filter_rect.x + 10, ctx.log_filter_rect.y + 10) ||
        !ctx.log_errors_only) {
        fprintf(stderr, "SELF_TEST_FAIL: log filter toggle failed\n");
        goto out;
    }
    render_frame(&ctx, telem);

    /* 3. Render SVCS, NET, and POWER tabs + AMOLED dimmer pill cycle + sparklines */
    snprintf(telem->services_sum, sizeof(telem->services_sum), "AUTOSTART_DONE 10-nginx.sh:OK");
    snprintf(telem->ota_slot, sizeof(telem->ota_slot), "SLOT=b MODE=CONFIRMED GEN=2");
    telem->svc_count = 2;
    snprintf(telem->svc_lines[0], sizeof(telem->svc_lines[0]), "10-nginx.sh    enabled  running");
    snprintf(telem->svc_lines[1], sizeof(telem->svc_lines[1]), "40-caddy.sh    enabled  running");
    telem->ctr_count = 1;
    snprintf(telem->ctr_lines[0], sizeof(telem->ctr_lines[0]), "alpine-demo    Up 2 hours");
    telem->therm_count = 2;
    snprintf(telem->therm[0].label, sizeof(telem->therm[0].label), "big_cpu_0");
    telem->therm[0].c10 = 486;
    snprintf(telem->therm[1].label, sizeof(telem->therm[1].label), "gpu");
    telem->therm[1].c10 = 460;
    for (int s = 0; s < 12; s++) {
        telem->t10 = 420 + s * 10;
        telem->bat_pct = 50 + s;
        record_history(&ctx, telem);
    }

    if (!handle_tap(&ctx, ctx.tab_rects[TAB_SVCS].x + 20, ctx.tab_rects[TAB_SVCS].y + 20) ||
        ctx.active_tab != TAB_SVCS) {
        fprintf(stderr, "SELF_TEST_FAIL: SVCS tab tap failed\n");
        goto out;
    }
    render_frame(&ctx, telem);

    ctx.active_tab = TAB_NET;
    render_frame(&ctx, telem);

    ctx.active_tab = TAB_POWER;
    ctx.dim_pct = 100;
    render_frame(&ctx, telem);
    if (!ctx.dim_btn_visible) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer pill not visible on POWER tab\n");
        goto out;
    }
    if (!handle_tap(&ctx, ctx.dim_btn_rect.x + 10, ctx.dim_btn_rect.y + 10) || ctx.dim_pct != 60) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer 100->60 failed\n");
        goto out;
    }
    if (!handle_tap(&ctx, ctx.dim_btn_rect.x + 10, ctx.dim_btn_rect.y + 10) || ctx.dim_pct != 30) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer 60->30 failed\n");
        goto out;
    }
    if (!handle_tap(&ctx, ctx.dim_btn_rect.x + 10, ctx.dim_btn_rect.y + 10) || ctx.dim_pct != 100) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer 30->100 failed\n");
        goto out;
    }
    render_frame(&ctx, telem);

    /* 4. Verify OLED sleep emits an all-black pixel buffer */
    ctx.screen_sleeping = true;
    render_frame(&ctx, telem);
    uint32_t black = hex_color(&ctx, 0x000000);
    for (size_t i = 0; i < (size_t)ctx.width * (size_t)ctx.height; i += 97) {
        if (ctx.shadow[i] != black) {
            fprintf(stderr, "SELF_TEST_FAIL: non-black pixel during OLED sleep\n");
            goto out;
        }
    }

    printf("SPIRAL_DRM_UI_SELF_TEST_OK 1080x2424 tabs=5 sticky=1 filter=1 dimmer=1 sparkline=1 oled_sleep=1\n");
    rc = 0;
out:
    free(telem);
    free(ctx.shadow);
    free(ctx.prev_frame);
    return rc;
}

int main(int argc, char **argv) {
    uint64_t idle_sleep_sec = DEFAULT_IDLE_SLEEP_SEC;
    const char *env_idle = getenv("SPIRAL_UI_IDLE_SLEEP_SEC");
    if (env_idle && env_idle[0]) {
        long v = strtol(env_idle, NULL, 10);
        if (v >= 0) idle_sleep_sec = (uint64_t)v;
    }
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--self-test") == 0) {
            return run_self_test();
        } else if (strcmp(argv[i], "--idle-sleep-sec") == 0 && i + 1 < argc) {
            long v = strtol(argv[++i], NULL, 10);
            if (v >= 0) idle_sleep_sec = (uint64_t)v;
        }
    }

    signal(SIGTERM, on_sig);
    signal(SIGINT, on_sig);

    g_log = fopen("/run/spiral-diag/drm-ui.log", "w");
    if (g_log) chmod("/run/spiral-diag/drm-ui.log", 0640);
    log_msg("SPIRAL_DRM_UI_START pid=%d idle_sleep_sec=%lu",
            (int)getpid(), (unsigned long)idle_sleep_sec);

    struct spiral_drm ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.idle_sleep_ms = idle_sleep_sec * 1000u;
    ctx.last_activity_ms = monotonic_ms();

    if (!display_init(&ctx)) {
        log_msg("SPIRAL_DRM_UI_EXIT_NO_DISPLAY");
        free(ctx.shadow);
        free(ctx.prev_frame);
        if (g_log) fclose(g_log);
        return 1;
    }
    set_backlight_level(&ctx, true);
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

        /* OLED burn-in idle sleep check */
        if (!ctx.screen_sleeping && ctx.idle_sleep_ms > 0 &&
            (now - ctx.last_activity_ms) >= ctx.idle_sleep_ms) {
            ctx.screen_sleeping = true;
            ctx.velocity_y = 0;
            ctx.dragging = false;
            set_backlight_level(&ctx, false);
            log_msg("OLED_IDLE_SLEEP after %lu ms", (unsigned long)(now - ctx.last_activity_ms));
            need_render = true;
        }

        if (!ctx.has_touch && (now - ctx.last_input_scan_ms) >= 3000) {
            scan_input_devices(&ctx);
            if (ctx.has_touch && !ctx.screen_sleeping) need_render = true;
        }

        if (!ctx.screen_sleeping && !ctx.dragging &&
            (last_telem_ms == 0 || (now - last_telem_ms) >= 2000)) {
            refresh_telemetry(telem, kbuf);
            record_history(&ctx, telem);
            last_telem_ms = now;
            need_render = true;
        }

        if (!ctx.screen_sleeping && !ctx.dragging && ctx.velocity_y != 0) {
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

        int timeout_ms = 2000;
        if (ctx.screen_sleeping) {
            timeout_ms = 5000; /* Deep idle while OLED is off; wakes instantly on input */
        } else if (ctx.dragging || ctx.velocity_y != 0) {
            timeout_ms = 16;
        } else {
            uint64_t since_telem = monotonic_ms() - last_telem_ms;
            timeout_ms = (since_telem < 2000) ? (int)(2000 - since_telem) : 50;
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
    if (ctx.fb_map) munmap(ctx.fb_map, ctx.fb_map_size);
    if (ctx.fd >= 0) close(ctx.fd);
    free(telem);
    free(kbuf);
    free(ctx.shadow);
    free(ctx.prev_frame);
    if (g_log) fclose(g_log);
    return 0;
}
