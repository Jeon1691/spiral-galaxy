# SpiralGalaxy Native DRM/KMS & fbdev Interactive Status UI (`spiral-drm-ui`)

Minimal, zero-external-dependency (`libc`-only, ~70 KB stripped) Linux DRM/KMS + `fbdev` status dashboard and live kernel console renderer with native `evdev` touch navigation, scrolling, and OLED burn-in protection for SpiralGalaxy ARM64 devices.

## Features & Architecture

1. **Dual Display Backend (DRM/KMS + `/dev/fb0` Fallback)**:
   - Prefers Linux DRM/KMS (`/dev/dri/card0`, `DRM_MODE_CONNECTOR_DSI` preferred) with a single initial `DRM_IOCTL_MODE_SETCRTC` followed by zero-flicker double-buffered `DRM_IOCTL_MODE_PAGE_FLIP` (`DRM_MODE_PAGE_FLIP_EVENT` + `poll` until `DRM_EVENT_FLIP_COMPLETE`) from a cached CPU RAM shadow buffer.
   - Automatically falls back to Linux `fbdev` (`/dev/fb0`, 32-bit `XRGB`/`XBGR` and 16-bit `RGB565`) on boards exposing legacy framebuffers.
2. **Interactive Touch Tabs, Safe-Area Insets & Sticky Header**:
   - Bottom navigation bar (`[STATUS]` · `[LOGS]` · `[NET]` · `[POWER]`) inside the bottom safe area.
   - Automatic rounded-corner / front-camera safe-area insets on tall mobile OLED panels (`1080×2424`, `1440×2960`, etc.).
   - Smoothly sliding 2-line **Sticky Summary Header** (`SPIRALGALAXY <MODEL> | UP ... [READY]` + `OVERLAY | WIFI | BAT | RAM | % ^TOP`) with an embedded scroll-progress bar; tapping the sticky header jumps back to the top.
   - Dedicated `LOGS` view with a tappable `[ALL LOGS]` / `[ERR ONLY]` filter pill over the last 120 lines of live kernel `dmesg`.
3. **Native `evdev` Touch, Volume-Key & Power-Key Support**:
   - Event-driven `poll()` loop over `/dev/input/event*` supporting Multi-Touch Type B (`ABS_MT_SLOT`, `ABS_MT_TRACKING_ID`, `ABS_MT_POSITION_X/Y`), single-touch (`BTN_TOUCH`, `ABS_X/Y`), `KEY_VOLUMEUP`/`KEY_VOLUMEDOWN` scrolling, and `KEY_POWER` OLED sleep/wake toggle.
4. **OLED Burn-In Protection**:
   - Automatically dims `/sys/class/backlight/*` to `0` and presents an all-black pixel buffer after `--idle-sleep-sec` seconds (default `120`, override via `SPIRAL_UI_IDLE_SLEEP_SEC`, `0` disables); wakes instantaneously on any touch or hardware key press.
5. **Headless CI Smoke Test (`--self-test`)**:
   - Exercises layout, scrolling, sticky-header tap-to-top, tab switching, log error filtering, and OLED all-black sleep verification on an off-screen `1080×2424` framebuffer with zero hardware required.

## Build & Self-Test (Linux)

Requires standard Linux kernel UAPI headers (`<drm/drm.h>`, `<linux/fb.h>`, `<linux/input.h>`, provided by `linux-libc-dev` on Debian/Ubuntu):

```bash
make -C runtime/drm-ui
./runtime/drm-ui/spiral-drm-ui --self-test
# Cross-compile example for ARM64:
make -C runtime/drm-ui CC=aarch64-linux-gnu-gcc
```
