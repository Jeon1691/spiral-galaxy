# SpiralGalaxy Native DRM/KMS Touch-Scrollable Status & Console UI (`spiral-drm-ui`)

Minimal, zero-external-dependency (`libc`-only, ~67 KB stripped) Linux DRM/KMS status dashboard and live kernel console renderer with native `evdev` touch & volume-key scrolling for SpiralGalaxy devices whose DRM drivers do not expose a `fbcon` console (such as Android GKI VeriSilicon `vs_drm` on Google Pixel 10).

## Features & Architecture

1. **Zero-Flicker Double-Buffered DRM/KMS Pipeline**:
   - Opens `/dev/dri/card0`, discovers the connected internal DSI/panel connector (`DRM_MODE_CONNECTOR_DSI` preferred) and preferred mode (e.g., `1080×2424 @ 60 Hz` on Pixel 10 `panel-gs-flea`), disables non-main CRTCs, and allocates two `XRGB8888`/`ARGB8888` dumb buffers (`DRM_IOCTL_MODE_CREATE_DUMB` + `DRM_IOCTL_MODE_ADDFB2` + `DRM_IOCTL_MODE_MAP_DUMB`).
   - Renders into a cached CPU RAM shadow buffer, skips redundant flips when pixels are unchanged, performs an initial `DRM_IOCTL_MODE_SETCRTC` **once**, and uses double-buffered **`DRM_IOCTL_MODE_PAGE_FLIP`** (`DRM_MODE_PAGE_FLIP_EVENT` + `poll` until `DRM_EVENT_FLIP_COMPLETE`) on every subsequent update.
2. **Safe-Area Layout & Pinned Sticky Summary Header**:
   - Automatically applies top/bottom/side safe-area insets on tall rounded-corner/punch-hole OLED displays so content never clips into the front camera cutout or curved bezel corners.
   - When scrolled down, a compact 2-line **Sticky Summary Header** (`SPIRALGALAXY <MODEL> | UP ... [READY]` + `OVERLAY | WIFI | BAT | RAM | scroll %` with an embedded scroll-progress bar) smoothly slides in and stays pinned at the top while cards and the 120-line live `dmesg` log scroll underneath.
3. **Native `evdev` Touch & Inertia Scrolling**:
   - Event-driven `poll()` loop over `/dev/input/event*` supporting Linux Multi-Touch Type B (`ABS_MT_SLOT`, `ABS_MT_TRACKING_ID`, `ABS_MT_POSITION_Y`), single-touch (`BTN_TOUCH`, `ABS_Y`), and hardware `KEY_VOLUMEUP`/`KEY_VOLUMEDOWN` fallback.
   - Runs at ~60 FPS while dragging or decelerating with smooth inertia coasting, and idles at a 2-second telemetry refresh interval with near-zero CPU usage.
4. **Zero-Subprocess Telemetry**:
   - Reads directly from `/etc/spiral-device.conf`, `/proc`, `/sys`, `/run/spiral-diag/*`, and `klogctl(SYSLOG_ACTION_READ_ALL)` without spawning subprocesses or requiring Android userland.

## Build (Linux)

Requires standard Linux kernel UAPI headers (`<drm/drm.h>`, `<linux/input.h>`, provided by `linux-libc-dev` on Debian/Ubuntu or `make headers_install`):

```bash
make -C runtime/drm-ui
# Cross-compile example for ARM64:
make -C runtime/drm-ui CC=aarch64-linux-gnu-gcc
```
