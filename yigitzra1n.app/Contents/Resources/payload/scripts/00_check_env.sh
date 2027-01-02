#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
HOST_OS="$(uname -s)"
HOST_ARCH="$(uname -m)"

if [[ "$HOST_OS" == "Linux" ]]; then
  for _p in "$ROOT_DIR/tools/host_bin/linux-$HOST_ARCH" "$ROOT_DIR/tools/host_bin/linux-x86_64"; do
    if [[ -d "$_p" ]]; then
      if [[ ":$PATH:" != *":$_p:"* ]]; then
        export PATH="$_p:$PATH"
      fi
      if [[ ":${LD_LIBRARY_PATH:-}:" != *":$_p:"* ]]; then
        export LD_LIBRARY_PATH="$_p${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
      fi
    fi
  done
  for _p in "/usr/local/bin" "/usr/sbin" "/sbin" /usr/lib/llvm-*/bin; do
    if [[ -d "$_p" && ":$PATH:" != *":$_p:"* ]]; then
      export PATH="$PATH:$_p"
    fi
  done
else
  for _p in /opt/local/bin /usr/local/bin /opt/homebrew/bin "$ROOT_DIR/tools/host_bin/macos-universal"; do
    if [[ -d "$_p" && ":$PATH:" != *":$_p:"* ]]; then
      export PATH="$_p:$PATH"
    fi
  done
fi
unset _p

find_irecovery_bin() {
  local cand
  if [[ "$HOST_OS" == "Darwin" && -x "$ROOT_DIR/tools/host_bin/macos-universal/irecovery" ]]; then
    printf '%s' "$ROOT_DIR/tools/host_bin/macos-universal/irecovery"
    return 0
  fi
  if [[ "$HOST_OS" == "Linux" ]]; then
    for cand in "$ROOT_DIR/tools/host_bin/linux-$HOST_ARCH/irecovery" "$ROOT_DIR/tools/host_bin/linux-x86_64/irecovery"; do
      if [[ -x "$cand" ]]; then
        printf '%s' "$cand"
        return 0
      fi
    done
  fi
  cand="$(command -v irecovery 2>/dev/null || true)"
  if [[ -n "$cand" && -x "$cand" ]]; then
    printf '%s' "$cand"
    return 0
  fi
  for cand in /opt/homebrew/bin/irecovery /usr/local/bin/irecovery /opt/local/bin/irecovery /usr/bin/irecovery; do
    if [[ -x "$cand" ]]; then
      printf '%s' "$cand"
      return 0
    fi
  done
  printf '%s' "irecovery"
}

find_brew_bin() {
  local cand
  cand="$(command -v brew 2>/dev/null || true)"
  if [[ -n "$cand" && -x "$cand" ]]; then
    printf '%s' "$cand"
    return 0
  fi
  for cand in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    if [[ -x "$cand" ]]; then
      printf '%s' "$cand"
      return 0
    fi
  done
  return 1
}

check_host_os() {
  if [[ "$HOST_OS" == "Darwin" ]]; then
    return 0
  fi
  if [[ "$HOST_OS" == "Linux" && "$HOST_ARCH" == "x86_64" ]]; then
    return 0
  fi
  echo "[ERROR] Unsupported host OS/arch: ${HOST_OS} ${HOST_ARCH} (supported: macOS, Linux x86_64)." >&2
  if declare -F telemetry_send >/dev/null 2>&1; then
    telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-ENV_CHECK}" "00_check_env.sh" "$LINENO" 1 "unsupported_host" "OS=$HOST_OS ARCH=$HOST_ARCH"
    telemetry_mark_reported
  fi
  exit 1
}

check_macos_host() {
  check_host_os
}

_find_libusb_linux() {
  local p
  for p in \
    /usr/lib/x86_64-linux-gnu/libusb-1.0.so.0 \
    /usr/lib/x86_64-linux-gnu/libusb-1.0.so \
    /lib/x86_64-linux-gnu/libusb-1.0.so.0 \
    /usr/lib/aarch64-linux-gnu/libusb-1.0.so.0 \
    /usr/lib/aarch64-linux-gnu/libusb-1.0.so \
    /usr/lib64/libusb-1.0.so.0 \
    /usr/lib64/libusb-1.0.so \
    /lib64/libusb-1.0.so.0 \
    /usr/lib/libusb-1.0.so.0 \
    /usr/lib/libusb-1.0.so \
    /usr/local/lib64/libusb-1.0.so.0 \
    /usr/local/lib/libusb-1.0.so.0; do
    if [[ -e "$p" ]]; then
      return 0
    fi
  done
  if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists libusb-1.0 2>/dev/null; then
    return 0
  fi
  (ldconfig -p 2>/dev/null || /sbin/ldconfig -p 2>/dev/null || /usr/sbin/ldconfig -p 2>/dev/null) | grep -q 'libusb-1\.0\.so'
}

_find_header_linux() {
  local rel="$1"
  local base
  for base in /usr/include /usr/local/include /usr/include/x86_64-linux-gnu /usr/include/aarch64-linux-gnu; do
    if [[ -f "${base}/${rel}" ]]; then
      return 0
    fi
  done
  return 1
}

_find_ipsw_bin() {
  local cand
  cand="$(command -v ipsw 2>/dev/null || true)"
  if [[ -n "$cand" && -x "$cand" ]]; then
    return 0
  fi
  local cands=(
    "$ROOT_DIR/deps_ios26/boot_tools/bin/ipsw"
    "$ROOT_DIR/build/d111_ios26/deps/boot_tools/bin/ipsw"
    "$ROOT_DIR/build/d111_ios18/deps/boot_tools/bin/ipsw"
    "$HOME/.local/bin/ipsw"
  )
  if [[ "$HOST_OS" == "Darwin" ]]; then
    cands=(
      "$ROOT_DIR/tools/host_bin/macos-universal/ipsw"
      "/opt/homebrew/bin/ipsw"
      "/usr/local/bin/ipsw"
      "/opt/local/bin/ipsw"
      "${cands[@]}"
    )
  else
    cands=(
      "$ROOT_DIR/tools/host_bin/linux-$HOST_ARCH/ipsw"
      "$ROOT_DIR/tools/host_bin/linux-x86_64/ipsw"
      "/usr/local/bin/ipsw"
      "/usr/bin/ipsw"
      "${cands[@]}"
    )
  fi
  for cand in "${cands[@]}"; do
    if [[ -x "$cand" ]]; then
      local cdir
      cdir="$(dirname "$cand")"
      if [[ ":$PATH:" != *":$cdir:"* ]]; then
        export PATH="$cdir:$PATH"
      fi
      return 0
    fi
  done
  return 1
}

_ensure_ipsw_cli_bin() {
  _find_ipsw_bin && return 0
  [[ "${YIGITZRA1N_NO_AUTO_INSTALL:-0}" == "1" ]] && return 1
  command -v curl >/dev/null 2>&1 || return 1
  command -v tar >/dev/null 2>&1 || return 1

  local dst_dir="$ROOT_DIR/deps_ios26/boot_tools/bin"
  local dst="$dst_dir/ipsw"
  mkdir -p "$dst_dir" 2>/dev/null || return 1

  local subs=()
  if [[ "$HOST_OS" == "Darwin" ]]; then
    subs=("macOS_universal.tar.gz" "macOS_${HOST_ARCH}.tar.gz")
  else
    local larch="x86_64"
    [[ "$HOST_ARCH" == "aarch64" || "$HOST_ARCH" == "arm64" ]] && larch="arm64"
    subs=("linux_${larch}.tar.gz" "linux_x86_64.tar.gz")
  fi

  local latest_tag=""
  local redir=""
  redir="$(curl -fsSI --connect-timeout 10 --max-time 15 -o /dev/null -w '%{redirect_url}' "https://github.com/blacktop/ipsw/releases/latest" 2>/dev/null || true)"
  if [[ "$redir" == *"/releases/tag/"* ]]; then
    latest_tag="${redir##*/releases/tag/}"
    latest_tag="${latest_tag%%/*}"
  fi

  local tags=()
  [[ -n "$latest_tag" ]] && tags+=("$latest_tag")
  [[ "$latest_tag" != "v3.1.763" ]] && tags+=("v3.1.763")

  local tmp_d=""
  tmp_d="$(mktemp -d "${TMPDIR:-/tmp}/ygr_ipsw_dl.XXXXXX" 2>/dev/null || true)"
  [[ -n "$tmp_d" && -d "$tmp_d" ]] || return 1

  echo "[*] Downloading ipsw CLI from GitHub releases..."
  local tag ver sub url
  for tag in "${tags[@]}"; do
    ver="${tag#v}"
    for sub in "${subs[@]}"; do
      url="https://github.com/blacktop/ipsw/releases/download/${tag}/ipsw_${ver}_${sub}"
      rm -rf "$tmp_d/extract" "$tmp_d/ipsw.tar.gz"
      mkdir -p "$tmp_d/extract"
      if curl -fsSL --connect-timeout 15 --max-time 120 -o "$tmp_d/ipsw.tar.gz" "$url" 2>/dev/null; then
        if tar -xzf "$tmp_d/ipsw.tar.gz" -C "$tmp_d/extract" 2>/dev/null; then
          local found_bin=""
          found_bin="$(find "$tmp_d/extract" -type f -name ipsw 2>/dev/null | head -n 1 || true)"
          if [[ -n "$found_bin" && -f "$found_bin" ]]; then
            cp -f "$found_bin" "$dst.tmp" && chmod 755 "$dst.tmp" && mv -f "$dst.tmp" "$dst"
            rm -rf "$tmp_d"
            if [[ ":$PATH:" != *":$dst_dir:"* ]]; then
              export PATH="$dst_dir:$PATH"
            fi
            hash -r 2>/dev/null || true
            echo "[+] Installed ipsw CLI to $dst"
            return 0
          fi
        fi
      fi
    done
  done

  rm -rf "$tmp_d"
  return 1
}

_refresh_linux_path() {
  local _p
  for _p in "$ROOT_DIR/tools/host_bin/linux-$HOST_ARCH" "$ROOT_DIR/tools/host_bin/linux-x86_64"; do
    if [[ -d "$_p" ]]; then
      if [[ ":$PATH:" != *":$_p:"* ]]; then
        export PATH="$_p:$PATH"
      fi
      if [[ ":${LD_LIBRARY_PATH:-}:" != *":$_p:"* ]]; then
        export LD_LIBRARY_PATH="$_p${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
      fi
    fi
  done
  for _p in "/usr/local/bin" "/usr/sbin" "/sbin" /usr/lib/llvm-*/bin; do
    if [[ -d "$_p" && ":$PATH:" != *":$_p:"* ]]; then
      export PATH="$PATH:$_p"
    fi
  done
  hash -r 2>/dev/null || true
}

_collect_linux_missing() {
  LINUX_MISSING=()
  local cmd_now="${TELEMETRY_CMD:-${CMD:-}}"
  local tgt_now="${RESOLVED_TARGET:-${TARGET:-}}"
  local is_a10_tgt=0
  local is_ios26_tgt=0
  case "$tgt_now" in
    d10*|d11*|a10*|*_ios18|*_ios26|d111_ios18|d111_ios26) is_a10_tgt=1 ;;
  esac
  case "$tgt_now" in
    *_ios26) is_ios26_tgt=1 ;;
  esac

  local need_build_chain=1
  local need_hfs=1
  local need_7z=1
  local need_sshpass=1
  local need_iproxy=1
  local need_irecovery=1
  local need_tar=1
  local need_ipsw=0

  case "$cmd_now" in
    boot)
      need_build_chain=0
      need_hfs=0
      need_7z=0
      need_sshpass=0
      need_iproxy=0
      need_tar=0
      ;;
    install|upgrade|upgrade-ios26|update-os)
      need_build_chain=0
      need_hfs=0
      need_7z=0
      ;;
    install-app|install_app|sideload|patch|patch-all|patch_all|patch-pmu|patch_pmu|patch-sileo|patch_sileo|patch-thermal|patch_thermal|fix-sileo|fix_sileo|remove-jb|restore-jb|panic-check|panic-send)
      need_build_chain=0
      need_hfs=0
      need_7z=0
      need_irecovery=0
      need_tar=0
      ;;
    activate|doctor|status|clean)
      need_build_chain=0
      need_hfs=0
      need_7z=0
      need_sshpass=0
      need_tar=0
      [[ "$cmd_now" == "status" || "$cmd_now" == "clean" ]] && { need_iproxy=0; need_irecovery=0; }
      ;;
    prepare|"")
      need_sshpass=0
      ;;
  esac

  if (( is_a10_tgt == 1 )); then
    need_hfs=0
    need_7z=0
    case "$cmd_now" in
      boot|install|prepare|doctor|upgrade|upgrade-ios26|update-os) need_sshpass=0 ;;
    esac
  fi
  if (( is_ios26_tgt == 1 && need_build_chain == 1 )); then
    need_ipsw=1
  fi

  local tool
  for tool in curl python3; do
    command -v "$tool" >/dev/null 2>&1 || LINUX_MISSING+=("$tool")
  done
  if (( need_tar == 1 )); then
    command -v tar >/dev/null 2>&1 || LINUX_MISSING+=("tar")
  fi
  if (( need_iproxy == 1 )); then
    command -v iproxy >/dev/null 2>&1 || LINUX_MISSING+=("iproxy")
  fi
  if (( need_irecovery == 1 )); then
    command -v irecovery >/dev/null 2>&1 || LINUX_MISSING+=("irecovery")
  fi
  if (( need_sshpass == 1 )); then
    command -v sshpass >/dev/null 2>&1 || LINUX_MISSING+=("sshpass")
  fi

  if (( need_build_chain == 1 )); then
    for tool in unzip ar clang cc ld.lld llvm-otool zstd apfs-tool dmg ldid img4 arm64-apple-darwin-ld; do
      command -v "$tool" >/dev/null 2>&1 || LINUX_MISSING+=("$tool")
    done
    if (( need_7z == 1 )); then
      command -v 7z >/dev/null 2>&1 || command -v 7zz >/dev/null 2>&1 || LINUX_MISSING+=("7z/7zz")
    fi
    if (( need_hfs == 1 )); then
      command -v mkfs.hfsplus >/dev/null 2>&1 || LINUX_MISSING+=("mkfs.hfsplus")
      command -v fsck.hfsplus >/dev/null 2>&1 || LINUX_MISSING+=("fsck.hfsplus")
    fi
    if ! _find_header_linux "openssl/sha.h"; then
      LINUX_MISSING+=("openssl/sha.h(libssl-dev)")
    fi
    if ! _find_header_linux "zlib.h"; then
      LINUX_MISSING+=("zlib.h(zlib1g-dev)")
    fi
    if command -v python3 >/dev/null 2>&1 && [[ ! -x "$VENV_DIR/bin/python3" ]]; then
      if ! python3 -c "import venv, ensurepip" >/dev/null 2>&1; then
        LINUX_MISSING+=("python3-venv")
      fi
    fi
  fi

  if (( need_ipsw == 1 )); then
    _find_ipsw_bin || LINUX_MISSING+=("ipsw")
  fi

  if ! _find_libusb_linux; then
    LINUX_MISSING+=("libusb-1.0")
  fi

  if (( need_build_chain == 1 )) && command -v ldd >/dev/null 2>&1; then
    local tool_path ldd_out missing_libs=""
    for tool in arm64-apple-darwin-ld ldid apfs-tool dmg img4; do
      tool_path="$(command -v "$tool" 2>/dev/null || true)"
      [[ -n "$tool_path" && -x "$tool_path" ]] || continue
      ldd_out="$(ldd "$tool_path" 2>&1 || true)"
      missing_libs="$(printf '%s\n' "$ldd_out" | awk '
        /=>[[:space:]]+not found/ { print $1; next }
        /version .* not found/ {
          if (match($0, /GLIBC(XX)?_[0-9.]+/)) print substr($0, RSTART, RLENGTH)
          else print "glibc-version"
        }
      ' | sort -u | paste -sd, -)"
      if [[ -n "$missing_libs" ]]; then
        LINUX_MISSING+=("${tool}[missing:${missing_libs}]")
      fi
    done
  fi
}

_print_linux_manual_install_hint() {
  if command -v apt-get >/dev/null 2>&1; then
    echo "        Install Ubuntu/Debian/Mint packages:" >&2
    echo "          sudo apt update && sudo apt install -y curl tar unzip binutils python3 python3-venv clang lld llvm zstd libimobiledevice-utils libusbmuxd-tools usbmuxd libirecovery-1.0-dev irecovery sshpass 7zip libusb-1.0-0-dev libssl-dev zlib1g-dev libuuid1 libjson-c5 libplist-2.0-4 zenity" >&2
    echo "          # Note: on older Ubuntu/Debian without '7zip', install 'p7zip-full' instead." >&2
    echo "          # For A9 (iPhone 6s) builds only: sudo apt install -y hfsprogs || true" >&2
  elif command -v pacman >/dev/null 2>&1; then
    echo "        Install Arch Linux packages:" >&2
    echo "          sudo pacman -S --needed curl tar unzip binutils python clang lld llvm zstd libimobiledevice usbmuxd sshpass 7zip libusb openssl zlib util-linux-libs json-c libplist" >&2
    echo "          # AUR packages (irecovery + hfsprogs): yay -S libirecovery hfsprogs   (or: paru -S libirecovery hfsprogs)" >&2
  elif [[ -f /run/ostree-booted ]] && command -v rpm-ostree >/dev/null 2>&1; then
    echo "        Install Fedora Silverblue/Kinoite (rpm-ostree) packages, then reboot:" >&2
    echo "          rpm-ostree install curl tar unzip binutils python3 clang lld llvm zstd libimobiledevice-utils usbmuxd libirecovery-utils sshpass 7zip libusb1-devel openssl-devel zlib-devel libuuid json-c libplist hfsplus-tools" >&2
  elif command -v dnf >/dev/null 2>&1; then
    echo "        Install Fedora/RHEL packages:" >&2
    echo "          sudo dnf install -y curl tar unzip binutils python3 clang lld llvm zstd libimobiledevice-utils usbmuxd libirecovery-utils sshpass 7zip libusb1-devel openssl-devel zlib-devel libuuid json-c libplist hfsplus-tools" >&2
  else
    echo "        Install required Linux packages (clang, lld, llvm, zstd, libimobiledevice, usbmuxd, libirecovery, sshpass, 7z/7zip, hfsprogs, libusb, openssl-dev, zlib-dev, python3-venv)." >&2
  fi
}

_has_linux_pongo_udev() {
  if [[ -f /etc/udev/rules.d/70-yigitzra1n.rules ]] && grep -q 'yigitzra1n-udev-v5' /etc/udev/rules.d/70-yigitzra1n.rules 2>/dev/null; then
    return 0
  fi
  return 1
}

_linux_udev_install_snippet() {
  cat <<'YGR_UDEV_SNIP'
set -e
rm -f /etc/udev/rules.d/99-yigitzra1n.rules /etc/udev/rules.d/99-yigitzra1n-pongo.rules
cat > /etc/udev/rules.d/70-yigitzra1n.rules <<'YIGITZ_UDEV'
# yigitzra1n-udev-v5
ACTION!="remove", SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1222", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
ACTION!="remove", SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1227", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
ACTION!="remove", SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="128[0-3]", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
ACTION!="remove", SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1338", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
ACTION!="remove", SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="4141", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
ACTION!="remove", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="05ac", ATTR{idProduct}=="12a8", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
ACTION!="remove", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="05ac", ATTR{idProduct}=="12ab", MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1", RUN+="/bin/sh -c 'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true'"
YIGITZ_UDEV
chmod 644 /etc/udev/rules.d/70-yigitzra1n.rules || true
if [[ -d /etc/modprobe.d ]]; then
  printf 'blacklist apple_mfi_fastcharge\ninstall apple_mfi_fastcharge /bin/true\n' > /etc/modprobe.d/yigitzra1n-apple-fastcharge.conf 2>/dev/null || true
fi
modprobe -r apple_mfi_fastcharge >/dev/null 2>&1 || true
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules >/dev/null 2>&1 || true
  udevadm trigger --subsystem-match=usb --attr-match=idVendor=05ac >/dev/null 2>&1 || udevadm trigger >/dev/null 2>&1 || true
fi
YGR_UDEV_SNIP
}

_ensure_linux_udev_rules() {
  [[ "$HOST_OS" == "Linux" ]] || return 0
  [[ -d /etc/udev/rules.d ]] || return 0
  _has_linux_pongo_udev && return 0

  if [[ "${YIGITZRA1N_NO_AUTO_INSTALL:-0}" == "1" ]]; then
    echo "[WARN] Linux USB udev rules (/etc/udev/rules.d/70-yigitzra1n.rules) not installed; non-root DFU/PongoOS access may require sudo." >&2
    return 0
  fi

  local elev=()
  if [[ "$(id -u)" -eq 0 ]]; then
    elev=()
  elif [[ "${YIGITZRA1N_FROM_GUI:-0}" == "1" ]]; then
    if sudo -n true >/dev/null 2>&1; then
      elev=(sudo -n)
    elif [[ -n "${SUDO_ASKPASS:-}" ]] && command -v sudo >/dev/null 2>&1; then
      elev=(sudo)
    elif command -v pkexec >/dev/null 2>&1; then
      elev=(pkexec)
    else
      echo "[WARN] Linux USB udev rules not installed; run with sudo or install /etc/udev/rules.d/70-yigitzra1n.rules." >&2
      return 0
    fi
  else
    if sudo -n true >/dev/null 2>&1; then
      elev=(sudo)
    elif command -v sudo >/dev/null 2>&1 && [[ -t 0 ]]; then
      local ans=""
      read -r -p "[?] Install Linux USB udev rules (/etc/udev/rules.d/70-yigitzra1n.rules) for non-root DFU/PongoOS access? [Y/n]: " ans || true
      case "${ans:-Y}" in
        [Nn]*)
          echo "[WARN] Skipped udev rules; DFU/PongoOS USB operations may require sudo." >&2
          return 0
          ;;
      esac
      elev=(sudo)
    else
      echo "[WARN] Linux USB udev rules not installed; non-root DFU/PongoOS access may require sudo." >&2
      return 0
    fi
  fi

  local udev_script=""
  udev_script="$(_linux_udev_install_snippet)"
  echo "[*] Installing Linux USB udev rules (/etc/udev/rules.d/70-yigitzra1n.rules)..."
  local rc=0
  if (( ${#elev[@]} > 0 )); then
    "${elev[@]}" sh -c "$udev_script" || rc=$?
  else
    sh -c "$udev_script" || rc=$?
  fi
  if (( rc == 0 )) && _has_linux_pongo_udev; then
    echo "[+] Linux USB udev rules installed (/etc/udev/rules.d/70-yigitzra1n.rules)."
  else
    echo "[WARN] Could not install udev rules automatically; DFU/PongoOS USB access may require sudo." >&2
  fi
  return 0
}

_ensure_linux_host_tools_compat() {
  [[ "$HOST_OS" == "Linux" ]] || return 0
  local arch_dir="$ROOT_DIR/tools/host_bin/linux-$(uname -m)"
  [[ -d "$arch_dir" ]] || return 0
  local cc_bin=""
  cc_bin="$(command -v cc 2>/dev/null || command -v gcc 2>/dev/null || command -v clang 2>/dev/null || true)"
  [[ -n "$cc_bin" ]] || return 0
  if [[ -x "$arch_dir/Kernel64Patcher" ]] && ! "$arch_dir/Kernel64Patcher" >/dev/null 2>&1; then
    local k64_out=""
    k64_out="$("$arch_dir/Kernel64Patcher" 2>&1 || true)"
    if echo "$k64_out" | grep -qiE "GLIBC_|GLIBCXX_|not found|Exec format"; then
      if [[ -f "$ROOT_DIR/src/host_tools/Kernel64Patcher/Kernel64Patcher.c" ]]; then
        echo "[*] Rebuilding Kernel64Patcher for host glibc..."
        "$cc_bin" -O2 "$ROOT_DIR/src/host_tools/Kernel64Patcher/Kernel64Patcher.c" -o "$arch_dir/Kernel64Patcher.local" 2>/dev/null && mv -f "$arch_dir/Kernel64Patcher.local" "$arch_dir/Kernel64Patcher" && chmod +x "$arch_dir/Kernel64Patcher" || true
      fi
    fi
  fi
  if [[ -x "$arch_dir/iBootpatch2" ]]; then
    local ib_out=""
    ib_out="$("$arch_dir/iBootpatch2" 2>&1 || true)"
    if echo "$ib_out" | grep -qiE "GLIBC_|GLIBCXX_|not found|Exec format"; then
      if [[ -f "$ROOT_DIR/src/host_tools/iBootpatch2/iBootpatch2.c" ]]; then
        echo "[*] Rebuilding iBootpatch2 for host glibc..."
        "$cc_bin" -O2 "$ROOT_DIR/src/host_tools/iBootpatch2/iBootpatch2.c" -o "$arch_dir/iBootpatch2.local" 2>/dev/null && mv -f "$arch_dir/iBootpatch2.local" "$arch_dir/iBootpatch2" && chmod +x "$arch_dir/iBootpatch2" || true
      fi
    fi
  fi
}

_linux_preflight_checks() {
  [[ "$HOST_OS" == "Linux" ]] || return 0
  if grep -qiE 'microsoft|wsl' /proc/sys/kernel/osrelease 2>/dev/null; then
    echo "[ERROR] WSL2 detected. USB DFU re-enumeration cannot run inside WSL2 — use native Linux (or a Live USB) or macOS." >&2
    exit 1
  fi
  if command -v systemd-detect-virt >/dev/null 2>&1; then
    local virt=""
    virt="$(systemd-detect-virt 2>/dev/null || true)"
    case "$virt" in
      oracle|vmware|qemu|kvm)
        echo "[WARN] Virtual machine detected ($virt). For DFU/PongoOS USB re-enumeration, add a Vendor ID 05ac wildcard USB passthrough filter or run bare-metal Linux." >&2
        ;;
    esac
  fi
  if command -v stat >/dev/null 2>&1; then
    local fs_type=""
    fs_type="$(stat -f -c '%T' "$ROOT_DIR" 2>/dev/null || true)"
    case "$fs_type" in
      ntfs|ntfs3|fuseblk|vfat|exfat|msdos|cifs|smb*)
        echo "[ERROR] Project directory ($ROOT_DIR) is on a non-POSIX filesystem ($fs_type)." >&2
        echo "        Symlinks, executable permissions and sparse DMG writes fail on NTFS/FAT." >&2
        echo "        Move yigitzra1n to a native Linux filesystem (e.g. ~/yigitzra1n on ext4/btrfs/xfs) and retry." >&2
        exit 1
        ;;
    esac
  fi
  local probe_d="$ROOT_DIR/.ygr_posix_probe_$$"
  if mkdir -p "$probe_d" 2>/dev/null; then
    if ! ln -s "a" "$probe_d/l" 2>/dev/null; then
      rm -rf "$probe_d" 2>/dev/null || true
      echo "[ERROR] Filesystem at $ROOT_DIR does not support POSIX symlinks. Move yigitzra1n to ~/yigitzra1n (ext4/btrfs/xfs)." >&2
      exit 1
    fi
    rm -rf "$probe_d" 2>/dev/null || true
  fi
}

_auto_install_linux_deps() {
  [[ "${YIGITZRA1N_NO_AUTO_INSTALL:-0}" == "1" ]] && return 1

  local pm=""
  if command -v apt-get >/dev/null 2>&1; then
    pm="apt"
  elif command -v pacman >/dev/null 2>&1; then
    pm="pacman"
  elif [[ -f /run/ostree-booted ]] && command -v rpm-ostree >/dev/null 2>&1; then
    return 1
  elif command -v dnf >/dev/null 2>&1; then
    pm="dnf"
  else
    return 1
  fi

  local elev=()
  if [[ "$(id -u)" -eq 0 ]]; then
    elev=()
  elif [[ "${YIGITZRA1N_FROM_GUI:-0}" == "1" ]]; then
    if sudo -n true >/dev/null 2>&1; then
      elev=(sudo -n)
    elif [[ -n "${SUDO_ASKPASS:-}" ]] && command -v sudo >/dev/null 2>&1; then
      elev=(sudo)
    elif command -v pkexec >/dev/null 2>&1; then
      elev=(pkexec)
    else
      return 1
    fi
  else
    if sudo -n true >/dev/null 2>&1; then
      elev=(sudo)
    elif command -v sudo >/dev/null 2>&1 && [[ -t 0 ]]; then
      echo "[!] Missing Linux dependencies: ${LINUX_MISSING[*]}"
      local ans=""
      read -r -p "[?] Install missing Linux packages automatically via ${pm}? [Y/n]: " ans || true
      case "${ans:-Y}" in
        [Nn]*) return 1 ;;
      esac
      elev=(sudo)
    else
      return 1
    fi
  fi

  echo "[*] Installing missing Linux dependencies automatically (${pm})..."
  local rc=0
  local install_script=""
  if [[ "$pm" == "apt" ]]; then
    install_script='
set -e
apt-get update
pkgs="curl tar unzip binutils python3 python3-venv clang lld llvm zstd libimobiledevice-utils libusbmuxd-tools usbmuxd libirecovery-1.0-dev sshpass libusb-1.0-0-dev libssl-dev zlib1g-dev"
has_pkg() {
  cand="$(apt-cache policy "$1" 2>/dev/null | awk "/Candidate:/ {print \$2; exit}")"
  [ -n "$cand" ] && [ "$cand" != "(none)" ]
}
if has_pkg hfsprogs; then pkgs="$pkgs hfsprogs"; fi
if has_pkg libuuid1; then pkgs="$pkgs libuuid1"; fi
if has_pkg irecovery; then pkgs="$pkgs irecovery"
elif has_pkg libirecovery-1.0-tools; then pkgs="$pkgs libirecovery-1.0-tools"; fi
if has_pkg 7zip; then pkgs="$pkgs 7zip"
elif has_pkg p7zip-full; then pkgs="$pkgs p7zip-full"; fi
if has_pkg libjson-c5; then pkgs="$pkgs libjson-c5"
elif has_pkg libjson-c4; then pkgs="$pkgs libjson-c4"; fi
if has_pkg libplist-2.0-4; then pkgs="$pkgs libplist-2.0-4"
elif has_pkg libplist3; then pkgs="$pkgs libplist3"; fi
if has_pkg zenity; then pkgs="$pkgs zenity"; fi
if has_pkg libwebkit2gtk-4.1-0; then pkgs="$pkgs libwebkit2gtk-4.1-0"; fi
DEBIAN_FRONTEND=noninteractive apt-get install -y $pkgs
if command -v systemctl >/dev/null 2>&1; then
  systemctl start usbmuxd >/dev/null 2>&1 || true
fi
'
  elif [[ "$pm" == "dnf" ]]; then
    install_script='
set -e
pkgs="curl tar unzip binutils python3 clang lld llvm zstd libimobiledevice-utils usbmuxd libirecovery-utils sshpass libusb1-devel openssl-devel openssl-libs zlib-devel libuuid json-c libplist"
if dnf info openssl3-libs >/dev/null 2>&1; then pkgs="$pkgs openssl3-libs"; fi
if dnf info 7zip >/dev/null 2>&1; then pkgs="$pkgs 7zip"
else pkgs="$pkgs p7zip p7zip-plugins"; fi
dnf install -y $pkgs
dnf install -y hfsplus-tools >/dev/null 2>&1 || true
if command -v systemctl >/dev/null 2>&1; then
  systemctl start usbmuxd >/dev/null 2>&1 || true
fi
'
  elif [[ "$pm" == "pacman" ]]; then
    install_script='
set -e
zip_pkg="7zip"
pacman -Si 7zip >/dev/null 2>&1 || zip_pkg="p7zip"
zlib_pkg="zlib"
pacman -Qq zlib-ng-compat >/dev/null 2>&1 && zlib_pkg=""
extra_pkgs=""
pacman -Si libirecovery >/dev/null 2>&1 && extra_pkgs="$extra_pkgs libirecovery"
pacman -Si openssl-3 >/dev/null 2>&1 && extra_pkgs="$extra_pkgs openssl-3"
pacman -S --needed --noconfirm curl tar unzip binutils python clang lld llvm zstd libimobiledevice usbmuxd $extra_pkgs sshpass "$zip_pkg" libusb openssl $zlib_pkg util-linux-libs json-c libplist
if command -v systemctl >/dev/null 2>&1; then
  systemctl start usbmuxd >/dev/null 2>&1 || true
fi
'
  fi

  if [[ -d /etc/udev/rules.d ]] && ! _has_linux_pongo_udev; then
    install_script="${install_script}
$(_linux_udev_install_snippet)"
  fi

  if (( ${#elev[@]} > 0 )); then
    "${elev[@]}" sh -c "$install_script" || rc=$?
  else
    sh -c "$install_script" || rc=$?
  fi

  if [[ "$pm" == "pacman" ]] && (( rc == 0 )) && [[ "$(id -u)" -ne 0 ]]; then
    local aur_pkgs=()
    command -v irecovery >/dev/null 2>&1 || aur_pkgs+=(libirecovery)
    local _need_hfs_aur=1
    case "${RESOLVED_TARGET:-${TARGET:-}}" in
      d10*|d11*|a10*|*_ios18|*_ios26|d111_ios18|d111_ios26) _need_hfs_aur=0 ;;
    esac
    case "${TELEMETRY_CMD:-${CMD:-}}" in
      boot|install|upgrade|upgrade-ios26|update-os|doctor|activate|panic-check|panic-send|remove-jb|restore-jb|status|clean|install-app|install_app|sideload|patch|patch-all|patch_all|patch-pmu|patch_pmu|patch-sileo|patch_sileo|patch-thermal|patch_thermal|fix-sileo|fix_sileo) _need_hfs_aur=0 ;;
    esac
    if (( _need_hfs_aur == 1 )) && { ! command -v fsck.hfsplus >/dev/null 2>&1 || ! command -v mkfs.hfsplus >/dev/null 2>&1; }; then
      aur_pkgs+=(hfsprogs)
    fi
    if (( ${#aur_pkgs[@]} > 0 )); then
      if command -v yay >/dev/null 2>&1; then
        echo "[*] Installing ${aur_pkgs[*]} from AUR via yay..."
        yay -S --needed --noconfirm "${aur_pkgs[@]}" || true
      elif command -v paru >/dev/null 2>&1; then
        echo "[*] Installing ${aur_pkgs[*]} from AUR via paru..."
        paru -S --needed --noconfirm "${aur_pkgs[@]}" || true
      fi
    fi
  fi

  _refresh_linux_path
  return "$rc"
}

check_linux_cli_tools() {
  _linux_preflight_checks
  _ensure_linux_host_tools_compat
  local LINUX_MISSING=()
  _collect_linux_missing

  if [[ " ${LINUX_MISSING[*]-} " == *" ipsw "* ]]; then
    _ensure_ipsw_cli_bin || true
    _collect_linux_missing
  fi

  if (( ${#LINUX_MISSING[@]} > 0 )); then
    if _auto_install_linux_deps; then
      _collect_linux_missing
      if [[ " ${LINUX_MISSING[*]-} " == *" ipsw "* ]]; then
        _ensure_ipsw_cli_bin || true
        _collect_linux_missing
      fi
      if (( ${#LINUX_MISSING[@]} == 0 )); then
        echo "[+] All Linux dependencies installed and verified."
        _ensure_linux_udev_rules
        return 0
      fi
    else
      _collect_linux_missing
    fi
  fi

  if (( ${#LINUX_MISSING[@]} > 0 )); then
    local extra_hint=""
    case " ${LINUX_MISSING[*]} " in
      *"mkfs.hfsplus"*|*"fsck.hfsplus"*) extra_hint=" (install package: hfsprogs on Debian/Ubuntu/Arch, hfsplus-tools on Fedora)" ;;
    esac
    echo "[ERROR] Missing Linux dependencies: ${LINUX_MISSING[*]}${extra_hint}" >&2
    _print_linux_manual_install_hint
    if declare -F telemetry_send >/dev/null 2>&1; then
      telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-ENV_CHECK}" "00_check_env.sh" "$LINENO" 1 "missing_linux_tools" "Missing Linux tools: ${LINUX_MISSING[*]}"
      telemetry_mark_reported
    fi
    exit 1
  fi

  _ensure_linux_udev_rules
}

check_cli_tools() {
  if [[ "$HOST_OS" == "Linux" ]]; then
    check_linux_cli_tools
    return 0
  fi
  local missing=()
  for tool in curl tar unzip python3 clang codesign hdiutil asr; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  if (( ${#missing[@]} > 0 )); then
    echo "[ERROR] Missing core macOS tools: ${missing[*]}" >&2
    echo "        Run: xcode-select --install" >&2
    if declare -F telemetry_send >/dev/null 2>&1; then
      telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-ENV_CHECK}" "00_check_env.sh" "$LINENO" 1 "missing_xcode_cli" "Missing macOS tools: ${missing[*]}"
      telemetry_mark_reported
    fi
    exit 1
  fi

  local brew_missing=()
  local brew_pkgs=()
  local need_sshpass=0
  local need_ipsw=0
  local need_libusb=0
  local cmd_now="${TELEMETRY_CMD:-${CMD:-}}"

  local bundled_mac="$ROOT_DIR/tools/host_bin/macos-universal"
  command -v zstd >/dev/null 2>&1 || [[ -x "$bundled_mac/zstd" ]] || [[ -x "/opt/homebrew/bin/zstd" ]] || [[ -x "/usr/local/bin/zstd" ]] || [[ -x "/opt/local/bin/zstd" ]] || { brew_missing+=("zstd"); brew_pkgs+=("zstd"); }
  command -v iproxy >/dev/null 2>&1 || [[ -x "$bundled_mac/iproxy" ]] || [[ -x "/opt/homebrew/bin/iproxy" ]] || [[ -x "/usr/local/bin/iproxy" ]] || [[ -x "/opt/local/bin/iproxy" ]] || { brew_missing+=("iproxy"); brew_pkgs+=("libimobiledevice"); }
  command -v irecovery >/dev/null 2>&1 || [[ -x "$bundled_mac/irecovery" ]] || [[ -x "/opt/homebrew/bin/irecovery" ]] || [[ -x "/usr/local/bin/irecovery" ]] || [[ -x "/opt/local/bin/irecovery" ]] || { brew_missing+=("irecovery"); brew_pkgs+=("libirecovery"); }
  command -v sshpass >/dev/null 2>&1 || [[ -x "$bundled_mac/sshpass" ]] || [[ -x "/opt/homebrew/bin/sshpass" ]] || [[ -x "/usr/local/bin/sshpass" ]] || [[ -x "/opt/local/bin/sshpass" ]] || { brew_missing+=("sshpass"); need_sshpass=1; }
  if [[ "${RESOLVED_TARGET:-}" == *_ios26 && ( "$cmd_now" == "prepare" || -z "$cmd_now" ) ]]; then
    if ! _find_ipsw_bin; then
      if ! _ensure_ipsw_cli_bin; then
        brew_missing+=("ipsw")
        need_ipsw=1
      fi
    fi
  fi

  if [[ ! -f "$bundled_mac/libusb-1.0.dylib" && ! -f "/opt/homebrew/lib/libusb-1.0.dylib" && ! -f "/usr/local/lib/libusb-1.0.dylib" && ! -f "/opt/local/lib/libusb-1.0.dylib" ]]; then
    need_libusb=1
    brew_missing+=("libusb")
    brew_pkgs+=("libusb")
  fi

  if (( ${#brew_missing[@]} > 0 )); then
    local brew_bin=""
    brew_bin="$(find_brew_bin || true)"

    if [[ -z "$brew_bin" ]]; then
      if [[ "${YIGITZRA1N_NO_AUTO_INSTALL:-0}" != "1" && "$(id -u)" -ne 0 ]]; then
        local try_brew_install=0
        if [[ "${YIGITZRA1N_FROM_GUI:-0}" == "1" ]]; then
          echo "[!] Missing tools: ${brew_missing[*]}"
          echo "[*] Homebrew is not installed — installing Homebrew automatically..."
          try_brew_install=1
        elif [[ -t 0 ]]; then
          echo "[!] Missing tools: ${brew_missing[*]}"
          echo "[!] Homebrew is not installed on this Mac."
          local brew_ans=""
          read -r -p "[?] Install Homebrew automatically now? [Y/n]: " brew_ans || true
          case "${brew_ans:-Y}" in
            [Nn]*) try_brew_install=0 ;;
            *) try_brew_install=1 ;;
          esac
        fi

        if (( try_brew_install == 1 )); then
          if [[ "${YIGITZRA1N_FROM_GUI:-0}" == "1" ]]; then
            if sudo -v; then
              NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || true
            fi
          else
            /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || true
          fi
          for _p in /opt/homebrew/bin /usr/local/bin; do
            if [[ -d "$_p" && ":$PATH:" != *":$_p:"* ]]; then
              export PATH="$_p:$PATH"
            fi
          done
          unset _p
          hash -r 2>/dev/null || true
          brew_bin="$(find_brew_bin || true)"
          if [[ -n "$brew_bin" ]]; then
            echo "[+] Homebrew installed ($brew_bin)."
          fi
        fi
      fi
    fi

    if [[ -z "$brew_bin" ]]; then
      echo "[!] Missing tools: ${brew_missing[*]}" >&2
      echo "[!] Homebrew is not installed on this Mac." >&2
      echo "    First, install Homebrew:" >&2
      echo '      /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"' >&2
      echo "    Then install required tools (or re-run yigitzra1n and it will install them automatically):" >&2
      echo "      brew install zstd libimobiledevice libirecovery libusb" >&2
      echo "      brew install hudochenkov/sshpass/sshpass" >&2
      if (( need_ipsw == 1 )); then
        echo "      brew install blacktop/tap/ipsw" >&2
      fi
      if declare -F telemetry_send >/dev/null 2>&1; then
        telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-ENV_CHECK}" "00_check_env.sh" "$LINENO" 1 "missing_homebrew" "Missing Homebrew and tools: ${brew_missing[*]}"
        telemetry_mark_reported
      fi
      exit 1
    fi

    if [[ "$(id -u)" -eq 0 ]]; then
      echo "[!] Missing Homebrew tools: ${brew_missing[*]}" >&2
      echo "    Run as your normal user (not sudo):" >&2
      if (( ${#brew_pkgs[@]} > 0 )); then
        echo "      brew install ${brew_pkgs[*]}" >&2
      fi
      if (( need_sshpass == 1 )); then
        echo "      brew install hudochenkov/sshpass/sshpass" >&2
      fi
      if (( need_ipsw == 1 )); then
        echo "      brew install blacktop/tap/ipsw" >&2
      fi
      if declare -F telemetry_send >/dev/null 2>&1; then
        telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-ENV_CHECK}" "00_check_env.sh" "$LINENO" 1 "missing_brew_tools" "Missing Homebrew tools under root: ${brew_missing[*]}"
        telemetry_mark_reported
      fi
      exit 1
    fi

    echo "[*] Missing Homebrew tools: ${brew_missing[*]}"
    echo "[*] Homebrew found ($brew_bin) — installing missing dependencies automatically..."
    local install_rc=0
    if (( ${#brew_pkgs[@]} > 0 )); then
      "$brew_bin" install "${brew_pkgs[@]}" || install_rc=$?
    fi
    if (( install_rc == 0 && need_sshpass == 1 )); then
      "$brew_bin" install hudochenkov/sshpass/sshpass || install_rc=$?
    fi
    if (( install_rc == 0 && need_ipsw == 1 )); then
      "$brew_bin" install blacktop/tap/ipsw || install_rc=$?
    fi

    for _p in /opt/homebrew/bin /usr/local/bin; do
      if [[ -d "$_p" && ":$PATH:" != *":$_p:"* ]]; then
        export PATH="$_p:$PATH"
      fi
    done
    unset _p

    local still_missing=()
    local t
    for t in zstd iproxy irecovery sshpass; do
      if ! command -v "$t" >/dev/null 2>&1 && [[ ! -x "$bundled_mac/$t" ]] && [[ ! -x "/opt/homebrew/bin/$t" ]] && [[ ! -x "/usr/local/bin/$t" ]] && [[ ! -x "/opt/local/bin/$t" ]]; then
        still_missing+=("$t")
      fi
    done
    if (( need_ipsw == 1 )) && ! _find_ipsw_bin; then
      still_missing+=("ipsw")
    fi
    if [[ ! -f "$bundled_mac/libusb-1.0.dylib" && ! -f "/opt/homebrew/lib/libusb-1.0.dylib" && ! -f "/usr/local/lib/libusb-1.0.dylib" && ! -f "/opt/local/lib/libusb-1.0.dylib" ]]; then
      still_missing+=("libusb")
    fi

    if (( install_rc != 0 || ${#still_missing[@]} > 0 )); then
      echo "[!] Automatic Homebrew installation failed or tools are still missing: ${still_missing[*]:-${brew_missing[*]}}" >&2
      echo "    Install them manually with:" >&2
      echo "      brew install zstd libimobiledevice libirecovery libusb" >&2
      echo "      brew install hudochenkov/sshpass/sshpass" >&2
      if (( need_ipsw == 1 )); then
        echo "      brew install blacktop/tap/ipsw" >&2
      fi
      if declare -F telemetry_send >/dev/null 2>&1; then
        telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-ENV_CHECK}" "00_check_env.sh" "$LINENO" 1 "missing_brew_tools" "Brew auto-install failed: ${still_missing[*]:-${brew_missing[*]}}"
        telemetry_mark_reported
      fi
      exit 1
    fi

    echo "[+] Homebrew dependencies installed!"
  fi
}

ensure_python_venv() {
  if [[ ! -x "$VENV_DIR/bin/python3" ]]; then
    echo "[*] Creating Python virtual environment at $VENV_DIR..."
    if ! python3 -m venv "$VENV_DIR" 2>/dev/null; then
      rm -rf "$VENV_DIR" 2>/dev/null || true
      if ! python3 -m venv --copies "$VENV_DIR" 2>/dev/null; then
        rm -rf "$VENV_DIR" 2>/dev/null || true
        if python3 -m venv --without-pip "$VENV_DIR" 2>/dev/null; then
          echo "[*] System ensurepip unavailable; bootstrapping pip into $VENV_DIR..."
          curl -fsSL "https://bootstrap.pypa.io/get-pip.py" | "$VENV_DIR/bin/python3" - --quiet || {
            rm -rf "$VENV_DIR" 2>/dev/null || true
            local py_mm
            py_mm="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo 3)"
            echo "[ERROR] Failed creating Python venv. Install venv support first: sudo apt install python3-venv python${py_mm}-venv" >&2
            exit 1
          }
        else
          local py_mm
          py_mm="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo 3)"
          echo "[ERROR] Failed creating Python venv. Install venv support first: sudo apt install python3-venv python${py_mm}-venv" >&2
          exit 1
        fi
      fi
    fi
  fi
  if ! "$VENV_DIR/bin/python3" -c "import pyimg4, capstone, remotezip, requests" >/dev/null 2>&1; then
    echo "[*] Installing required Python packages (pyimg4, capstone, remotezip, requests)..."
    "$VENV_DIR/bin/python3" -m pip install --quiet --upgrade pip || true
    "$VENV_DIR/bin/python3" -m pip install --quiet pyimg4 capstone remotezip requests
  fi
  if "$VENV_DIR/bin/python3" -c "import sys, importlib.metadata as m; v=tuple(int(x) for x in m.version('pyimg4').split('.')[:3] if x.isdigit()); sys.exit(0 if (sys.version_info >= (3, 9) and v < (0, 8, 9)) else 1)" >/dev/null 2>&1; then
    echo "[*] Upgrading pyimg4 to >=0.8.9 (fixes complzss LZSS decompression)..."
    "$VENV_DIR/bin/python3" -m pip install --quiet --upgrade "pyimg4>=0.8.9" || true
  fi
}

check_disk_space() {
  local min_gb="${1:-30}"
  local avail_kb
  avail_kb="$(df -k "$ROOT_DIR" | awk 'NR==2 {print $4}')"
  local avail_gb=$(( avail_kb / 1024 / 1024 ))
  if (( avail_gb < min_gb )); then
    echo "[WARN] Free disk space at $ROOT_DIR is ${avail_gb} GB (recommended >= ${min_gb} GB for 3 IPSWs + hybrid RootFS)." >&2
  fi
}

check_device_cpid() {
  local force="${1:-0}"
  local irec
  irec="$(find_irecovery_bin)"
  local info=""
  local attempt
  for attempt in 1 2 3 4 5; do
    if info="$("$irec" -q 2>&1)" && printf '%s\n' "$info" | grep -q '^CPID:'; then
      break
    fi
    info=""
    sleep 0.4
  done
  if [[ -z "$info" ]]; then
    echo "[!] USB DFU/Recovery handle was not ready yet (transient USB drop)." >&2
    return 1
  fi

  local cpid bdid mode pwnd ecid
  cpid="$(printf '%s\n' "$info" | awk -F': ' '/^CPID:/ {print tolower($2)}' | tr -d '\r')"
  bdid="$(printf '%s\n' "$info" | awk -F': ' '/^BDID:/ {print tolower($2)}' | tr -d '\r')"
  mode="$(printf '%s\n' "$info" | awk -F': ' '/^MODE:/ {print $2}' | tr -d '\r')"
  pwnd="$(printf '%s\n' "$info" | awk -F': ' '/^PWND:/ {print $2}' | tr -d '\r')"
  ecid="$(printf '%s\n' "$info" | awk -F': ' '/^ECID:/ {print $2}' | tr -d '\r')"

  local ecid_dec=""
  if [[ -n "$ecid" ]]; then
    ecid_dec="$(python3 -c 'import sys; s=sys.argv[1].strip(); print(int(s, 16) if s.lower().startswith("0x") else int(s))' "$ecid" 2>/dev/null || true)"
  fi
  if [[ -n "$ecid_dec" ]]; then
    export YIGITZRA1N_DEVICE_ECID_DEC="$ecid_dec"
  fi

  echo "[*] Detected device: MODE=${mode:-unknown} CPID=${cpid:-unknown} BDID=${bdid:-unknown} ECID=${ecid_dec:-${ecid:-unknown}} PWND=${pwnd:-none}"

  if [[ "$cpid" == "0x8003" || "$cpid" == "0x8000" ]]; then
    local expect_bdid="0x04"
    local expect_name="iPhone 6s (N71AP/N71mAP)"
    if [[ "${YIGITZRA1N_TARGET_MODEL:-n71}" == "n66" ]]; then
      expect_bdid="0x06"
      expect_name="iPhone 6s Plus (N66AP/N66mAP)"
    fi
    if [[ -n "$bdid" && "$bdid" != "$expect_bdid" ]]; then
      case "$bdid" in
        0x06)
          echo "[STOP] iPhone 6s Plus (CPID $cpid / BDID 0x06 / N66AP-N66mAP) detected while target is ${expect_name}!" >&2
          echo "       Re-run with '--target n66_ios16' (or '--target auto')." >&2
          return 2
          ;;
        0x04)
          echo "[STOP] iPhone 6s (CPID $cpid / BDID 0x04 / N71AP-N71mAP) detected while target is ${expect_name}!" >&2
          echo "       Re-run with '--target n71_ios16' (or '--target auto')." >&2
          return 2
          ;;
        0x02)
          echo "[STOP] iPhone SE (1st gen / CPID $cpid / BDID 0x02 / N69AP-N69uAP) detected — NOT supported!" >&2
          echo "       Supported A9 targets: iPhone 6s (0x04) and iPhone 6s Plus (0x06)." >&2
          if declare -F telemetry_send >/dev/null 2>&1; then
            telemetry_send "security_block" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-BDID_CHECK}" "00_check_env.sh" "$LINENO" 2 "bdid_0x02_unsupported" "iPhone SE 1st gen (BDID 0x02 / $cpid) blocked"
            telemetry_mark_reported
          fi
          return 2
          ;;
        0x10|0x12)
          echo "[STOP] iPad 5th gen (CPID $cpid / BDID $bdid) detected — NOT supported!" >&2
          echo "       This release targets iPhone 6s / 6s Plus, not the donor iPad." >&2
          if declare -F telemetry_send >/dev/null 2>&1; then
            telemetry_send "security_block" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-BDID_CHECK}" "00_check_env.sh" "$LINENO" 2 "bdid_ipad5_blocked" "iPad 5th gen (BDID $bdid / $cpid) blocked"
            telemetry_mark_reported
          fi
          return 2
          ;;
        *)
          echo "[STOP] Unsupported A9 board BDID: $bdid (CPID $cpid). Expected ${expect_name} (BDID ${expect_bdid})." >&2
          if declare -F telemetry_send >/dev/null 2>&1; then
            telemetry_send "security_block" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-BDID_CHECK}" "00_check_env.sh" "$LINENO" 2 "bdid_unsupported_blocked" "Unsupported A9 BDID $bdid ($cpid)"
            telemetry_mark_reported
          fi
          return 2
          ;;
      esac
    fi
  fi

  local a9_label="iPhone 6s"
  local a9_tsmc="N71mAP"
  local a9_sam="N71AP"
  local a9_bdid_def="0x04"
  if [[ "${YIGITZRA1N_TARGET_MODEL:-n71}" == "n66" ]]; then
    a9_label="iPhone 6s Plus"
    a9_tsmc="N66mAP"
    a9_sam="N66AP"
    a9_bdid_def="0x06"
  fi
  if [[ "$cpid" == "0x8003" ]]; then
    export YIGITZRA1N_DEVICE_SOC="tsmc_0x8003"
    echo "[+] Confirmed TSMC A9 (${a9_label} ${a9_tsmc} / s8003, BDID ${bdid:-$a9_bdid_def})."
    return 0
  elif [[ "$cpid" == "0x8000" ]]; then
    export YIGITZRA1N_DEVICE_SOC="samsung_0x8000"
    export YIGITZRA1N_S8000_CONFIRMED=1
    echo "[+] Confirmed Samsung A9 (${a9_label} ${a9_sam} / s8000, BDID ${bdid:-$a9_bdid_def})."
    return 0
  else
    if [[ "$force" == "1" ]]; then
      export YIGITZRA1N_DEVICE_SOC="unexpected_forced"
      echo "[WARN] Unexpected CPID (${cpid:-unknown}) — continuing only because --force was passed." >&2
      return 0
    fi
    echo "[STOP] Unsupported device CPID: ${cpid:-unknown} (expected iPhone 6s A9: 0x8003 or 0x8000)." >&2
    if declare -F telemetry_send >/dev/null 2>&1; then
      telemetry_send "security_block" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-CPID_CHECK}" "00_check_env.sh" "$LINENO" 2 "cpid_unsupported_blocked" "Unsupported CPID ${cpid:-unknown}"
      telemetry_mark_reported
    fi
    return 2
  fi
}

check_connected_device_early() {
  local force="${1:-0}"
  local irec
  irec="$(find_irecovery_bin)"

  if [[ -x "$irec" ]]; then
    local qout=""
    qout="$(python3 - "$irec" <<'PY' 2>/dev/null || true
import subprocess, sys
try:
    r = subprocess.run([sys.argv[1], "-q"], capture_output=True, text=True, timeout=1.5)
    if "CPID:" in r.stdout:
        print(r.stdout.strip())
except Exception:
    pass
PY
)"
    if [[ -n "$qout" ]]; then
      local cpid_rc=0
      check_device_cpid "$force" || cpid_rc=$?
      if [[ "$cpid_rc" -eq 2 ]]; then
        exit 1
      fi
      return 0
    fi
  fi

  command -v idevice_id >/dev/null 2>&1 || return 0
  command -v ideviceinfo >/dev/null 2>&1 || return 0

  local udid=""
  udid="$(idevice_id -l 2>/dev/null | grep -v -E 'SSHRD|^ffffffff' | head -n 1 | tr -d '\r' || true)"
  [[ -n "$udid" ]] || return 0

  local dev_meta=""
  dev_meta="$(python3 - "$udid" <<'PY' 2>/dev/null || true
import subprocess, sys
def prop(key):
    r = subprocess.run(["ideviceinfo", "-u", sys.argv[1], "-k", key], capture_output=True, text=True, timeout=2.0)
    return r.stdout.strip() if r.returncode == 0 else ""
pt = prop("ProductType")
hw = prop("HardwareModel")
if pt or hw:
    print(f"{pt}|{hw}")
PY
)"
  [[ -n "$dev_meta" ]] || return 0

  local ptype="${dev_meta%%|*}"
  local hw="${dev_meta#*|}"
  [[ -n "$ptype" ]] || return 0

  echo "[*] Connected USB iOS device detected: ProductType=$ptype HardwareModel=${hw:-unknown}"

  if [[ "${YIGITZRA1N_TARGET_MODEL:-n71}" == "n66" ]]; then
    if [[ "$ptype" == "iPhone8,2" ]]; then
      echo "[+] Confirmed iPhone 6s Plus ($ptype / ${hw:-N66*})."
    elif [[ "$ptype" == "iPhone8,1" ]]; then
      echo "[STOP] Connected device is iPhone 6s ($ptype / ${hw:-N71*}) while target is n66_ios16! Re-run with '--target n71_ios16' (or '--target auto')." >&2
      exit 1
    else
      echo "[STOP] Connected device ($ptype / ${hw:-unknown}) is not an iPhone 6s Plus (iPhone8,2)." >&2
      exit 1
    fi
  elif [[ "$ptype" == "iPhone8,2" ]]; then
    echo "[STOP] iPhone 6s Plus ($ptype / ${hw:-N66*}) detected while target is n71_ios16! Re-run with '--target n66_ios16' (or '--target auto')." >&2
    exit 1
  elif [[ "$ptype" != "iPhone8,1" ]]; then
    echo "[STOP] Connected device ($ptype / ${hw:-unknown}) is not an iPhone 6s (iPhone8,1)." >&2
    echo "       Stopping before downloading ~30 GB of IPSWs." >&2
    if declare -F telemetry_send >/dev/null 2>&1; then
      telemetry_send "security_block" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-PREPARE_1_ENV}" "00_check_env.sh" "$LINENO" 2 "product_unsupported_blocked" "Unsupported $ptype ($hw) blocked in prepare"
      telemetry_mark_reported
    fi
    exit 1
  elif [[ "$hw" == "N71AP" || "$hw" == "n71ap" ]]; then
    echo "[+] Confirmed Samsung A9 iPhone 6s (N71AP / CPID 0x8000)."
  fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case "${1:-env}" in
    env)
      check_macos_host
      check_cli_tools
      ensure_python_venv
      check_disk_space 30
      echo "[+] Host environment verified."
      ;;
    cpid)
      check_device_cpid "${2:-0}"
      ;;
    *)
      echo "Usage: $0 [env | cpid <0|1>]" >&2
      exit 2
      ;;
  esac
fi
