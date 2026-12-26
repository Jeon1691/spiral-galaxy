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

struct network_status {
    char wifi_ip[64];
    char ipv4_addr[64];
    char wg0_state[64];
    char usb_ip[64];
    char ssh_port[16];
    char wifi_st[128];
    char usb_st[128];
    char wlan_op[32];
    char rx_pkts[32];
    char tx_pkts[32];
    char rx_err[16];
    char tx_err[16];
};

struct power_status {
    char bat_guard[160];
    int therm_count;
    struct therm_chan therm[MAX_THERM_CH];
    int reg_count;
    int bat_pct;
    char bat_st[32];
    long mv;
    long ma;
    long t10;
    bool temp_is_soc;
};

struct service_status {
    char services_sum[160];
    int svc_count;
    char svc_lines[MAX_SVC_LINES][96];
    int ctr_count;
    char ctr_lines[MAX_CTR_LINES][96];
};

struct memory_status {
    long mem_used_mb;
    long mem_tot_mb;
    int mem_pct;
    int loaded_mods;
};

struct kernel_log {
    int klog_count;
    char klog_lines[MAX_KLOG_LINES][128];
    bool klog_is_err[MAX_KLOG_LINES];
};

struct sys_telemetry {
    struct utsname uts;
    char model[64];
    char dt_model[96];
    char part_dev[32];
    char state_sz_label[24];
    char boot_mode[64];
    char boot_cnt[32];
    char boot_id[64];
    char autostart[128];
    char health[64];
    char os_label[64];
    char fixture[96];
    char ota_slot[128];
    long up_s;
    struct memory_status memory;
    struct network_status network;
    struct power_status power;
    struct service_status services;
    struct kernel_log logs;
};

struct rect_hit {
    int x;
    int y;
    int w;
    int h;
};

struct kms_state {
    uint32_t conn_id;
    uint32_t crtc_id;
    uint32_t format;
    struct drm_mode_modeinfo mode;
    struct dumb_fb fbs[2];
    int cur;
    bool crtc_enabled;
    bool flip_logged_ok;
    bool flip_logged_err;
};

struct fbdev_state {
    uint8_t *fb_map;
    size_t fb_map_size;
    uint32_t fb_line_len;
    uint32_t fb_bpp;
};

struct ui_state {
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
};

struct history {
    int hist_len;
    int hist_pos;
    int hist_bat[HIST_SAMPLES];
    int hist_t10[HIST_SAMPLES];
};

struct hitboxes {
    struct rect_hit tab_rects[TAB_COUNT];
    struct rect_hit sticky_rect;
    bool sticky_visible;
    struct rect_hit log_filter_rect;
    bool log_filter_visible;
    struct rect_hit dim_btn_rect;
    bool dim_btn_visible;
};

struct input_state {
    struct input_dev inputs[MAX_INPUT_DEVS];
    int num_inputs;
    bool has_touch;
    char touch_name[96];
    uint64_t last_input_scan_ms;
    uint64_t touch_events_seen;
};

struct spiral_drm {
    enum display_backend backend;
    int fd;
    uint32_t width;
    uint32_t height;
    uint32_t vrefresh;
    bool bgr_order;
    struct kms_state kms;
    struct fbdev_state fbdev;

    /* Shadow buffers (32bpp ARGB/ABGR) */
    uint32_t shadow_pitch;
    uint32_t *shadow;
    uint32_t *prev_frame;
    size_t frame_bytes;
    bool initialized;

    /* Safe-area viewport clipping */
    int clip_top;
    int clip_bot;

    struct ui_state ui;
    struct history history;
    struct hitboxes hit;
    struct input_state input;
};

static volatile sig_atomic_t g_stop = 0;
static FILE *g_log = NULL;

static void on_sig(int sig) {
    (void)sig;
    g_stop = 1;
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
    if (ctx->ui.dim_pct > 0 && ctx->ui.dim_pct < 100) {
        r = (uint8_t)(((unsigned)r * (unsigned)ctx->ui.dim_pct) / 100u);
        g = (uint8_t)(((unsigned)g * (unsigned)ctx->ui.dim_pct) / 100u);
        b = (uint8_t)(((unsigned)b * (unsigned)ctx->ui.dim_pct) / 100u);
    }
    if (ctx->bgr_order) {
        return 0xff000000u | ((uint32_t)b << 16) | ((uint32_t)g << 8) | (uint32_t)r;
    }
    return 0xff000000u | ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
}

static uint32_t hex_color(const struct spiral_drm *ctx, uint32_t rgb) {
    return pack_rgb(ctx, (rgb >> 16) & 0xff, (rgb >> 8) & 0xff, rgb & 0xff);
}

static void fill_rect_raw(const struct spiral_drm *ctx,
                          int x, int y, int w, int h, uint32_t col) {
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > (int)ctx->width) w = (int)ctx->width - x;
    if (y + h > (int)ctx->height) h = (int)ctx->height - y;
    if (w <= 0 || h <= 0) return;
    for (int row = y; row < y + h; row++) {
        uint32_t *dst = ctx->shadow + (size_t)row * (ctx->shadow_pitch / 4) + x;
        for (int i = 0; i < w; i++) dst[i] = col;
    }
}

static void fill_rect(const struct spiral_drm *ctx,
                      int x, int y, int w, int h, uint32_t col) {
    if (x < 0) { w += x; x = 0; }
    if (y < ctx->clip_top) { h -= (ctx->clip_top - y); y = ctx->clip_top; }
    if (x + w > (int)ctx->width) w = (int)ctx->width - x;
    if (y + h > ctx->clip_bot) h = ctx->clip_bot - y;
    if (w <= 0 || h <= 0) return;
    for (int row = y; row < y + h; row++) {
        uint32_t *dst = ctx->shadow + (size_t)row * (ctx->shadow_pitch / 4) + x;
        for (int i = 0; i < w; i++) dst[i] = col;
    }
}

static void draw_card(const struct spiral_drm *ctx,
                      struct rect_hit r, uint32_t bg, uint32_t border,
                      uint32_t accent, bool top_accent) {
    if (r.y + r.h <= ctx->clip_top || r.y >= ctx->clip_bot) return;
    fill_rect(ctx, r.x, r.y, r.w, r.h, bg);
    fill_rect(ctx, r.x, r.y, r.w, 2, border);
    fill_rect(ctx, r.x, r.y + r.h - 2, r.w, 2, border);
    fill_rect(ctx, r.x, r.y, 2, r.h, border);
    fill_rect(ctx, r.x + r.w - 2, r.y, 2, r.h, border);
    if (top_accent) {
        fill_rect(ctx, r.x, r.y, r.w, 6, accent);
    } else {
        fill_rect(ctx, r.x, r.y, 6, r.h, accent);
    }
}

static void draw_bar(const struct spiral_drm *ctx,
                     struct rect_hit r, int pct, uint32_t track, uint32_t fill) {
    if (r.y + r.h <= ctx->clip_top || r.y >= ctx->clip_bot) return;
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    fill_rect(ctx, r.x, r.y, r.w, r.h, track);
    int fw = (r.w * pct) / 100;
    if (fw > 0) fill_rect(ctx, r.x, r.y, fw, r.h, fill);
}

static void draw_glyph(const struct spiral_drm *ctx,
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
                fill_rect(ctx, px, py, scale, scale, fg);
            }
        }
    }
}

static void draw_text(const struct spiral_drm *ctx,
                      int x, int y, int scale, int max_chars, const char *s, uint32_t fg) {
    if (y + 16 * scale <= ctx->clip_top || y >= ctx->clip_bot) return;
    int adv = 8 * scale;
    for (int i = 0; s[i] && i < max_chars; i++) {
        if (x + adv > (int)ctx->width) break;
        draw_glyph(ctx, x, y, scale, (unsigned char)s[i], fg);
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

static long brightness_target(struct spiral_drm *ctx, long current, long maximum, bool wake_on) {
    if (!wake_on) {
        if (current > 0) ctx->ui.saved_brightness = current;
        return 0;
    }
    if (current > maximum / 10) return current;
    if (ctx->ui.saved_brightness > maximum / 10) return ctx->ui.saved_brightness;
    long target = (maximum * 45) / 100;
    return target < 1 ? 1 : target;
}

static void update_backlight(struct spiral_drm *ctx, const char *root, const char *name, bool wake_on) {
    char max_p[512];
    char cur_p[512];
    char max_s[64];
    char cur_s[64];
    snprintf(max_p, sizeof(max_p), "%s/%s/max_brightness", root, name);
    snprintf(cur_p, sizeof(cur_p), "%s/%s/brightness", root, name);
    if (!read_first_line(max_p, max_s, sizeof(max_s))) return;
    long max_v = strtol(max_s, NULL, 10);
    if (max_v <= 0) return;
    long cur_v = 0;
    if (read_first_line(cur_p, cur_s, sizeof(cur_s)))
        cur_v = strtol(cur_s, NULL, 10);

    long target = brightness_target(ctx, cur_v, max_v, wake_on);
    if (target == cur_v) return;
    int fd = open(cur_p, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return;
    char buf[32];
    int len = snprintf(buf, sizeof(buf), "%ld\n", target);
    ssize_t w = write(fd, buf, (size_t)len);
    (void)w;
    close(fd);
    if (g_log) fprintf(g_log, "BACKLIGHT %s: %ld -> %ld (max=%ld wake=%d)\n",
            name, cur_v, target, max_v, (int)wake_on);
}

static void set_backlight_level(struct spiral_drm *ctx, bool wake_on) {
    if (ctx->backend == BACKEND_HEADLESS) return;
    const char *roots[] = { "/run/spiral-usb-control/sys/class/backlight", "/sys/class/backlight" };
    for (size_t r = 0; r < 2; r++) {
        DIR *d = opendir(roots[r]);
        if (!d) continue;
        const struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (de->d_name[0] == '.') continue;
            update_backlight(ctx, roots[r], de->d_name, wake_on);
        }
        closedir(d);
        return;
    }
}

static bool test_bit(const unsigned char *bits, int bit) {
    return (bits[bit / 8] & (1u << (bit % 8))) != 0;
}

static bool input_path_open(const struct spiral_drm *ctx, const char *path) {
    for (int i = 0; i < ctx->input.num_inputs; i++) {
        if (strcmp(ctx->input.inputs[i].path, path) == 0) return true;
    }
    return false;
}

static void read_axis(int fd, unsigned int axis, int *minimum, int *maximum) {
    struct input_absinfo info = {0};
    if (ioctl(fd, EVIOCGABS(axis), &info) == 0 && info.maximum > info.minimum) {
        *minimum = info.minimum;
        *maximum = info.maximum;
    }
}

static void probe_touch(struct input_dev *dev) {
    unsigned char abs_bits[(ABS_MAX + 7) / 8] = {0};
    if (ioctl(dev->fd, EVIOCGBIT(EV_ABS, sizeof(abs_bits)), abs_bits) < 0) return;
    dev->is_mt = test_bit(abs_bits, ABS_MT_POSITION_Y);
    dev->is_touch = dev->is_mt || test_bit(abs_bits, ABS_Y);
    if (!dev->is_touch) return;
    read_axis(dev->fd, dev->is_mt ? ABS_MT_POSITION_X : ABS_X, &dev->abs_min_x, &dev->abs_max_x);
    read_axis(dev->fd, dev->is_mt ? ABS_MT_POSITION_Y : ABS_Y, &dev->abs_min_y, &dev->abs_max_y);
}

static bool probe_keys(int fd) {
    unsigned char key_bits[(KEY_MAX + 7) / 8] = {0};
    if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(key_bits)), key_bits) < 0) return false;
    return test_bit(key_bits, KEY_VOLUMEUP) || test_bit(key_bits, KEY_VOLUMEDOWN) ||
           test_bit(key_bits, KEY_POWER);
}

static void attach_input(struct spiral_drm *ctx, const char *path, int idx) {
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return;
    struct input_dev *dev = &ctx->input.inputs[ctx->input.num_inputs];
    memset(dev, 0, sizeof(*dev));
    dev->fd = fd;
    dev->abs_max_x = (int)ctx->width;
    dev->abs_max_y = (int)ctx->height;

    unsigned char ev_bits[(EV_MAX + 7) / 8] = {0};
    if (ioctl(fd, EVIOCGBIT(0, sizeof(ev_bits)), ev_bits) >= 0) {
        if (test_bit(ev_bits, EV_ABS)) probe_touch(dev);
        if (test_bit(ev_bits, EV_KEY)) dev->has_keys = probe_keys(fd);
    }
    if (!dev->is_touch && !dev->has_keys) {
        close(fd);
        return;
    }
    ctx->input.num_inputs++;
    snprintf(dev->path, sizeof(dev->path), "%s", path);
    if (ioctl(fd, EVIOCGNAME(sizeof(dev->name) - 1), dev->name) < 0) {
        snprintf(dev->name, sizeof(dev->name), "input%d", idx);
    }

    if (dev->is_touch && !ctx->input.has_touch) {
        ctx->input.has_touch = true;
        snprintf(ctx->input.touch_name, sizeof(ctx->input.touch_name), "%s", dev->name);
    }
    if (g_log) fprintf(g_log, "INPUT_ATTACH %s name='%s' touch=%d mt=%d keys=%d x=[%d..%d] y=[%d..%d]\n",
            dev->path, dev->name, (int)dev->is_touch, (int)dev->is_mt, (int)dev->has_keys,
            dev->abs_min_x, dev->abs_max_x, dev->abs_min_y, dev->abs_max_y);
}

static void scan_input_devices(struct spiral_drm *ctx) {
    ctx->input.last_input_scan_ms = monotonic_ms();
    if (ctx->backend == BACKEND_HEADLESS) return;

    for (int idx = 0; idx < 32 && ctx->input.num_inputs < MAX_INPUT_DEVS; idx++) {
        char path[64];
        snprintf(path, sizeof(path), "/dev/input/event%d", idx);
        if (!input_path_open(ctx, path)) attach_input(ctx, path, idx);
    }
}

static void clamp_scroll(struct spiral_drm *ctx) {
    if (ctx->ui.scroll_y < 0) {
        ctx->ui.scroll_y = 0;
        if (!ctx->ui.dragging) ctx->ui.velocity_y = 0;
    } else if (ctx->ui.scroll_y > ctx->ui.max_scroll_y) {
        ctx->ui.scroll_y = ctx->ui.max_scroll_y;
        if (!ctx->ui.dragging) ctx->ui.velocity_y = 0;
    }
}

static bool handle_tap(struct spiral_drm *ctx, int sx, int sy) {
    for (int t = 0; t < TAB_COUNT; t++) {
        if (hit_test(&ctx->hit.tab_rects[t], sx, sy)) {
            if (ctx->ui.active_tab != (enum ui_tab)t) {
                ctx->ui.active_tab = (enum ui_tab)t;
                ctx->ui.scroll_y = 0;
                ctx->ui.velocity_y = 0;
                return true;
            }
            if (ctx->ui.scroll_y > 0) {
                ctx->ui.scroll_y = 0;
                ctx->ui.velocity_y = 0;
                return true;
            }
            return false;
        }
    }
    if (ctx->hit.sticky_visible && hit_test(&ctx->hit.sticky_rect, sx, sy)) {
        ctx->ui.scroll_y = 0;
        ctx->ui.velocity_y = 0;
        return true;
    }
    if (ctx->hit.log_filter_visible && hit_test(&ctx->hit.log_filter_rect, sx, sy)) {
        ctx->ui.log_errors_only = !ctx->ui.log_errors_only;
        ctx->ui.scroll_y = 0;
        ctx->ui.velocity_y = 0;
        return true;
    }
    if (ctx->hit.dim_btn_visible && hit_test(&ctx->hit.dim_btn_rect, sx, sy)) {
        if (ctx->ui.dim_pct == 0 || ctx->ui.dim_pct >= 100) ctx->ui.dim_pct = 60;
        else if (ctx->ui.dim_pct >= 60) ctx->ui.dim_pct = 30;
        else ctx->ui.dim_pct = 100;
        if (g_log) fprintf(g_log, "AMOLED_DIM pct=%d\n", ctx->ui.dim_pct);
        return true;
    }
    return false;
}

static bool wake_screen_if_sleeping(struct spiral_drm *ctx) {
    ctx->ui.last_activity_ms = monotonic_ms();
    if (ctx->ui.screen_sleeping) {
        ctx->ui.screen_sleeping = false;
        set_backlight_level(ctx, true);
        if (g_log) fprintf(g_log, "OLED_WAKE\n");
        return true;
    }
    return false;
}

static bool set_touch_active(struct spiral_drm *ctx, struct input_dev *dev, bool pressed) {
    if (pressed) {
        bool woke = wake_screen_if_sleeping(ctx);
        dev->active = !woke; /* Consume wake touch safely */
        dev->have_last_pt = false;
        dev->drag_dist_px = 0;
        ctx->ui.dragging = dev->active;
        ctx->ui.velocity_y = 0;
        ctx->input.touch_events_seen++;
        return woke;
    }

    bool tapped = dev->active && dev->have_last_pt && dev->drag_dist_px < 24;
    bool changed = tapped && handle_tap(ctx, dev->down_screen_x, dev->down_screen_y);
    dev->active = false;
    dev->have_last_pt = false;
    ctx->ui.dragging = false;
    return changed;
}

static bool update_touch_axis(struct spiral_drm *ctx, struct input_dev *dev, const struct input_event *e) {
    if (!dev->is_mt) {
        if (e->code == ABS_X) dev->raw_x = e->value;
        if (e->code == ABS_Y) dev->raw_y = e->value;
        return false;
    }
    if (e->code == ABS_MT_SLOT) dev->cur_slot = e->value;
    if (dev->cur_slot != 0) return false;
    if (e->code == ABS_MT_TRACKING_ID) return set_touch_active(ctx, dev, e->value >= 0);
    if (e->code == ABS_MT_POSITION_X) dev->raw_x = e->value;
    if (e->code == ABS_MT_POSITION_Y) dev->raw_y = e->value;
    return false;
}

static bool sync_touch(struct spiral_drm *ctx, struct input_dev *dev) {
    int span_x = dev->abs_max_x - dev->abs_min_x;
    int span_y = dev->abs_max_y - dev->abs_min_y;
    if (span_x <= 0) span_x = (int)ctx->width;
    if (span_y <= 0) span_y = (int)ctx->height;

    int sx = (int)(((int64_t)(dev->raw_x - dev->abs_min_x) * (int64_t)ctx->width) / span_x);
    int sy = (int)(((int64_t)(dev->raw_y - dev->abs_min_y) * (int64_t)ctx->height) / span_y);
    ctx->ui.last_activity_ms = monotonic_ms();
    if (!dev->have_last_pt) {
        dev->last_screen_x = sx;
        dev->last_screen_y = sy;
        dev->down_screen_x = sx;
        dev->down_screen_y = sy;
        dev->have_last_pt = true;
        return false;
    }

    int dx = sx - dev->last_screen_x;
    int dy = sy - dev->last_screen_y;
    dev->last_screen_x = sx;
    dev->last_screen_y = sy;
    dev->drag_dist_px += abs(dx) + abs(dy);
    if (dy == 0 || dev->drag_dist_px < 12) return false;
    int delta = -dy;
    ctx->ui.scroll_y += delta;
    clamp_scroll(ctx);
    if (delta > 120) delta = 120;
    if (delta < -120) delta = -120;
    ctx->ui.velocity_y = (ctx->ui.velocity_y + delta * 2) / 3;
    ctx->ui.last_scroll_ms = monotonic_ms();
    return true;
}

static bool handle_key(struct spiral_drm *ctx, const struct input_event *e) {
    if (e->value != 1 && e->value != 2) return false;
    if (e->code == KEY_POWER && e->value == 1) {
        if (ctx->ui.screen_sleeping) {
            wake_screen_if_sleeping(ctx);
        } else {
            ctx->ui.screen_sleeping = true;
            set_backlight_level(ctx, false);
            if (g_log) fprintf(g_log, "OLED_SLEEP_POWER_KEY\n");
        }
        return true;
    }
    if (e->code != KEY_VOLUMEDOWN && e->code != KEY_VOLUMEUP) return false;
    if (wake_screen_if_sleeping(ctx)) return true;
    int step = (ctx->height >= 2000) ? 240 : 120;
    ctx->ui.scroll_y += (e->code == KEY_VOLUMEDOWN) ? step : -step;
    ctx->ui.velocity_y = 0;
    clamp_scroll(ctx);
    ctx->ui.last_scroll_ms = monotonic_ms();
    return true;
}

static bool handle_input(struct spiral_drm *ctx, struct input_dev *dev, const struct input_event *e) {
    if (dev->is_touch) {
        if (e->type == EV_ABS) return update_touch_axis(ctx, dev, e);
        if (!dev->is_mt && e->type == EV_KEY && e->code == BTN_TOUCH)
            return set_touch_active(ctx, dev, e->value != 0);
        if (e->type == EV_SYN && e->code == SYN_REPORT && dev->active)
            return sync_touch(ctx, dev);
    }
    return dev->has_keys && e->type == EV_KEY && handle_key(ctx, e);
}

static bool drain_input_dev(struct spiral_drm *ctx, struct input_dev *dev) {
    struct input_event evs[64];
    bool changed = false;

    for (;;) {
        ssize_t n = read(dev->fd, evs, sizeof(evs));
        if (n <= 0) break;
        size_t cnt = (size_t)n / sizeof(evs[0]);
        for (size_t i = 0; i < cnt; i++) {
            if (handle_input(ctx, dev, &evs[i])) changed = true;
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
        if (g_log) fprintf(g_log, "CREATE_DUMB failed: %s\n", strerror(errno));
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
            ctx->kms.format = fmts[i];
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
            ctx->kms.format = DRM_FORMAT_XRGB8888;
            ctx->bgr_order = false;
        } else {
            if (g_log) fprintf(g_log, "ADDFB2/ADDFB failed: %s\n", strerror(errno));
            return false;
        }
    }

    struct drm_mode_map_dumb mreq;
    memset(&mreq, 0, sizeof(mreq));
    mreq.handle = fb->handle;
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_MAP_DUMB, &mreq) < 0) {
        if (g_log) fprintf(g_log, "MAP_DUMB failed: %s\n", strerror(errno));
        return false;
    }
    void *ptr = mmap(NULL, (size_t)fb->size, PROT_READ | PROT_WRITE, MAP_SHARED, ctx->fd, (off_t)mreq.offset);
    if (ptr == MAP_FAILED) {
        if (g_log) fprintf(g_log, "mmap failed: %s\n", strerror(errno));
        return false;
    }
    memset(ptr, 0, (size_t)fb->size);
    fb->map = (uint32_t *)ptr;
    return true;
}

static void disable_non_main_crtcs(const struct spiral_drm *ctx, const uint32_t *crtcs, uint32_t count) {
    for (uint32_t i = 0; i < count; i++) {
        if (crtcs[i] == 0 || crtcs[i] == ctx->kms.crtc_id) continue;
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
        if (g_log) fprintf(g_log, "OOM allocating shadow buffers (%zu bytes)\n", ctx->frame_bytes);
        free(ctx->shadow);
        free(ctx->prev_frame);
        ctx->shadow = NULL;
        ctx->prev_frame = NULL;
        return false;
    }
    return true;
}

struct drm_resources {
    uint32_t crtcs[32];
    uint32_t conns[32];
    uint32_t count_crtcs;
    uint32_t count_connectors;
};

static bool get_drm_resources(int fd, struct drm_resources *out) {
    struct drm_mode_card_res res = {0};
    if (xioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) return false;
    uint32_t fbs[32] = {0};
    uint32_t encs[32] = {0};
    if (res.count_fbs > 32) res.count_fbs = 32;
    if (res.count_crtcs > 32) res.count_crtcs = 32;
    if (res.count_connectors > 32) res.count_connectors = 32;
    if (res.count_encoders > 32) res.count_encoders = 32;
    res.fb_id_ptr = (uint64_t)(uintptr_t)fbs;
    res.crtc_id_ptr = (uint64_t)(uintptr_t)out->crtcs;
    res.connector_id_ptr = (uint64_t)(uintptr_t)out->conns;
    res.encoder_id_ptr = (uint64_t)(uintptr_t)encs;
    if (xioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) return false;
    if (res.count_crtcs > 32 || res.count_connectors > 32) return false;
    out->count_crtcs = res.count_crtcs;
    out->count_connectors = res.count_connectors;
    if (g_log) fprintf(g_log, "DRM_RES conns=%u crtcs=%u encs=%u\n", res.count_connectors, res.count_crtcs, res.count_encoders);
    return true;
}

static uint32_t encoder_crtc(int fd, const struct drm_resources *res, uint32_t id, bool current) {
    struct drm_mode_get_encoder enc = { .encoder_id = id };
    if (xioctl(fd, DRM_IOCTL_MODE_GETENCODER, &enc) < 0) return 0;
    if (current && enc.crtc_id) return enc.crtc_id;
    for (uint32_t c = 0; c < res->count_crtcs; c++) {
        if (enc.possible_crtcs & (1u << c)) return res->crtcs[c];
    }
    return 0;
}

static uint32_t choose_crtc(int fd, const struct drm_resources *res,
                            const struct drm_mode_get_connector *conn, const uint32_t *encoders) {
    uint32_t id = 0;
    if (conn->encoder_id) id = encoder_crtc(fd, res, conn->encoder_id, true);
    for (uint32_t i = 0; i < conn->count_encoders && !id; i++) {
        id = encoder_crtc(fd, res, encoders[i], false);
    }
    if (!id && res->count_crtcs) id = res->crtcs[0];
    return id;
}

static struct drm_mode_modeinfo choose_mode(const struct drm_mode_modeinfo *modes, uint32_t count) {
    struct drm_mode_modeinfo chosen = modes[0];
    bool has_pref = false;
    for (uint32_t m = 0; m < count; m++) {
        if (g_log) fprintf(g_log, "DRM_MODE[%u] %ux%u@%u type=0x%x name=%s\n",
                m, modes[m].hdisplay, modes[m].vdisplay, modes[m].vrefresh,
                modes[m].type, modes[m].name);
        if (!has_pref && (modes[m].type & DRM_MODE_TYPE_PREFERRED)) {
            chosen = modes[m];
            has_pref = true;
        }
    }
    return chosen;
}

static bool try_connector(struct spiral_drm *ctx, const struct drm_resources *res,
                          uint32_t connector_id, bool *is_dsi) {
    struct drm_mode_get_connector conn;
    memset(&conn, 0, sizeof(conn));
    conn.connector_id = connector_id;
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0) return false;
    if (conn.connection != 1 || conn.count_modes == 0) return false;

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
    if (xioctl(ctx->fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0) return false;

    /* Hotplug can change the counts between discovery and the second ioctl. */
    if (!conn.count_modes || conn.count_modes > n_modes || conn.count_encoders > n_encs) return false;
    struct drm_mode_modeinfo chosen = choose_mode(modes, conn.count_modes);
    uint32_t crtc_id = choose_crtc(ctx->fd, res, &conn, c_encs);
    if (!crtc_id) return false;

    ctx->kms.conn_id = conn.connector_id;
    ctx->kms.crtc_id = crtc_id;
    ctx->kms.mode = chosen;
    ctx->width = chosen.hdisplay;
    ctx->height = chosen.vdisplay;
    ctx->vrefresh = chosen.vrefresh;
    if (g_log) fprintf(g_log, "DRM_CONN id=%u type=%u crtc=%u mode=%ux%u@%u name=%s\n",
            ctx->kms.conn_id, conn.connector_type, ctx->kms.crtc_id,
            ctx->width, ctx->height, ctx->vrefresh, chosen.name);
    *is_dsi = conn.connector_type == DRM_MODE_CONNECTOR_DSI;
    return true;
}

static bool select_connector(struct spiral_drm *ctx, const struct drm_resources *res) {
    bool found = false;
    for (uint32_t i = 0; i < res->count_connectors; i++) {
        bool is_dsi = false;
        if (!try_connector(ctx, res, res->conns[i], &is_dsi)) continue;
        found = true;
        if (is_dsi) break;
    }
    return found;
}

static bool try_drm_init(struct spiral_drm *ctx) {
    ctx->fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
    if (ctx->fd < 0) return false;
    (void)xioctl(ctx->fd, DRM_IOCTL_SET_MASTER, NULL);

    struct drm_resources res = {0};
    if (!get_drm_resources(ctx->fd, &res) || !select_connector(ctx, &res)) {
        close(ctx->fd);
        ctx->fd = -1;
        return false;
    }

    disable_non_main_crtcs(ctx, res.crtcs, res.count_crtcs);

    if (!create_dumb_fb(ctx, &ctx->kms.fbs[0]) || !create_dumb_fb(ctx, &ctx->kms.fbs[1])) {
        close(ctx->fd);
        ctx->fd = -1;
        return false;
    }
    if (!alloc_shadow_buffers(ctx, ctx->kms.fbs[0].pitch)) {
        close(ctx->fd);
        ctx->fd = -1;
        return false;
    }

    ctx->backend = BACKEND_DRM;
    ctx->initialized = true;
    if (g_log) fprintf(g_log, "DRM_UI_READY %ux%u pitch=%u fmt=0x%08x fb0=%u fb1=%u\n",
            ctx->width, ctx->height, ctx->kms.fbs[0].pitch, ctx->kms.format,
            ctx->kms.fbs[0].fb_id, ctx->kms.fbs[1].fb_id);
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
    ctx->fbdev.fb_map = (uint8_t *)ptr;
    ctx->fbdev.fb_map_size = map_sz;
    ctx->fbdev.fb_line_len = finfo.line_length;
    ctx->fbdev.fb_bpp = vinfo.bits_per_pixel;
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
    if (g_log) fprintf(g_log, "FBDEV_UI_READY %ux%u bpp=%u line_len=%u bgr=%d\n",
            ctx->width, ctx->height, ctx->fbdev.fb_bpp, ctx->fbdev.fb_line_len, (int)ctx->bgr_order);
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
    if (g_log) fprintf(g_log, "OPEN /dev/dri/card0 and /dev/fb0 failed\n");
    return false;
}

static bool flip_completed(const unsigned char *evbuf, ssize_t n) {
    ssize_t pos = 0;
    while (pos + (ssize_t)sizeof(struct drm_event) <= n) {
        struct drm_event ev;
        memcpy(&ev, evbuf + pos, sizeof(ev));
        if (ev.length == 0 || pos + (ssize_t)ev.length > n) break;
        if (ev.type == DRM_EVENT_FLIP_COMPLETE) return true;
        pos += (ssize_t)ev.length;
    }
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
        if (flip_completed(evbuf, n)) return true;
    }
}

static void present_fbdev(struct spiral_drm *ctx) {
    uint32_t pitch_px = ctx->shadow_pitch / 4;
    if (ctx->fbdev.fb_bpp == 32) {
        size_t row_bytes = (size_t)ctx->width * 4u;
        for (uint32_t y = 0; y < ctx->height; y++) {
            memcpy(ctx->fbdev.fb_map + (size_t)y * ctx->fbdev.fb_line_len,
                   ctx->shadow + (size_t)y * pitch_px,
                   row_bytes);
        }
    } else if (ctx->fbdev.fb_bpp == 16) {
        for (uint32_t y = 0; y < ctx->height; y++) {
            const uint32_t *src = ctx->shadow + (size_t)y * pitch_px;
            uint16_t *dst = (uint16_t *)(ctx->fbdev.fb_map + (size_t)y * ctx->fbdev.fb_line_len);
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

static void flip_frame(struct spiral_drm *ctx, const struct dumb_fb *fb) {
    struct drm_mode_crtc_page_flip flip;
    memset(&flip, 0, sizeof(flip));
    flip.crtc_id = ctx->kms.crtc_id;
    flip.fb_id = fb->fb_id;
    flip.flags = DRM_MODE_PAGE_FLIP_EVENT;
    flip.user_data = (uint64_t)fb->fb_id;

    int rc = xioctl(ctx->fd, DRM_IOCTL_MODE_PAGE_FLIP, &flip);
    if (rc == 0) {
        bool got_ev = wait_for_flip_event(ctx->fd, 1500);
        if (!ctx->kms.flip_logged_ok) {
            if (g_log) fprintf(g_log, "PAGE_FLIP_OK fb=%u event=%s\n", fb->fb_id, got_ev ? "COMPLETE" : "TIMEOUT");
            ctx->kms.flip_logged_ok = true;
        }
        memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
        ctx->kms.cur = 1 - ctx->kms.cur;
    } else if (!ctx->kms.flip_logged_err) {
        if (g_log) fprintf(g_log, "PAGE_FLIP_ERR rc=%d errno=%d (%s)\n", rc, errno, strerror(errno));
        ctx->kms.flip_logged_err = true;
    }
}

static void drm_present(struct spiral_drm *ctx) {
    if (ctx->kms.crtc_enabled && memcmp(ctx->shadow, ctx->prev_frame, ctx->frame_bytes) == 0) {
        return;
    }
    if (ctx->backend == BACKEND_HEADLESS) {
        ctx->kms.crtc_enabled = true;
        memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
        return;
    }
    if (ctx->backend == BACKEND_FBDEV) {
        ctx->kms.crtc_enabled = true;
        present_fbdev(ctx);
        return;
    }

    struct dumb_fb *fb = &ctx->kms.fbs[ctx->kms.cur];
    memcpy(fb->map, ctx->shadow, ctx->frame_bytes);
    __sync_synchronize();

    if (ctx->kms.crtc_enabled) {
        flip_frame(ctx, fb);
        return;
    }
    struct drm_mode_crtc crtc;
    memset(&crtc, 0, sizeof(crtc));
    crtc.set_connectors_ptr = (uint64_t)(uintptr_t)&ctx->kms.conn_id;
    crtc.count_connectors = 1;
    crtc.crtc_id = ctx->kms.crtc_id;
    crtc.fb_id = fb->fb_id;
    crtc.mode_valid = 1;
    crtc.mode = ctx->kms.mode;

    if (g_log) fprintf(g_log, "SETCRTC_CALL crtc=%u conn=%u fb=%u\n", ctx->kms.crtc_id, ctx->kms.conn_id, fb->fb_id);
    int rc = xioctl(ctx->fd, DRM_IOCTL_MODE_SETCRTC, &crtc);
    if (g_log) fprintf(g_log, "SETCRTC_DONE rc=%d errno=%d (%s)\n", rc, rc < 0 ? errno : 0, rc < 0 ? strerror(errno) : "OK");
    if (rc == 0) {
        ctx->kms.crtc_enabled = true;
        memcpy(ctx->prev_frame, ctx->shadow, ctx->frame_bytes);
        ctx->kms.cur = 1 - ctx->kms.cur;
        set_backlight_level(ctx, true);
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
    char *end1 = s[0] == '[' ? strchr(s, ']') : NULL;
    if (end1) {
        char ts[32];
        size_t tlen = (size_t)(end1 - s - 1);
        if (tlen >= sizeof(ts)) tlen = sizeof(ts) - 1;
        memcpy(ts, s + 1, tlen);
        ts[tlen] = '\0';
        const char *t = ts;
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
    snprintf(out, cap, "%s", s);
    *is_err = line_looks_like_error(s, prio);
}

static bool find_battery_supply_dir(char *out, size_t cap) {
    DIR *dir = opendir("/sys/class/power_supply");
    if (dir) {
        const struct dirent *de;
        while ((de = readdir(dir)) != NULL) {
            if (de->d_name[0] == '.') continue;
            char tp[320];
            char cp[320];
            char tval[32] = "";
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
    const struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        if (strncmp(de->d_name, "thermal_zone", 12) != 0) continue;
        char tp[320];
        char buf[32] = "";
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
    t->power.therm_count = 0;
    DIR *hdir = opendir("/sys/class/hwmon");
    if (!hdir) return;
    const struct dirent *de;
    while ((de = readdir(hdir)) != NULL && t->power.therm_count < MAX_THERM_CH) {
        if (strncmp(de->d_name, "hwmon", 5) != 0) continue;
        for (int ch = 1; ch <= 16 && t->power.therm_count < MAX_THERM_CH; ch++) {
            char ip[320];
            char lp[320];
            char iv[32] = "";
            char lv[32] = "";
            snprintf(ip, sizeof(ip), "/sys/class/hwmon/%s/temp%d_input", de->d_name, ch);
            if (!read_first_line(ip, iv, sizeof(iv))) continue;
            long mc = strtol(iv, NULL, 10);
            if (mc < 5000 || mc > 125000) continue;
            snprintf(lp, sizeof(lp), "/sys/class/hwmon/%s/temp%d_label", de->d_name, ch);
            if (!read_first_line(lp, lv, sizeof(lv)) || !lv[0]) {
                snprintf(lv, sizeof(lv), "temp%d", ch);
            }
            snprintf(t->power.therm[t->power.therm_count].label, sizeof(t->power.therm[0].label), "%s", lv);
            t->power.therm[t->power.therm_count].c10 = mc / 100;
            t->power.therm_count++;
        }
    }
    closedir(hdir);
}

static int count_sysfs_dir(const char *path) {
    DIR *d = opendir(path);
    if (!d) return 0;
    int n = 0;
    const struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] != '.') n++;
    }
    closedir(d);
    return n;
}

static void record_history(struct spiral_drm *ctx, const struct sys_telemetry *t) {
    ctx->history.hist_bat[ctx->history.hist_pos] = t->power.bat_pct;
    ctx->history.hist_t10[ctx->history.hist_pos] = (int)t->power.t10;
    ctx->history.hist_pos = (ctx->history.hist_pos + 1) % HIST_SAMPLES;
    if (ctx->history.hist_len < HIST_SAMPLES) ctx->history.hist_len++;
}

static void refresh_battery(struct sys_telemetry *t) {
    char bat_dir[320] = "";
    char bat_cap[16] = "0";
    char bat_v[32] = "0";
    char bat_cur[32] = "0";
    char bat_t[32] = "0";
    snprintf(t->power.bat_st, sizeof(t->power.bat_st), "?");
    t->power.temp_is_soc = false;
    if (find_battery_supply_dir(bat_dir, sizeof(bat_dir))) {
        char p[384];
        snprintf(p, sizeof(p), "%s/capacity", bat_dir);
        read_first_line(p, bat_cap, sizeof(bat_cap));
        snprintf(p, sizeof(p), "%s/status", bat_dir);
        read_first_line(p, t->power.bat_st, sizeof(t->power.bat_st));
        snprintf(p, sizeof(p), "%s/voltage_now", bat_dir);
        read_first_line(p, bat_v, sizeof(bat_v));
        snprintf(p, sizeof(p), "%s/current_now", bat_dir);
        read_first_line(p, bat_cur, sizeof(bat_cur));
        snprintf(p, sizeof(p), "%s/temp", bat_dir);
        read_first_line(p, bat_t, sizeof(bat_t));
    }
    t->power.bat_pct = (int)strtol(bat_cap, NULL, 10);
    t->power.mv = strtol(bat_v, NULL, 10) / 1000;
    t->power.ma = strtol(bat_cur, NULL, 10) / 1000;
    t->power.t10 = strtol(bat_t, NULL, 10);
    if (t->power.t10 <= 0) {
        long soc_t10 = read_soc_thermal_c10();
        if (soc_t10 > 0) {
            t->power.t10 = soc_t10;
            t->power.temp_is_soc = true;
        }
    }
}

static void refresh_memory(struct sys_telemetry *t) {
    long mem_tot_kb = 0;
    long mem_av_kb = 0;
    FILE *mf = fopen("/proc/meminfo", "r");
    if (mf) {
        char ml[128];
        while (fgets(ml, sizeof(ml), mf)) {
            if (strncmp(ml, "MemTotal:", 9) == 0) mem_tot_kb = strtol(ml + 9, NULL, 10);
            else if (strncmp(ml, "MemAvailable:", 13) == 0) mem_av_kb = strtol(ml + 13, NULL, 10);
        }
        fclose(mf);
    }
    t->memory.mem_used_mb = (mem_tot_kb > mem_av_kb) ? (mem_tot_kb - mem_av_kb) / 1024 : 0;
    t->memory.mem_tot_mb  = mem_tot_kb / 1024;
    t->memory.mem_pct     = (mem_tot_kb > 0) ? (int)(((mem_tot_kb - mem_av_kb) * 100) / mem_tot_kb) : 0;

    int mods = 0;
    FILE *pm = fopen("/proc/modules", "r");
    if (pm) {
        char ml[256];
        while (fgets(ml, sizeof(ml), pm)) mods++;
        fclose(pm);
    }
    t->memory.loaded_mods = mods;
}

static void refresh_log(struct sys_telemetry *t, char *kbuf) {
    t->logs.klog_count = 0;
    int kn = klogctl(3 /* SYSLOG_ACTION_READ_ALL */, kbuf, KLOG_BUF_BYTES - 1);
    if (kn <= 0) return;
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
        format_klog_line(raw_lines[i], t->logs.klog_lines[i], sizeof(t->logs.klog_lines[i]), &t->logs.klog_is_err[i]);
    }
    t->logs.klog_count = nlines;
}

static void refresh_telemetry(struct sys_telemetry *t, char *kbuf) {
    memset(&t->uts, 0, sizeof(t->uts));
    uname(&t->uts);

    snprintf(t->model, sizeof(t->model), "ARM64");
    t->dt_model[0] = '\0';
    t->network.wifi_ip[0] = '\0';
    t->network.usb_ip[0] = '\0';
    snprintf(t->network.ssh_port, sizeof(t->network.ssh_port), "2222");
    t->part_dev[0] = '\0';
    snprintf(t->state_sz_label, sizeof(t->state_sz_label), "256M RW");
    read_conf_val("SPIRAL_DEVICE_MODEL", t->model, sizeof(t->model));
    read_conf_val("SPIRAL_WIFI_IPV6", t->network.wifi_ip, sizeof(t->network.wifi_ip));
    read_conf_val("SPIRAL_USB_IPV6", t->network.usb_ip, sizeof(t->network.usb_ip));
    read_conf_val("SPIRAL_SSH_PORT", t->network.ssh_port, sizeof(t->network.ssh_port));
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
    snprintf(t->network.wifi_st, sizeof(t->network.wifi_st), "WAITING");
    snprintf(t->network.usb_st, sizeof(t->network.usb_st), "PENDING");
    snprintf(t->power.bat_guard, sizeof(t->power.bat_guard), "INACTIVE (run spiral-battery-guard)");
    snprintf(t->services.services_sum, sizeof(t->services.services_sum), "NONE");
    snprintf(t->ota_slot, sizeof(t->ota_slot), "SLOT=a MODE=CONFIRMED (single-slot)");
    snprintf(t->network.ipv4_addr, sizeof(t->network.ipv4_addr), "pending");
    snprintf(t->network.wg0_state, sizeof(t->network.wg0_state), "down");
    read_first_line("/run/spiral-diag/boot-mode", t->boot_mode, sizeof(t->boot_mode));
    read_first_line("/run/spiral-diag/boot-count", t->boot_cnt, sizeof(t->boot_cnt));
    read_first_line("/proc/sys/kernel/random/boot_id", t->boot_id, sizeof(t->boot_id));
    read_first_line("/run/spiral-diag/autostart", t->autostart, sizeof(t->autostart));
    read_first_line("/run/spiral-loopback-content/health.txt", t->health, sizeof(t->health));
    read_first_line("/run/spiral-diag/os-label", t->os_label, sizeof(t->os_label));
    read_first_line("/run/spiral-diag/fixture-sha256", t->fixture, sizeof(t->fixture));
    read_first_line("/run/spiral-diag/wifi", t->network.wifi_st, sizeof(t->network.wifi_st));
    read_first_line("/run/spiral-usb.status", t->network.usb_st, sizeof(t->network.usb_st));
    read_first_line("/run/spiral-diag/battery-guard", t->power.bat_guard, sizeof(t->power.bat_guard));
    read_first_line("/run/spiral-diag/services", t->services.services_sum, sizeof(t->services.services_sum));
    read_first_line("/run/spiral-diag/ota-slot", t->ota_slot, sizeof(t->ota_slot));
    read_first_line("/run/spiral-diag/ipv4", t->network.ipv4_addr, sizeof(t->network.ipv4_addr));
    if (!read_first_line("/run/spiral-diag/wg0", t->network.wg0_state, sizeof(t->network.wg0_state))) {
        read_first_line("/sys/class/net/wg0/operstate", t->network.wg0_state, sizeof(t->network.wg0_state));
    }
    t->services.svc_count = read_lines_file("/run/spiral-diag/services-detail", t->services.svc_lines, MAX_SVC_LINES);
    t->services.ctr_count = read_lines_file("/run/spiral-diag/containers", t->services.ctr_lines, MAX_CTR_LINES);
    read_hwmon_thermals(t);
    t->power.reg_count = count_sysfs_dir("/sys/class/regulator");

    char up_raw[64] = "0.0";
    read_first_line("/proc/uptime", up_raw, sizeof(up_raw));
    t->up_s = strtol(up_raw, NULL, 10);

    refresh_battery(t);
    snprintf(t->network.wlan_op, sizeof(t->network.wlan_op), "down");
    snprintf(t->network.rx_pkts, sizeof(t->network.rx_pkts), "0");
    snprintf(t->network.tx_pkts, sizeof(t->network.tx_pkts), "0");
    snprintf(t->network.rx_err, sizeof(t->network.rx_err), "0");
    snprintf(t->network.tx_err, sizeof(t->network.tx_err), "0");
    read_first_line("/sys/class/net/wlan0/operstate", t->network.wlan_op, sizeof(t->network.wlan_op));
    read_first_line("/sys/class/net/wlan0/statistics/rx_packets", t->network.rx_pkts, sizeof(t->network.rx_pkts));
    read_first_line("/sys/class/net/wlan0/statistics/tx_packets", t->network.tx_pkts, sizeof(t->network.tx_pkts));
    read_first_line("/sys/class/net/wlan0/statistics/rx_errors", t->network.rx_err, sizeof(t->network.rx_err));
    read_first_line("/sys/class/net/wlan0/statistics/tx_errors", t->network.tx_err, sizeof(t->network.tx_err));

    refresh_memory(t);
    refresh_log(t, kbuf);
}

struct palette {
    uint32_t bg;
    uint32_t card;
    uint32_t tab_bg;
    uint32_t tab_act;
    uint32_t border;
    uint32_t sep;
    uint32_t track;
    uint32_t cyan;
    uint32_t white;
    uint32_t muted;
    uint32_t green;
    uint32_t amber;
    uint32_t red;
    uint32_t console;
};

struct layout {
    int scale;
    int title_scale;
    int log_scale;
    int lh;
    int margin;
    int top_inset;
    int bot_inset;
    int tab_bar_h;
    int gap;
    int pad_x;
    int cw;
    int max_cols;
    int tab_bar_y;
    int view_h;
    int bar_h;
    int bar_w;
    int log_lh;
    int spark_h;
};

struct frame {
    struct spiral_drm *ctx;
    const struct sys_telemetry *t;
    struct palette colors;
    struct layout layout;
    bool overlay_ok;
    bool health_ok;
    bool wifi_ok;
    const char *badge;
    int badge_w;
    const char *be_name;
    int shown_logs;
};

static void init_frame(struct frame *f) {
    struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    f->colors.bg      = hex_color(ctx, 0x050810);
    f->colors.card    = hex_color(ctx, 0x0D1526);
    f->colors.tab_bg  = hex_color(ctx, 0x0A1120);
    f->colors.tab_act = hex_color(ctx, 0x13233F);
    f->colors.border  = hex_color(ctx, 0x1E2D45);
    f->colors.sep     = hex_color(ctx, 0x475569);
    f->colors.track   = hex_color(ctx, 0x1A253A);
    f->colors.cyan    = hex_color(ctx, 0x38BDF8);
    f->colors.white   = hex_color(ctx, 0xF8FAFC);
    f->colors.muted   = hex_color(ctx, 0x94A3B8);
    f->colors.green   = hex_color(ctx, 0x22C55E);
    f->colors.amber   = hex_color(ctx, 0xF59E0B);
    f->colors.red     = hex_color(ctx, 0xF87171);
    f->colors.console = hex_color(ctx, 0xCBD5E1);

    f->layout.scale       = (ctx->width >= 900) ? 2 : 1;
    f->layout.title_scale = (ctx->width >= 900) ? 3 : 2;
    f->layout.log_scale   = (ctx->width >= 1000) ? 2 : 1;
    f->layout.lh          = 16 * f->layout.scale + 10;
    f->layout.margin      = (ctx->width >= 900) ? (int)((ctx->width * 45) / 1000) : 16;
    f->layout.top_inset   = (ctx->height >= 2000) ? (int)((ctx->height * 75) / 1000) : 24;
    f->layout.bot_inset   = (ctx->height >= 2000) ? (int)((ctx->height * 60) / 1000) : 20;
    f->layout.tab_bar_h   = (f->layout.scale >= 2) ? 92 : 48;
    f->layout.gap         = (ctx->height >= 2000) ? 20 : 12;
    f->layout.pad_x       = (ctx->width >= 900) ? 24 : 14;
    f->layout.cw          = (int)ctx->width - f->layout.margin * 2;
    f->layout.max_cols    = (f->layout.cw - f->layout.pad_x * 2) / (8 * f->layout.scale);

    f->layout.tab_bar_y = (int)ctx->height - f->layout.bot_inset - f->layout.tab_bar_h;
    ctx->clip_top = f->layout.top_inset;
    ctx->clip_bot = f->layout.tab_bar_y - 12;
    f->layout.view_h    = ctx->clip_bot - ctx->clip_top;

    f->layout.bar_h  = (f->layout.scale >= 2) ? 14 : 8;
    f->layout.bar_w  = f->layout.cw - f->layout.pad_x * 2;
    f->layout.log_lh = 16 * f->layout.log_scale + 6;
    f->layout.spark_h = (f->layout.scale >= 2) ? 112 : 64;

    f->overlay_ok = (strcmp(t->boot_mode, "DISK_OVERLAY") == 0);
    f->health_ok  = (strcmp(t->health, "SPIRAL_DEBIAN_OK") == 0 ||
                       strcmp(t->health, "SPIRAL_ROOTFS_OK") == 0);
    f->wifi_ok    = (strncmp(t->network.wifi_st, "WIFI_CONNECTED", 14) == 0);
    f->badge = (f->overlay_ok && f->health_ok) ? "[READY]" : "[BOOT ]";
    f->badge_w = 7 * 8 * f->layout.scale;
    f->be_name = "HEADLESS";
    if (ctx->backend == BACKEND_DRM) f->be_name = "DRM";
    else if (ctx->backend == BACKEND_FBDEV) f->be_name = "FBDEV";

    ctx->hit.sticky_visible = false;
    ctx->hit.log_filter_visible = false;
    ctx->hit.dim_btn_visible = false;
}

static void draw_sparkline(const struct frame *f, struct rect_hit r, const int *samples,
                           int min_v, int max_v, uint32_t fg) {
    const struct spiral_drm *ctx = f->ctx;
    int len = ctx->history.hist_len;
    int head_pos = ctx->history.hist_pos;
    uint32_t bg = f->colors.tab_bg;
    uint32_t border = f->colors.border;
    fill_rect(ctx, r.x, r.y, r.w, r.h, bg);
    fill_rect(ctx, r.x, r.y, r.w, 2, border);
    fill_rect(ctx, r.x, r.y + r.h - 2, r.w, 2, border);
    fill_rect(ctx, r.x, r.y, 2, r.h, border);
    fill_rect(ctx, r.x + r.w - 2, r.y, 2, r.h, border);
    if (len <= 0 || max_v <= min_v) return;
    int inner_w = r.w - 8;
    int inner_h = r.h - 8;
    if (inner_w <= 0 || inner_h <= 0) return;
    int start = (len < HIST_SAMPLES) ? 0 : head_pos;
    int step = inner_w / HIST_SAMPLES;
    if (step < 2) step = 2;
    int bar_w = step > 2 ? step - 1 : step;
    int x0 = r.x + 4 + (HIST_SAMPLES - len) * step;
    for (int i = 0; i < len; i++) {
        int val = samples[(start + i) % HIST_SAMPLES];
        if (val < min_v) val = min_v;
        if (val > max_v) val = max_v;
        int bh = (int)(((int64_t)(val - min_v) * (int64_t)inner_h) / (max_v - min_v));
        if (bh < 2) bh = 2;
        int bx = x0 + i * step;
        if (bx + bar_w <= r.x + r.w - 4) {
            fill_rect(ctx, bx, r.y + r.h - 4 - bh, bar_w, bh, fg);
        }
    }
}

static void render_header(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Shared Hero Header Card */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->cyan, true);
    int y = vy + 22;
    draw_text(ctx, l->margin + l->pad_x, y, l->title_scale, 24, "SPIRALGALAXY", c->cyan);
    draw_text(ctx, l->margin + l->cw - l->pad_x - f->badge_w, y + 6, l->scale, 8,
              f->badge, (f->overlay_ok && f->health_ok) ? c->green : c->amber);
    y += 16 * l->title_scale + 14;
    snprintf(line, sizeof(line), "%s // %s (%s)",
             t->os_label[0] ? t->os_label : "LINUX ARM64",
             t->model, t->dt_model[0] ? t->dt_model : t->uts.machine);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh;
    snprintf(line, sizeof(line), "KERNEL %s | UP %02ld:%02ld:%02ld | %s %ux%u",
             t->uts.release, t->up_s / 3600, (t->up_s % 3600) / 60, t->up_s % 60,
             f->be_name, ctx->width, ctx->height);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
}

static void render_storage(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card 1: Boot & Storage Integrity */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border,
              f->overlay_ok ? c->green : c->amber, false);
    int y = vy + 16;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "BOOT & STORAGE INTEGRITY", c->cyan);
    y += l->lh;
    snprintf(line, sizeof(line), "MODE    : %s  (BOOT_COUNT=%s)", t->boot_mode, t->boot_cnt);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, f->overlay_ok ? c->green : c->amber);
    y += l->lh;
    snprintf(line, sizeof(line), "HEALTH  : %s  (UID 10001)", t->health);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, f->health_ok ? c->green : c->amber);
    y += l->lh;
    snprintf(line, sizeof(line), "STATE   : %s", t->autostart);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh;
    snprintf(line, sizeof(line), "BOOT_ID : %s", t->boot_id);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "FIXTURE : %.32s...", t->fixture);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "STORAGE : %s guarded-sd (768M RO + %s)",
             t->part_dev[0] ? t->part_dev : "/dev/sda24",
             t->state_sz_label[0] ? t->state_sz_label : "256M RW");
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh;
    snprintf(line, sizeof(line), "A/B OTA : %s", t->ota_slot);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->cyan);
}

static void render_services(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    int log_cols = (l->cw - l->pad_x * 2) / (8 * l->log_scale);
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->green, false);
    int y = vy + 16;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "AUTOSTART SERVICES & PODMAN OCI", c->cyan);
    y += l->lh;
    snprintf(line, sizeof(line), "BOOT    : %s", t->services.services_sum);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->green);
    y += l->lh;
    snprintf(line, sizeof(line), "A/B OTA : %s", t->ota_slot);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "SERVICES / CONTAINERS:", c->muted);
    y += l->lh;
    if (t->services.svc_count > 0) {
        for (int i = 0; i < t->services.svc_count; i++) {
            draw_text(ctx, l->margin + l->pad_x, y, l->log_scale, log_cols, t->services.svc_lines[i], c->console);
            y += l->log_lh;
        }
    } else {
        draw_text(ctx, l->margin + l->pad_x, y, l->log_scale, log_cols, "(waiting for spiral-service refresh)", c->muted);
        y += l->log_lh;
    }
    if (t->services.ctr_count > 0) {
        for (int i = 0; i < t->services.ctr_count; i++) {
            draw_text(ctx, l->margin + l->pad_x, y, l->log_scale, log_cols, t->services.ctr_lines[i], c->cyan);
            y += l->log_lh;
        }
    } else {
        draw_text(ctx, l->margin + l->pad_x, y, l->log_scale, log_cols, "PODMAN  : ready (no active containers)", c->muted);
    }
}

static void render_thermal(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->cyan, false);
    int y = vy + 16;
    snprintf(line, sizeof(line), "HARDWARE THERMAL SENSORS (%d channels)", t->power.therm_count);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->cyan);
    y += l->lh;
    if (t->power.therm_count > 0) {
        for (int i = 0; i < t->power.therm_count; i++) {
            long c10 = t->power.therm[i].c10;
            int pct = (int)((c10 * 100) / 900);
            if (pct > 100) pct = 100;
            uint32_t col = c->green;
            if (c10 >= 700) col = c->red;
            else if (c10 >= 550) col = c->amber;
            snprintf(line, sizeof(line), "%-14s : %ld.%ld C", t->power.therm[i].label, c10 / 10, labs(c10 % 10));
            draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
            y += l->lh - 4;
            draw_bar(ctx, (struct rect_hit){l->margin + l->pad_x, y, l->bar_w, l->bar_h}, pct, c->track, col);
            y += l->bar_h + 8;
        }
    } else {
        draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "(no hwmon thermal channels detected)", c->muted);
    }
}

static void render_network(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card 2: Network & SSH */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border,
              f->wifi_ok ? c->green : c->amber, false);
    int y = vy + 16;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "NETWORK & SSH (KEY-ONLY)", c->cyan);
    y += l->lh;
    snprintf(line, sizeof(line), "WIFI    : %s", t->network.wifi_st);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, f->wifi_ok ? c->green : c->amber);
    y += l->lh;
    snprintf(line, sizeof(line), "LAN V4  : %s  (SSH :2223)", t->network.ipv4_addr);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh;
    snprintf(line, sizeof(line), "WG0 VPN : %s", t->network.wg0_state);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line,
              (strncmp(t->network.wg0_state, "up", 2) == 0 || strncmp(t->network.wg0_state, "UP", 2) == 0) ? c->green : c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "SSH LL6 : [%s]:%s (%s)", t->network.wifi_ip, t->network.ssh_port, t->network.wlan_op);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "PACKETS : RX %s (%s err) | TX %s (%s err)",
             t->network.rx_pkts, t->network.rx_err, t->network.tx_pkts, t->network.tx_err);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "SSH USB : [%s]:%s | %.24s", t->network.usb_ip, t->network.ssh_port, t->network.usb_st);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
}

static void render_battery(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card 3: Power & Memory */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->cyan, false);
    int y = vy + 16;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "POWER & MEMORY", c->cyan);
    y += l->lh;
    snprintf(line, sizeof(line), "BATTERY : %d%% %s %ld.%03ldV %ldmA %ld.%ldC%s",
             t->power.bat_pct, t->power.bat_st, t->power.mv / 1000, t->power.mv % 1000, t->power.ma,
             t->power.t10 / 10, labs(t->power.t10 % 10), t->power.temp_is_soc ? "(SoC)" : "");
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh - 4;
    draw_bar(ctx, (struct rect_hit){l->margin + l->pad_x, y, l->bar_w, l->bar_h}, t->power.bat_pct, c->track,
             (t->power.bat_pct >= 20) ? c->green : c->amber);
    y += l->bar_h + 16;
    snprintf(line, sizeof(line), "MEMORY  : %ld / %ld MiB used (%d%%)",
             t->memory.mem_used_mb, t->memory.mem_tot_mb, t->memory.mem_pct);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh - 4;
    draw_bar(ctx, (struct rect_hit){l->margin + l->pad_x, y, l->bar_w, l->bar_h}, t->memory.mem_pct, c->track, c->cyan);
}

static void render_guard(const struct frame *f, int vy, int height) {
    struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card: 24/7 Longevity, AMOLED Dimmer & PMIC Status */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->green, false);
    int y = vy + 16;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols - 14, "24/7 POWER & OLED GUARD", c->cyan);

    int eff_dim = (ctx->ui.dim_pct > 0 && ctx->ui.dim_pct <= 100) ? ctx->ui.dim_pct : 100;
    char dlbl[24];
    snprintf(dlbl, sizeof(dlbl), "[DIM:%3d%%]", eff_dim);
    int dlen = (int)strlen(dlbl);
    int dw = dlen * 8 * l->scale + 18;
    int dh = 16 * l->scale + 12;
    int dx = l->margin + l->cw - l->pad_x - dw;
    int dy = y - 6;
    fill_rect(ctx, dx, dy, dw, dh, c->tab_act);
    draw_text(ctx, dx + 9, y, l->scale, dlen, dlbl,
              (eff_dim < 100) ? c->green : c->cyan);
    if (dy + dh > ctx->clip_top && dy < ctx->clip_bot) {
        ctx->hit.dim_btn_rect.x = dx;
        ctx->hit.dim_btn_rect.y = dy;
        ctx->hit.dim_btn_rect.w = dw;
        ctx->hit.dim_btn_rect.h = dh;
        ctx->hit.dim_btn_visible = true;
    }

    y += l->lh;
    snprintf(line, sizeof(line), "GUARD   : %s", t->power.bat_guard);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->white);
    y += l->lh;
    if (ctx->ui.idle_sleep_ms > 0) {
        snprintf(line, sizeof(line), "SLEEP   : AUTO OLED OFF %lus (tap/power wakes)",
                 (unsigned long)(ctx->ui.idle_sleep_ms / 1000u));
    } else {
        snprintf(line, sizeof(line), "SLEEP   : ALWAYS ON (power key toggles OLED)");
    }
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "PMIC    : %d kernel regulators | %ld mA batt", t->power.reg_count, t->power.ma);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
    y += l->lh;
    snprintf(line, sizeof(line), "BACKEND : %s %ux%u@%uHz | OLED LUM %d%%",
             f->be_name, ctx->width, ctx->height, ctx->vrefresh, eff_dim);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
}

static void render_history(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card: Live Sparkline History Graphs */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->cyan, false);
    int y = vy + 16;
    snprintf(line, sizeof(line), "LIVE TELEMETRY HISTORY (%d/%d samples)", ctx->history.hist_len, HIST_SAMPLES);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->cyan);
    y += l->lh;
    snprintf(line, sizeof(line), "TEMP TREND (20..80C) : now %ld.%ldC", t->power.t10 / 10, labs(t->power.t10 % 10));
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->amber);
    y += l->lh - 4;
    draw_sparkline(f, (struct rect_hit){l->margin + l->pad_x, y, l->bar_w, l->spark_h},
                   ctx->history.hist_t10, 200, 800,
                   (t->power.t10 >= 650) ? c->red : c->amber);
    y += l->spark_h + 16;
    snprintf(line, sizeof(line), "BATTERY SOC TREND (0..100%%) : now %d%%", t->power.bat_pct);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->green);
    y += l->lh - 4;
    draw_sparkline(f, (struct rect_hit){l->margin + l->pad_x, y, l->bar_w, l->spark_h},
                   ctx->history.hist_bat, 0, 100,
                   c->green);
}

static void render_input(const struct frame *f, int vy, int height) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card 4: Input & Hardware */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border,
              ctx->input.has_touch ? c->green : c->amber, false);
    int y = vy + 16;
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, "INPUT & HARDWARE", c->cyan);
    y += l->lh;
    if (ctx->input.has_touch) {
        snprintf(line, sizeof(line), "TOUCH   : READY (%s) - swipe/tap", ctx->input.touch_name);
    } else {
        snprintf(line, sizeof(line), "TOUCH   : WAITING (volume keys scroll)");
    }
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line,
              ctx->input.has_touch ? c->green : c->amber);
    y += l->lh;
    snprintf(line, sizeof(line), "MODULES : %d loaded | SCROLL %d/%d px",
             t->memory.loaded_mods, ctx->ui.scroll_y, ctx->ui.max_scroll_y);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols, line, c->muted);
}

static void render_logs(const struct frame *f, int vy, int height) {
    struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Card 5: Scrollable Kernel Log */
    draw_card(ctx, (struct rect_hit){l->margin, vy, l->cw, height}, c->card, c->border, c->border, true);
    int y = vy + 16;
    snprintf(line, sizeof(line), "CONSOLE & KERNEL LOG (%d lines)", f->shown_logs);
    draw_text(ctx, l->margin + l->pad_x, y, l->scale, l->max_cols - 12, line, c->cyan);

    if (ctx->ui.active_tab == TAB_LOGS) {
        const char *flbl = ctx->ui.log_errors_only ? "[ERR ONLY]" : "[ALL LOGS]";
        int flen = (int)strlen(flbl);
        int fw = flen * 8 * l->scale + 20;
        int fh = 16 * l->scale + 12;
        int fx = l->margin + l->cw - l->pad_x - fw;
        int fy = y - 6;
        fill_rect(ctx, fx, fy, fw, fh,
                  ctx->ui.log_errors_only ? hex_color(ctx, 0x3B1822) : c->tab_act);
        draw_text(ctx, fx + 10, y, l->scale, flen, flbl,
                  ctx->ui.log_errors_only ? c->red : c->cyan);
        if (fy + fh > ctx->clip_top && fy < ctx->clip_bot) {
            ctx->hit.log_filter_rect.x = fx;
            ctx->hit.log_filter_rect.y = fy;
            ctx->hit.log_filter_rect.w = fw;
            ctx->hit.log_filter_rect.h = fh;
            ctx->hit.log_filter_visible = true;
        }
    }

    y += l->lh;
    fill_rect(ctx, l->margin + l->pad_x, y - 4, l->cw - l->pad_x * 2, 2, c->border);
    y += 6;

    int log_cols = (l->cw - l->pad_x * 2) / (8 * l->log_scale);
    int drawn = 0;
    for (int i = 0; i < t->logs.klog_count; i++) {
        if (ctx->ui.active_tab == TAB_LOGS && ctx->ui.log_errors_only && !t->logs.klog_is_err[i]) continue;
        uint32_t col = t->logs.klog_is_err[i] ? c->amber : c->console;
        draw_text(ctx, l->margin + l->pad_x, y, l->log_scale, log_cols,
                  t->logs.klog_lines[i], col);
        y += l->log_lh;
        drawn++;
    }
    if (drawn == 0) {
        draw_text(ctx, l->margin + l->pad_x, y, l->log_scale, log_cols,
                  "(no matching kernel log lines)", c->muted);
    }
}

static void render_summary(const struct frame *f, int sy2, int prog_pct) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;

    int adv = 8 * l->scale;
    int sx = l->margin + l->pad_x;
    int sx_max = l->margin + l->cw - l->pad_x;
    const char *st_mode = f->overlay_ok ? "OVERLAY" : "BOOTING";
    const char *st_wifi = f->wifi_ok ? "WIFI UP" : "WIFI --";
    char seg_bat[32];
    char seg_ram[24];
    char seg_pct[24];
    snprintf(seg_bat, sizeof(seg_bat), "BAT %d%% %ld.%ldC",
             t->power.bat_pct, t->power.t10 / 10, labs(t->power.t10 % 10));
    snprintf(seg_ram, sizeof(seg_ram), "RAM %d%%", t->memory.mem_pct);
    snprintf(seg_pct, sizeof(seg_pct), "%d%% ^TOP", prog_pct);

    struct { const char *txt; uint32_t col; } segs[] = {
        { st_mode, f->overlay_ok ? c->green : c->amber },
        { " | ", c->sep },
        { st_wifi, f->wifi_ok ? c->green : c->amber },
        { " | ", c->sep },
        { seg_bat, (t->power.bat_pct >= 20) ? c->white : c->amber },
        { " | ", c->sep },
        { seg_ram, c->cyan },
        { " | ", c->sep },
        { seg_pct, c->muted },
    };
    for (size_t i = 0; i < sizeof(segs) / sizeof(segs[0]); i++) {
        int slen = (int)strlen(segs[i].txt);
        if (sx + slen * adv > sx_max) break;
        draw_text(ctx, sx, sy2, l->scale, slen, segs[i].txt, segs[i].col);
        sx += slen * adv;
    }
}

static int render_sticky(const struct frame *f) {
    struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;
    char line[256];

    /* Sticky Compact Summary Header when scrolled down (tap to jump to top) */
    if (ctx->ui.scroll_y <= 40) return 0;
    int slh = 16 * l->scale + 6;
    int sticky_h = 14 + slh * 2 + 12;
    int sticky_vis = ctx->ui.scroll_y - 40;
    if (sticky_vis > sticky_h) sticky_vis = sticky_h;

    int bar_y = l->top_inset - sticky_h + sticky_vis;
    ctx->clip_top = l->top_inset;
    ctx->clip_bot = l->top_inset + sticky_vis + 8;

    fill_rect(ctx, l->margin, bar_y + sticky_h, l->cw, 8, c->bg);
    fill_rect(ctx, l->margin, bar_y, l->cw, sticky_h, hex_color(ctx, 0x0B1528));
    fill_rect(ctx, l->margin, bar_y, l->cw, 4, c->cyan);
    fill_rect(ctx, l->margin, bar_y, 2, sticky_h, c->border);
    fill_rect(ctx, l->margin + l->cw - 2, bar_y, 2, sticky_h, c->border);

    int prog_pct = (ctx->ui.max_scroll_y > 0) ? (int)(((int64_t)ctx->ui.scroll_y * 100) / ctx->ui.max_scroll_y) : 0;
    draw_bar(ctx, (struct rect_hit){l->margin, bar_y + sticky_h - 4, l->cw, 4}, prog_pct, c->track, c->cyan);

    int sy1 = bar_y + 12;
    int adv = 8 * l->scale;
    draw_text(ctx, l->margin + l->pad_x, sy1, l->scale, 14, "SPIRALGALAXY", c->cyan);
    snprintf(line, sizeof(line), " %s", t->model);
    draw_text(ctx, l->margin + l->pad_x + 12 * adv, sy1, l->scale, 18, line, c->white);

    char up_txt[32];
    snprintf(up_txt, sizeof(up_txt), "UP %02ld:%02ld:%02ld ",
             t->up_s / 3600, (t->up_s % 3600) / 60, t->up_s % 60);
    int up_w = (int)strlen(up_txt) * adv;
    int right_x = l->margin + l->cw - l->pad_x - f->badge_w;
    draw_text(ctx, right_x, sy1, l->scale, 8, f->badge,
              (f->overlay_ok && f->health_ok) ? c->green : c->amber);
    draw_text(ctx, right_x - up_w, sy1, l->scale, 16, up_txt, c->muted);

    render_summary(f, sy1 + slh, prog_pct);

    ctx->hit.sticky_rect.x = l->margin;
    ctx->hit.sticky_rect.y = l->top_inset;
    ctx->hit.sticky_rect.w = l->cw;
    ctx->hit.sticky_rect.h = sticky_vis;
    ctx->hit.sticky_visible = true;

    ctx->clip_top = l->top_inset;
    ctx->clip_bot = l->tab_bar_y - 12;
    return sticky_vis;
}

static void render_scrollbar(const struct frame *f, int sticky_vis, int total_h) {
    const struct spiral_drm *ctx = f->ctx;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;

    /* Right-edge scrollbar indicator inside safe viewport */
    if (ctx->ui.max_scroll_y > 0) {
        int sb_w = (ctx->width >= 900) ? 8 : 4;
        int sb_x = (int)ctx->width - (l->margin / 2) - (sb_w / 2);
        int track_y = ctx->clip_top + sticky_vis + 10;
        int track_h = ctx->clip_bot - track_y - 8;
        if (track_h > 80) {
            int thumb_h = (int)(((int64_t)track_h * l->view_h) / total_h);
            if (thumb_h < 64) thumb_h = 64;
            if (thumb_h > track_h) thumb_h = track_h;
            int thumb_y = track_y + (int)(((int64_t)(track_h - thumb_h) * ctx->ui.scroll_y) / ctx->ui.max_scroll_y);
            bool active_sb = ctx->ui.dragging || ctx->ui.velocity_y != 0 ||
                             (monotonic_ms() - ctx->ui.last_scroll_ms) < 1200;
            fill_rect(ctx, sb_x, track_y, sb_w, track_h, c->track);
            fill_rect(ctx, sb_x, thumb_y, sb_w, thumb_h, active_sb ? c->cyan : c->muted);
        }
    }
}

static void render_tabs(const struct frame *f) {
    struct spiral_drm *ctx = f->ctx;
    const struct layout *l = &f->layout;
    const struct palette *c = &f->colors;

    /* Pinned Bottom Navigation Tab Bar inside bottom safe inset */
    ctx->clip_top = l->tab_bar_y;
    ctx->clip_bot = l->tab_bar_y + l->tab_bar_h;
    fill_rect(ctx, l->margin, l->tab_bar_y, l->cw, l->tab_bar_h, c->tab_bg);
    fill_rect(ctx, l->margin, l->tab_bar_y, l->cw, 2, c->border);
    fill_rect(ctx, l->margin, l->tab_bar_y + l->tab_bar_h - 2, l->cw, 2, c->border);
    fill_rect(ctx, l->margin, l->tab_bar_y, 2, l->tab_bar_h, c->border);
    fill_rect(ctx, l->margin + l->cw - 2, l->tab_bar_y, 2, l->tab_bar_h, c->border);

    const char *tab_names[TAB_COUNT] = { "STATUS", "SVCS", "LOGS", "NET", "POWER" };
    int tab_w = l->cw / TAB_COUNT;
    for (int ti = 0; ti < TAB_COUNT; ti++) {
        int tx = l->margin + ti * tab_w;
        int tw = (ti == TAB_COUNT - 1) ? (l->margin + l->cw - tx) : tab_w;
        bool act = (ctx->ui.active_tab == (enum ui_tab)ti);
        ctx->hit.tab_rects[ti].x = tx;
        ctx->hit.tab_rects[ti].y = l->tab_bar_y;
        ctx->hit.tab_rects[ti].w = tw;
        ctx->hit.tab_rects[ti].h = l->tab_bar_h;
        if (act) {
            fill_rect(ctx, tx + 2, l->tab_bar_y + 2, tw - 4, l->tab_bar_h - 4, c->tab_act);
            fill_rect(ctx, tx + 2, l->tab_bar_y + 2, tw - 4, 5, c->cyan);
        }
        if (ti > 0) {
            fill_rect(ctx, tx, l->tab_bar_y + 12, 2, l->tab_bar_h - 24, c->border);
        }
        int llen = (int)strlen(tab_names[ti]);
        int text_w = llen * 8 * l->scale;
        int text_h = 16 * l->scale;
        int text_x = tx + (tw - text_w) / 2;
        int text_y = l->tab_bar_y + (l->tab_bar_h - text_h) / 2 + 2;
        draw_text(ctx, text_x, text_y, l->scale, llen, tab_names[ti],
                  act ? c->cyan : c->muted);
    }
}

struct panel {
    void (*draw)(const struct frame *, int, int);
    int height;
};

static int plan_panels(struct frame *f, struct panel *panels) {
    const struct spiral_drm *ctx = f->ctx;
    const struct sys_telemetry *t = f->t;
    const struct layout *l = &f->layout;

    int hdr_h  = 22 + 16 * l->title_scale + 14 + l->lh * 2 + 16;
    int s1_h   = 16 + l->lh * 8 + 14;
    int s2_h   = 16 + l->lh * 7 + 14;
    int s3_h   = 16 + l->lh * 3 + (l->bar_h + 14) * 2 + 12;
    int s4_h   = 16 + l->lh * 3 + 14;
    int svc_rows = (t->services.svc_count > 0 ? t->services.svc_count : 1) + (t->services.ctr_count > 0 ? t->services.ctr_count : 1);
    int svcs_h = 16 + l->lh * 4 + svc_rows * l->log_lh + 24;
    int therm_rows = t->power.therm_count > 0 ? t->power.therm_count : 1;
    int therm_h = 16 + l->lh + therm_rows * (l->lh + l->bar_h + 4) + 14;
    int p2_h = 16 + l->lh * 5 + 14;
    int p3_h = 16 + l->lh * 3 + (l->spark_h + 16) * 2 + 16;

    /* Count visible log lines according to active filter */
    f->shown_logs = 0;
    for (int i = 0; i < t->logs.klog_count; i++) {
        if (ctx->ui.active_tab == TAB_LOGS && ctx->ui.log_errors_only && !t->logs.klog_is_err[i]) continue;
        f->shown_logs++;
    }
    int log_n = f->shown_logs > 0 ? f->shown_logs : 1;
    int s5_h  = 16 + l->lh + 10 + log_n * l->log_lh + 18;

    int n = 0;
    panels[n++] = (struct panel){render_header, hdr_h};
    switch (ctx->ui.active_tab) {
    case TAB_STATUS:
        panels[n++] = (struct panel){render_storage, s1_h};
        panels[n++] = (struct panel){render_network, s2_h};
        panels[n++] = (struct panel){render_battery, s3_h};
        panels[n++] = (struct panel){render_input, s4_h};
        panels[n++] = (struct panel){render_logs, s5_h};
        break;
    case TAB_SVCS:
        panels[n++] = (struct panel){render_services, svcs_h};
        panels[n++] = (struct panel){render_thermal, therm_h};
        break;
    case TAB_LOGS:
        panels[n++] = (struct panel){render_logs, s5_h};
        break;
    case TAB_NET:
        panels[n++] = (struct panel){render_network, s2_h};
        panels[n++] = (struct panel){render_input, s4_h};
        break;
    case TAB_POWER:
        panels[n++] = (struct panel){render_battery, s3_h};
        panels[n++] = (struct panel){render_guard, p2_h};
        panels[n++] = (struct panel){render_history, p3_h};
        break;
    default:
        break;
    }
    return n;
}

static void render_frame(struct spiral_drm *ctx, const struct sys_telemetry *t) {
    if (ctx->ui.screen_sleeping) {
        /* Pure zero black frame prevents OLED pixel wear during idle sleep */
        fill_rect_raw(ctx, 0, 0, (int)ctx->width, (int)ctx->height,
                      hex_color(ctx, 0x000000));
        drm_present(ctx);
        return;
    }

    struct frame f = { .ctx = ctx, .t = t };
    init_frame(&f);
    fill_rect_raw(ctx, 0, 0, (int)ctx->width, (int)ctx->height, f.colors.bg);

    struct panel panels[6]; /* Status has the most panels, including the header. */
    int count = plan_panels(&f, panels);
    int total_h = (count - 1) * f.layout.gap;
    for (int i = 0; i < count; i++) total_h += panels[i].height;
    ctx->ui.max_scroll_y = total_h > f.layout.view_h ? total_h - f.layout.view_h : 0;
    clamp_scroll(ctx);

    int vy = f.layout.top_inset - ctx->ui.scroll_y;
    for (int i = 0; i < count; i++) {
        panels[i].draw(&f, vy, panels[i].height);
        vy += panels[i].height + f.layout.gap;
    }

    int sticky_vis = render_sticky(&f);
    render_scrollbar(&f, sticky_vis, total_h);
    render_tabs(&f);
    drm_present(ctx);
}

static bool test_scroll(struct spiral_drm *ctx, const struct sys_telemetry *telem) {
    /* 1. Render STATUS top + scrolled sticky header + tap sticky header to return top */
    render_frame(ctx, telem);
    if (ctx->ui.max_scroll_y <= 0) {
        fprintf(stderr, "SELF_TEST_FAIL: expected scrollable STATUS content\n");
        return false;
    }
    ctx->ui.scroll_y = 300;
    render_frame(ctx, telem);
    if (!ctx->hit.sticky_visible) {
        fprintf(stderr, "SELF_TEST_FAIL: expected sticky header visible at scroll_y=300\n");
        return false;
    }
    if (!handle_tap(ctx, ctx->hit.sticky_rect.x + 20, ctx->hit.sticky_rect.y + 20) || ctx->ui.scroll_y != 0) {
        fprintf(stderr, "SELF_TEST_FAIL: sticky header tap did not jump to top\n");
        return false;
    }

    /* 2. Tap LOGS tab and toggle error-only filter */
    if (!handle_tap(ctx, ctx->hit.tab_rects[TAB_LOGS].x + 20, ctx->hit.tab_rects[TAB_LOGS].y + 20) ||
        ctx->ui.active_tab != TAB_LOGS) {
        fprintf(stderr, "SELF_TEST_FAIL: LOGS tab tap failed\n");
        return false;
    }
    render_frame(ctx, telem);
    if (!ctx->hit.log_filter_visible) {
        fprintf(stderr, "SELF_TEST_FAIL: log filter button not visible on LOGS tab\n");
        return false;
    }
    if (!handle_tap(ctx, ctx->hit.log_filter_rect.x + 10, ctx->hit.log_filter_rect.y + 10) ||
        !ctx->ui.log_errors_only) {
        fprintf(stderr, "SELF_TEST_FAIL: log filter toggle failed\n");
        return false;
    }
    render_frame(ctx, telem);
    return true;
}

static bool test_power(struct spiral_drm *ctx, struct sys_telemetry *telem) {
    /* 3. Render SVCS, NET, and POWER tabs + AMOLED dimmer pill cycle + sparklines */
    snprintf(telem->services.services_sum, sizeof(telem->services.services_sum), "AUTOSTART_DONE 10-nginx.sh:OK");
    snprintf(telem->ota_slot, sizeof(telem->ota_slot), "SLOT=b MODE=CONFIRMED GEN=2");
    telem->services.svc_count = 2;
    snprintf(telem->services.svc_lines[0], sizeof(telem->services.svc_lines[0]), "10-nginx.sh    enabled  running");
    snprintf(telem->services.svc_lines[1], sizeof(telem->services.svc_lines[1]), "40-caddy.sh    enabled  running");
    telem->services.ctr_count = 1;
    snprintf(telem->services.ctr_lines[0], sizeof(telem->services.ctr_lines[0]), "alpine-demo    Up 2 hours");
    telem->power.therm_count = 2;
    snprintf(telem->power.therm[0].label, sizeof(telem->power.therm[0].label), "big_cpu_0");
    telem->power.therm[0].c10 = 486;
    snprintf(telem->power.therm[1].label, sizeof(telem->power.therm[1].label), "gpu");
    telem->power.therm[1].c10 = 460;
    for (int s = 0; s < 12; s++) {
        telem->power.t10 = 420 + s * 10;
        telem->power.bat_pct = 50 + s;
        record_history(ctx, telem);
    }

    if (!handle_tap(ctx, ctx->hit.tab_rects[TAB_SVCS].x + 20, ctx->hit.tab_rects[TAB_SVCS].y + 20) ||
        ctx->ui.active_tab != TAB_SVCS) {
        fprintf(stderr, "SELF_TEST_FAIL: SVCS tab tap failed\n");
        return false;
    }
    render_frame(ctx, telem);

    ctx->ui.active_tab = TAB_NET;
    render_frame(ctx, telem);

    ctx->ui.active_tab = TAB_POWER;
    ctx->ui.dim_pct = 100;
    render_frame(ctx, telem);
    if (!ctx->hit.dim_btn_visible) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer pill not visible on POWER tab\n");
        return false;
    }
    if (!handle_tap(ctx, ctx->hit.dim_btn_rect.x + 10, ctx->hit.dim_btn_rect.y + 10) || ctx->ui.dim_pct != 60) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer 100->60 failed\n");
        return false;
    }
    if (!handle_tap(ctx, ctx->hit.dim_btn_rect.x + 10, ctx->hit.dim_btn_rect.y + 10) || ctx->ui.dim_pct != 30) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer 60->30 failed\n");
        return false;
    }
    if (!handle_tap(ctx, ctx->hit.dim_btn_rect.x + 10, ctx->hit.dim_btn_rect.y + 10) || ctx->ui.dim_pct != 100) {
        fprintf(stderr, "SELF_TEST_FAIL: AMOLED dimmer 30->100 failed\n");
        return false;
    }
    render_frame(ctx, telem);
    return true;
}

static bool test_sleep(struct spiral_drm *ctx, const struct sys_telemetry *telem) {
    /* 4. Verify OLED sleep emits an all-black pixel buffer */
    ctx->ui.screen_sleeping = true;
    render_frame(ctx, telem);
    uint32_t black = hex_color(ctx, 0x000000);
    for (size_t i = 0; i < (size_t)ctx->width * (size_t)ctx->height; i += 97) {
        if (ctx->shadow[i] != black) {
            fprintf(stderr, "SELF_TEST_FAIL: non-black pixel during OLED sleep\n");
            return false;
        }
    }
    return true;
}

static bool test_input_events(void) {
    struct spiral_drm ctx = { .backend = BACKEND_HEADLESS, .width = 720, .height = 1280 };
    struct input_dev dev = { .is_touch = true, .is_mt = true, .has_keys = true };
    ctx.ui.screen_sleeping = true;
    ctx.ui.max_scroll_y = 200;

    /* Slot one is ignored. The first real contact wakes the screen without dragging. */
    const struct input_event wake[] = {
        { .type = EV_ABS, .code = ABS_MT_SLOT, .value = 1 },
        { .type = EV_ABS, .code = ABS_MT_TRACKING_ID, .value = 4 },
        { .type = EV_ABS, .code = ABS_MT_SLOT, .value = 0 },
        { .type = EV_ABS, .code = ABS_MT_TRACKING_ID, .value = 5 },
        { .type = EV_SYN, .code = SYN_REPORT },
    };
    for (size_t i = 0; i < sizeof(wake) / sizeof(wake[0]); i++) {
        handle_input(&ctx, &dev, &wake[i]);
    }
    if (ctx.ui.screen_sleeping || ctx.ui.dragging || dev.active || ctx.input.touch_events_seen != 1) {
        fprintf(stderr, "SELF_TEST_FAIL: multitouch wake was not consumed\n");
        return false;
    }

    dev.is_mt = false;
    const struct input_event drag[] = {
        { .type = EV_KEY, .code = BTN_TOUCH, .value = 1 },
        { .type = EV_ABS, .code = ABS_Y, .value = 400 },
        { .type = EV_SYN, .code = SYN_REPORT },
        { .type = EV_ABS, .code = ABS_Y, .value = 250 },
        { .type = EV_SYN, .code = SYN_REPORT },
        { .type = EV_KEY, .code = BTN_TOUCH, .value = 0 },
    };
    for (size_t i = 0; i < sizeof(drag) / sizeof(drag[0]); i++) {
        handle_input(&ctx, &dev, &drag[i]);
    }
    if (ctx.ui.dragging || ctx.ui.scroll_y != 150 || ctx.ui.velocity_y != 80) {
        fprintf(stderr, "SELF_TEST_FAIL: single-touch drag or inertia\n");
        return false;
    }
    const struct input_event key = { .type = EV_KEY, .code = KEY_VOLUMEDOWN, .value = 2 };
    if (!handle_input(&ctx, &dev, &key) || ctx.ui.scroll_y != 200 || ctx.ui.velocity_y != 0) {
        fprintf(stderr, "SELF_TEST_FAIL: volume repeat did not clamp scrolling\n");
        return false;
    }
    return true;
}

static int run_self_test(void) {
    if (!test_input_events()) return 1;
    int rc = 1;
    struct spiral_drm ctx;
    struct sys_telemetry *telem = NULL;
    memset(&ctx, 0, sizeof(ctx));
    ctx.backend = BACKEND_HEADLESS;
    ctx.fd = -1;
    ctx.width = 1080;
    ctx.height = 2424;
    ctx.vrefresh = 60;
    ctx.input.has_touch = true;
    snprintf(ctx.input.touch_name, sizeof(ctx.input.touch_name), "virtual_ts");
    ctx.ui.idle_sleep_ms = 60000;
    if (!alloc_shadow_buffers(&ctx, ctx.width * 4u)) goto out;

    telem = (struct sys_telemetry *)calloc(1, sizeof(*telem));
    if (!telem) goto out;
    snprintf(telem->model, sizeof(telem->model), "PIXEL-10");
    snprintf(telem->dt_model, sizeof(telem->dt_model), "HEADLESS SELF-TEST");
    snprintf(telem->uts.release, sizeof(telem->uts.release), "6.12.81-spiral-test");
    snprintf(telem->boot_mode, sizeof(telem->boot_mode), "DISK_OVERLAY");
    snprintf(telem->boot_cnt, sizeof(telem->boot_cnt), "5");
    snprintf(telem->health, sizeof(telem->health), "SPIRAL_DEBIAN_OK");
    snprintf(telem->network.wifi_st, sizeof(telem->network.wifi_st), "WIFI_CONNECTED");
    snprintf(telem->power.bat_guard, sizeof(telem->power.bat_guard), "BATTERY_GUARD cap=55%% window=45-60%%");
    telem->power.bat_pct = 55;
    telem->power.mv = 4120;
    telem->power.t10 = 315;
    telem->memory.mem_used_mb = 512;
    telem->memory.mem_tot_mb = 11239;
    telem->memory.mem_pct = 5;
    telem->logs.klog_count = 80;
    for (int i = 0; i < telem->logs.klog_count; i++) {
        snprintf(telem->logs.klog_lines[i], sizeof(telem->logs.klog_lines[i]),
                 "[%4.1fs] spiral-selftest %s line %d",
                 (double)i * 0.2, (i % 10 == 0) ? "error sample" : "info sample", i);
        telem->logs.klog_is_err[i] = (i % 10 == 0);
    }

    if (test_scroll(&ctx, telem) && test_power(&ctx, telem) && test_sleep(&ctx, telem)) {
        printf("SPIRAL_DRM_UI_SELF_TEST_OK 1080x2424 tabs=5 sticky=1 filter=1 dimmer=1 sparkline=1 oled_sleep=1\n");
        rc = 0;
    }
out:
    free(telem);
    free(ctx.shadow);
    free(ctx.prev_frame);
    return rc;
}

static bool handle_idle(struct spiral_drm *ctx, uint64_t now) {
    bool need_render = false;
    /* OLED burn-in idle sleep check */
    if (!ctx->ui.screen_sleeping && ctx->ui.idle_sleep_ms > 0 &&
        (now - ctx->ui.last_activity_ms) >= ctx->ui.idle_sleep_ms) {
        ctx->ui.screen_sleeping = true;
        ctx->ui.velocity_y = 0;
        ctx->ui.dragging = false;
        set_backlight_level(ctx, false);
        if (g_log) fprintf(g_log, "OLED_IDLE_SLEEP after %lu ms\n", (unsigned long)(now - ctx->ui.last_activity_ms));
        need_render = true;
    }

    if (!ctx->input.has_touch && (now - ctx->input.last_input_scan_ms) >= 3000) {
        scan_input_devices(ctx);
        if (ctx->input.has_touch && !ctx->ui.screen_sleeping) need_render = true;
    }
    return need_render;
}

static bool advance_scroll(struct spiral_drm *ctx, uint64_t now) {
    if (ctx->ui.screen_sleeping || ctx->ui.dragging || !ctx->ui.velocity_y) return false;
    int prev_y = ctx->ui.scroll_y;
    ctx->ui.scroll_y += ctx->ui.velocity_y;
    clamp_scroll(ctx);
    ctx->ui.velocity_y = (ctx->ui.velocity_y * 82) / 100;
    if (ctx->ui.velocity_y > -2 && ctx->ui.velocity_y < 2) ctx->ui.velocity_y = 0;
    if (ctx->ui.scroll_y == prev_y) return false;
    ctx->ui.last_scroll_ms = now;
    return true;
}

static int poll_timeout(const struct spiral_drm *ctx, uint64_t last_telem_ms) {
    if (ctx->ui.screen_sleeping) return 5000;
    if (ctx->ui.dragging || ctx->ui.velocity_y != 0) return 16;
    uint64_t since_telem = monotonic_ms() - last_telem_ms;
    int timeout_ms = (since_telem < 2000) ? (int)(2000 - since_telem) : 50;
    uint64_t since_scroll = monotonic_ms() - ctx->ui.last_scroll_ms;
    if (ctx->ui.last_scroll_ms != 0 && since_scroll < 1250) {
        int rem_sb = (int)(1250 - since_scroll);
        if (rem_sb < timeout_ms) timeout_ms = rem_sb;
    }
    return timeout_ms;
}

static bool poll_inputs(struct spiral_drm *ctx, int timeout_ms) {
    struct pollfd pfds[MAX_INPUT_DEVS];
    for (int i = 0; i < ctx->input.num_inputs; i++) {
        pfds[i].fd = ctx->input.inputs[i].fd;
        pfds[i].events = POLLIN;
        pfds[i].revents = 0;
    }

    int pr = (ctx->input.num_inputs > 0) ? poll(pfds, (nfds_t)ctx->input.num_inputs, timeout_ms)
                                  : poll(NULL, 0, timeout_ms);
    if (pr <= 0) return false;
    bool changed = false;
    for (int i = 0; i < ctx->input.num_inputs; i++) {
        if (!(pfds[i].revents & POLLIN)) continue;
        if (drain_input_dev(ctx, &ctx->input.inputs[i])) changed = true;
    }
    return changed;
}

static void event_loop(struct spiral_drm *ctx, struct sys_telemetry *telem, char *kbuf) {
    uint64_t last_telem_ms = 0;
    bool need_render = true;

    while (!g_stop) {
        uint64_t now = monotonic_ms();

        if (handle_idle(ctx, now)) need_render = true;
        if (!ctx->ui.screen_sleeping && !ctx->ui.dragging &&
            (last_telem_ms == 0 || (now - last_telem_ms) >= 2000)) {
            refresh_telemetry(telem, kbuf);
            record_history(ctx, telem);
            last_telem_ms = now;
            need_render = true;
        }

        if (advance_scroll(ctx, now)) need_render = true;
        if (need_render) render_frame(ctx, telem);
        need_render = poll_inputs(ctx, poll_timeout(ctx, last_telem_ms));
    }
}

static bool parse_options(int argc, char **argv, uint64_t *idle_sec) {
    uint64_t idle_sleep_sec = DEFAULT_IDLE_SLEEP_SEC;
    const char *env_idle = getenv("SPIRAL_UI_IDLE_SLEEP_SEC");
    if (env_idle && env_idle[0]) {
        long v = strtol(env_idle, NULL, 10);
        if (v >= 0) idle_sleep_sec = (uint64_t)v;
    }
    int i = 1;
    while (i < argc) {
        const char *option = argv[i++];
        if (strcmp(option, "--self-test") == 0) return true;
        if (strcmp(option, "--idle-sleep-sec") == 0 && i < argc) {
            long v = strtol(argv[i++], NULL, 10);
            if (v >= 0) idle_sleep_sec = (uint64_t)v;
        }
    }
    *idle_sec = idle_sleep_sec;
    return false;
}

int main(int argc, char **argv) {
    uint64_t idle_sleep_sec;
    if (parse_options(argc, argv, &idle_sleep_sec)) return run_self_test();

    signal(SIGTERM, on_sig);
    signal(SIGINT, on_sig);

    g_log = fopen("/run/spiral-diag/drm-ui.log", "w");
    if (g_log) {
        setvbuf(g_log, NULL, _IOLBF, 0);
        chmod("/run/spiral-diag/drm-ui.log", 0640);
        fprintf(g_log, "SPIRAL_DRM_UI_START pid=%d idle_sleep_sec=%lu\n",
                (int)getpid(), (unsigned long)idle_sleep_sec);
    }

    struct spiral_drm ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.ui.idle_sleep_ms = idle_sleep_sec * 1000u;
    ctx.ui.last_activity_ms = monotonic_ms();

    if (!display_init(&ctx)) {
        if (g_log) fprintf(g_log, "SPIRAL_DRM_UI_EXIT_NO_DISPLAY\n");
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
        if (g_log) fprintf(g_log, "OOM allocating telemetry buffers\n");
        free(telem);
        free(kbuf);
        free(ctx.shadow);
        free(ctx.prev_frame);
        if (g_log) fclose(g_log);
        return 1;
    }

    event_loop(&ctx, telem, kbuf);

    for (int i = 0; i < ctx.input.num_inputs; i++) close(ctx.input.inputs[i].fd);
    if (ctx.fbdev.fb_map) munmap(ctx.fbdev.fb_map, ctx.fbdev.fb_map_size);
    if (ctx.fd >= 0) close(ctx.fd);
    free(telem);
    free(kbuf);
    free(ctx.shadow);
    free(ctx.prev_frame);
    if (g_log) fclose(g_log);
    return 0;
}
