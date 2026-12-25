# SpiralGalaxy Native DRM/KMS & fbdev Interactive Status UI (`spiral-drm-ui`)

Minimal, zero-external-dependency (`libc`-only, ~70 KB stripped) Linux DRM/KMS + `fbdev` status dashboard and live kernel console renderer with native `evdev` touch navigation, scrolling, and OLED burn-in protection for SpiralGalaxy ARM64 devices.

## Features & Architecture

1. **Dual Display Backend (DRM/KMS + `/dev/fb0` Fallback)**:
   - Prefers Linux DRM/KMS (`/dev/dri/card0`, `DRM_MODE_CONNECTOR_DSI` preferred) with a single initial `DRM_IOCTL_MODE_SETCRTC` followed by zero-flicker double-buffered `DRM_IOCTL_MODE_PAGE_FLIP` (`DRM_MODE_PAGE_FLIP_EVENT` + `poll` until `DRM_EVENT_FLIP_COMPLETE`) from a cached CPU RAM shadow buffer.
   - Automatically falls back to Linux `fbdev` (`/dev/fb0`, 32-bit `XRGB`/`XBGR` and 16-bit `RGB565`) on boards exposing legacy framebuffers.
2. **Interactive 5-Tab Touch UI, Safe-Area Insets & Sticky Header (`v2`)**:
   - Bottom navigation bar (`[STATUS]` · `[SVCS]` · `[LOGS]` · `[NET]` · `[POWER]`) inside the bottom safe area.
   - Automatic rounded-corner / front-camera safe-area insets on tall mobile OLED panels (`1080×2424`, `1440×2960`, etc.).
   - Smoothly sliding 2-line **Sticky Summary Header** (`SPIRALGALAXY <MODEL> | UP ... [READY]` + `OVERLAY | WIFI | BAT | RAM | % ^TOP`) with an embedded scroll-progress bar; tapping the sticky header jumps back to the top.
   - **`[SVCS]` tab**: Live `/etc/spiral/autostart.d/` service states (`spiral-service`), running Podman OCI containers, A/B OTA active/pending slot & generation, and live multi-channel `hwmon` thermal bars (up to 12 SoC TMU sensors).
   - **`[LOGS]` tab**: Tappable `[ALL LOGS]` / `[ERR ONLY]` filter pill over the last 120 lines of live kernel `dmesg`.
   - **`[NET]` tab**: Wi-Fi link-local IPv6, DHCP LAN IPv4, WireGuard `wg0` mesh status, interface link/RX/TX counters, and SSH server status.
   - **`[POWER]` tab**: Vendor-agnostic `/sys/class/power_supply/*` (`type == Battery`) telemetry with `/sys/class/thermal/thermal_zone*` SoC fallback, **60-sample live sparkline graphs** (temperature & battery SoC), active Linux PMIC regulator count, and a tappable **AMOLED software luminance dimmer (`[DIM: 100% / 60% / 30%]`)** that scales pixel brightness directly on self-emissive OLED panels even when `/sys/class/backlight/*` is absent.
3. **Native `evdev` Touch, Volume-Key & Power-Key Support**:
   - Event-driven `poll()` loop over `/dev/input/event*` supporting Multi-Touch Type B (`ABS_MT_SLOT`, `ABS_MT_TRACKING_ID`, `ABS_MT_POSITION_X/Y`), single-touch (`BTN_TOUCH`, `ABS_X/Y`), `KEY_VOLUMEUP`/`KEY_VOLUMEDOWN` scrolling, and `KEY_POWER` OLED sleep/wake toggle.
4. **OLED Burn-In Protection**:
   - Automatically dims `/sys/class/backlight/*` to `0` and presents an all-black pixel buffer after `--idle-sleep-sec` seconds (default `120`, override via `SPIRAL_UI_IDLE_SLEEP_SEC`, `0` disables); wakes instantaneously on any touch or hardware key press.
5. **Headless CI Smoke Test (`--self-test`)**:
   - Exercises layout, scrolling, sticky-header tap-to-top, 5-tab switching, log error filtering, software luminance dimmer, sparkline rendering, and OLED all-black sleep verification on an off-screen `1080×2424` framebuffer with zero hardware required (`tabs=5 sticky=1 filter=1 dimmer=1 sparkline=1 oled_sleep=1`).

## Build & Self-Test (Linux)

Requires standard Linux kernel UAPI headers (`<drm/drm.h>`, `<linux/fb.h>`, `<linux/input.h>`, provided by `linux-libc-dev` on Debian/Ubuntu):

```bash
make -C runtime/drm-ui
./runtime/drm-ui/spiral-drm-ui --self-test
# Cross-compile example for ARM64:
make -C runtime/drm-ui CC=aarch64-linux-gnu-gcc
```
