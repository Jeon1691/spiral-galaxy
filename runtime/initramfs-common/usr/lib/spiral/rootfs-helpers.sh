#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Shared distribution-agnostic and libc-agnostic rootfs helpers for SpiralGalaxy
# early-userspace initramfs scripts (supports Debian 12/13/sid, Ubuntu, Alpine/musl,
# Fedora, Arch Linux ARM, Void, and custom ARM64 Linux rootfses).

SPIRAL_DETECTED_OS_ID="linux"
SPIRAL_DETECTED_OS_VERSION="unknown"
SPIRAL_DETECTED_OS_LABEL="LINUX ARM64"
SPIRAL_DETECTED_PKG_MGR="custom"

_spiral_cmd() {
  if command -v busybox >/dev/null 2>&1; then
    busybox "$@"
  else
    "$@"
  fi
}

spiral_health_token_ok() {
  case "${1:-}" in
    SPIRAL_DEBIAN_OK|SPIRAL_ROOTFS_OK) return 0 ;;
    *) return 1 ;;
  esac
}

spiral_validate_root_version() {
  ver_file="$1"
  [ -r "$ver_file" ] && [ -f "$ver_file" ] && [ ! -L "$ver_file" ] || return 1
  ver=$(_spiral_cmd head -c 64 "$ver_file" | _spiral_cmd tr -d '\r\n')
  case "$ver" in
    spiral-debian12-storage-v1|spiral-rootfs-v2|spiral-linux-storage-v2)
      return 0
      ;;
    spiral-*-storage-v1|spiral-*-storage-v2)
      slug=${ver#spiral-}
      slug=${slug%-storage-v[12]}
      case "$slug" in
        ''|*[!a-z0-9._-]*) return 1 ;;
      esac
      [ "${#slug}" -ge 2 ] && [ "${#slug}" -le 32 ] || return 1
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

spiral_detect_pkg_mgr() {
  root="$1"
  if [ -x "$root/usr/bin/dpkg" ]; then
    printf 'apt'
  elif [ -x "$root/sbin/apk" ] || [ -x "$root/usr/sbin/apk" ]; then
    printf 'apk'
  elif [ -x "$root/usr/bin/zypper" ]; then
    printf 'zypper'
  elif [ -x "$root/usr/bin/rpm" ]; then
    printf 'dnf'
  elif [ -x "$root/usr/bin/pacman" ]; then
    printf 'pacman'
  elif [ -x "$root/usr/bin/xbps-query" ]; then
    printf 'xbps'
  elif [ -d "$root/var/db/pkg" ] || [ -x "$root/usr/bin/emerge" ]; then
    printf 'portage'
  elif [ -d "$root/nix/store" ]; then
    printf 'nix'
  else
    printf 'custom'
  fi
}

spiral_detect_rootfs_os() {
  root="$1"
  os_id=""
  os_ver=""

  # Bounded, symlink-safe key-value parse of /etc/os-release (never sourced)
  osrel=""
  for cand in "$root/etc/os-release" "$root/usr/lib/os-release"; do
    if [ -r "$cand" ] && [ -f "$cand" ]; then
      osrel="$cand"
      break
    fi
  done
  if [ -n "$osrel" ]; then
    os_id=$(_spiral_cmd head -c 4096 "$osrel" | _spiral_cmd awk -F= '
      $1=="ID" { gsub(/["'\''\r]/, "", $2); print $2; exit }
    ' | _spiral_cmd tr -cd 'A-Za-z0-9._-')
    os_ver=$(_spiral_cmd head -c 4096 "$osrel" | _spiral_cmd awk -F= '
      $1=="VERSION_ID" { gsub(/["'\''\r]/, "", $2); print $2; exit }
    ' | _spiral_cmd tr -cd 'A-Za-z0-9._-')
  fi

  # Fallback to SpiralGalaxy os-profile.conf (regular non-symlink file only)
  prof="$root/etc/spiral/os-profile.conf"
  if [ -r "$prof" ] && [ -f "$prof" ] && [ ! -L "$prof" ]; then
    if [ -z "$os_id" ]; then
      os_id=$(_spiral_cmd head -c 1024 "$prof" | _spiral_cmd awk -F= '
        $1=="SPIRAL_OS_ID" { gsub(/["'\''\r]/, "", $2); print $2; exit }
      ' | _spiral_cmd tr -cd 'A-Za-z0-9._-')
    fi
    if [ -z "$os_ver" ]; then
      os_ver=$(_spiral_cmd head -c 1024 "$prof" | _spiral_cmd awk -F= '
        $1=="SPIRAL_OS_VERSION" { gsub(/["'\''\r]/, "", $2); print $2; exit }
      ' | _spiral_cmd tr -cd 'A-Za-z0-9._-')
    fi
  fi

  [ -n "$os_id" ] || os_id="linux"
  [ -n "$os_ver" ] || os_ver="rolling"
  pkg_mgr=$(spiral_detect_pkg_mgr "$root")

  id_upper=$(printf '%s' "$os_id" | _spiral_cmd tr 'a-z' 'A-Z')
  if [ "$os_ver" = "rolling" ] || [ "$os_ver" = "unknown" ]; then
    label="${id_upper} ARM64"
  else
    ver_upper=$(printf '%s' "$os_ver" | _spiral_cmd tr 'a-z' 'A-Z')
    label="${id_upper} ${ver_upper} ARM64"
  fi

  SPIRAL_DETECTED_OS_ID="$os_id"
  SPIRAL_DETECTED_OS_VERSION="$os_ver"
  SPIRAL_DETECTED_OS_LABEL="$label"
  SPIRAL_DETECTED_PKG_MGR="$pkg_mgr"
}

spiral_publish_os_diag() {
  root="$1"
  diag_dir="${2:-/run/spiral-diag}"
  spiral_detect_rootfs_os "$root"
  _spiral_cmd mkdir -p "$diag_dir" 2>/dev/null || :
  printf 'ID=%s VERSION_ID=%s PKG_MGR=%s\n' \
    "$SPIRAL_DETECTED_OS_ID" "$SPIRAL_DETECTED_OS_VERSION" "$SPIRAL_DETECTED_PKG_MGR" \
    > "$diag_dir/os-release"
  printf '%s\n' "$SPIRAL_DETECTED_OS_LABEL" > "$diag_dir/os-label"
  printf '%s:%s\n' "$SPIRAL_DETECTED_OS_ID" "$SPIRAL_DETECTED_OS_VERSION" > "$diag_dir/os-token"
  _spiral_cmd chmod 644 "$diag_dir/os-release" "$diag_dir/os-label" "$diag_dir/os-token" 2>/dev/null || :
}

spiral_check_pkg_db() {
  root="$1"
  pm=$(spiral_detect_pkg_mgr "$root")
  case "$pm" in
    apt)
      if [ -x "$root/usr/bin/apt" ]; then
        _spiral_cmd chroot "$root" /usr/bin/apt --version >/dev/null || return 81
      elif [ -x "$root/usr/bin/apt-get" ]; then
        _spiral_cmd chroot "$root" /usr/bin/apt-get --version >/dev/null || return 81
      fi
      audit=$(_spiral_cmd chroot "$root" /usr/bin/dpkg --audit) || return 82
      [ -z "$audit" ] || return 82
      printf 'APT_OK DPKG_AUDIT_OK'
      ;;
    apk)
      apk_bin="/sbin/apk"
      [ -x "$root$apk_bin" ] || apk_bin="/usr/sbin/apk"
      _spiral_cmd chroot "$root" "$apk_bin" --version >/dev/null || return 81
      _spiral_cmd chroot "$root" "$apk_bin" info >/dev/null || return 82
      printf 'APK_OK'
      ;;
    dnf|zypper)
      _spiral_cmd chroot "$root" /usr/bin/rpm --version >/dev/null || return 81
      _spiral_cmd chroot "$root" /usr/bin/rpm -qa >/dev/null || return 82
      if [ "$pm" = "zypper" ]; then printf 'ZYPPER_RPM_OK'; else printf 'RPM_OK'; fi
      ;;
    pacman)
      _spiral_cmd chroot "$root" /usr/bin/pacman --version >/dev/null || return 81
      _spiral_cmd chroot "$root" /usr/bin/pacman -Q >/dev/null || return 82
      printf 'PACMAN_OK'
      ;;
    xbps)
      _spiral_cmd chroot "$root" /usr/bin/xbps-query -l >/dev/null || return 82
      printf 'XBPS_OK'
      ;;
    portage)
      [ -d "$root/var/db/pkg" ] || return 82
      _spiral_cmd chroot "$root" /bin/sh -c 'exit 0' || return 82
      printf 'PORTAGE_OK'
      ;;
    nix)
      [ -d "$root/nix/store" ] || return 82
      _spiral_cmd chroot "$root" /bin/sh -c 'exit 0' || return 82
      printf 'NIX_STORE_OK'
      ;;
    *)
      [ -x "$root/bin/sh" ] || return 81
      _spiral_cmd chroot "$root" /bin/sh -c 'exit 0' || return 82
      printf 'POSIX_ROOTFS_OK'
      ;;
  esac
}

spiral_http_get() {
  root="$1"
  url="$2"
  if command -v busybox >/dev/null 2>&1; then
    if out=$(busybox wget -qO- -T 2 "$url" 2>/dev/null); then
      printf '%s' "$out"
      return 0
    fi
  fi
  if [ -n "$root" ] && [ -x "$root/usr/bin/curl" ]; then
    _spiral_cmd chroot "$root" /usr/bin/curl --noproxy '*' -fsS --connect-timeout 1 --max-time 2 "$url" 2>/dev/null
    return $?
  fi
  return 1
}

spiral_find_e2fsprog_bin() {
  lo="$1"
  prog="$2"
  for cand in "$lo/sbin/$prog" "$lo/usr/sbin/$prog"; do
    if [ -x "$cand" ]; then
      printf '%s' "$cand"
      return 0
    fi
  done
  return 1
}

spiral_exec_e2fsprog() {
  lo="$1"
  prog="$2"
  shift 2

  # Prefer initramfs-native tool if installed
  for host_bin in "/sbin/$prog" "/usr/sbin/$prog"; do
    if [ -x "$host_bin" ]; then
      "$host_bin" "$@"
      return $?
    fi
  done

  bin=$(spiral_find_e2fsprog_bin "$lo" "$prog") || return 127

  # 1. Debian / Ubuntu glibc multiarch
  if [ -x "$lo/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1" ]; then
    "$lo/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1" \
      --library-path "$lo/lib/aarch64-linux-gnu:$lo/usr/lib/aarch64-linux-gnu" \
      "$bin" "$@"
    return $?
  fi
  # 2. Alpine musl libc
  if [ -x "$lo/lib/ld-musl-aarch64.so.1" ]; then
    "$lo/lib/ld-musl-aarch64.so.1" \
      --library-path "$lo/lib:$lo/usr/lib" \
      "$bin" "$@"
    return $?
  fi
  # 3. Fedora / Arch / generic glibc (/lib or /lib64)
  for ld in "$lo/lib64/ld-linux-aarch64.so.1" "$lo/lib/ld-linux-aarch64.so.1" "$lo/usr/lib/ld-linux-aarch64.so.1"; do
    if [ -x "$ld" ]; then
      "$ld" --library-path "$lo/lib64:$lo/usr/lib64:$lo/lib:$lo/usr/lib" "$bin" "$@"
      return $?
    fi
  done
  return 127
}
