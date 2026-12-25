# SpiralGalaxy Native DRM/KMS Status & Console UI (`spiral-drm-ui`)

Minimal, zero-external-dependency (`libc`-only, ~66 KB stripped) Linux DRM/KMS status dashboard and live kernel console renderer for SpiralGalaxy devices whose DRM drivers do not expose a `fbcon` console (such as Android GKI VeriSilicon `vs_drm` on Google Pixel 10).

## How It Works

1. Opens `/dev/dri/card0`, discovers the connected internal DSI/panel connector (`DRM_MODE_CONNECTOR_DSI` preferred) and preferred mode (e.g., `1344×2992 @ 120 Hz`), and allocates two double-buffered `XRGB8888`/`ARGB8888` dumb buffers (`DRM_IOCTL_MODE_CREATE_DUMB` + `DRM_IOCTL_MODE_ADDFB2` + `DRM_IOCTL_MODE_MAP_DUMB`).
2. Sets the active CRTC **once** via `DRM_IOCTL_MODE_SETCRTC` and brings up `/sys/class/backlight/*/brightness` if dimmed.
3. Refreshes every 2 seconds using double-buffered **`DRM_IOCTL_MODE_PAGE_FLIP`** (`DRM_MODE_PAGE_FLIP_EVENT` + `poll`) so command-mode MIPI-DSI OLED panels flush cleanly without repeated modesets.
4. Reads all telemetry directly from `/etc/spiral-device.conf`, `/proc`, `/sys`, `/run/spiral-diag/*`, and `klogctl(SYSLOG_ACTION_READ_ALL)` without spawning subprocesses or requiring Android userland.

## Build (Linux)

Requires standard Linux kernel UAPI DRM headers (`<drm/drm.h>`, provided by `linux-libc-dev` on Debian/Ubuntu or `make headers_install`):

```bash
make -C runtime/drm-ui
# Cross-compile example for ARM64:
make -C runtime/drm-ui CC=aarch64-linux-gnu-gcc
```
