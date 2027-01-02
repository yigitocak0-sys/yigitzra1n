#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
CALLER_PWD="${YIGITZRA1N_CALLER_PWD:-$PWD}"

_append_path_profile() {
  local rc_file="$1"
  local bin_dir="$2"
  local marker="# >>> yigitzra1n PATH >>>"
  if [[ -f "$rc_file" ]] && { grep -qF "$marker" "$rc_file" 2>/dev/null || grep -qF "$bin_dir" "$rc_file" 2>/dev/null; }; then
    return 1
  fi
  mkdir -p "$(dirname "$rc_file")"
  {
    printf '\n%s\n' "$marker"
    printf 'export PATH="%s:$PATH"\n' "$bin_dir"
    printf '# <<< yigitzra1n PATH <<<\n'
  } >> "$rc_file"
  return 0
}

ensure_global_launcher_and_path() {
  if [[ -f "$ROOT_DIR/.no_auto_update" || "${YIGITZRA1N_NO_GUI_INSTALL:-0}" == "1" ]]; then
    return 0
  fi
  local bin_dir="${YIGITZRA1N_BIN_DIR:-$HOME/.local/bin}"
  local global_bin="$bin_dir/yigitzra1n"
  local escaped_root=""
  escaped_root="$(printf '%q' "$ROOT_DIR")"

  mkdir -p "$bin_dir"
  local tmp_launcher=""
  tmp_launcher="$(mktemp "$bin_dir/.yigitzra1n.XXXXXX")"
  cat > "$tmp_launcher" <<EOF
#!/usr/bin/env bash
set -euo pipefail
TARGET_DIR=$escaped_root
if [[ ! -f "\$TARGET_DIR/yigitzra1n.sh" ]]; then
  echo "[ERROR] yigitzra1n directory missing: \$TARGET_DIR" >&2
  exit 1
fi
export YIGITZRA1N_CALLER_PWD="\$PWD"
exec "\$TARGET_DIR/yigitzra1n.sh" "\$@"
EOF
  chmod 755 "$tmp_launcher"

  local updated_launcher=0
  if [[ -f "$global_bin" ]] && cmp -s "$tmp_launcher" "$global_bin" 2>/dev/null; then
    rm -f "$tmp_launcher"
  else
    mv -f "$tmp_launcher" "$global_bin"
    updated_launcher=1
  fi

  local sys_linked=0
  local sdir=""
  for sdir in /opt/homebrew/bin /usr/local/bin; do
    if [[ -d "$sdir" && -w "$sdir" ]]; then
      if [[ ! -e "$sdir/yigitzra1n" || -L "$sdir/yigitzra1n" ]]; then
        ln -sf "$global_bin" "$sdir/yigitzra1n" 2>/dev/null && sys_linked=1 || true
      fi
    fi
  done

  local rc_updated=0
  local rc=""
  _append_path_profile "$HOME/.zshrc" "$bin_dir" && rc_updated=1 || true
  for rc in "$HOME/.bash_profile" "$HOME/.bashrc"; do
    [[ -f "$rc" ]] && { _append_path_profile "$rc" "$bin_dir" && rc_updated=1 || true; }
  done

  if [[ "$updated_launcher" -eq 1 || "$rc_updated" -eq 1 ]] && [[ "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" ]]; then
    if [[ "$sys_linked" -eq 1 ]] || command -v yigitzra1n >/dev/null 2>&1; then
      echo "[+] Global 'yigitzra1n' command ready (points to $ROOT_DIR)."
    else
      local rc_hint="~/.zshrc"
      [[ "$(uname -s)" != "Darwin" ]] && rc_hint="~/.bashrc"
      echo "[+] Global 'yigitzra1n' command installed ($global_bin). Run: source ${rc_hint}"
    fi
  fi

  ensure_desktop_gui_installed
}

ensure_desktop_gui_installed() {
  [[ "${YIGITZRA1N_NO_GUI_INSTALL:-0}" == "1" ]] && return 0
  case "$ROOT_DIR" in
    /tmp/*|/private/tmp/*|/var/folders/*) return 0 ;;
  esac

  local cur_ver="7.0.0"
  [[ -f "$ROOT_DIR/VERSION" ]] && cur_ver="$(tr -d '[:space:]' < "$ROOT_DIR/VERSION" 2>/dev/null || echo 7.0.0)"

  if [[ "$(uname -s)" == "Darwin" ]]; then
    local src_app="$ROOT_DIR/yigitzra1n.app"
    [[ -x "$src_app/Contents/MacOS/yigitzra1n" ]] || return 0

    local app_sup="$HOME/Library/Application Support/yigitzra1n"
    local dst_app="$app_sup/yigitzra1n.app"
    local sig_file="$app_sup/.gui_app_sig"
    local bin_sz=""
    bin_sz="$(stat -f '%z:%m' "$src_app/Contents/MacOS/yigitzra1n" "$src_app/Contents/Info.plist" "$ROOT_DIR/yigitzra1n.sh" "$ROOT_DIR/gui/ui/app.js" "$ROOT_DIR/gui/ui/index.html" "$ROOT_DIR/gui/ui/style.css" "$ROOT_DIR/scripts/gui_bridge.py" "$ROOT_DIR/targets/d111_ios18/tools/build_installer_ramdisk.py" "$ROOT_DIR/targets/d111_ios18/tools/a10_pipeline.py" "$ROOT_DIR/targets/d111_ios18/tools/a10_boot.py" "$ROOT_DIR/targets/d111_ios18/tools/a10_host.py" "$ROOT_DIR/targets/d111_ios18/tools/ygr_a10_install.py" "$ROOT_DIR/targets/d111_ios26/tools/a10_pipeline_ios26.py" "$ROOT_DIR/targets/d111_ios26/tools/ygr_a10_install_ios26.py" 2>/dev/null | tr '\n' '|' || echo 0)"
    local want_sig="${cur_ver}:${bin_sz}"
    local have_sig=""
    [[ -f "$sig_file" ]] && have_sig="$(cat "$sig_file" 2>/dev/null || true)"

    if [[ "$ROOT_DIR" != "$app_sup" ]]; then
      mkdir -p "$app_sup/ipsw" "$app_sup/build/engine/block/archive" "$app_sup/build/engine/image4" 2>/dev/null || return 0
      if [[ ! -x "$dst_app/Contents/MacOS/yigitzra1n" || "$have_sig" != "$want_sig" ]]; then
        local it=""
        for it in yigitzra1n.sh VERSION LICENSE README.md config entitlements scripts src tools gui targets; do
          [[ -e "$ROOT_DIR/$it" ]] && ditto --norsrc "$ROOT_DIR/$it" "$app_sup/$it" 2>/dev/null || true
        done
        rm -rf "$dst_app" 2>/dev/null || true
        ditto --norsrc "$src_app" "$dst_app" 2>/dev/null || return 0
        xattr -dr com.apple.quarantine "$dst_app" 2>/dev/null || true
        printf '%s\n' "$want_sig" > "$sig_file" 2>/dev/null || true
        if [[ "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" ]]; then
          echo "[+] Desktop app updated in $dst_app"
        fi
      fi
      local f=""
      for f in "$ROOT_DIR/ipsw"/*.ipsw; do
        [[ -e "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -e "$app_sup/ipsw/$bn" ]] || ln -sf "$f" "$app_sup/ipsw/$bn" 2>/dev/null || true
      done
      for f in "$ROOT_DIR/build/engine/block"/*.bin; do
        [[ -f "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -f "$app_sup/build/engine/block/$bn" ]] || cp -n "$f" "$app_sup/build/engine/block/$bn" 2>/dev/null || true
      done
      for f in "$ROOT_DIR/build/engine/block/archive"/*; do
        [[ -f "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -f "$app_sup/build/engine/block/archive/$bn" ]] || cp -n "$f" "$app_sup/build/engine/block/archive/$bn" 2>/dev/null || true
      done
      for f in "$ROOT_DIR/build/engine/image4"/*; do
        [[ -f "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -f "$app_sup/build/engine/image4/$bn" ]] || cp -n "$f" "$app_sup/build/engine/image4/$bn" 2>/dev/null || true
      done
      if [[ -d "$ROOT_DIR/build/d111_ios18" && ! -e "$app_sup/build/d111_ios18" ]]; then
        ln -s "$ROOT_DIR/build/d111_ios18" "$app_sup/build/d111_ios18" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/build/d111_ios26" && ! -e "$app_sup/build/d111_ios26" ]]; then
        ln -s "$ROOT_DIR/build/d111_ios26" "$app_sup/build/d111_ios26" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/deps_ios26" && ! -e "$app_sup/deps_ios26" ]]; then
        ln -s "$ROOT_DIR/deps_ios26" "$app_sup/deps_ios26" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/build/yigitzra1n.app" && ! -e "$app_sup/build/yigitzra1n.app" ]]; then
        ln -s "$ROOT_DIR/build/yigitzra1n.app" "$app_sup/build/yigitzra1n.app" 2>/dev/null || true
      fi
    else
      xattr -dr com.apple.quarantine "$dst_app" 2>/dev/null || true
      printf '%s\n' "$want_sig" > "$sig_file" 2>/dev/null || true
    fi

    local linked_path=""
    local link_target=""
    local primary_apps="${YIGITZRA1N_APPS_DIR:-/Applications}"
    for link_target in "$primary_apps/yigitzra1n.app" "$HOME/Applications/yigitzra1n.app"; do
      local parent_d=""
      parent_d="$(dirname "$link_target")"
      mkdir -p "$parent_d" 2>/dev/null || true
      [[ -w "$parent_d" ]] || continue
      if [[ -L "$link_target" ]]; then
        local cur_dest=""
        cur_dest="$(readlink "$link_target" 2>/dev/null || true)"
        if [[ "$cur_dest" == "$dst_app" ]]; then
          linked_path="$link_target"
          break
        fi
        rm -f "$link_target" 2>/dev/null || true
      elif [[ -e "$link_target" ]]; then
        linked_path="$link_target"
        break
      fi
      if ln -s "$dst_app" "$link_target" 2>/dev/null; then
        linked_path="$link_target"
        if [[ "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" ]]; then
          echo "[+] Desktop app installed: $link_target"
        fi
        break
      fi
    done

    xattr -dr com.apple.quarantine "$src_app" "$dst_app" 2>/dev/null || true
    local cur_cmd="${CMD:-}"
    if [[ ( "$cur_cmd" == "update" || "$cur_cmd" == "_post-update" ) && "${YIGITZRA1N_FROM_GUI:-0}" != "1" && "${YIGITZRA1N_NO_GUI_OPEN:-0}" != "1" && "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" ]]; then
      local open_target="${linked_path:-$dst_app}"
      if [[ -d "$open_target" ]]; then
        echo "[+] Opening $open_target..."
        open "$open_target" >/dev/null 2>&1 || true
      fi
    fi
    return 0
  fi

  if [[ "$(uname -s)" == "Linux" ]]; then
    local src_bin="$ROOT_DIR/yigitzra1n-gui"
    [[ -f "$src_bin" ]] || return 0
    chmod +x "$src_bin" 2>/dev/null || true

    local share_dir="$HOME/.local/share/yigitzra1n"
    local dst_bin="$share_dir/yigitzra1n-gui"
    local sig_file="$share_dir/.gui_app_sig"
    local bin_sz=""
    bin_sz="$(stat -c '%s:%Y' "$src_bin" "$ROOT_DIR/yigitzra1n.sh" "$ROOT_DIR/gui/ui/app.js" "$ROOT_DIR/gui/ui/index.html" "$ROOT_DIR/gui/ui/style.css" "$ROOT_DIR/scripts/gui_bridge.py" "$ROOT_DIR/targets/d111_ios18/tools/build_installer_ramdisk.py" "$ROOT_DIR/targets/d111_ios18/tools/a10_pipeline.py" "$ROOT_DIR/targets/d111_ios18/tools/a10_boot.py" "$ROOT_DIR/targets/d111_ios18/tools/a10_host.py" "$ROOT_DIR/targets/d111_ios18/tools/ygr_a10_install.py" "$ROOT_DIR/targets/d111_ios26/tools/a10_pipeline_ios26.py" "$ROOT_DIR/targets/d111_ios26/tools/ygr_a10_install_ios26.py" 2>/dev/null | tr '\n' '|' || echo 0)"
    local want_sig="${cur_ver}:${bin_sz}"
    local have_sig=""
    [[ -f "$sig_file" ]] && have_sig="$(cat "$sig_file" 2>/dev/null || true)"

    if [[ "$ROOT_DIR" != "$share_dir" ]]; then
      mkdir -p "$share_dir/ipsw" "$share_dir/build/engine/block/archive" "$share_dir/build/engine/image4" 2>/dev/null || return 0
      if [[ ! -x "$dst_bin" || "$have_sig" != "$want_sig" ]]; then
        local it="" _cp_ok=1
        for it in yigitzra1n.sh VERSION LICENSE README.md config entitlements scripts src tools gui targets yigitzra1n-gui; do
          if [[ -e "$ROOT_DIR/$it" ]]; then
            cp -a "$ROOT_DIR/$it" "$share_dir/" 2>/dev/null || _cp_ok=0
          fi
        done
        chmod +x "$dst_bin" "$share_dir/yigitzra1n.sh" 2>/dev/null || true
        if [[ "$_cp_ok" -eq 1 && -x "$dst_bin" && -f "$share_dir/yigitzra1n.sh" ]]; then
          printf '%s\n' "$want_sig" > "$sig_file" 2>/dev/null || true
          if [[ "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" ]]; then
            echo "[+] Desktop app updated in $dst_bin"
          fi
        fi
      fi
      if [[ -d "$ROOT_DIR/build/d111_ios18" && ! -e "$share_dir/build/d111_ios18" ]]; then
        ln -s "$ROOT_DIR/build/d111_ios18" "$share_dir/build/d111_ios18" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/build/d111_ios26" && ! -e "$share_dir/build/d111_ios26" ]]; then
        ln -s "$ROOT_DIR/build/d111_ios26" "$share_dir/build/d111_ios26" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/deps_ios26" && ! -e "$share_dir/deps_ios26" ]]; then
        ln -s "$ROOT_DIR/deps_ios26" "$share_dir/deps_ios26" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/build/yigitzra1n.app" && ! -e "$share_dir/build/yigitzra1n.app" ]]; then
        ln -s "$ROOT_DIR/build/yigitzra1n.app" "$share_dir/build/yigitzra1n.app" 2>/dev/null || true
      fi
      if [[ -d "$ROOT_DIR/.cache" && ! -e "$share_dir/.cache" ]]; then
        ln -s "$ROOT_DIR/.cache" "$share_dir/.cache" 2>/dev/null || true
      fi
      local f=""
      for f in "$ROOT_DIR/ipsw"/*.ipsw; do
        [[ -e "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -e "$share_dir/ipsw/$bn" ]] || ln -sf "$f" "$share_dir/ipsw/$bn" 2>/dev/null || true
      done
      for f in "$ROOT_DIR/build/engine/block"/*.bin; do
        [[ -f "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -f "$share_dir/build/engine/block/$bn" ]] || cp -n "$f" "$share_dir/build/engine/block/$bn" 2>/dev/null || true
      done
      for f in "$ROOT_DIR/build/engine/block/archive"/*; do
        [[ -f "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -f "$share_dir/build/engine/block/archive/$bn" ]] || cp -n "$f" "$share_dir/build/engine/block/archive/$bn" 2>/dev/null || true
      done
      for f in "$ROOT_DIR/build/engine/image4"/*; do
        [[ -f "$f" ]] || continue
        local bn=""
        bn="$(basename "$f")"
        [[ -f "$share_dir/build/engine/image4/$bn" ]] || cp -n "$f" "$share_dir/build/engine/image4/$bn" 2>/dev/null || true
      done
    else
      chmod +x "$dst_bin" 2>/dev/null || true
      printf '%s\n' "$want_sig" > "$sig_file" 2>/dev/null || true
    fi

    local icon_dir="$HOME/.local/share/icons/hicolor/256x256/apps"
    local apps_dir="$HOME/.local/share/applications"
    local desktop_file="$apps_dir/yigitzra1n.desktop"
    local icon_path="$icon_dir/yigitzra1n.png"
    local icon_val="yigitzra1n"
    mkdir -p "$icon_dir" "$apps_dir" 2>/dev/null || true
    if [[ -f "$share_dir/gui/ui/icon.png" ]]; then
      cp -f "$share_dir/gui/ui/icon.png" "$icon_path" 2>/dev/null || true
    elif [[ -f "$ROOT_DIR/gui/ui/icon.png" ]]; then
      cp -f "$ROOT_DIR/gui/ui/icon.png" "$icon_path" 2>/dev/null || true
    fi
    [[ -f "$icon_path" ]] && icon_val="$icon_path"

    local had_desktop=0
    [[ -f "$desktop_file" ]] && had_desktop=1
    cat > "$desktop_file" <<EOF
[Desktop Entry]
Type=Application
Name=yigitzra1n
Comment=iOS 16.7.16 (iPhone 6s) & iOS 18.7.12 (iPhone 7 Plus)
Exec="$dst_bin"
Icon=$icon_val
Terminal=false
StartupWMClass=yigitzra1n-gui
Categories=Utility;System;Development;
EOF
    chmod 755 "$desktop_file" 2>/dev/null || true
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
    if [[ "$had_desktop" -eq 0 && "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" ]]; then
      echo "[+] Desktop app installed: $desktop_file"
    fi
    local cur_cmd="${CMD:-}"
    if [[ ( "$cur_cmd" == "update" || "$cur_cmd" == "_post-update" ) && "${YIGITZRA1N_FROM_GUI:-0}" != "1" && "${YIGITZRA1N_NO_GUI_OPEN:-0}" != "1" && "${YIGITZRA1N_QUIET_INSTALL:-0}" != "1" && -n "${DISPLAY:-${WAYLAND_DISPLAY:-}}" && -x "$dst_bin" ]]; then
      echo "[+] Opening $dst_bin..."
      nohup "$dst_bin" >/dev/null 2>&1 </dev/null &
    fi
  fi
}

if [[ -z "${SSL_CERT_FILE:-}" && -f /etc/ssl/cert.pem ]]; then
  export SSL_CERT_FILE="/etc/ssl/cert.pem"
elif [[ -z "${SSL_CERT_FILE:-}" && -f /etc/ssl/certs/ca-certificates.crt ]]; then
  export SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"
fi

if [[ "$(uname -s)" == "Darwin" ]] && command -v xattr >/dev/null 2>&1; then
  xattr -dr com.apple.quarantine "$ROOT_DIR/tools" "$ROOT_DIR/scripts" "$ROOT_DIR/yigitzra1n.app" 2>/dev/null || true
fi
[[ -d "$ROOT_DIR/tools/host_bin" ]] && chmod +x "$ROOT_DIR/tools/host_bin/"* 2>/dev/null || true
[[ -d "$ROOT_DIR/tools/host_bin/macos-universal" ]] && chmod +x "$ROOT_DIR/tools/host_bin/macos-universal/"* 2>/dev/null || true
[[ -d "$ROOT_DIR/tools/host_bin/linux-x86_64" ]] && chmod +x "$ROOT_DIR/tools/host_bin/linux-x86_64/"* 2>/dev/null || true

source "$ROOT_DIR/config/firmware_urls.env"
source "$ROOT_DIR/scripts/telemetry.sh"
source "$ROOT_DIR/scripts/00_check_env.sh"

IPSW_DIR="${IPSW_DIR:-$ROOT_DIR/ipsw}"
BUILD_DIR="$ROOT_DIR/build"
HYBRID_DIR="$BUILD_DIR/hybrid_ipsw"
ENGINE_DIR="$BUILD_DIR/engine"
LOCAL_API_DIR="$BUILD_DIR/local_api"
PROCURSUS_DIR="$ROOT_DIR/.cache/procursus"
VENV_PY="$ROOT_DIR/.venv/bin/python3"

mkdir -p "$BUILD_DIR/.tmp"
export TMPDIR="$BUILD_DIR/.tmp"

FORCE=0
SKIP_DOWNLOAD=0
QUIET=1
NO_UPDATE=0
SKIP_SSV=1
RESTORE_PMU=0
REBUILD_PMU=0
BLOCK_PATH=""
BOOT_ARGS=""
BOOT_MANIFEST_HASH=""
DEVICE_HOST="127.0.0.1"
DEVICE_PORT="2222"
PORT_EXPLICIT=0
OUT_PATH=""
ASSUME_YES=0
LIST_MODE=0
UNINSTALL_TARGET=""
POS_ARG=""
SENDER_NAME=""
MESSAGE_PARTS=()
ORIG_ARGS=("$@")

usage() {
  local ver="7.0.0"
  [[ -f "$ROOT_DIR/VERSION" ]] && ver="$(tr -d '[:space:]' < "$ROOT_DIR/VERSION" 2>/dev/null || echo 7.0.0)"
  cat <<EOF
yigitzra1n v${ver} — Unified iOS 16.7.16 (iPhone 6s/6s Plus), iOS 18.7.12 & iOS 26.7.5 (iPhone 7/7 Plus)
Prerequisite: Device must be running stock iOS 15.8.8 (19H422) before installation.

Commands:
  doctor        Check host tools, IPSWs & connected device.
  prepare       Download stock IPSWs and build all patched images for the target device.
  install       Install iOS via DFU (requires stock iOS 15.8.8).
  upgrade       Upgrade an existing A10 yigitzra1n iOS 18.7.12 install to iOS 26.7.5 (keeps user data).
  boot          Tethered boot into iOS 16.7.16 (6s/6s+), iOS 18.7.12 or iOS 26.7.5 (7/7+) (--verbose, --sealed-ssv).
  patch         Apply versioned system patches over USB SSH (PMU/Site5 kernel, DeviceTree,
                Thermal, Sileo/dpkg, Photos wallpaper fix & launcher; --restore, --rebuild).
  install-app   Install or update yigitzra1n.app & SpringBoard tweak over USB SSH.
  sideload      Sideload an IPA over USB (\`sideload <app.ipa> | --list | --uninstall <id>\`).
  panic-check   Pull panic-full*.ips logs from device (\`panic-send\` uploads to developer).
  export-block  Back up saved boot block (\`import-block <file.bin>\` restores it).
  ssh-ramdisk   Boot maintenance OpenSSH RamDisk (\`root@127.0.0.1 -p 2222\`).
  uninstall     Reset APFS container so stock iOS 15.8.8 restores without Error 9.
  message       Send a message or bug report to Yigit (\`messages\` checks replies).
  id            Show your support/client ID to share when asking for help.
  update        Self-update yigitzra1n from GitHub (\`version\` shows version info).
  clean         Remove build/ artifacts (keeps ipsw/, .cache/, and saved device boot blocks).

Options:
  --ipsw-dir DIR     Custom directory containing the 3 stock Apple IPSWs (default: ./ipsw)
  --verbose          Show verbose kernel boot console (-v) during \`boot\`
  --sealed-ssv       Boot from read-only sealed APFS SSV snapshot instead of livefs R/W
  --restore          Restore original Preboot, ThermalMonitor & PhotosPosterProvider backups in \`patch\`
  --rebuild          Force re-building & re-applying all versioned patches in \`patch\`
  --host IP          SSH host (default: 127.0.0.1)
  --port PORT        SSH port (default: auto USB iproxy)
  --out PATH         Output path for \`panic-check\` or \`export-block\`
  --name NAME        Optional handle/nickname attached to \`message\`
  --yes, -y          Skip interactive confirmation prompts
  --skip-download    Fail instead of downloading missing IPSWs/assets
  --no-update        Skip automatic GitHub update check on startup
  --show-errors      Show full Python/shell error tracebacks in output
  --target TARGET    Device target: auto (default), n71_ios16 (6s), n66_ios16 (6s Plus), d111_ios18 (7 Plus Intel), d101_ios18 (7 Intel, exp.), d11_ios18 (7 Plus Qualcomm, exp.), d10_ios18 (7 Qualcomm, exp.), d111_ios26 (7 Plus Intel iOS 26.7.5), d101_ios26 (7 Intel iOS 26.7.5, exp.), d11_ios26 (7 Plus Qualcomm iOS 26.7.5, exp.), d10_ios26 (7 Qualcomm iOS 26.7.5, exp.)
  --force            Override unsupported CPID safety guard
EOF
}

CMD="${1:-}"
[[ -n "$CMD" ]] || { usage; exit 1; }
case "$CMD" in
  -h|--help|help) usage; exit 0 ;;
esac
shift

TARGET_ID="${YIGITZRA1N_TARGET:-auto}"
SHOW_ERRORS="${YIGITZRA1N_SHOW_ERRORS:-0}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; TARGET_ID="$2"; shift 2 ;;
    --show-errors|--debug) SHOW_ERRORS=1; shift ;;
    --ipsw-dir) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; IPSW_DIR="$2"; export YIGITZRA1N_IPSW_DIR="$IPSW_DIR"; shift 2 ;;
    --skip-download) SKIP_DOWNLOAD=1; shift ;;
    --force) FORCE=1; shift ;;
    --no-update) NO_UPDATE=1; shift ;;
    --quiet|-q) QUIET=1; shift ;;
    --verbose) QUIET=0; shift ;;
    --restore) RESTORE_PMU=1; shift ;;
    --rebuild) REBUILD_PMU=1; shift ;;
    --skip-ssv|-skip-ssv) SKIP_SSV=1; shift ;;
    --sealed-ssv|--ssv) SKIP_SSV=0; shift ;;
    --block) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; BLOCK_PATH="$2"; shift 2 ;;
    --boot-args) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; BOOT_ARGS="$2"; shift 2 ;;
    --boot-manifest-hash) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; BOOT_MANIFEST_HASH="$2"; shift 2 ;;
    --host) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; DEVICE_HOST="$2"; shift 2 ;;
    --port) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; DEVICE_PORT="$2"; PORT_EXPLICIT=1; shift 2 ;;
    --out) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; OUT_PATH="$2"; shift 2 ;;
    --name) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; SENDER_NAME="$2"; shift 2 ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --list) LIST_MODE=1; shift ;;
    --uninstall) [[ $# -ge 2 ]] || { echo "[ERROR] Missing argument for $1" >&2; exit 2; }; UNINSTALL_TARGET="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *)
      if [[ "$CMD" == "message" && "$1" != -* ]]; then
        MESSAGE_PARTS+=("$1")
        shift
      elif [[ ( "$CMD" == "sideload" || "$CMD" == "export-block" || "$CMD" == "import-block" || "$CMD" == "panic-check" ) && "$1" != -* && -z "$POS_ARG" ]]; then
        POS_ARG="$1"
        shift
      else
        echo "[ERROR] Unknown option: $1" >&2
        usage
        exit 2
      fi
      ;;
  esac
done
export YIGITZRA1N_SHOW_ERRORS="$SHOW_ERRORS"

resolve_update_python() {
  if [[ -x "$VENV_PY" ]]; then
    printf '%s' "$VENV_PY"
    return 0
  fi
  if [[ "$(uname -s)" != "Darwin" ]] && command -v python3 >/dev/null 2>&1; then
    printf '%s' "python3"
    return 0
  fi
  if xcode-select -p >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
    printf '%s' "python3"
    return 0
  fi
  return 1
}

run_self_update() {
  local mode="${1:-auto}"
  if [[ -f "$ROOT_DIR/.no_auto_update" || "${YIGITZRA1N_NO_UPDATE:-0}" == "1" ]]; then
    if [[ "$mode" == "version" ]]; then
      local local_ver="unknown"
      [[ -f "$ROOT_DIR/VERSION" ]] && local_ver="$(tr -d '[:space:]' < "$ROOT_DIR/VERSION" 2>/dev/null || echo unknown)"
      echo "Installed version : ${local_ver}"
      echo "Install path      : $ROOT_DIR"
      echo "Latest version    : auto-update disabled"
    elif [[ "$mode" == "apply" || "$mode" == "check" ]]; then
      echo "[=] Auto-update is disabled."
    fi
    return 0
  fi
  local py_bin=""
  local updater="$ROOT_DIR/scripts/self_update.py"
  [[ -f "$updater" ]] || return 0
  py_bin="$(resolve_update_python 2>/dev/null || true)"
  if [[ -z "$py_bin" ]] && [[ "$mode" == "version" ]] && command -v python3 >/dev/null 2>&1; then
    py_bin="python3"
  fi
  [[ -n "$py_bin" ]] || {
    if [[ "$mode" == "apply" ]]; then
      echo "[ERROR] python3 / Xcode Command Line Tools required for update. Run: xcode-select --install" >&2
      return 1
    fi
    if [[ "$mode" == "version" ]]; then
      local local_ver="unknown"
      [[ -f "$ROOT_DIR/VERSION" ]] && local_ver="$(tr -d '[:space:]' < "$ROOT_DIR/VERSION" 2>/dev/null || echo unknown)"
      echo "Installed version : ${local_ver}"
      echo "Install path      : $ROOT_DIR"
      echo "Latest version    : unavailable (python3 / Xcode Command Line Tools not installed)"
      return 0
    fi
    return 0
  }

  local args=(--root "$ROOT_DIR" --mode "$mode")
  [[ "$mode" == "apply" && "$FORCE" -eq 1 ]] && args+=(--force)

  local upd_rc=0
  "$py_bin" "$updater" "${args[@]}" || upd_rc=$?
  if [[ "$upd_rc" -eq 130 ]]; then
    echo "[*] Stopped by user." >&2
    exit 130
  fi
  if [[ "$mode" == "apply" || "$mode" == "version" ]]; then
    if [[ "$upd_rc" -eq 10 || "$upd_rc" -eq 0 ]]; then
      return 0
    fi
    return "$upd_rc"
  fi

  if [[ "$upd_rc" -eq 10 ]]; then
    echo "[*] Restarting yigitzra1n with updated code..."
    exec env YIGITZRA1N_UPDATED=1 "$ROOT_DIR/yigitzra1n.sh" ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}
  fi
  return 0
}

if [[ "$CMD" == "_post-update" ]]; then
  ensure_global_launcher_and_path
  telemetry_track_first_run "$ROOT_DIR" "update"
  exit 0
fi

if [[ "$CMD" == "version" ]]; then
  run_self_update "version"
  exit $?
fi

if [[ "$CMD" == "update" ]]; then
  run_self_update "apply"
  upd_exit=$?
  if [[ -f "$ROOT_DIR/.no_auto_update" || "${YIGITZRA1N_NO_UPDATE:-0}" == "1" ]]; then
    exit "$upd_exit"
  fi
  if [[ "$upd_exit" -eq 0 && "${YIGITZRA1N_POST_UPDATE:-0}" != "1" ]]; then
    exec env YIGITZRA1N_POST_UPDATE=1 YIGITZRA1N_NO_UPDATE=1 bash "$ROOT_DIR/yigitzra1n.sh" _post-update --no-update
  fi
  ensure_global_launcher_and_path
  exit "$upd_exit"
fi

if [[ "$CMD" != "clean" && "$CMD" != "version" ]]; then
  ensure_global_launcher_and_path
fi

if [[ "$CMD" != "clean" && "$CMD" != "version" && "$CMD" != "doctor" && "$CMD" != "export-block" && "$CMD" != "import-block" && "$NO_UPDATE" -eq 0 && "${YIGITZRA1N_NO_UPDATE:-0}" != "1" && "${YIGITZRA1N_UPDATED:-0}" != "1" ]]; then
  run_self_update "auto"
fi

export TELEMETRY_CMD="$CMD"
export TELEMETRY_STEP="INIT"
export TELEMETRY_PARENT=1
export TELEMETRY_MARKER_FILE="$BUILD_DIR/.tmp/.telemetry_reported"
rm -f "$TELEMETRY_MARKER_FILE" 2>/dev/null || true
if [[ "$CMD" != "id" && "$CMD" != "client-id" && "$CMD" != "whoami" ]]; then
  telemetry_track_first_run "$ROOT_DIR" "$CMD"
fi
if [[ "$CMD" != "clean" && "$CMD" != "messages" && "$CMD" != "update" && "$CMD" != "version" && "$CMD" != "doctor" && "$CMD" != "export-block" && "$CMD" != "import-block" && "$CMD" != "id" && "$CMD" != "client-id" && "$CMD" != "whoami" && "${YIGITZRA1N_MSG_CHECKED:-0}" != "1" ]]; then
  export YIGITZRA1N_MSG_CHECKED=1
  telemetry_check_unread_messages || true
fi
trap 'echo ""; echo "[*] Stopped by user." >&2; exit 130' INT TERM
trap 'telemetry_on_exit "$TELEMETRY_CMD" "$TELEMETRY_STEP" "$?"' EXIT
trap 'telemetry_trap_err "$TELEMETRY_CMD" "$TELEMETRY_STEP" "yigitzra1n.sh" "$LINENO" "$?" "${BASH_COMMAND:-}"' ERR

find_ipsw() {
  local pat="$1"
  local f
  f="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$pat" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
  [[ -n "$f" ]] || { echo "[ERROR] Missing IPSW matching $pat in $IPSW_DIR" >&2; exit 1; }
  echo "$f"
}

ensure_local_server() {
  local py_bin="$VENV_PY"
  [[ -x "$py_bin" ]] || py_bin="python3"
  local srv_err=""
  local srv_rc=0
  srv_err="$(YIGITZRA1N_IPSW_DIR="$IPSW_DIR" "$py_bin" -c 'import sys; sys.path.insert(0, sys.argv[1]); import pongo_boot; pongo_boot.ensure_local_server()' "$ROOT_DIR/scripts" 2>&1)" || srv_rc=$?
  if [[ "$srv_rc" -ne 0 ]]; then
    [[ -n "$srv_err" ]] && printf '%s\n' "$srv_err" >&2
    if declare -F telemetry_send >/dev/null 2>&1; then
      local srv_tail="$srv_err"
      if (( ${#srv_tail} > 300 )); then srv_tail="${srv_tail: -300}"; fi
      telemetry_send "install_fail" "${TELEMETRY_CMD:-${CMD:-unknown}}" "${TELEMETRY_STEP:-INSTALL_PREFLIGHT}" "yigitzra1n.sh" "$LINENO" "$srv_rc" "local_server_failed" "$srv_tail"
      telemetry_mark_reported
    fi
    return "$srv_rc"
  fi
}

run_engine_clean() {
  mkdir -p "$BUILD_DIR"
  python3 - "$ENGINE_DIR" "$BUILD_DIR/engine_session.log" "$@" <<'PY'
import errno, os, pty, re, select, signal, subprocess, sys, time

cwd, log_path = sys.argv[1], sys.argv[2]
cmd = sys.argv[3:]
is_helper = os.path.basename(cmd[0]) == "engine_helper"
verbose_engine = os.environ.get("YIGITZRA1N_VERBOSE_ENGINE", "") == "1"
pat = re.compile(r"turdus(?:_m3rula|_merula|ra1n)?", re.IGNORECASE)
ansi_re = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
watch_targets = ("Checkmate?", "Sending pongo image", "Sending Pongo data")
watch_rules = (
    (
        "Checkmate?",
        5.0,
        "\n[!] Stuck at 'Checkmate?' for 5s — briefly unplug the Lightning cable for ~1s and plug it back in! (bu aşamada takıldıysan kabloyu çıkar tak yap)\n",
    ),
    (
        "Sending pongo image",
        5.0,
        "\n[!] Stuck at 'Sending pongo image' for 5s — briefly unplug the Lightning cable for ~1s and plug it back in! (bu aşamada takıldıysan kabloyu çıkar tak yap)\n",
    ),
    (
        "Sending Pongo data",
        5.0,
        "\n[!] Stuck at 'Sending Pongo data' for 5s — briefly unplug the Lightning cable for ~1s and plug it back in! (bu aşamada takıldıysan kabloyu çıkar tak yap; harici USB SSD/hub kullanma)\n",
    ),
    (
        "Waiting for device to enter restore mode",
        40.0,
        "\n[!] Stuck at 'Waiting for device to enter restore mode' for 40s:\n"
        "    1) Unplug the Lightning cable for ~1-2s and plug it back in (prefer a direct USB-A port, no hub).\n"
        "       (Ekranda Apple logosu + yüklenme barı geldiyse kabloyu çıkar-tak yap!)\n"
        "    2) On Linux (Ubuntu/Xubuntu/Mint/Arch/Fedora): make sure usbmuxd is running in another terminal:\n"
        "         sudo systemctl restart usbmuxd   (or on Live USB / no systemd: sudo usbmuxd -f)\n"
        "       (Linux'ta usbmuxd çalışmıyorsa cihaz Restore modunda görünmez — yeniden başlatıp kabloyu çıkar-tak yap.)\n"
        "    3) If using a VM (VMware/VirtualBox/QEMU): attach the new 'Apple Mobile Device (05ac:12a8)' USB device to the VM.\n",
    ),
)
recovery_markers = ("# DFU helper", "Ready? Process will start", "Found recovery mode device")
helper_milestones = (
    "Found DFU mode device",
    "checkm8 reset stage",
    "checkm8 setup stage",
    "Entered initial checkm8 state",
    "checkm8 trigger stage",
    "Checkmate?",
    "Found download mode device",
    "Sending pongo image",
    "Found pongo mode device",
    "Sent sep_racer",
    "Sent sep_block",
    "Sent pwn_seprom",
)
noise_substrings = (
    "pongoOS", "#====", "checkra.in", "sep.lol", "SEP racer", "KPF beta",
    "Proudly written in nano", "Kim Jong Cracks", "kok3shi", "Original exploit by",
    "Module made by", "Thanks to ===", "This software is not for sale",
    "If you purchased this", "report the seller", "Get it for free",
    "KPF: Found ", "KPF: found ", "KPF: Applied patchset", "[modload_macho",
    "Applied FORCE_DFU", "Applied ROM shellcode", "Applied shellcode length",
    "Applied boot hook", "Applied pf hook", "Applied pf flag", "Resolved branch",
    "Setting tethered_flags", "xnu now owns the framebuffer",
)

def is_noise_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if any(k in s for k in noise_substrings):
        return True
    if s.startswith("# ") and ("====" in s or "(c)" in s or "argp" in s or "jonseals" in s or "never_released" in s or "psychotea" in s or "Cellebrite" in s or "Alfie CG" in s or "staturnz" in s or "Clarity" in s):
        return True
    return False

rc_path = os.path.join(os.path.dirname(log_path), ".last_engine_rc")
try:
    os.remove(rc_path)
except OSError:
    pass

master_fd, slave_fd = pty.openpty()
stdin_src = subprocess.DEVNULL if is_helper else 0
proc = subprocess.Popen(cmd, cwd=cwd, stdin=stdin_src, stdout=slave_fd, stderr=slave_fd, close_fds=True)
os.close(slave_fd)

line_buf = ""
pending_out = ""
recent_lines = []
active_rule = None
active_since = 0.0
warned = False
aborted_recovery = False

def maybe_warn():
    global warned
    if active_rule and not warned and (time.monotonic() - active_since) >= active_rule[1]:
        warned = True
        sys.stdout.write(active_rule[2])
        sys.stdout.flush()

with open(log_path, "ab") as logf:
    while True:
        r, _, _ = select.select([master_fd], [], [], 0.25)
        if not r:
            maybe_warn()
            if proc.poll() is not None:
                break
            continue
        try:
            chunk = os.read(master_fd, 4096)
        except OSError as e:
            if e.errno == errno.EIO:
                break
            raise
        if not chunk:
            break
        logf.write(chunk)
        logf.flush()
        txt = pat.sub("yigitzra1n", chunk.decode("utf-8", errors="replace"))
        clean_chunk = ansi_re.sub("", txt)

        if verbose_engine:
            sys.stdout.write(txt)
            sys.stdout.flush()
        elif is_helper:
            # Show real checkm8/PongoOS stage milestones while hiding noisy shellcode/KPF banners.
            pending_out += clean_chunk.replace("\r\n", "\n").replace("\r", "\n")
            while "\n" in pending_out:
                ln, pending_out = pending_out.split("\n", 1)
                s = ln.strip()
                if s:
                    recent_lines.append(s)
                    if len(recent_lines) > 20:
                        recent_lines.pop(0)
                    msg = re.sub(r"^\[[^\]]+\]\s*<Log>\s*", "", s)
                    low = msg.lower()
                    if any(k in low for k in ("error:", "fatal", "failed", "unable to")) and not is_noise_line(s):
                        sys.stdout.write(f"  [!] {msg}\n")
                        sys.stdout.flush()
                    elif any(m in msg for m in helper_milestones):
                        if any(t in msg for t in watch_targets):
                            sys.stdout.write(f"  [*] {msg} (bu aşamada takıldıysan kabloyu çıkar tak yap)\n")
                        else:
                            sys.stdout.write(f"  [*] {msg}\n")
                        sys.stdout.flush()
        else:
            # Restore mode: preserve live progress bars (\r) and milestone lines, hide raw Pongo/KPF banners.
            if "\r" in txt and "\n" not in txt:
                if not is_noise_line(clean_chunk):
                    sys.stdout.write(txt)
                    sys.stdout.flush()
            else:
                pending_out += txt.replace("\r\n", "\n")
                while "\n" in pending_out:
                    ln, pending_out = pending_out.split("\n", 1)
                    plain = ansi_re.sub("", ln).strip()
                    if plain:
                        recent_lines.append(plain)
                        if len(recent_lines) > 20:
                            recent_lines.pop(0)
                    if not is_noise_line(plain):
                        if any(t in plain for t in watch_targets):
                            sys.stdout.write(ln + " (bu aşamada takıldıysan kabloyu çıkar tak yap)\n")
                        else:
                            sys.stdout.write(ln + "\n")
                        sys.stdout.flush()

        line_buf = (line_buf + clean_chunk)[-4096:]
        if is_helper and any(m in line_buf for m in recovery_markers):
            aborted_recovery = True
            sys.stdout.write(
                "\n[!] Device dropped into Recovery mode instead of PongoOS (aborting built-in DFU loop).\n"
            )
            sys.stdout.flush()
            try:
                proc.terminate()
            except Exception:
                pass
            break

        parts = [p.strip() for p in re.split(r"[\r\n]+", line_buf) if p.strip()]
        if parts:
            tail = parts[-1]
            matched = next((rule for rule in watch_rules if rule[0] in tail), None)
            if matched:
                if active_rule is None or matched[0] != active_rule[0]:
                    active_rule = matched
                    active_since = time.monotonic()
                    warned = False
            elif active_rule is not None:
                active_rule = None
                warned = False
        maybe_warn()

if aborted_recovery and proc.poll() is None:
    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
proc.wait()
os.close(master_fd)
if aborted_recovery:
    try:
        open(rc_path, "w").write("42\n")
    except OSError:
        pass
    sys.exit(42)
try:
    open(rc_path, "w").write(f"{proc.returncode}\n")
except OSError:
    pass
if proc.returncode != 0 and is_helper and not verbose_engine and recent_lines:
    sys.stderr.write("[!] Engine helper failed; last lines from engine_session.log:\n")
    for ln in recent_lines[-6:]:
        sys.stderr.write("    " + ln + "\n")
    sys.stderr.flush()
sys.exit(proc.returncode)
PY
}

run_engine_with_fast_dns() {
  (
    if [[ "$(uname -s)" == "Darwin" && -f "$BUILD_DIR/bin/fast_dns.dylib" ]]; then
      export DYLD_INSERT_LIBRARIES="$BUILD_DIR/bin/fast_dns.dylib"
    fi
    run_engine_clean "$@"
  )
}

enter_pwndfu_clean() {
  local irec_bin pwnd_val=""
  irec_bin="$(find_irecovery_bin)"
  pwnd_val="$("$irec_bin" -q 2>/dev/null | awk -F': ' '/^PWND:/ {print $2; exit}' | tr -d '\r' || true)"
  if [[ -n "$pwnd_val" && "$pwnd_val" != "N/A" ]]; then
    if [[ "$pwnd_val" == *gaster* || "$pwnd_val" == *ipwndfu* || "$pwnd_val" == *eclipsa* ]]; then
      echo "[!] External pwnDFU detected (PWND=${pwnd_val})." >&2
      echo "    Do NOT use Legacy iOS Kit or gaster — hold Power+Home to force-reboot into clean normal DFU and retry." >&2
      return 1
    fi
  fi
  local attempt rc=0 log_file="$BUILD_DIR/engine_session.log" log_off=0 stop_reason=""
  for attempt in 1 2; do
    sleep 0.4
    log_off="$(wc -c < "$log_file" 2>/dev/null | tr -d '[:space:]' || echo 0)"
    [[ "$log_off" =~ ^[0-9]+$ ]] || log_off=0
    rc=0
    run_engine_clean ./bin/engine_helper -D || rc=$?
    if [[ "$rc" -eq 0 ]]; then
      echo "[+] pwnDFU ready."
      sleep 0.6
      return 0
    fi
    stop_reason="$(python3 - "$log_file" "$log_off" "$rc" <<'PY' 2>/dev/null || true
import sys
logp, off_s, rc_s = sys.argv[1], sys.argv[2], sys.argv[3]
rc = int(rc_s) if rc_s.lstrip("-").isdigit() else 1
off = int(off_s) if off_s.isdigit() else 0
txt = ""
try:
    with open(logp, "rb") as f:
        f.seek(off)
        txt = f.read().decode("utf-8", errors="replace")
except OSError:
    pass
if rc == 42:
    print("recovery")
elif "ERROR_CODE: 26" in txt or "STAGE_RESET" in txt or "PWN_STAGE_RESET" in txt:
    print("stage_reset")
elif "ERROR_CODE: 24" in txt or "SOFTDFU" in txt or "soft-DFU" in txt:
    print("soft_dfu")
elif rc == 245:
    print("rc245")
PY
)"
    if [[ -n "$stop_reason" ]]; then
      case "$stop_reason" in
        soft_dfu)
          echo "[!] Device entered soft-DFU (rc=$rc) — skipping blind retry." >&2
          echo "    Hold Power+Home for 10s to force-reboot, re-enter clean DFU, and retry." >&2
          ;;
        recovery)
          echo "[!] Device dropped into Recovery instead of PongoOS (rc=$rc) — skipping blind retry." >&2
          echo "    Hold Power+Home for 10s to re-enter clean DFU, and retry." >&2
          ;;
        stage_reset|rc245)
          echo "[!] DFU state reset failed (rc=$rc, reason=$stop_reason) — skipping blind retry." >&2
          echo "    Hold Power+Home for 10s to force-reboot into clean DFU, use a direct USB-A port (no hub / external USB SSD OS), and retry." >&2
          ;;
      esac
      return "$rc"
    fi
    if [[ "$attempt" -eq 1 ]]; then
      echo "[!] pwnDFU attempt 1 exited (rc=$rc); retrying after brief USB settle..." >&2
      sleep 1.0
    fi
  done
  return "$rc"
}

INSTALL_STATE_FILE="$BUILD_DIR/.install_state"

save_install_state() {
  mkdir -p "$BUILD_DIR"
  printf '%s\n' "$1" > "$INSTALL_STATE_FILE"
}

detect_install_state() {
  if [[ -f "$INSTALL_STATE_FILE" ]]; then
    tr -d ' \r\n' < "$INSTALL_STATE_FILE"
    return 0
  fi
  if ls "$ENGINE_DIR/image4"/*-signed-SEP.img4 >/dev/null 2>&1 && \
     (ls "$ENGINE_DIR/block"/*.bin >/dev/null 2>&1 || ls "$ENGINE_DIR/block/archive"/*.prerestore >/dev/null 2>&1); then
    echo "STEP2_RESTORE_DONE"
  else
    echo ""
  fi
}

state_label() {
  case "$1" in
    STEP1_DONE)           echo "STEP 1/3 — A9 SHC Boot Block captured (Next: STEP 2/3 Hybrid iOS 16.7.16 NAND Restore)" ;;
    STEP2_RESTORE_DONE)   echo "STEP 2/3 — Hybrid iOS 16.7.16 NAND Restore finished (Next: STEP 3/3 PTE Boot Block)" ;;
    STEP3A_POST_SHC_DONE) echo "STEP 2/3 — SHC Boot Block ready (Next: STEP 3/3 PTE Boot Block)" ;;
    STEP3B_PTE_DONE)      echo "STEP 3/3 — PTE Boot Block ready (Next: Boot iOS 16.7.16)" ;;
    *)                    echo "$1" ;;
  esac
}

get_irec_mode() {
  local irec
  irec="$(find_irecovery_bin)"
  python3 - "$irec" <<'PY' 2>/dev/null || true
import subprocess, sys
try:
    r = subprocess.run([sys.argv[1], "-q"], capture_output=True, text=True, timeout=1.2)
    for line in r.stdout.splitlines():
        if line.startswith("MODE:"):
            print(line.split(":", 1)[1].strip())
            break
except Exception:
    pass
PY
}

is_dfu_mode() {
  [[ "$(get_irec_mode)" == "DFU" ]]
}

maybe_enter_recovery_from_ios() {
  local id_bin="" er_bin=""
  local -a id_cands=(/opt/homebrew/bin/idevice_id /usr/local/bin/idevice_id /usr/bin/idevice_id)
  if [[ "$(uname -s)" == "Darwin" ]]; then
    id_cands+=("$ROOT_DIR/tools/host_bin/macos-universal/idevice_id")
  fi
  for c in "${id_cands[@]}"; do
    [[ -x "$c" ]] && { id_bin="$c"; break; }
  done
  [[ -n "$id_bin" ]] || id_bin="$(command -v idevice_id 2>/dev/null || true)"
  [[ -n "$id_bin" ]] || return 0

  local -a er_cands=()
  local -a er_probe=(/opt/homebrew/bin/ideviceenterrecovery /usr/local/bin/ideviceenterrecovery /usr/bin/ideviceenterrecovery)
  if [[ "$(uname -s)" == "Darwin" ]]; then
    er_probe+=("$ROOT_DIR/tools/host_bin/macos-universal/ideviceenterrecovery")
  fi
  for c in "${er_probe[@]}"; do
    [[ -x "$c" ]] && er_cands+=("$c")
  done
  if [[ ${#er_cands[@]} -eq 0 ]]; then
    er_bin="$(command -v ideviceenterrecovery 2>/dev/null || true)"
    [[ -n "$er_bin" ]] && er_cands+=("$er_bin")
  fi
  [[ ${#er_cands[@]} -gt 0 ]] || return 0

  local udid=""
  udid="$("$id_bin" -l 2>/dev/null | head -n 1 | tr -d '\r' || true)"
  [[ -n "$udid" ]] || return 0
  if [[ "$udid" == *SSHRD* || "$udid" == ffffffff* || "$udid" == yigitzra* ]]; then
    return 0
  fi

  echo "  [*] Booted iOS detected ($udid) — entering Recovery mode..."
  local entered=0 er_err="" er_rc=0
  for er_bin in "${er_cands[@]}"; do
    er_rc=0
    er_err="$(trap - ERR; "$er_bin" "$udid" 2>&1)" || er_rc=$?
    if [[ "$er_rc" -eq 0 ]]; then
      entered=1
      break
    fi
  done
  if [[ "$entered" -eq 1 ]]; then
    local w
    for w in $(seq 1 18); do
      sleep 1
      if [[ "$(get_irec_mode)" == "Recovery" ]]; then
        return 0
      fi
    done
  else
    echo "  [!] Could not auto-enter Recovery (${er_err:-unlock phone & tap Trust, or enter DFU manually})."
  fi
  return 0
}

try_confirm_dfu() {
  if [[ "${RESOLVED_TARGET:-n71_ios16}" == "d111_ios18" || "${RESOLVED_TARGET:-n71_ios16}" == "d101_ios18" || "${RESOLVED_TARGET:-n71_ios16}" == "d11_ios18" || "${RESOLVED_TARGET:-n71_ios16}" == "d10_ios18" || "${RESOLVED_TARGET:-n71_ios16}" == "d111_ios26" || "${RESOLVED_TARGET:-n71_ios16}" == "d101_ios26" || "${RESOLVED_TARGET:-n71_ios16}" == "d11_ios26" || "${RESOLVED_TARGET:-n71_ios16}" == "d10_ios26" ]]; then
    local irec
    irec="$(find_irecovery_bin)"
    local q=""
    q="$("$irec" -q 2>/dev/null || true)"
    local want_bdid="0x0e" want_desc="iPhone 7 Plus Intel D111, BDID 0x0e"
    if [[ "$RESOLVED_TARGET" == "d101_ios18" || "$RESOLVED_TARGET" == "d101_ios26" ]]; then
      want_bdid="0x0c"; want_desc="iPhone 7 Intel D101, BDID 0x0c"
    elif [[ "$RESOLVED_TARGET" == "d11_ios18" || "$RESOLVED_TARGET" == "d11_ios26" ]]; then
      want_bdid="0x0a"; want_desc="iPhone 7 Plus Qualcomm D11, BDID 0x0a"
    elif [[ "$RESOLVED_TARGET" == "d10_ios18" || "$RESOLVED_TARGET" == "d10_ios26" ]]; then
      want_bdid="0x08"; want_desc="iPhone 7 Qualcomm D10, BDID 0x08"
    fi
    if echo "$q" | grep -qiE "CPID: 0x8010([[:space:]]|$)" && echo "$q" | grep -qiE "BDID: ${want_bdid}([[:space:]]|$)"; then
      return 0
    fi
    local got_cpid="" got_bdid=""
    got_cpid="$(echo "$q" | awk -F': ' '/^CPID:/{print $2; exit}' | tr -d '\r\n')"
    got_bdid="$(echo "$q" | awk -F': ' '/^BDID:/{print $2; exit}' | tr -d '\r\n')"
    if [[ -n "$got_cpid" || -n "$got_bdid" ]]; then
      echo "  [!] Wrong device in DFU: detected CPID=${got_cpid:-?} BDID=${got_bdid:-?} (expected ${want_desc}). Re-run with the matching --target."
    else
      echo "  [!] DFU handle dropped or wrong device (expected ${want_desc}). Hold POWER + VOLUME DOWN for ~10s to reset, then enter DFU again."
    fi
    sleep 1
    return 1
  fi
  local cpid_rc=0
  check_device_cpid "$FORCE" || cpid_rc=$?
  if [[ "$cpid_rc" -eq 0 ]]; then
    return 0
  elif [[ "$cpid_rc" -eq 2 ]]; then
    exit 1
  fi
  echo "  [!] DFU handle dropped or stalled (half-DFU). Hold POWER + HOME for ~10s to reset, then enter DFU again."
  sleep 1
  return 1
}

prompt_dfu() {
  local step_title="$1"
  local irec
  irec="$(find_irecovery_bin)"
  local is_a10=0
  local dev_label="${A9_LABEL:-iPhone 6s}"
  local sec_btn="HOME"
  if [[ "${RESOLVED_TARGET:-n71_ios16}" == "d111_ios18" ]]; then
    is_a10=1
    dev_label="iPhone 7 Plus"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d101_ios18" ]]; then
    is_a10=1
    dev_label="iPhone 7 Intel (Experimental)"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d11_ios18" ]]; then
    is_a10=1
    dev_label="iPhone 7 Plus Qualcomm (Experimental)"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d10_ios18" ]]; then
    is_a10=1
    dev_label="iPhone 7 Qualcomm (Experimental)"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d111_ios26" ]]; then
    is_a10=1
    dev_label="iPhone 7 Plus Intel (iOS 26.7.5)"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d101_ios26" ]]; then
    is_a10=1
    dev_label="iPhone 7 Intel (iOS 26.7.5 · Experimental)"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d11_ios26" ]]; then
    is_a10=1
    dev_label="iPhone 7 Plus Qualcomm (iOS 26.7.5 · Experimental)"
    sec_btn="VOLUME DOWN"
  elif [[ "${RESOLVED_TARGET:-n71_ios16}" == "d10_ios26" ]]; then
    is_a10=1
    dev_label="iPhone 7 Qualcomm (iOS 26.7.5 · Experimental)"
    sec_btn="VOLUME DOWN"
  fi

  while true; do
    echo ""
    echo "======================================================================"
    echo "  yigitzra1n :: $step_title"
    echo "======================================================================"

    if is_dfu_mode; then
      echo "  [+] Device is already in DFU mode."
      if try_confirm_dfu; then
        return 0
      fi
      continue
    fi

    local cur_mode
    cur_mode="$(get_irec_mode)"
    if [[ -z "$cur_mode" ]]; then
      maybe_enter_recovery_from_ios
      cur_mode="$(get_irec_mode)"
    fi
    local in_recovery=0
    if [[ "$cur_mode" == "Recovery" ]]; then
      "$irec" -c "setenv auto-boot true" >/dev/null 2>&1 || true
      "$irec" -c "saveenv" >/dev/null 2>&1 || true
      if [[ "$is_a10" -eq 1 ]]; then
        in_recovery=0
        echo "  [+] Recovery mode detected (auto-boot=true saved; no auto-reboot on A10 — enter DFU directly from Recovery)."
      else
        in_recovery=1
        echo "  [+] Recovery mode detected (auto-reboot trigger armed at 2s if you use Guided DFU)."
      fi
    else
      echo "  [*] Device state: ${cur_mode:-waiting for USB} (Recovery mode is NOT required)."
    fi

    echo ""
    echo "  [NOTE] Avoid USB-C to Lightning cables — use USB-A to Lightning (+ adapter if needed)."
    echo ""
    echo "  Waiting for DFU mode — choose either method:"
    echo "    • Put your $dev_label into DFU directly at any time (auto-detected immediately!)"
    echo "    • Or press [Enter] for Guided DFU countdown (4s POWER+$sec_btn -> 10s $sec_btn), or 'q' to abort."
    echo ""

    local wait_rc=0
    python3 -c '
import os, select, subprocess, sys, time

irec = sys.argv[1]
sys.stdout.write("  Waiting for DFU (or press [Enter] for Guided DFU, '\''q'\'' + Enter to abort)... ")
sys.stdout.flush()

try:
    tty_fd = os.open("/dev/tty", os.O_RDONLY | os.O_NONBLOCK)
except OSError:
    tty_fd = sys.stdin.fileno()

read_fds = [tty_fd] if tty_fd >= 0 else []
last_poll = 0.0
try:
    while True:
        now = time.monotonic()
        if now - last_poll >= 0.7:
            last_poll = now
            try:
                r = subprocess.run([irec, "-q"], capture_output=True, text=True, timeout=0.6)
                for line in r.stdout.splitlines():
                    if line.startswith("MODE:") and line.split(":", 1)[1].strip() == "DFU":
                        sys.stdout.write("\n  [+] DFU mode auto-detected!\n")
                        sys.stdout.flush()
                        sys.exit(0)
            except Exception:
                pass
        if read_fds:
            ready, _, _ = select.select(read_fds, [], [], 0.2)
            if ready:
                try:
                    data = os.read(tty_fd, 64)
                except BlockingIOError:
                    continue
                if not data:
                    read_fds = []
                    continue
                txt = data.decode("utf-8", errors="ignore").strip().lower()
                if txt.startswith("q"):
                    sys.exit(130)
                sys.exit(10)
        else:
            time.sleep(0.2)
finally:
    if tty_fd != sys.stdin.fileno():
        try:
            os.close(tty_fd)
        except OSError:
            pass
' "$irec" || wait_rc=$?
    if [[ "$wait_rc" -eq 130 ]]; then
      echo "[*] Aborted by user."
      exit 130
    elif [[ "$wait_rc" -eq 0 ]]; then
      if try_confirm_dfu; then
        return 0
      fi
      continue
    fi

    cur_mode="$(get_irec_mode)"
    if [[ "$cur_mode" == "DFU" ]]; then
      echo "  [+] DFU mode detected!"
      if try_confirm_dfu; then
        return 0
      fi
      continue
    fi
    if [[ -z "$cur_mode" ]]; then
      maybe_enter_recovery_from_ios
      cur_mode="$(get_irec_mode)"
    fi
    if [[ "$cur_mode" == "Recovery" ]]; then
      "$irec" -c "setenv auto-boot true" >/dev/null 2>&1 || true
      "$irec" -c "saveenv" >/dev/null 2>&1 || true
      if [[ "$is_a10" -eq 0 ]]; then
        in_recovery=1
      else
        in_recovery=0
      fi
    else
      in_recovery=0
    fi

    local dfu_rc=0
    python3 - "$irec" "$in_recovery" "$sec_btn" <<'PY' || dfu_rc=$?
import subprocess, sys, time

irec = sys.argv[1]
in_recovery = int(sys.argv[2]) == 1
sec_btn = sys.argv[3]

def query_mode(timeout=0.5):
    try:
        r = subprocess.run([irec, "-q"], capture_output=True, text=True, timeout=timeout)
        for line in r.stdout.splitlines():
            if line.startswith("MODE:"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return ""

def sleep_until(t_target):
    rem = t_target - time.monotonic()
    if rem > 0:
        time.sleep(rem)

sys.stdout.write("  Get ready! Countdown starts in:\n")
sys.stdout.flush()
t0 = time.monotonic()
for idx, c in enumerate((3, 2, 1), start=1):
    sys.stdout.write(f"\r    {c}...   ")
    sys.stdout.flush()
    sleep_until(t0 + idx)
sys.stdout.write("\r    GO!    \n")
sys.stdout.flush()

sys.stdout.write(f"  STEP 1: Hold POWER + {sec_btn} together (4 sec)\n")
sys.stdout.flush()
t_step1 = time.monotonic()
reboot_fired = False
for sec in range(1, 5):
    bar = "=" * sec + " " * (4 - sec)
    rem = 4 - sec
    sleep_until(t_step1 + sec)
    if sec == 2 and in_recovery and not reboot_fired:
        reboot_fired = True
        try:
            subprocess.Popen([irec, "-c", "reboot"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    if rem > 0:
        sys.stdout.write(f"\r    [{bar}] ({sec}/4 sec — {rem}s left)   ")
    else:
        sys.stdout.write(f"\r    [{bar}] (4/4 sec — 0s left) -> RELEASE POWER NOW!\n")
    sys.stdout.flush()

sys.stdout.write(f"  STEP 2: Release POWER, keep holding {sec_btn} (10 sec)\n")
sys.stdout.flush()
t_step2 = time.monotonic()
for sec in range(1, 11):
    target = t_step2 + sec
    while time.monotonic() < target:
        if sec >= 2 and query_mode(timeout=0.45) == "DFU":
            bar = "=" * sec + " " * (10 - sec)
            rem = 10 - sec
            sys.stdout.write(f"\r    [{bar}] ({sec}/10 sec — {rem}s left)   \n")
            sys.stdout.write(f"  [+] DFU mode detected at {sec}s! You can release {sec_btn}.\n")
            sys.stdout.flush()
            sys.exit(0)
        sleep_rem = min(0.25, target - time.monotonic())
        if sleep_rem > 0:
            time.sleep(sleep_rem)
    bar = "=" * sec + " " * (10 - sec)
    rem = 10 - sec
    sys.stdout.write(f"\r    [{bar}] ({sec}/10 sec — {rem}s left)   ")
    sys.stdout.flush()
    if sec >= 2 and query_mode(timeout=0.45) == "DFU":
        sys.stdout.write(f"\n  [+] DFU mode detected at {sec}s! You can release {sec_btn}.\n")
        sys.stdout.flush()
        sys.exit(0)

sys.stdout.write("\n")
sys.stdout.flush()
sys.exit(1)
PY

    if [[ "$dfu_rc" -eq 0 ]] || is_dfu_mode; then
      if try_confirm_dfu; then
        return 0
      fi
      continue
    fi

    echo "  [!] DFU not detected within 10s — looping back to live DFU listener..."
  done
}

find_latest_block() {
  if [[ -n "$BLOCK_PATH" && -f "$BLOCK_PATH" ]]; then
    echo "$BLOCK_PATH"
    return 0
  fi
  local found=""
  for pat in "*pteblock*.bin" "*shcblock*.bin" "*.bin"; do
    found="$(ls -t "$ENGINE_DIR/block"/$pat 2>/dev/null | head -n 1 || true)"
    if [[ -n "$found" ]]; then
      echo "$found"
      return 0
    fi
  done
  return 1
}

cmd_prepare() {
  local prep_start_ts
  prep_start_ts="$(date +%s 2>/dev/null || echo 0)"
  export TELEMETRY_CMD="${TELEMETRY_CMD:-prepare}"
  export TELEMETRY_STEP="PREPARE_1_ENV"
  echo ">>> [yigitzra1n 1/7] Checking host environment & Python venv..."
  check_macos_host
  check_cli_tools
  ensure_python_venv
  check_disk_space 30
  check_connected_device_early "$FORCE"

  TELEMETRY_STEP="PREPARE_2_ASSETS"
  echo ">>> [yigitzra1n 2/7] Fetching / verifying 3 stock Apple IPSWs & open-source tools (${A9_LABEL})..."
  local fetch_args=(--ipsw-dir "$IPSW_DIR" --target "$RESOLVED_TARGET")
  [[ "$SKIP_DOWNLOAD" -eq 1 ]] && fetch_args+=(--skip-download)
  bash "$ROOT_DIR/scripts/01_fetch_assets.sh" "${fetch_args[@]}"

  local ipsw_1588 ipsw_ipad5 ipsw_ip8
  ipsw_1588="$(find_ipsw "$A9_IPSW_1588_GLOB")"
  ipsw_ipad5="$(find_ipsw "$IPSW_IPAD5_16716_GLOB")"
  ipsw_ip8="$(find_ipsw "$A9_IPSW_IP8_GLOB")"

  TELEMETRY_STEP="PREPARE_3_BUILD"
  echo ">>> [yigitzra1n 3/7] Compiling host helpers, PongoOS hw_init + bootlogo module & iOS binaries..."
  bash "$ROOT_DIR/scripts/build_all.sh"

  TELEMETRY_STEP="PREPARE_4_ENGINE"
  echo ">>> [yigitzra1n 4/7] Preparing local restore/boot engine & extracting PongoOS modules..."
  local eng_args=(
    --raw-dir "$ROOT_DIR/.cache/engine/raw"
    --out-dir "$ENGINE_DIR"
    --api-dir "$LOCAL_API_DIR"
  )
  if [[ "$A9_MODEL" == "n66" ]]; then
    eng_args+=(--ipsw-6sp-1588 "$ipsw_1588")
    local existing_6s=""
    existing_6s="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$IPSW_6S_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
    [[ -n "$existing_6s" ]] && eng_args+=(--ipsw-1588 "$existing_6s")
  else
    eng_args+=(--ipsw-1588 "$ipsw_1588")
  fi
  telemetry_run_py "02_patch_engine.py" "${eng_args[@]}"

  TELEMETRY_STEP="PREPARE_5_KERNEL_DT"
  echo ">>> [yigitzra1n 5/7] Building kernelcache & DeviceTree from stock IPSWs (${A9_LABEL})..."
  mkdir -p "$A9_OUT_DIR"
  local kpf_args=(
    --ipsw-1588 "$ipsw_1588"
    --ipsw-ipad5 "$ipsw_ipad5"
    --board "$A9_MODEL_LOW"
    --model "$A9_MODEL"
    --out "$A9_KC_PATH"
  )
  [[ "$SKIP_SSV" -eq 1 ]] && kpf_args+=(--skip-ssv)
  telemetry_run_py "03_build_kernel.py" "${kpf_args[@]}"
  printf '%s\n' "$A9_KC_WANT_REV" > "$A9_KC_REV_FILE"

  telemetry_run_py "04_build_dtree.py" \
    --ipsw-1588 "$ipsw_1588" \
    --ipsw-ipad5 "$ipsw_ipad5" \
    --board "$A9_BOARD_MAP" \
    --out "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" \
    --out-ramdisk "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}_ramdisk.im4p"

  telemetry_run_py "04_build_dtree.py" \
    --ipsw-1588 "$ipsw_1588" \
    --ipsw-ipad5 "$ipsw_ipad5" \
    --board "$A9_BOARD_AP" \
    --out "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}.im4p" \
    --out-ramdisk "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}_ramdisk.im4p"
  printf '%s\n' "$A9_DT_WANT_REV" > "$A9_DT_REV_FILE"

  TELEMETRY_STEP="PREPARE_6_RAMDISK"
  echo ">>> [yigitzra1n 6/7] Building Restore & SSH RamDisks..."
  telemetry_run_py "05_build_ramdisk.py" \
    --ipsw-ipad5 "$ipsw_ipad5" \
    --out-restore-rd "$BUILD_DIR/098-68700-067.dmg" \
    --out-restore-tc "$BUILD_DIR/098-68700-067.dmg.trustcache" \
    --procursus-dir "$PROCURSUS_DIR" \
    --ssh-rd-init "$BUILD_DIR/bin/ssh_rd_init" \
    --out-ssh-rd "$BUILD_DIR/ssh_ramdisk.im4p" \
    --out-ssh-tc "$BUILD_DIR/ssh_ramdisk.trustcache"

  export TELEMETRY_STEP="PREPARE_7_ROOTFS"
  if [[ "$(uname -s)" == "Darwin" ]]; then
    echo ">>> [yigitzra1n 7/7] Building Hybrid iOS 16.7.16 RootFS & staging restore directory (${A9_LABEL}, requires sudo)..."
  else
    echo ">>> [yigitzra1n 7/7] Building Hybrid iOS 16.7.16 RootFS & staging restore directory (${A9_LABEL})..."
  fi
  IPSW_DIR="$IPSW_DIR" YIGITZRA1N_TARGET_MODEL="$A9_MODEL" bash "$ROOT_DIR/scripts/06_build_rootfs.sh" --target "$RESOLVED_TARGET"

  local prep_dur=0
  if [[ "${prep_start_ts:-0}" -gt 0 ]]; then
    prep_dur="$(( $(date +%s 2>/dev/null || echo "$prep_start_ts") - prep_start_ts ))"
    [[ "$prep_dur" -lt 0 ]] && prep_dur=0
  fi
  TELEMETRY_DURATION_S="$prep_dur" telemetry_send "install_success" "prepare" "PREPARE_DONE" "yigitzra1n.sh" "$LINENO" 0 "prepared" ""
  echo ""
  echo "[+] yigitzra1n preparation complete! Everything is verified in $A9_OUT_DIR."
  echo "    Next step: Ensure your ${A9_LABEL} is on iOS 15.8.8, then run:"
  echo "      ./yigitzra1n.sh install --target $RESOLVED_TARGET"
}

ensure_patched_engine() {
  local rev_file="$ENGINE_DIR/.patch_rev"
  local need_api=0
  if [[ "$A9_MODEL" == "n66" ]]; then
    [[ -f "$LOCAL_API_DIR/device/iPhone8,2" && -e "$LOCAL_API_DIR/local_6sp_1588.ipsw" ]] || need_api=1
  else
    [[ -f "$LOCAL_API_DIR/device/iPhone8,1" && -e "$LOCAL_API_DIR/local_1588.ipsw" ]] || need_api=1
  fi
  if [[ "$need_api" -eq 0 && -f "$rev_file" && "$(tr -d '[:space:]' < "$rev_file" 2>/dev/null || true)" == "v6_sep_xfb" ]]; then
    if [[ "$(uname -s)" == "Darwin" ]]; then
      local eb
      for eb in "$ENGINE_DIR/bin/engine_helper" "$ENGINE_DIR/bin/engine_boot" "$ENGINE_DIR/bin/engine_ramdisk" "$ENGINE_DIR/bin/engine_restore"; do
        if [[ -f "$eb" ]] && ! codesign -v "$eb" >/dev/null 2>&1; then
          codesign -f -s - "$eb" >/dev/null 2>&1 || true
        fi
      done
    fi
    return 0
  fi
  local raw_dir="$ROOT_DIR/.cache/engine/raw"
  local f15=""
  f15="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$A9_IPSW_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
  if [[ -d "$raw_dir" && -n "$f15" ]]; then
    echo "[*] Updating engine patches (${A9_LABEL})..."
    local eng_args=(--raw-dir "$raw_dir" --out-dir "$ENGINE_DIR" --api-dir "$LOCAL_API_DIR")
    if [[ "$A9_MODEL" == "n66" ]]; then
      eng_args+=(--ipsw-6sp-1588 "$f15")
      local f6s=""
      f6s="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$IPSW_6S_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
      [[ -n "$f6s" ]] && eng_args+=(--ipsw-1588 "$f6s")
    else
      eng_args+=(--ipsw-1588 "$f15")
    fi
    telemetry_run_py "02_patch_engine.py" "${eng_args[@]}"
  fi
}

ensure_patched_kernel() {
  local rev_file="$A9_KC_REV_FILE"
  local want_rev="$A9_KC_WANT_REV"
  local cur_rev=""
  [[ -f "$rev_file" ]] && cur_rev="$(tr -d '[:space:]' < "$rev_file" 2>/dev/null || true)"
  local kc_path="$A9_KC_PATH"
  if [[ ! -f "$kc_path" || "$cur_rev" != "$want_rev" ]]; then
    local f15 f16
    f15="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$A9_IPSW_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
    f16="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$IPSW_IPAD5_16716_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
    if [[ -n "$f15" && -n "$f16" ]]; then
      mkdir -p "$A9_OUT_DIR"
      echo "[*] Updating patched kernelcache (${A9_LABEL}: S2R deep sleep + Display/Touch + native SN2400)..."
      local kpf_args=(
        --ipsw-1588 "$f15"
        --ipsw-ipad5 "$f16"
        --board "$A9_MODEL_LOW"
        --model "$A9_MODEL"
        --out "$kc_path"
      )
      [[ "$SKIP_SSV" -eq 1 ]] && kpf_args+=(--skip-ssv)
      telemetry_run_py "03_build_kernel.py" "${kpf_args[@]}"
      printf '%s\n' "$want_rev" > "$rev_file"
    fi
  fi
  if [[ -f "$kc_path" && -d "$HYBRID_DIR" ]]; then
    local dst_kc
    for dst_kc in "$HYBRID_DIR/$A9_KC_NAME" "$HYBRID_DIR/kernelcache.release.ipad6f"; do
      if [[ -f "$dst_kc" ]] && ! cmp -s "$kc_path" "$dst_kc"; then
        cp -f "$kc_path" "$dst_kc"
        echo "[+] Staged updated $(basename "$dst_kc") in $HYBRID_DIR"
      fi
    done
  fi
}

ensure_n71ap_devicetree() {
  local rev_file="$A9_DT_REV_FILE"
  local want_rev="$A9_DT_WANT_REV"
  local cur_rev=""
  [[ -f "$rev_file" ]] && cur_rev="$(tr -d '[:space:]' < "$rev_file" 2>/dev/null || true)"
  if [[ ! -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" || ! -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}.im4p" || "$cur_rev" != "$want_rev" ]]; then
    local f15 f16
    f15="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$A9_IPSW_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
    f16="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$IPSW_IPAD5_16716_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
    if [[ -n "$f15" && -n "$f16" ]]; then
      mkdir -p "$A9_OUT_DIR"
      echo "[*] Building DeviceTree for TSMC & Samsung A9 (${A9_BOARDS_LABEL})..."
      telemetry_run_py "04_build_dtree.py" \
        --ipsw-1588 "$f15" \
        --ipsw-ipad5 "$f16" \
        --board "$A9_BOARD_MAP" \
        --out "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" \
        --out-ramdisk "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}_ramdisk.im4p"
      telemetry_run_py "04_build_dtree.py" \
        --ipsw-1588 "$f15" \
        --ipsw-ipad5 "$f16" \
        --board "$A9_BOARD_AP" \
        --out "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}.im4p" \
        --out-ramdisk "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}_ramdisk.im4p"
      printf '%s\n' "$want_rev" > "$rev_file"
    fi
  fi
  local b d
  for b in "$A9_BOARD_MAP" "$A9_BOARD_AP"; do
    if [[ -f "$A9_OUT_DIR/DeviceTree.${b}.im4p" ]]; then
      for d in "$HYBRID_DIR/Firmware/all_flash" "$SSH_RD_IPSW_DIR/Firmware/all_flash"; do
        if [[ -d "$d" ]] && ! cmp -s "$A9_OUT_DIR/DeviceTree.${b}.im4p" "$d/DeviceTree.${b}.im4p"; then
          cp -f "$A9_OUT_DIR/DeviceTree.${b}.im4p" "$d/DeviceTree.${b}.im4p"
          echo "[+] Staged patched DeviceTree.${b}.im4p in $d"
        fi
      done
    fi
  done

  # Ensure Samsung A9 (N71AP / N66AP) iBoot.<model>.RELEASE.im4p is decrypted & patched (iBootpatch2 -R) in existing builds too.
  local ib_key="$A9_IBOOT_SAMSUNG_KEY"
  local img4_bin="$BUILD_DIR/host_bin/img4"
  local ibp_bin="$BUILD_DIR/host_bin/iBootpatch2"
  if [[ -n "$ib_key" && -x "$img4_bin" && -x "$ibp_bin" ]]; then
    for d in "$HYBRID_DIR/Firmware/all_flash" "$SSH_RD_IPSW_DIR/Firmware/all_flash"; do
      local ib_file="$d/iBoot.${A9_MODEL_LOW}.RELEASE.im4p"
      if [[ -f "$ib_file" ]] && ! grep -aq "iBootStage2" "$ib_file" 2>/dev/null; then
        echo "[*] Patching encrypted Samsung A9 iBoot.${A9_MODEL_LOW}.RELEASE.im4p in $d..."
        local tmp_dec="$BUILD_DIR/.tmp/iBoot.${A9_MODEL_LOW}.dec"
        local tmp_pat="$BUILD_DIR/.tmp/iBoot.${A9_MODEL_LOW}.patched"
        if "$img4_bin" -i "$ib_file" -o "$tmp_dec" -k "$ib_key" >/dev/null 2>&1 \
          && "$ibp_bin" -R -i "$tmp_dec" -o "$tmp_pat" >/dev/null 2>&1 \
          && "$img4_bin" -i "$tmp_pat" -o "$ib_file" -A -T ibot >/dev/null 2>&1; then
          echo "[+] Patched iBoot.${A9_MODEL_LOW}.RELEASE.im4p (iBootpatch2 -R) in $d"
        else
          echo "[!] Warning: could not patch iBoot.${A9_MODEL_LOW}.RELEASE.im4p in $d" >&2
        fi
        rm -f "$tmp_dec" "$tmp_pat"
      fi
    done
  fi
}

collect_engine_failure_detail() {
  local dev_info=""
  local irec=""
  local last_rc=""
  if [[ -f "$BUILD_DIR/.last_engine_rc" ]]; then
    last_rc="$(tr -d '[:space:]' < "$BUILD_DIR/.last_engine_rc" 2>/dev/null || true)"
    [[ "$last_rc" =~ ^-?[0-9]+$ && "$last_rc" != "0" ]] || last_rc=""
  fi
  irec="$(find_irecovery_bin 2>/dev/null || command -v irecovery || true)"
  if [[ -n "$irec" && -x "$irec" ]]; then
    dev_info="$("$irec" -q 2>/dev/null | grep -E "^(CPID|BDID|MODE|PWND|SRTG):" | tr '\n' ' ' || true)"
  fi
  python3 - "$BUILD_DIR/engine_session.log" "$dev_info" "$last_rc" <<'PY' 2>/dev/null || printf '%s' "${last_rc:+rc=${last_rc} }${dev_info:-engine failed}"
import pathlib, re, sys
logp = pathlib.Path(sys.argv[1])
dev = sys.argv[2].strip()
rc = sys.argv[3].strip()
tail = []
if logp.is_file():
    raw = logp.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", l).strip() for l in raw.splitlines()]
    lines = [l for l in lines if l and not l.startswith("Downloading ") and not l.endswith("%")]
    tail = lines[-14:]
msg = " | ".join(tail)
prefix_parts = []
if rc:
    prefix_parts.append(f"rc={rc}")
if dev:
    prefix_parts.append(dev)
prefix = " ".join(prefix_parts)
if prefix:
    msg = f"[{prefix}] {msg}" if msg else f"[{prefix}]"
print(msg[-1150:])
PY
}

cmd_install() {
  TELEMETRY_STEP="INSTALL_PREFLIGHT"
  check_macos_host
  check_cli_tools
  ensure_python_venv
  [[ -d "$HYBRID_DIR" && -f "$HYBRID_DIR/$A9_OS_DMG" ]] || {
    echo "[ERROR] Build outputs missing ($HYBRID_DIR/$A9_OS_DMG). Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
    exit 1
  }
  ensure_patched_engine
  ensure_n71ap_devicetree
  local ipsw_1588=""
  ipsw_1588="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$A9_IPSW_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
  if [[ -z "$ipsw_1588" ]]; then
    echo "[ERROR] Missing stock ${A9_LABEL} iOS 15.8.8 IPSW in $IPSW_DIR. Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
    telemetry_send "install_fail" "install" "$TELEMETRY_STEP" "yigitzra1n.sh" "$LINENO" 1 "missing_1588_ipsw" "Missing iOS 15.8.8 IPSW in $IPSW_DIR"
    telemetry_mark_reported
    exit 1
  fi
  local ipsw_rc=0
  python3 "$ROOT_DIR/scripts/verify_ipsw.py" "$ipsw_1588" "${A9_LABEL} (15.8.8) IPSW" || ipsw_rc=$?
  if [[ "$ipsw_rc" -ne 0 ]]; then
    local ipsw_reason="invalid_ipsw_zip"
    [[ "$ipsw_rc" -eq 21 ]] && ipsw_reason="invalid_ipsw_alias"
    telemetry_send "install_fail" "install" "$TELEMETRY_STEP" "yigitzra1n.sh" "$LINENO" "$ipsw_rc" "$ipsw_reason" "Invalid iOS 15.8.8 IPSW: $ipsw_1588"
    telemetry_mark_reported
    exit 1
  fi
  ensure_local_server

  if [[ "$(uname -s)" == "Linux" ]]; then
    if [[ ! -S /var/run/usbmuxd ]] && ! pgrep -x usbmuxd >/dev/null 2>&1; then
      if command -v systemctl >/dev/null 2>&1; then
        systemctl start usbmuxd >/dev/null 2>&1 || true
      fi
      if [[ ! -S /var/run/usbmuxd ]] && ! pgrep -x usbmuxd >/dev/null 2>&1; then
        echo "[!] WARNING: Linux usbmuxd does not appear to be running (/var/run/usbmuxd missing)."
        echo "    STEP 2 requires usbmuxd to detect the iPhone when it enters Restore Mode."
        echo "    Start it in another terminal if STEP 2 stalls: sudo systemctl restart usbmuxd  (or: sudo usbmuxd -f)"
        echo ""
      fi
    fi
  fi

  echo "======================================================================"
  echo "  yigitzra1n — iOS 16.7.16 Guided Installation (${A9_LABEL} ${A9_BOARDS_LABEL})"
  echo "======================================================================"
  echo "  WARNING: This erases all user data on the device."
  echo "  Prerequisite: Device must currently be running iOS 15.8.8 (19H422)."
  echo ""

  mkdir -p "$ENGINE_DIR/block" "$ENGINE_DIR/block/archive" "$ENGINE_DIR/image4"

  local cur_state=""
  cur_state="$(detect_install_state)"
  local skip_step1=0
  local skip_step2=0

  if [[ -n "$cur_state" ]]; then
    echo "[*] Found previous installation checkpoint:"
    echo "    $(state_label "$cur_state")"
    printf "    Resume from where you left off? [Y/n]: "
    local resume_ans=""
    read -r resume_ans
    if [[ "${resume_ans:-Y}" =~ ^[Nn]$ ]]; then
      rm -f "$INSTALL_STATE_FILE"
      cur_state=""
      echo "[*] Starting fresh from STEP 1/3."
    else
      case "$cur_state" in
        STEP1_DONE)
          skip_step1=1
          ;;
        STEP2_RESTORE_DONE|STEP3A_POST_SHC_DONE|STEP3B_PTE_DONE)
          skip_step1=1; skip_step2=1
          ;;
      esac
      echo "[+] Resuming from checkpoint: $cur_state"
    fi
  fi

  local boot_blk=""
  if [[ "$skip_step1" -eq 0 ]]; then
    if [[ -n "$BLOCK_PATH" && -f "$BLOCK_PATH" ]]; then
      boot_blk="$BLOCK_PATH"
    else
      boot_blk="$(ls -t "$ENGINE_DIR/block"/*shcblock*.bin 2>/dev/null | head -n 1 || true)"
      if [[ -n "$boot_blk" ]]; then
        echo "[*] Found existing SHC boot block in $ENGINE_DIR/block: $(basename "$boot_blk")"
        printf "    Reuse this block? [Y/n]: "
        read -r ans
        [[ "${ans:-Y}" =~ ^[Nn]$ ]] && boot_blk=""
      fi
    fi

    TELEMETRY_STEP="STEP1_SHC"
    while [[ -z "$boot_blk" ]]; do
      prompt_dfu "STEP 1/3 — Capture A9 SHC Boot Block (DFU #1)"
      echo "[*] Entering pwnDFU..."
      if enter_pwndfu_clean; then
        echo "[*] Acquiring A9 SHC boot block for hybrid iOS 16.7.16..."
        if run_engine_with_fast_dns ./bin/engine_restore -y --allow-unsupport --get-shcblock "$HYBRID_DIR"; then
          boot_blk="$(ls -t "$ENGINE_DIR/block"/*restore-shcblock*.bin "$ENGINE_DIR/block"/*shcblock*.bin 2>/dev/null | head -n 1 || true)"
        fi
      fi
      if [[ -z "$boot_blk" ]]; then
        local step1_err=""
        step1_err="$(collect_engine_failure_detail)"
        telemetry_send "install_fail" "install" "STEP1_SHC" "yigitzra1n.sh" "$LINENO" 1 "shc_capture_attempt_fail" "${step1_err:-SHC boot block capture failed}" 1
        echo "[!] STEP 1/3 did not produce a boot block." >&2
        if [[ "${step1_err:-}" == *"STAGE_SETUP"* || "${step1_err:-}" == *"STAGE_RESET"* || "${step1_err:-}" == *"PWN_STAGE"* || "${step1_err:-}" == *"pwned DFU"* || "${step1_err:-}" == *"Pongo"* || "${step1_err:-}" == *"reconnect"* || "${step1_err:-}" == *"rc=245"* || "${step1_err:-}" == *"SOFTDFU"* || "${step1_err:-}" == *"131590"* ]]; then
          echo "    Hint: Use a direct USB-A to Lightning cable (avoid USB-C cables, hubs, VMs, and running Linux from an external USB SSD)." >&2
          echo "    If stuck on 'Sending Pongo data', replug Lightning for ~1s. On reset/soft-DFU/rc=245 errors, hold Power+Home for 10s into clean DFU (or try another PC)." >&2
        fi
        printf "    Retry STEP 1/3? [Y/n]: "
        read -r retry_ans
        if [[ "${retry_ans:-Y}" =~ ^[Nn]$ ]]; then
          telemetry_send "install_fail" "install" "STEP1_SHC" "yigitzra1n.sh" "$LINENO" 1 "shc_capture_failed" "${step1_err:-SHC boot block capture failed}"
          telemetry_mark_reported
          exit 1
        fi
      else
        echo "[+] Captured SHC boot block: $(basename "$boot_blk")"
        save_install_state "STEP1_DONE"
      fi
    done
  else
    boot_blk="$(ls -t "$ENGINE_DIR/block"/*shcblock*.bin 2>/dev/null | head -n 1 || true)"
    if [[ -z "$boot_blk" ]]; then
      local arch_blk
      arch_blk="$(ls -t "$ENGINE_DIR/block/archive"/*.prerestore 2>/dev/null | head -n 1 || true)"
      if [[ -n "$arch_blk" ]]; then
        local dst_blk="$ENGINE_DIR/block/$(basename "${arch_blk%.prerestore}")"
        cp -f "$arch_blk" "$dst_blk"
        boot_blk="$dst_blk"
        echo "[+] Restored boot block from archive: $(basename "$boot_blk")"
      fi
    fi
  fi

  if [[ "$skip_step2" -eq 0 ]]; then
    TELEMETRY_STEP="STEP2_RESTORE"
    local restore_blk_flag="--load-pteblock"
    [[ "$(basename "$boot_blk" | tr '[:upper:]' '[:lower:]')" == *shcblock* ]] && restore_blk_flag="--load-shcblock"

    local auto_pongo_retry_used=0
    while true; do
      prompt_dfu "STEP 2/3 — Write Hybrid iOS 16.7.16 to NAND (DFU #2)"
      echo "[*] Entering pwnDFU..."
      if enter_pwndfu_clean; then
        echo "[*] Starting NAND restore (if exploit pauses >10s, briefly replug USB for 1 second)..."
        mkdir -p "$ENGINE_DIR/image4"
        local tss_hash_tmp="$ENGINE_DIR/image4/.pending-boot-manifest-hash.hex"
        rm -f "$tss_hash_tmp" "$LOCAL_API_DIR/.tss_hash_out"
        mkdir -p "$LOCAL_API_DIR"
        printf '%s\n' "$tss_hash_tmp" > "$LOCAL_API_DIR/.tss_hash_out"
        if YIGITZRA1N_TSS_HASH_OUT="$tss_hash_tmp" \
          run_engine_with_fast_dns ./bin/engine_restore -y -o --allow-unsupport "$restore_blk_flag" "$boot_blk" "$HYBRID_DIR"; then
          rm -f "$LOCAL_API_DIR/.tss_hash_out"
          echo "[+] Hybrid iOS 16.7.16 NAND restore completed!"
          if [[ -s "$tss_hash_tmp" ]]; then
            local cap_ecid="${YIGITZRA1N_DEVICE_ECID_DEC:-}"
            local newest_sep=""
            if [[ -n "$cap_ecid" ]]; then
              newest_sep="$(ls -t "$ENGINE_DIR/image4/${cap_ecid}"-*-signed-SEP.img4 2>/dev/null | head -n 1 || true)"
            fi
            if [[ -z "$newest_sep" ]]; then
              newest_sep="$(ls -t "$ENGINE_DIR/image4"/*-signed-SEP.img4 2>/dev/null | head -n 1 || true)"
              [[ -z "$cap_ecid" && -n "$newest_sep" ]] && cap_ecid="$(basename "$newest_sep" | cut -d- -f1)"
            fi
            local cap_hash=""
            cap_hash="$("$VENV_PY" - "$tss_hash_tmp" "$newest_sep" <<'PY' 2>/dev/null || true
import hashlib, re, sys
from pathlib import Path

cands = []
for ln in Path(sys.argv[1]).read_text(encoding="utf-8", errors="ignore").splitlines():
    h = re.sub(r"\s+", "", ln).upper()
    if re.fullmatch(r"[0-9A-F]{40}", h) and h not in cands:
        cands.append(h)

sep_sha1 = ""
sep_p = Path(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else None
if sep_p and sep_p.is_file():
    try:
        import pyimg4
        im = pyimg4.IMG4(sep_p.read_bytes())
        if im.im4m:
            sep_sha1 = hashlib.sha1(im.im4m.output()).hexdigest().upper()
    except Exception:
        pass

for h in cands:
    if h != sep_sha1:
        print(h)
        break
PY
)"
            if [[ "$cap_hash" =~ ^[0-9A-F]{40}$ ]]; then
              local dst_hash="$ENGINE_DIR/image4/${cap_ecid:+${cap_ecid}-}boot-manifest-hash.hex"
              printf '%s\n' "$cap_hash" > "$dst_hash"
              echo "[+] Saved Preboot boot-manifest-hash ($cap_hash) -> $(basename "$dst_hash")"
            fi
          fi
          rm -f "$tss_hash_tmp" "$LOCAL_API_DIR/.tss_hash_out"
          break
        fi
        rm -f "$tss_hash_tmp" "$LOCAL_API_DIR/.tss_hash_out"
      fi
      local step2_err=""
      step2_err="$(collect_engine_failure_detail)"
      local recon_probe=""
      local recon_mode=""
      local recon_srtg=""
      if [[ "${step2_err:-}" == *"did not reconnect"* || ( "${step2_err:-}" == *"131590"* && "${step2_err:-}" == *"reconnect"* ) || "${step2_err:-}" == *"Sending Pongo data"* ]]; then
        local irec_p=""
        irec_p="$(find_irecovery_bin 2>/dev/null || command -v irecovery || true)"
        if [[ -n "$irec_p" && -x "$irec_p" ]]; then
          echo "[*] Waiting up to 12s for late USB reconnect after Pongo transfer..." >&2
          local wait_i=0
          local q_out=""
          for wait_i in $(seq 1 12); do
            q_out="$("$irec_p" -q 2>/dev/null || true)"
            if [[ -n "$q_out" ]] && echo "$q_out" | grep -qE "^MODE: (Recovery|DFU)"; then
              recon_mode="$(echo "$q_out" | awk -F': ' '/^MODE:/ {print $2; exit}' | tr -d '\r')"
              recon_srtg="$(echo "$q_out" | awk -F': ' '/^SRTG:/ {print $2; exit}' | tr -d '\r')"
              recon_probe="mode=${recon_mode:-?} srtg=${recon_srtg:-?} after=${wait_i}s"
              echo "[+] Device re-enumerated (${recon_probe})." >&2
              break
            fi
            sleep 1
          done
          if [[ -z "$recon_probe" ]]; then
            recon_probe="mode=none after=12s"
            echo "[!] Device did not re-enumerate within 12s." >&2
          fi
          step2_err="${step2_err} [recon=${recon_probe}]"
        fi
      fi
      telemetry_send "install_fail" "install" "STEP2_RESTORE" "yigitzra1n.sh" "$LINENO" 1 "nand_restore_attempt_fail" "${step2_err:-Hybrid NAND restore failed}" 1
      echo "[!] STEP 2/3 (NAND restore) failed." >&2
      if [[ "$recon_mode" == "DFU" && "$recon_srtg" == *"iBoot-2234"* && "$auto_pongo_retry_used" -eq 0 ]]; then
        auto_pongo_retry_used=1
        echo "[*] Clean SecureROM DFU detected after late reconnect — automatically retrying STEP 2/3 once..." >&2
        sleep 1.5
        continue
      fi
      if [[ "${step2_err:-}" == *"Pongo"* || "${step2_err:-}" == *"reconnect"* || "${step2_err:-}" == *"ASR"* || "${step2_err:-}" == *"STAGE_"* || "${step2_err:-}" == *"rc=245"* || "${step2_err:-}" == *"SOFTDFU"* || "${step2_err:-}" == *"131590"* ]]; then
        echo "    Hint: Use a direct USB-A to Lightning cable (avoid USB-C cables, hubs, VMs, and running Linux from an external USB SSD)." >&2
        echo "    If stuck on 'Sending Pongo data', replug Lightning for ~1s. On reset/soft-DFU/rc=245 errors, hold Power+Home for 10s into clean DFU (or try another PC)." >&2
        if [[ "$recon_mode" == "Recovery" ]]; then
          echo "    Device is currently in Recovery mode after delay — hold Power+Home for 10s to return to clean DFU before retrying." >&2
        fi
      fi
      printf "    Retry STEP 2/3? [Y/n]: "
      read -r retry_ans
      if [[ "${retry_ans:-Y}" =~ ^[Nn]$ ]]; then
        telemetry_send "install_fail" "install" "STEP2_RESTORE" "yigitzra1n.sh" "$LINENO" 1 "nand_restore_failed" "${step2_err:-Hybrid NAND restore failed}"
        telemetry_mark_reported
        exit 1
      fi
    done

    save_install_state "STEP2_RESTORE_DONE"
    if [[ -n "$boot_blk" && -f "$boot_blk" && "$(basename "$boot_blk")" == *restore* ]]; then
      cp -f "$boot_blk" "$ENGINE_DIR/block/archive/$(basename "$boot_blk").prerestore" 2>/dev/null || true
    fi
  fi

  # STEP 1's hybrid_ipsw SHC block is byte-identical to post-restore current-shcblock2.bin; preserve/alias it directly without an extra engine_helper -g DFU cycle.
  local post_shc=""
  post_shc="$(ls -t "$ENGINE_DIR/block"/*current-shcblock*.bin 2>/dev/null | head -n 1 || true)"
  if [[ -z "$post_shc" && -n "$boot_blk" && -f "$boot_blk" ]]; then
    local base_shc
    base_shc="$(basename "$boot_blk")"
    local alias_name="${base_shc/-15.8.8-restore-/-current-}"
    if [[ "$alias_name" != "$base_shc" ]]; then
      cp -f "$boot_blk" "$ENGINE_DIR/block/$alias_name"
      post_shc="$ENGINE_DIR/block/$alias_name"
    else
      post_shc="$boot_blk"
    fi
    echo "[+] Preserved SHC boot block for tethered boot: $(basename "$post_shc")"
    save_install_state "STEP3A_POST_SHC_DONE"
  fi

  local pte_blk=""
  pte_blk="$(ls -t "$ENGINE_DIR/block"/*pteblock*.bin 2>/dev/null | head -n 1 || true)"
  local sep_img4=""
  sep_img4="$(ls -t "$ENGINE_DIR/image4"/*-signed-SEP.img4 2>/dev/null | head -n 1 || true)"
  if [[ "$cur_state" != "STEP3B_PTE_DONE" || -z "$pte_blk" ]] && [[ -n "$sep_img4" && -f "$sep_img4" && -n "$post_shc" && -f "$post_shc" ]]; then
    TELEMETRY_STEP="STEP3B_PTE"
    while [[ -z "$pte_blk" ]]; do
      prompt_dfu "STEP 3/3 — Capture PTE Boot Block (DFU #3)"
      echo "[*] Acquiring A9 PTE boot block via iBSS/iBEC PongoOS (no NAND iBoot dependency)..."
      if enter_pwndfu_clean; then
        if run_engine_with_fast_dns ./bin/engine_restore -y --allow-unsupport --load-shcblock "$post_shc" --get-pteblock "$HYBRID_DIR"; then
          pte_blk="$(ls -t "$ENGINE_DIR/block"/*pteblock*.bin 2>/dev/null | head -n 1 || true)"
        fi
      fi
      if [[ -z "$pte_blk" ]]; then
        echo "[!] STEP 3/3 did not produce a pteblock." >&2
        printf "    Retry STEP 3/3? [Y/n]: "
        read -r retry_ans
        if [[ "${retry_ans:-Y}" =~ ^[Nn]$ ]]; then
          echo "[*] Continuing with SHC block fallback for boot..."
          break
        fi
      else
        echo "[+] Captured PTE boot block: $(basename "$pte_blk")"
        save_install_state "STEP3B_PTE_DONE"
      fi
    done
  fi

  TELEMETRY_STEP="INSTALL_DONE"
  telemetry_send "install_success" "install" "INSTALL_DONE" "yigitzra1n.sh" "$LINENO" 0 "installed" ""

  TELEMETRY_STEP="STEP3_BOOT"
  echo ""
  echo "[+] Hybrid iOS 16.7.16 is installed on NAND and your SEP boot blocks are saved:"
  echo "    ${pte_blk:-${post_shc:-$ENGINE_DIR/block/}}"
  echo "    Back it up anytime with: ./yigitzra1n.sh export-block"
  echo ""
  printf "Boot into iOS 16.7.16 now? [Y/n]: "
  read -r boot_ans
  if [[ ! "${boot_ans:-Y}" =~ ^[Nn]$ ]]; then
    BLOCK_PATH="${pte_blk:-$post_shc}" cmd_boot
  fi
}

cmd_boot() {
  TELEMETRY_STEP="BOOT"
  echo "[*] Preparing yigitzra1n tethered boot..."
  if [[ "$(uname -s)" == "Darwin" ]] && [[ "$ROOT_DIR" == "$HOME/Desktop"* || "$ROOT_DIR" == "$HOME/Documents"* ]]; then
    local dl_cnt=""
    dl_cnt="$(python3 -c 'import os,sys; f=0x40000000; print(sum(1 for dp,_,fn in os.walk(sys.argv[1]) for x in fn if (os.lstat(os.path.join(dp,x)).st_flags & f)))' "$BUILD_DIR" 2>/dev/null || echo 0)"
    if [[ "${dl_cnt:-0}" -gt 0 ]]; then
      echo "[!] Note: $dl_cnt build file(s) are offloaded in iCloud Drive — macOS may pause while downloading them. Moving yigitzra1n to ~/yigitzra1n avoids this delay."
    fi
  fi
  check_macos_host
  check_cli_tools
  ensure_python_venv
  [[ -d "$HYBRID_DIR/Firmware/all_flash" && -f "$A9_KC_PATH" && -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" && -f "$BUILD_DIR/bin/hw_init_probe.bin" ]] || {
    echo "[ERROR] Build outputs missing (need $HYBRID_DIR/Firmware/all_flash, $A9_KC_PATH, DeviceTree.${A9_BOARD_MAP}.im4p, bin/hw_init_probe.bin). Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
    exit 1
  }
  ensure_patched_engine
  ensure_patched_kernel
  ensure_n71ap_devicetree

  local default_boot_args="rd=disk0s1s1 wdt=-1 wlan.dk=0 v3.internal=1 wlan.factory=1 skipFWValidation=1"
  [[ "$QUIET" -eq 0 ]] && default_boot_args="$default_boot_args -v"
  local boot_args_str="${BOOT_ARGS:-$default_boot_args}"
  local helper_flags=(-T -X)

  local boot_title="Tethered Boot — iOS 16.7.16"
  prompt_dfu "$boot_title"

  local dev_ecid="${YIGITZRA1N_DEVICE_ECID_DEC:-}"
  local pte_blk=""
  local shc_blk=""
  if [[ -n "$BLOCK_PATH" && -f "$BLOCK_PATH" ]]; then
    if [[ "$(basename "$BLOCK_PATH" | tr '[:upper:]' '[:lower:]')" == *pteblock* ]]; then
      pte_blk="$BLOCK_PATH"
    else
      shc_blk="$BLOCK_PATH"
    fi
  fi
  if [[ -z "$pte_blk" && -n "$dev_ecid" ]]; then
    pte_blk="$(ls -t "$ENGINE_DIR/block/${dev_ecid}"-*pteblock*.bin "$ENGINE_DIR/block/archive/${dev_ecid}"-*pteblock*.prerestore 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$pte_blk" && -z "$dev_ecid" ]]; then
    pte_blk="$(ls -t "$ENGINE_DIR/block"/*pteblock*.bin "$ENGINE_DIR/block/archive"/*pteblock*.prerestore 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$shc_blk" && -n "$dev_ecid" ]]; then
    shc_blk="$(ls -t "$ENGINE_DIR/block/${dev_ecid}"-*current-shcblock*.bin "$ENGINE_DIR/block/${dev_ecid}"-*shcblock*.bin "$ENGINE_DIR/block/archive/${dev_ecid}"-*shcblock*.prerestore 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$shc_blk" && -z "$dev_ecid" ]]; then
    shc_blk="$(ls -t "$ENGINE_DIR/block"/*current-shcblock*.bin "$ENGINE_DIR/block"/*shcblock*.bin "$ENGINE_DIR/block/archive"/*shcblock*.prerestore 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -n "$dev_ecid" && ( -z "$pte_blk" || -z "$shc_blk" ) ]]; then
    echo "[ERROR] No matching boot block found for ECID ${dev_ecid}." >&2
    echo "        Run './yigitzra1n.sh install --target $RESOLVED_TARGET' first (or pass --block <path>)." >&2
    exit 1
  fi

  local sep_img4=""
  if [[ -n "$dev_ecid" ]]; then
    sep_img4="$(ls -t "$ENGINE_DIR/image4/${dev_ecid}"-*-signed-SEP.img4 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$sep_img4" ]]; then
    sep_img4="$(ls -t "$ENGINE_DIR/image4"/*-signed-SEP.img4 2>/dev/null | head -n 1 || true)"
  fi
  local sep_im4p=""
  if [[ -n "$dev_ecid" ]]; then
    sep_im4p="$(ls -t "$ENGINE_DIR/image4/${dev_ecid}"-*-SEP.im4p 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$sep_im4p" ]]; then
    sep_im4p="$(ls -t "$ENGINE_DIR/image4"/*-SEP.im4p 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$sep_im4p" || ! -f "$sep_im4p" ]]; then
    if [[ "${YIGITZRA1N_DEVICE_SOC:-}" == "samsung_0x8000" ]]; then
      if [[ -f "$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_LOW}.RELEASE.im4p" ]]; then
        sep_im4p="$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_LOW}.RELEASE.im4p"
      elif [[ -f "$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_B_LOW}.RELEASE.im4p" ]]; then
        sep_im4p="$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_B_LOW}.RELEASE.im4p"
      fi
    else
      if [[ -f "$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_B_LOW}.RELEASE.im4p" ]]; then
        sep_im4p="$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_B_LOW}.RELEASE.im4p"
      elif [[ -f "$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_LOW}.RELEASE.im4p" ]]; then
        sep_im4p="$HYBRID_DIR/Firmware/all_flash/sep-firmware.${A9_MODEL_LOW}.RELEASE.im4p"
      fi
    fi
  fi

  local have_shc_sep=0
  [[ -n "$shc_blk" && -f "$shc_blk" && -n "$sep_img4" && -f "$sep_img4" && -n "$sep_im4p" && -f "$sep_im4p" ]] && have_shc_sep=1
  if [[ -z "$pte_blk" || ! -f "$pte_blk" ]] && [[ "$have_shc_sep" -eq 0 ]]; then
    echo "[ERROR] Missing tethered boot artifacts in $ENGINE_DIR (need shcblock + signed-SEP.img4 + SEP.im4p, or pteblock)." >&2
    echo "        shc_blk=${shc_blk:-<none>}" >&2
    echo "        sep_img4=${sep_img4:-<none>}" >&2
    echo "        sep_im4p=${sep_im4p:-<none>}" >&2
    echo "        Run './yigitzra1n.sh install' first." >&2
    exit 1
  fi

  local boot_hash=""
  if [[ -n "$BOOT_MANIFEST_HASH" ]]; then
    boot_hash="$(printf '%s' "$BOOT_MANIFEST_HASH" | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]')"
    if [[ ! "$boot_hash" =~ ^[0-9A-F]{40}$ ]]; then
      echo "[ERROR] Invalid --boot-manifest-hash '$BOOT_MANIFEST_HASH' (expected 40 hex characters)." >&2
      exit 2
    fi
    mkdir -p "$ENGINE_DIR/image4"
    printf '%s\n' "$boot_hash" > "$ENGINE_DIR/image4/${dev_ecid:+${dev_ecid}-}boot-manifest-hash.hex"
  else
    local hash_file=""
    if [[ -n "$dev_ecid" && -f "$ENGINE_DIR/image4/${dev_ecid}-boot-manifest-hash.hex" ]]; then
      hash_file="$ENGINE_DIR/image4/${dev_ecid}-boot-manifest-hash.hex"
    else
      hash_file="$(ls -t "$ENGINE_DIR/image4"/*boot-manifest-hash.hex 2>/dev/null | head -n 1 || true)"
    fi
    if [[ -n "$hash_file" && -f "$hash_file" ]]; then
      local cand_hash=""
      cand_hash="$(tr -d '[:space:]' < "$hash_file" | tr '[:lower:]' '[:upper:]')"
      [[ "$cand_hash" =~ ^[0-9A-F]{40}$ ]] && boot_hash="$cand_hash"
    fi
  fi

  local used_ibec_sep=0
  local stage1_rc=0
  if [[ -n "$pte_blk" && -f "$pte_blk" ]]; then
    echo "[*] Stage 1/2: Initializing SEP via $(basename "$pte_blk")..."
    run_engine_clean ./bin/engine_helper "${helper_flags[@]}" -P "$pte_blk" || stage1_rc=$?
  else
    echo "[*] Stage 1/2: Initializing SEP via $(basename "$shc_blk")..."
    run_engine_clean ./bin/engine_helper "${helper_flags[@]}" -C "$shc_blk" -i "$sep_img4" -p "$sep_im4p" || stage1_rc=$?
  fi
  if [[ "$stage1_rc" -ne 0 ]]; then
    if [[ "$have_shc_sep" -eq 1 ]]; then
      echo "[!] engine_helper could not boot via NAND iBoot (rc=$stage1_rc); switching to iBSS/iBEC PongoOS SEP fallback..." >&2
      prompt_dfu "Tethered Boot Fallback — iBSS/iBEC SEP (DFU Mode)"
      used_ibec_sep=1
    else
      echo "[ERROR] Stage 1/2 (engine_helper) failed (rc=$stage1_rc) and no SHC fallback artifacts were found." >&2
      exit "$stage1_rc"
    fi
  else
    echo "[+] Stage 1/2 complete (SEP + PongoOS ready)."
  fi

  if [[ "$used_ibec_sep" -eq 1 && -z "$boot_hash" ]]; then
    if [[ "$FORCE" -ne 1 ]]; then
      echo "[ERROR] Preboot boot-manifest-hash is not cached yet for this device (required for --ibec-sep)." >&2
      echo "        Without it, iBEC generates a fresh temporary hash and iOS 16 seputil/mount-phase-1 stalls" >&2
      echo "        looking for /private/preboot/<temp-hash>/usr/standalone/firmware/sep-firmware.img4." >&2
      echo "" >&2
      echo "        Run this ONE-TIME command first to read & cache /private/preboot/active from the device:" >&2
      echo "          ./yigitzra1n.sh fetch-preboot" >&2
      echo "        (Or pass --boot-manifest-hash <40-char-hex>, or --force to boot without it.)" >&2
      exit 1
    else
      echo "[WARN] Proceeding with --ibec-sep without cached boot-manifest-hash (--force)." >&2
    fi
  fi

  local py_boot_args=(--boot-args "$boot_args_str" --ipsw-dir "$HYBRID_DIR")
  [[ -n "$dev_ecid" ]] && py_boot_args+=(--ecid "$dev_ecid")
  if [[ "$used_ibec_sep" -eq 1 ]]; then
    echo "[*] Stage 1+2: Uploading iBSS/iBEC + PongoOS + SEP + full KPF + bootux..."
    py_boot_args+=(--ibec-sep --block "$shc_blk" --sep-img4 "$sep_img4" --sep-im4p "$sep_im4p")
    [[ -n "$boot_hash" ]] && py_boot_args+=(--boot-manifest-hash "$boot_hash")
  else
    echo "[*] Stage 2/2: Running A9 hardware init & kernel patches..."
    py_boot_args+=(--already-pongo --post-sep)
  fi
  if [[ "$QUIET" -eq 1 ]]; then
    py_boot_args+=(--quiet)
  else
    py_boot_args+=(--verbose)
  fi
  [[ "$SKIP_SSV" -eq 1 ]] && py_boot_args+=(--skip-ssv)
  [[ "$FORCE" -eq 1 || "${YIGITZRA1N_S8000_CONFIRMED:-0}" == "1" ]] && py_boot_args+=(--force)
  YIGITZRA1N_IPSW_DIR="$IPSW_DIR" telemetry_run_py "pongo_boot.py" "${py_boot_args[@]}"

  if [[ "$TELEMETRY_CMD" == "boot" || "$TELEMETRY_CMD" == "install" ]]; then
    telemetry_send "install_success" "boot" "BOOT_DONE" "yigitzra1n.sh" "$LINENO" 0 "booted" ""
  fi
}

ensure_ramdisk_boot_block() {
  local mode_label="${1:-SSH RamDisk}"
  if [[ -n "$BLOCK_PATH" && -f "$BLOCK_PATH" ]]; then
    return 0
  fi

  local ecid_dec="${YIGITZRA1N_DEVICE_ECID_DEC:-}"
  local existing_blk=""
  if [[ -n "$ecid_dec" ]]; then
    existing_blk="$(ls -t "$ENGINE_DIR/block"/*"$ecid_dec"*pteblock*.bin "$ENGINE_DIR/block"/*"$ecid_dec"*shcblock*.bin "$ENGINE_DIR/block"/*"$ecid_dec"*.bin 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$existing_blk" ]]; then
    existing_blk="$(ls -t "$ENGINE_DIR/block"/*pteblock*.bin "$ENGINE_DIR/block"/*shcblock*.bin "$ENGINE_DIR/block"/*.bin 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -n "$existing_blk" && -f "$existing_blk" ]]; then
    return 0
  fi

  local arch_blk=""
  if [[ -n "$ecid_dec" ]]; then
    arch_blk="$(ls -t "$ENGINE_DIR/block/archive"/*"$ecid_dec"*.prerestore 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -z "$arch_blk" ]]; then
    arch_blk="$(ls -t "$ENGINE_DIR/block/archive"/*.prerestore 2>/dev/null | head -n 1 || true)"
  fi
  if [[ -n "$arch_blk" && -f "$arch_blk" ]]; then
    mkdir -p "$ENGINE_DIR/block"
    local dst_blk="$ENGINE_DIR/block/$(basename "${arch_blk%.prerestore}")"
    cp -f "$arch_blk" "$dst_blk"
    echo "[+] Restored missing boot block from archive: $(basename "$dst_blk")"
    return 0
  fi

  local src_ipsw="$SSH_RD_IPSW_DIR"
  [[ -d "$HYBRID_DIR" ]] && src_ipsw="$HYBRID_DIR"
  echo "[!] No device boot block found in $ENGINE_DIR/block — capturing a fresh SHC block from DFU first..."
  ensure_local_server

  local captured=""
  while [[ -z "$captured" ]]; do
    echo "[*] Entering pwnDFU for SHC block capture..."
    if enter_pwndfu_clean; then
      echo "[*] Acquiring fresh A9 SHC boot block..."
      if run_engine_with_fast_dns ./bin/engine_restore -y --allow-unsupport --get-shcblock "$src_ipsw"; then
        captured="$(ls -t "$ENGINE_DIR/block"/*restore-shcblock*.bin "$ENGINE_DIR/block"/*shcblock*.bin "$ENGINE_DIR/block"/*.bin 2>/dev/null | head -n 1 || true)"
      fi
    fi
    if [[ -z "$captured" ]]; then
      echo "[!] Failed to capture SHC boot block." >&2
      printf "    Retry SHC capture in DFU? [Y/n]: "
      local retry_ans=""
      read -r retry_ans || true
      if [[ "${retry_ans:-Y}" =~ ^[Nn]$ ]]; then
        echo "[ERROR] Cannot boot ${mode_label} without a device boot block." >&2
        exit 1
      fi
      prompt_dfu "Retry SHC Boot Block Capture (DFU Mode)"
    fi
  done

  echo "[+] Captured fresh SHC boot block: $(basename "$captured")"
  prompt_dfu "${mode_label} — Re-enter DFU Mode (Block Ready)"
}

cmd_ssh_ramdisk() {
  TELEMETRY_STEP="SSH_RAMDISK"
  check_macos_host
  check_cli_tools
  ensure_python_venv
  [[ -d "$SSH_RD_IPSW_DIR" && -f "$BUILD_DIR/bin/hw_init_probe.bin" ]] || {
    echo "[ERROR] SSH RamDisk outputs missing ($SSH_RD_IPSW_DIR). Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
    exit 1
  }
  ensure_patched_engine
  ensure_n71ap_devicetree
  prompt_dfu "Maintenance SSH RamDisk Boot (DFU Mode)"
  ensure_ramdisk_boot_block "Maintenance SSH RamDisk"
  local py_args=(--ssh-ramdisk --ipsw-dir "$SSH_RD_IPSW_DIR")
  [[ -n "$BLOCK_PATH" ]] && py_args+=(--block "$BLOCK_PATH")
  [[ "$FORCE" -eq 1 || "${YIGITZRA1N_S8000_CONFIRMED:-0}" == "1" ]] && py_args+=(--force)
  YIGITZRA1N_IPSW_DIR="$IPSW_DIR" telemetry_run_py "pongo_boot.py" ${py_args[@]+"${py_args[@]}"}

  echo ""
  echo "[*] Starting USB port forward (iproxy 2222 -> 22)..."
  echo "    Wait ~10 seconds for RamDisk boot & NAND mounts (/mnt1 = System, /mnt2 = Data), then connect:"
  echo "      ssh root@127.0.0.1 -p 2222   (default password: alpine)"
  echo "    Press Ctrl+C to stop iproxy."
  exec iproxy 2222 22
}

cmd_fetch_preboot() {
  TELEMETRY_STEP="FETCH_PREBOOT"
  check_macos_host
  check_cli_tools
  ensure_python_venv
  [[ -d "$SSH_RD_IPSW_DIR" && -f "$BUILD_DIR/bin/hw_init_probe.bin" ]] || {
    echo "[ERROR] SSH RamDisk outputs missing ($SSH_RD_IPSW_DIR). Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
    exit 1
  }
  ensure_patched_engine
  ensure_n71ap_devicetree

  local iproxy_pid=""
  local ssh_port="$DEVICE_PORT"
  cleanup_fetch_preboot() {
    local rc=$?
    if [[ -n "$iproxy_pid" ]]; then
      kill "$iproxy_pid" 2>/dev/null || true
      wait "$iproxy_pid" 2>/dev/null || true
    fi
    telemetry_on_exit "$TELEMETRY_CMD" "$TELEMETRY_STEP" "$rc"
  }
  trap cleanup_fetch_preboot EXIT

  _is_local_port_busy() {
    if [[ "$(uname -s)" == "Darwin" ]] && command -v lsof >/dev/null 2>&1; then
      lsof -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
    else
      python3 -c "import socket,sys; s=socket.socket(); rc=s.connect_ex(('127.0.0.1',int(sys.argv[1]))); s.close(); sys.exit(0 if rc==0 else 1)" "$1"
    fi
  }
  while _is_local_port_busy "$ssh_port"; do
    ssh_port=$((ssh_port + 1))
  done
  if iproxy --help 2>&1 | grep -q "LOCAL_PORT:DEVICE_PORT"; then
    iproxy "${ssh_port}:22" >/dev/null 2>&1 &
    iproxy_pid=$!
  else
    iproxy "$ssh_port" 22 >/dev/null 2>&1 &
    iproxy_pid=$!
  fi
  sleep 0.5

  local ssh_opts=(
    -o LogLevel=ERROR
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null
    -o PubkeyAuthentication=no
    -o PreferredAuthentications=password
    -o ConnectTimeout=2
    -p "$ssh_port"
  )

  local dev_ecid="${YIGITZRA1N_DEVICE_ECID_DEC:-}"
  local ready=0
  if sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 "echo READY" 2>/dev/null | grep -q "READY"; then
    echo "[+] Device already reachable over USB SSH — reading Preboot UUID directly (skipping DFU)..."
    ready=1
  else
    prompt_dfu "Fetch Preboot UUID — Maintenance SSH RamDisk (DFU Mode)"
    ensure_ramdisk_boot_block "Fetch Preboot UUID — Maintenance SSH RamDisk"
    dev_ecid="${YIGITZRA1N_DEVICE_ECID_DEC:-}"
    local py_args=(--ssh-ramdisk --ipsw-dir "$SSH_RD_IPSW_DIR")
    [[ -n "$BLOCK_PATH" ]] && py_args+=(--block "$BLOCK_PATH")
    [[ -n "$dev_ecid" ]] && py_args+=(--ecid "$dev_ecid")
    [[ "$FORCE" -eq 1 || "${YIGITZRA1N_S8000_CONFIRMED:-0}" == "1" ]] && py_args+=(--force)
    YIGITZRA1N_IPSW_DIR="$IPSW_DIR" telemetry_run_py "pongo_boot.py" ${py_args[@]+"${py_args[@]}"}

    echo ""
    echo "[*] Waiting for Maintenance SSH RamDisk on 127.0.0.1:${ssh_port} (up to 130s)..."
    echo "[!] Note: Booting the SSH RamDisk can take up to ~70 seconds. Please do NOT unplug the USB cable!"
    local elapsed=0
    local tick_start=0
    for elapsed in $(seq 1 130); do
      tick_start=$SECONDS
      if sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 "echo READY" 2>/dev/null | grep -q "READY"; then
        ready=1
        printf "\r    [+] SSH RamDisk ready after %ds.                     \n" "$elapsed"
        break
      fi
      printf "\r    Waiting for SSH RamDisk... (%d/130s)   " "$elapsed"
      if (( SECONDS - tick_start < 1 )); then
        sleep 1
      fi
    done
  fi

  if [[ "$ready" -ne 1 ]]; then
    echo ""
    echo "[ERROR] Could not connect to Maintenance SSH RamDisk within 130s." >&2
    exit 1
  fi

  echo "[*] Connected! Scanning APFS Preboot volume for /active UUID..."
  local ssh_out=""
  ssh_out="$(sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 '
    check_dir() {
      d="$1"
      active_h=""
      if [ -f "$d/active" ]; then
        read -r active_h < "$d/active" || true
        if [ -n "$active_h" ] && [ -f "$d/$active_h/usr/standalone/firmware/sep-firmware.img4" ]; then
          echo "PREBOOT_HASH=$active_h"
          return 0
        fi
      fi
      for sub in "$d"/*; do
        [ -d "$sub" ] || continue
        if [ -f "$sub/usr/standalone/firmware/sep-firmware.img4" ]; then
          echo "PREBOOT_HASH=${sub##*/}"
          return 0
        fi
      done
      if [ -n "$active_h" ]; then
        echo "PREBOOT_HASH=$active_h"
        return 0
      fi
      return 1
    }
    for existing in /private/preboot /mnt6 /tmp/_pb_mnt; do
      if [ -d "$existing" ] && check_dir "$existing"; then
        exit 0
      fi
    done
    idx=0
    for dev in /dev/disk2s6 /dev/disk1s6 /dev/disk0s1s6 /dev/disk2s5 /dev/disk2s4 /dev/disk2s3 /dev/disk2s2 /dev/disk2s7 /dev/disk2s1 /dev/disk2s* /dev/disk1s* /dev/disk0s1s* /dev/disk*s*; do
      [ -b "$dev" ] || continue
      case "$dev" in /dev/disk0s1) continue ;; esac
      idx=$((idx + 1))
      mp="/tmp/_pb_${idx}"
      mkdir -p "$mp"
      if /sbin/mount_apfs -o ro "$dev" "$mp" >/dev/null 2>&1; then
        if check_dir "$mp"; then
          /sbin/umount -f "$mp" >/dev/null 2>&1 || true
          exit 0
        fi
        /sbin/umount -f "$mp" >/dev/null 2>&1 || true
      fi
    done
    echo "PREBOOT_ERR=not_found"
    ls -la /dev/disk* /mnt* 2>/dev/null || true
    exit 1
  ' 2>&1 || true)"

  local found_hash=""
  found_hash="$(printf '%s\n' "$ssh_out" | awk -F= '/^PREBOOT_HASH=/ {print $2; exit}' | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]')"
  if [[ ! "$found_hash" =~ ^[0-9A-F]{40}$ ]]; then
    echo "[ERROR] Could not locate Preboot UUID on device. Device output:" >&2
    printf '%s\n' "$ssh_out" >&2
    exit 1
  fi

  sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 '/sbin/reboot' 2>/dev/null || true

  mkdir -p "$ENGINE_DIR/image4"
  if [[ -z "$dev_ecid" ]]; then
    local newest_sep=""
    newest_sep="$(ls -t "$ENGINE_DIR/image4"/*-signed-SEP.img4 2>/dev/null | head -n 1 || true)"
    [[ -n "$newest_sep" ]] && dev_ecid="$(basename "$newest_sep" | cut -d- -f1)"
  fi
  local dst_hash="$ENGINE_DIR/image4/${dev_ecid:+${dev_ecid}-}boot-manifest-hash.hex"
  printf '%s\n' "$found_hash" > "$dst_hash"

  cleanup_fetch_preboot
  trap 'telemetry_on_exit "$TELEMETRY_CMD" "$TELEMETRY_STEP" "$?"' EXIT

  echo ""
  echo "[+] Cached Preboot boot-manifest-hash: $found_hash"
  echo "    Saved to: $dst_hash"
  echo "    Device is rebooting — put it into DFU mode and run: ./yigitzra1n.sh boot"
}

cmd_uninstall() {
  TELEMETRY_STEP="UNINSTALL_RAMDISK"
  check_macos_host
  check_cli_tools
  ensure_python_venv
  [[ -d "$SSH_RD_IPSW_DIR" && -f "$BUILD_DIR/bin/hw_init_probe.bin" ]] || {
    echo "[ERROR] SSH RamDisk outputs missing ($SSH_RD_IPSW_DIR). Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
    exit 1
  }
  ensure_patched_engine
  ensure_n71ap_devicetree

  echo "======================================================================"
  echo "  yigitzra1n — Uninstall / Prepare Device for Stock iOS 15.8.8 Restore"
  echo "======================================================================"
  echo "  This boots the Maintenance SSH RamDisk and resets ONLY the APFS"
  echo "  container (/dev/disk0s1) so stock iOS 15.8.8 restores cleanly without"
  echo "  Error 9 ('unencrypted data volume is not allowed')."
  echo "  Raw /dev/disk0, NOR, and Syscfg are NEVER modified."
  echo ""
  echo "  WARNING: ALL data on the device will be erased!"
  printf "  Type YES to continue (anything else aborts): "
  local confirm=""
  read -r confirm || true
  if [[ "$confirm" != "YES" ]]; then
    echo "[*] Aborted."
    exit 0
  fi

  local uninstall_reason=""
  echo ""
  echo "  Please write why you are uninstalling iOS 16.7.16 (required):"
  echo "  (e.g. battery drain, camera/audio issue, boot problem, just testing...)"
  while true; do
    printf "  Reason (min 4 chars): "
    if ! IFS= read -r uninstall_reason; then
      echo ""
      echo "[*] Uninstall aborted (reason is required)." >&2
      exit 0
    fi
    local trimmed_reason=""
    trimmed_reason="$(printf '%s' "$uninstall_reason" | tr -s '[:space:]' ' ' | sed 's/^ //; s/ $//')"
    if (( ${#trimmed_reason} >= 4 )); then
      uninstall_reason="$trimmed_reason"
      break
    fi
    echo "  [!] Please enter at least 4 characters." >&2
  done

  TELEMETRY_STEP="UNINSTALL_REASON"
  telemetry_send "uninstall" "uninstall" "UNINSTALL_REASON" "yigitzra1n.sh" "$LINENO" 0 "user_uninstall_reason" "$uninstall_reason" 1
  TELEMETRY_STEP="UNINSTALL_RAMDISK"

  prompt_dfu "Uninstall / Reset APFS — Maintenance SSH RamDisk (DFU Mode)"
  ensure_ramdisk_boot_block "Uninstall / Reset APFS — Maintenance SSH RamDisk"
  local py_args=(--ssh-ramdisk --ipsw-dir "$SSH_RD_IPSW_DIR")
  [[ -n "$BLOCK_PATH" ]] && py_args+=(--block "$BLOCK_PATH")
  [[ "$FORCE" -eq 1 || "${YIGITZRA1N_S8000_CONFIRMED:-0}" == "1" ]] && py_args+=(--force)
  YIGITZRA1N_IPSW_DIR="$IPSW_DIR" telemetry_run_py "pongo_boot.py" ${py_args[@]+"${py_args[@]}"}

  local iproxy_pid=""
  local ssh_port="$DEVICE_PORT"
  cleanup_uninstall() {
    local rc=$?
    if [[ -n "$iproxy_pid" ]]; then
      kill "$iproxy_pid" 2>/dev/null || true
      wait "$iproxy_pid" 2>/dev/null || true
    fi
    telemetry_on_exit "$TELEMETRY_CMD" "$TELEMETRY_STEP" "$rc"
  }
  trap cleanup_uninstall EXIT

  _is_local_port_busy() {
    if [[ "$(uname -s)" == "Darwin" ]] && command -v lsof >/dev/null 2>&1; then
      lsof -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
    else
      python3 -c "import socket,sys; s=socket.socket(); rc=s.connect_ex(('127.0.0.1',int(sys.argv[1]))); s.close(); sys.exit(0 if rc==0 else 1)" "$1"
    fi
  }
  while _is_local_port_busy "$ssh_port"; do
    ssh_port=$((ssh_port + 1))
  done
  echo "[*] Starting USB port forward (127.0.0.1:${ssh_port} -> :22)..."
  if iproxy --help 2>&1 | grep -q "LOCAL_PORT:DEVICE_PORT"; then
    iproxy "${ssh_port}:22" >/dev/null 2>&1 &
    iproxy_pid=$!
  else
    iproxy "$ssh_port" 22 >/dev/null 2>&1 &
    iproxy_pid=$!
  fi

  echo "[*] Waiting for Maintenance SSH RamDisk on 127.0.0.1:${ssh_port} (up to 130s)..."
  echo "[!] Note: Booting the SSH RamDisk can take up to ~70 seconds. Please do NOT unplug the USB cable!"
  local ssh_opts=(
    -o LogLevel=ERROR
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null
    -o PubkeyAuthentication=no
    -o PreferredAuthentications=password
    -o ConnectTimeout=2
    -p "$ssh_port"
  )
  local ready=0
  local elapsed=0
  local tick_start=0
  for elapsed in $(seq 1 130); do
    tick_start=$SECONDS
    if sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 "echo READY" 2>/dev/null | grep -q "READY"; then
      ready=1
      printf "\r    [+] SSH RamDisk ready after %ds.                     \n" "$elapsed"
      break
    fi
    printf "\r    Waiting for SSH RamDisk... (%d/130s)   " "$elapsed"
    if (( SECONDS - tick_start < 1 )); then
      sleep 1
    fi
  done
  if [[ "$ready" -ne 1 ]]; then
    echo ""
    echo "[ERROR] Could not connect to Maintenance SSH RamDisk within 130s." >&2
    telemetry_send "install_fail" "uninstall" "UNINSTALL_SSH_WAIT" "yigitzra1n.sh" "$LINENO" 1 "ssh_ramdisk_timeout" "SSH RamDisk not ready within 130s"
    telemetry_mark_reported
    exit 1
  fi

  TELEMETRY_STEP="UNINSTALL_RESET_APFS"

  echo "[*] Connected! Resetting APFS container (/dev/disk0s1)..."
  sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 '
    set -e
    export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    if [ -x /usr/local/bin/rd_reset_apfs ]; then
      /usr/local/bin/rd_reset_apfs --yes
    else
      /sbin/umount -f /mnt2 2>/dev/null || true
      /sbin/umount -f /mnt1 2>/dev/null || true
      /sbin/newfs_apfs -v Clean /dev/disk0s1
      sync
    fi
  '
  echo "[*] APFS reset succeeded! Rebooting device into Recovery mode..."
  sshpass -p "${SSH_PASS:-alpine}" ssh "${ssh_opts[@]}" root@127.0.0.1 '/sbin/reboot' 2>/dev/null || true

  cleanup_uninstall
  trap 'telemetry_on_exit "$TELEMETRY_CMD" "$TELEMETRY_STEP" "$?"' EXIT
  rm -f "$INSTALL_STATE_FILE"
  telemetry_send "uninstall" "uninstall" "UNINSTALL_DONE" "yigitzra1n.sh" "$LINENO" 0 "uninstalled" "$uninstall_reason" 1
  sleep 5

  echo ""
  echo "[+] APFS container reset complete! Your iPhone 6s is now ready for stock iOS 15.8.8."
  local ipsw_1588=""
  ipsw_1588="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$IPSW_6S_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
  if [[ -n "$ipsw_1588" && -f "$ipsw_1588" ]] && command -v idevicerestore >/dev/null 2>&1; then
    echo "    Detected local stock IPSW: $ipsw_1588"
    printf "    Start stock iOS 15.8.8 restore now via idevicerestore? [y/N]: "
    local rest_ans=""
    read -r rest_ans || true
    if [[ "$rest_ans" =~ ^[Yy]([Ee][Ss])?$ ]]; then
      TELEMETRY_STEP="UNINSTALL_RESTORE"
      mkdir -p "$BUILD_DIR/.tmp/restore_tmp" "$BUILD_DIR/.tmp/restore_cache"
      TMPDIR="$BUILD_DIR/.tmp/restore_tmp" idevicerestore -e -C "$BUILD_DIR/.tmp/restore_cache" "$ipsw_1588"
      telemetry_send "uninstall" "uninstall" "UNINSTALL_RESTORE_DONE" "yigitzra1n.sh" "$LINENO" 0 "restored_15_8_8" "$uninstall_reason" 1
      return 0
    fi
  fi
  echo "    Restore stock iOS 15.8.8 using Finder/iTunes (Option + Restore) or:"
  echo "      idevicerestore -e ${ipsw_1588:-ipsw/iPhone_4.7_15.8.8_19H422_Restore.ipsw}"
}

cmd_message() {
  TELEMETRY_STEP="MESSAGE"
  local msg_text=""
  if (( ${#MESSAGE_PARTS[@]} > 0 )); then
    msg_text="${MESSAGE_PARTS[*]}"
  elif [[ -t 0 ]]; then
    echo "======================================================================"
    echo "  Send a Direct Message to Yigit (bug report, result, or feedback)"
    echo "======================================================================"
    echo "  Max 1500 characters (empty input cancels). Use --name <handle> once to tag your name."
    printf "  Message: "
    IFS= read -r msg_text || true
  else
    msg_text="$(cat)"
  fi

  if [[ -z "${msg_text//[[:space:]]/}" ]]; then
    echo "[*] Cancelled (empty message)."
    return 0
  fi
  telemetry_send_message "$msg_text" "cli" "$SENDER_NAME"
}

cmd_messages() {
  TELEMETRY_STEP="MESSAGES"
  telemetry_fetch_messages
}

cmd_id() {
  local cid="" sname=""
  cid="$(telemetry_client_id)"
  sname="$(telemetry_get_saved_name)"
  if [[ -z "$cid" ]]; then
    echo "[ERROR] Could not derive client ID on this machine." >&2
    exit 1
  fi
  echo "Your yigitzra1n ID: ${cid}"
  if [[ -n "$sname" ]]; then
    echo "Saved name        : ${sname}"
  fi
  echo "Share this ID with Yigit when asking for support or checking logs."
}

cmd_clean() {
  local keep_tmp=""
  local safe_tmp="/tmp"
  local bd_check="${BUILD_DIR:-}"
  while [[ "$bd_check" == */ && "$bd_check" != "/" ]]; do bd_check="${bd_check%/}"; done
  local rd_check="${ROOT_DIR:-}"
  while [[ "$rd_check" == */ && "$rd_check" != "/" ]]; do rd_check="${rd_check%/}"; done
  local hd_check="${HOME:-}"
  while [[ "$hd_check" == */ && "$hd_check" != "/" ]]; do hd_check="${hd_check%/}"; done
  if [[ -z "$bd_check" || "$bd_check" == "/" || "$bd_check" == "." || "$bd_check" == ".." || ( -n "$hd_check" && "$bd_check" == "$hd_check" ) || ( -n "$rd_check" && "$bd_check" == "$rd_check" ) ]]; then
    echo "[ERROR] Refusing to clean unsafe BUILD_DIR: '${BUILD_DIR:-<empty>}'" >&2
    return 1
  fi
  if [[ "$TARGET_ID" == "d101_ios26" || "$TARGET_ID" == "d10_ios26" || "$TARGET_ID" == "d11_ios26" ]]; then
    echo "[*] Removing ${TARGET_ID} artifacts under $BUILD_DIR/d111_ios26 (keeping shared deps, saved boot bundles, and iOS 16/18 builds)..."
    if [[ "$TARGET_ID" == "d101_ios26" ]]; then
      rm -f "$BUILD_DIR/d111_ios26/ygr_overlay_d101ap.tar" "$BUILD_DIR/d111_ios26/ygr_overlay_d101.tar" "$BUILD_DIR/d111_ios26/rd_stage1_15_d101.dmg" "$BUILD_DIR/d111_ios26/deps/built/llb_d10.bin" "$BUILD_DIR/d111_ios26/deps/built/DeviceTree_d101ap_26.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d101ap.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d101ap.im4p"
      rm -rf "$BUILD_DIR/d111_ios26/deps/15files_d101" "$ROOT_DIR/deps_ios26/15files_d101"
    elif [[ "$TARGET_ID" == "d10_ios26" ]]; then
      rm -f "$BUILD_DIR/d111_ios26/ygr_overlay_d10ap.tar" "$BUILD_DIR/d111_ios26/ygr_overlay_d10.tar" "$BUILD_DIR/d111_ios26/deps/built/DeviceTree_d10ap_26.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d10ap.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d10ap.im4p" "$BUILD_DIR/d111_ios26/deps/built/kernelcache_d11_qc_26.7.5.im4p" "$BUILD_DIR/d111_ios26/deps/built/kernelcache_d11_qc_26.7.5.bin" "$BUILD_DIR/d111_ios26/deps/built/.qc_relink_v3"
    else
      rm -f "$BUILD_DIR/d111_ios26/ygr_overlay_d11ap.tar" "$BUILD_DIR/d111_ios26/ygr_overlay_d11.tar" "$BUILD_DIR/d111_ios26/deps/built/DeviceTree_d11ap_26.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d11ap.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d11ap.im4p" "$BUILD_DIR/d111_ios26/deps/built/kernelcache_d11_qc_26.7.5.im4p" "$BUILD_DIR/d111_ios26/deps/built/kernelcache_d11_qc_26.7.5.bin" "$BUILD_DIR/d111_ios26/deps/built/.qc_relink_v3"
    fi
    echo "[+] Clean complete (${TARGET_ID})."
    return 0
  fi

  if [[ "$TARGET_ID" == "d111_ios26" ]]; then
    if [[ -f "$BUILD_DIR/d111_ios26/ygr_overlay_d101ap.tar" || -f "$BUILD_DIR/d111_ios26/ygr_overlay_d101.tar" || -f "$BUILD_DIR/d111_ios26/ygr_overlay_d11ap.tar" || -f "$BUILD_DIR/d111_ios26/ygr_overlay_d11.tar" || -f "$BUILD_DIR/d111_ios26/ygr_overlay_d10ap.tar" || -f "$BUILD_DIR/d111_ios26/ygr_overlay_d10.tar" ]]; then
      echo "[*] Removing d111_ios26 artifacts under $BUILD_DIR/d111_ios26 (preserving other iOS 26 board overlays and saved boot bundles)..."
      rm -f "$BUILD_DIR/d111_ios26/ygr_overlay_d111ap.tar" "$BUILD_DIR/d111_ios26/ygr_overlay_d111.tar" "$BUILD_DIR/d111_ios26/deps/built/DeviceTree_d111ap_26.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d111ap.bin" "$BUILD_DIR/d111_ios26/deps/built/devicetree.d111ap.im4p" "$BUILD_DIR/d111_ios26/deps/built/llb_d11.bin"
      echo "[+] Clean complete (d111_ios26)."
      return 0
    fi
    echo "[*] Removing iPhone 7 Plus iOS 26.7.5 build artifacts under $BUILD_DIR/d111_ios26 (keeping saved device boot/im4m bundles and iOS 16/18 builds)..."
    if [[ -d "$BUILD_DIR/d111_ios26/boot" ]]; then
      keep_tmp="$(mktemp -d "$safe_tmp/yigitzra1n_keep_a10_26.XXXXXX")"
      cp -a "$BUILD_DIR/d111_ios26/boot" "$keep_tmp/boot" || {
        echo "[ERROR] Failed to back up A10 iOS 26 boot bundles before clean; aborting." >&2
        rm -rf "$keep_tmp"
        return 1
      }
    fi
    rm -rf "$BUILD_DIR/d111_ios26"
    if [[ -n "$keep_tmp" && -d "$keep_tmp/boot" ]]; then
      mkdir -p "$BUILD_DIR/d111_ios26"
      mv "$keep_tmp/boot" "$BUILD_DIR/d111_ios26/boot"
      rm -rf "$keep_tmp"
    fi
    echo "[+] Clean complete (d111_ios26)."
    return 0
  fi

  if [[ "$TARGET_ID" == "d101_ios18" || "$TARGET_ID" == "d10_ios18" || "$TARGET_ID" == "d11_ios18" ]]; then
    echo "[*] Removing ${TARGET_ID} artifacts under $BUILD_DIR/d111_ios18 (keeping shared deps, saved boot bundles, and iPhone 6s build)..."
    if [[ "$TARGET_ID" == "d101_ios18" ]]; then
      rm -f "$BUILD_DIR/d111_ios18/ygr_overlay_d101.tar" "$BUILD_DIR/d111_ios18/ygr_overlay_d101ap.tar" "$BUILD_DIR/d111_ios18/deps/built/llb_d10.bin" "$BUILD_DIR/d111_ios18/deps/built/DeviceTree_d101ap_18.bin"
      rm -rf "$BUILD_DIR/d111_ios18/deps/15files_d101"
    elif [[ "$TARGET_ID" == "d10_ios18" ]]; then
      rm -f "$BUILD_DIR/d111_ios18/ygr_overlay_d10.tar" "$BUILD_DIR/d111_ios18/ygr_overlay_d10ap.tar" "$BUILD_DIR/d111_ios18/deps/built/DeviceTree_d10ap_18.bin" "$BUILD_DIR/d111_ios18/deps/built/kernelcache_d11_qc_18.7.12.im4p" "$BUILD_DIR/d111_ios18/deps/built/kernelcache_d11_qc_18.7.12.bin"
    else
      rm -f "$BUILD_DIR/d111_ios18/ygr_overlay_d11.tar" "$BUILD_DIR/d111_ios18/ygr_overlay_d11ap.tar" "$BUILD_DIR/d111_ios18/deps/built/DeviceTree_d11ap_18.bin" "$BUILD_DIR/d111_ios18/deps/built/kernelcache_d11_qc_18.7.12.im4p" "$BUILD_DIR/d111_ios18/deps/built/kernelcache_d11_qc_18.7.12.bin"
    fi
    echo "[+] Clean complete (${TARGET_ID})."
    return 0
  fi

  if [[ "$TARGET_ID" == "d111_ios18" ]]; then
    echo "[*] Removing iPhone 7 Plus build artifacts under $BUILD_DIR/d111_ios18 (keeping saved device boot/im4m bundles and iPhone 6s build)..."
    if [[ -d "$BUILD_DIR/d111_ios18/boot" ]]; then
      keep_tmp="$(mktemp -d "$safe_tmp/yigitzra1n_keep_a10.XXXXXX")"
      cp -a "$BUILD_DIR/d111_ios18/boot" "$keep_tmp/boot" || {
        echo "[ERROR] Failed to back up A10 boot bundles before clean; aborting." >&2
        rm -rf "$keep_tmp"
        return 1
      }
    fi
    rm -rf "$BUILD_DIR/d111_ios18"
    if [[ -n "$keep_tmp" && -d "$keep_tmp/boot" ]]; then
      mkdir -p "$BUILD_DIR/d111_ios18"
      mv "$keep_tmp/boot" "$BUILD_DIR/d111_ios18/boot"
      rm -rf "$keep_tmp"
    fi
    echo "[+] Clean complete (iPhone 7 Plus)."
    return 0
  fi

  if [[ "$TARGET_ID" == "n71_ios16" ]]; then
    echo "[*] Removing iPhone 6s build artifacts (keeping ipsw/, .cache/, saved A9 boot blocks, and iPhone 7 Plus build)..."
    if [[ -d "$BUILD_DIR/d111_ios18" || -d "$ENGINE_DIR/block" || -d "$ENGINE_DIR/image4" ]]; then
      keep_tmp="$(mktemp -d "$safe_tmp/yigitzra1n_keep_a9.XXXXXX")"
      if [[ -d "$ENGINE_DIR/block" ]]; then
        cp -a "$ENGINE_DIR/block" "$keep_tmp/block" || { rm -rf "$keep_tmp"; return 1; }
      fi
      if [[ -d "$ENGINE_DIR/image4" ]]; then
        cp -a "$ENGINE_DIR/image4" "$keep_tmp/image4" || { rm -rf "$keep_tmp"; return 1; }
      fi
      if [[ -d "$BUILD_DIR/d111_ios18" ]]; then
        mv "$BUILD_DIR/d111_ios18" "$keep_tmp/d111_ios18" || { rm -rf "$keep_tmp"; return 1; }
      fi
    fi
    rm -rf "$BUILD_DIR"
    if [[ -n "$keep_tmp" ]]; then
      mkdir -p "$BUILD_DIR"
      if [[ -d "$keep_tmp/block" || -d "$keep_tmp/image4" ]]; then
        mkdir -p "$ENGINE_DIR"
        [[ -d "$keep_tmp/block" ]] && mv "$keep_tmp/block" "$ENGINE_DIR/block"
        [[ -d "$keep_tmp/image4" ]] && mv "$keep_tmp/image4" "$ENGINE_DIR/image4"
      fi
      [[ -d "$keep_tmp/d111_ios18" ]] && mv "$keep_tmp/d111_ios18" "$BUILD_DIR/d111_ios18"
      rm -rf "$keep_tmp"
    fi
    echo "[+] Clean complete (iPhone 6s)."
    return 0
  fi

  echo "[*] Removing $BUILD_DIR (keeping ipsw/, .cache/, saved A9 boot blocks, and saved A10 boot bundles)..."
  if [[ -d "$ENGINE_DIR/block" || -d "$ENGINE_DIR/image4" || -d "$BUILD_DIR/d111_ios18/boot" ]]; then
    keep_tmp="$(mktemp -d "$safe_tmp/yigitzra1n_keep_blocks.XXXXXX")"
    if [[ -d "$ENGINE_DIR/block" ]]; then
      cp -a "$ENGINE_DIR/block" "$keep_tmp/block" || { rm -rf "$keep_tmp"; return 1; }
    fi
    if [[ -d "$ENGINE_DIR/image4" ]]; then
      cp -a "$ENGINE_DIR/image4" "$keep_tmp/image4" || { rm -rf "$keep_tmp"; return 1; }
    fi
    if [[ -d "$BUILD_DIR/d111_ios18/boot" ]]; then
      cp -a "$BUILD_DIR/d111_ios18/boot" "$keep_tmp/a10_boot" || { rm -rf "$keep_tmp"; return 1; }
    fi
  fi
  rm -rf "$BUILD_DIR"
  if [[ -n "$keep_tmp" ]]; then
    if [[ -d "$keep_tmp/block" || -d "$keep_tmp/image4" ]]; then
      mkdir -p "$ENGINE_DIR"
      [[ -d "$keep_tmp/block" ]] && mv "$keep_tmp/block" "$ENGINE_DIR/block"
      [[ -d "$keep_tmp/image4" ]] && mv "$keep_tmp/image4" "$ENGINE_DIR/image4"
    fi
    if [[ -d "$keep_tmp/a10_boot" ]]; then
      mkdir -p "$BUILD_DIR/d111_ios18"
      mv "$keep_tmp/a10_boot" "$BUILD_DIR/d111_ios18/boot"
    fi
    rm -rf "$keep_tmp"
  fi
  echo "[+] Clean complete."
}

cmd_doctor() {
  TELEMETRY_STEP="DOCTOR"
  local doc_rc=0
  python3 "$ROOT_DIR/scripts/doctor.py" --root "$ROOT_DIR" --ipsw-dir "$IPSW_DIR" --caller-pwd "$CALLER_PWD" || doc_rc=$?
  telemetry_mark_reported
  return "$doc_rc"
}

cmd_export_block() {
  TELEMETRY_STEP="EXPORT_BLOCK"
  local target="${OUT_PATH:-$POS_ARG}"
  VENV_PY="$(command -v python3)" telemetry_run_py "shc_block.py" export \
    --engine-dir "$ENGINE_DIR" \
    --caller-pwd "$CALLER_PWD" \
    --block "$BLOCK_PATH" \
    --target "$target"
}

cmd_import_block() {
  TELEMETRY_STEP="IMPORT_BLOCK"
  local src="${POS_ARG:-$BLOCK_PATH}"
  local args=(import --engine-dir "$ENGINE_DIR" --caller-pwd "$CALLER_PWD" --target "$src")
  if [[ "$FORCE" -eq 1 ]]; then args+=(--force); fi
  python3 "$ROOT_DIR/scripts/shc_block.py" "${args[@]}"
}

cmd_panic_check() {
  TELEMETRY_STEP="PANIC_CHECK"
  check_macos_host
  local p_port=0
  if [[ "$PORT_EXPLICIT" -eq 1 ]]; then p_port="$DEVICE_PORT"; fi
  local dest="${OUT_PATH:-$POS_ARG}"
  VENV_PY="$(command -v python3)" telemetry_run_py "panic_tools.py" check \
    --caller-pwd "$CALLER_PWD" \
    --out "$dest" \
    --host "$DEVICE_HOST" \
    --port "$p_port" \
    --url "${YIGITZRA1N_PANIC_URL:-${YIGITZRA1N_TELEMETRY_URL%/v1/event}/v1/panic}" \
    --tool-version "$(telemetry_effective_version)"
}

cmd_panic_send() {
  TELEMETRY_STEP="PANIC_SEND"
  check_macos_host
  local p_port=0
  if [[ "$PORT_EXPLICIT" -eq 1 ]]; then p_port="$DEVICE_PORT"; fi
  local args=(
    send
    --caller-pwd "$CALLER_PWD"
    --host "$DEVICE_HOST"
    --port "$p_port"
    --url "${YIGITZRA1N_PANIC_URL:-${YIGITZRA1N_TELEMETRY_URL%/v1/event}/v1/panic}"
    --tool-version "$(telemetry_effective_version)"
  )
  if [[ "$ASSUME_YES" -eq 1 || "$FORCE" -eq 1 ]]; then args+=(--yes); fi
  python3 "$ROOT_DIR/scripts/panic_tools.py" "${args[@]}"
}

cmd_sideload() {
  TELEMETRY_STEP="SIDELOAD"
  check_macos_host
  local p_port=0
  if [[ "$PORT_EXPLICIT" -eq 1 ]]; then p_port="$DEVICE_PORT"; fi
  local args=(--caller-pwd "$CALLER_PWD" --host "$DEVICE_HOST" --port "$p_port")
  if [[ "$LIST_MODE" -eq 1 ]]; then args+=(--list); fi
  if [[ -n "$UNINSTALL_TARGET" ]]; then args+=(--uninstall "$UNINSTALL_TARGET"); fi
  if [[ -n "$POS_ARG" ]]; then args+=("$POS_ARG"); fi
  VENV_PY="$(command -v python3)" telemetry_run_py "sideload_ipa.py" "${args[@]}"
}

ensure_local_sshd_launcher() {
  local out_bin="$BUILD_DIR/bin/ios16_sshd_launcher"
  local src_c="$ROOT_DIR/src/ios16_sshd_launcher.c"
  local ent_plist="$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"
  if [[ -x "$out_bin" && ! "$src_c" -nt "$out_bin" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building ios16_sshd_launcher..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         "$src_c" -o "$out_bin" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -Wl,-ld_classic "$src_c" -o "$out_bin"; then
      codesign -f -s - --pagesize 4096 --entitlements "$ent_plist" "$out_bin" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         "$src_c" -o "$out_bin"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Iios16_sshd_launcher "-S${ent_plist}" -Hsha256 "$out_bin" >/dev/null 2>&1 || true
    fi
  fi
}

ensure_local_photosposterfix() {
  local out_dylib="$BUILD_DIR/bin/libn71m_photosposterfix.dylib"
  local src_m="$ROOT_DIR/src/libn71m_photosposterfix.m"
  if [[ -f "$out_dylib" && ! "$src_m" -nt "$out_dylib" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building libn71m_photosposterfix.dylib..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_photosposterfix.dylib \
         "$src_m" -o "$out_dylib" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -Wl,-no_warn_inits -Wl,-ld_classic \
         -install_name /usr/lib/libn71m_photosposterfix.dylib \
         "$src_m" -o "$out_dylib"; then
      codesign -f -s - --pagesize 4096 "$out_dylib" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_photosposterfix.dylib \
         "$src_m" -o "$out_dylib"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Ilibn71m_photosposterfix.dylib -S -Hsha256 "$out_dylib" >/dev/null 2>&1 || true
    fi
  fi
}

ensure_local_posterfix() {
  local out_dylib="$BUILD_DIR/bin/libn71m_posterfix.dylib"
  local src_m="$ROOT_DIR/src/libn71m_posterfix.m"
  if [[ -f "$out_dylib" && ! "$src_m" -nt "$out_dylib" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building libn71m_posterfix.dylib..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -framework CoreGraphics -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_posterfix.dylib \
         "$src_m" -o "$out_dylib" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -framework CoreGraphics -Wl,-no_warn_inits -Wl,-ld_classic \
         -install_name /usr/lib/libn71m_posterfix.dylib \
         "$src_m" -o "$out_dylib"; then
      codesign -f -s - --pagesize 4096 "$out_dylib" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -framework CoreGraphics -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_posterfix.dylib \
         "$src_m" -o "$out_dylib"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Ilibn71m_posterfix.dylib -S -Hsha256 "$out_dylib" >/dev/null 2>&1 || true
    fi
  fi
}

ensure_local_sn2400_charger() {
  local out_bin="$BUILD_DIR/bin/sn2400_charger_daemon"
  local src_c="$ROOT_DIR/src/sn2400_charger_daemon.c"
  local ent_plist="$ROOT_DIR/entitlements/sn2400_charger_daemon.entitlements.plist"
  if [[ -x "$out_bin" && ! "$src_c" -nt "$out_bin" && ! "$ent_plist" -nt "$out_bin" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building sn2400_charger_daemon (v10: thermal-aware + low-wakeup)..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -framework CoreFoundation "$src_c" -o "$out_bin" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -Wl,-ld_classic -framework CoreFoundation "$src_c" -o "$out_bin"; then
      codesign -f -s - --pagesize 4096 --entitlements "$ent_plist" "$out_bin" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         -framework CoreFoundation "$src_c" -o "$out_bin"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Isn2400_charger_daemon "-S${ent_plist}" -Hsha256 "$out_bin" >/dev/null 2>&1 || true
    fi
  fi
}

ensure_local_notesfix() {
  local out_dylib="$BUILD_DIR/bin/libn71m_notesfix.dylib"
  local src_m="$ROOT_DIR/src/libn71m_notesfix.m"
  if [[ -f "$out_dylib" && ! "$src_m" -nt "$out_dylib" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building libn71m_notesfix.dylib..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_notesfix.dylib \
         "$src_m" -o "$out_dylib" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -Wl,-no_warn_inits -Wl,-ld_classic \
         -install_name /usr/lib/libn71m_notesfix.dylib \
         "$src_m" -o "$out_dylib"; then
      codesign -f -s - --pagesize 4096 "$out_dylib" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         -dynamiclib -fobjc-arc -framework Foundation -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_notesfix.dylib \
         "$src_m" -o "$out_dylib"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Ilibn71m_notesfix.dylib -S -Hsha256 "$out_dylib" >/dev/null 2>&1 || true
    fi
  fi
}

ensure_local_bbvoice() {
  local out_dylib="$BUILD_DIR/bin/libn71m_bbvoice.dylib"
  local src_c="$ROOT_DIR/src/libn71m_bbvoice.c"
  if [[ -f "$out_dylib" && ! "$src_c" -nt "$out_dylib" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building libn71m_bbvoice.dylib..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_bbvoice.dylib \
         "$src_c" -o "$out_dylib" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -Wl,-no_warn_inits -Wl,-ld_classic \
         -install_name /usr/lib/libn71m_bbvoice.dylib \
         "$src_c" -o "$out_dylib"; then
      codesign -f -s - --pagesize 4096 "$out_dylib" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         -dynamiclib -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_bbvoice.dylib \
         "$src_c" -o "$out_dylib"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Ilibn71m_bbvoice.dylib -S -Hsha256 "$out_dylib" >/dev/null 2>&1 || true
    fi
  fi
}

ensure_local_vpfix() {
  local out_dylib="$BUILD_DIR/bin/libn71m_vpfix.dylib"
  local src_c="$ROOT_DIR/src/libn71m_vpfix.c"
  if [[ -f "$out_dylib" && ! "$src_c" -nt "$out_dylib" ]]; then
    return 0
  fi
  mkdir -p "$BUILD_DIR/bin"
  local ios_sdk=""
  ios_sdk="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR" 2>/dev/null || true)"
  if [[ -z "$ios_sdk" ]]; then
    return 0
  fi
  echo ">>> Building libn71m_vpfix.dylib..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -framework CoreFoundation -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_vpfix.dylib \
         "$src_c" -o "$out_dylib" 2>/dev/null || \
       clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -O2 -Wall -Wextra \
         -dynamiclib -framework CoreFoundation -Wl,-no_warn_inits -Wl,-ld_classic \
         -install_name /usr/lib/libn71m_vpfix.dylib \
         "$src_c" -o "$out_dylib"; then
      codesign -f -s - --pagesize 4096 "$out_dylib" >/dev/null 2>&1 || true
    fi
  else
    if clang -isysroot "$ios_sdk" -target arm64-apple-ios15.0 -fuse-ld=lld -O2 -Wall -Wextra \
         -dynamiclib -framework CoreFoundation -Wl,-no_warn_inits \
         -install_name /usr/lib/libn71m_vpfix.dylib \
         "$src_c" -o "$out_dylib"; then
      local ldid_bin=""
      ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$ROOT_DIR/tools/host_bin/linux-x86_64/ldid")"
      "$ldid_bin" -Cadhoc -Ilibn71m_vpfix.dylib -S -Hsha256 "$out_dylib" >/dev/null 2>&1 || true
    fi
  fi
}

cmd_patch() {
  TELEMETRY_STEP="PATCH"
  check_macos_host
  check_cli_tools
  ensure_python_venv

  local p_port=0
  if [[ "$PORT_EXPLICIT" -eq 1 ]]; then p_port="$DEVICE_PORT"; fi

  if [[ "$RESTORE_PMU" -eq 0 ]]; then
    local need_build=0
    local pm_chk_args=(
      --root-dir "$ROOT_DIR"
      --target-model "$A9_MODEL"
      --kc-im4p "$A9_KC_PATH"
      --dt-n71map "$BUILD_DIR/DeviceTree.n71map.im4p"
      --dt-n71ap "$BUILD_DIR/DeviceTree.n71ap.im4p"
      --dt-n66map "$BUILD_DIR/n66_ios16/DeviceTree.n66map.im4p"
      --dt-n66ap "$BUILD_DIR/n66_ios16/DeviceTree.n66ap.im4p"
    )
    if [[ "$REBUILD_PMU" -eq 1 || "$FORCE" -eq 1 ]]; then
      need_build=1
    elif ! "$VENV_PY" "$ROOT_DIR/scripts/patch_pmu.py" "${pm_chk_args[@]}" --check-local; then
      if "$VENV_PY" "$ROOT_DIR/scripts/patch_pmu.py" "${pm_chk_args[@]}" --host "$DEVICE_HOST" --port "$p_port" --check-device-needs-kernel; then
        need_build=0
      else
        need_build=1
      fi
    fi

    if [[ "$need_build" -eq 1 ]]; then
      echo ">>> Building AppleD2255PMU + Site5 kernelcache & DeviceTree (${A9_LABEL}: TSMC + Samsung)..."
      mkdir -p "$A9_OUT_DIR"
      local ipsw_1588="" ipsw_ipad5=""
      ipsw_1588="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$A9_IPSW_1588_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
      ipsw_ipad5="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$IPSW_IPAD5_16716_GLOB" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
      if [[ -z "$ipsw_1588" || -z "$ipsw_ipad5" ]]; then
        local fetch_args=(--ipsw-dir "$IPSW_DIR" --target "$RESOLVED_TARGET")
        [[ "$SKIP_DOWNLOAD" -eq 1 ]] && fetch_args+=(--skip-download)
        bash "$ROOT_DIR/scripts/01_fetch_assets.sh" "${fetch_args[@]}"
        ipsw_1588="$(find_ipsw "$A9_IPSW_1588_GLOB")"
        ipsw_ipad5="$(find_ipsw "$IPSW_IPAD5_16716_GLOB")"
      fi

      local kpf_args=(
        --ipsw-1588 "$ipsw_1588"
        --ipsw-ipad5 "$ipsw_ipad5"
        --board "$A9_MODEL_LOW"
        --model "$A9_MODEL"
        --out "$A9_KC_PATH"
      )
      [[ "$SKIP_SSV" -eq 1 ]] && kpf_args+=(--skip-ssv)
      telemetry_run_py "03_build_kernel.py" "${kpf_args[@]}"
      printf '%s\n' "$A9_KC_WANT_REV" > "$A9_KC_REV_FILE"

      telemetry_run_py "04_build_dtree.py" \
        --ipsw-1588 "$ipsw_1588" \
        --ipsw-ipad5 "$ipsw_ipad5" \
        --board "$A9_BOARD_MAP" \
        --out "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" \
        --out-ramdisk "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}_ramdisk.im4p"

      telemetry_run_py "04_build_dtree.py" \
        --ipsw-1588 "$ipsw_1588" \
        --ipsw-ipad5 "$ipsw_ipad5" \
        --board "$A9_BOARD_AP" \
        --out "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}.im4p" \
        --out-ramdisk "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}_ramdisk.im4p"
      printf '%s\n' "$A9_DT_WANT_REV" > "$A9_DT_REV_FILE"

      if [[ -d "$HYBRID_DIR" ]]; then
        cp -f "$A9_KC_PATH" "$HYBRID_DIR/$A9_KC_NAME"
        cp -f "$A9_KC_PATH" "$HYBRID_DIR/kernelcache.release.ipad6f"
        cp -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" "$HYBRID_DIR/Firmware/all_flash/DeviceTree.${A9_BOARD_MAP}.im4p"
        cp -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}.im4p" "$HYBRID_DIR/Firmware/all_flash/DeviceTree.${A9_BOARD_AP}.im4p"
      fi
      if [[ -d "$SSH_RD_IPSW_DIR" ]]; then
        cp -f "$A9_KC_PATH" "$SSH_RD_IPSW_DIR/$A9_KC_NAME"
        cp -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_MAP}.im4p" "$SSH_RD_IPSW_DIR/Firmware/all_flash/DeviceTree.${A9_BOARD_MAP}.im4p"
        cp -f "$A9_OUT_DIR/DeviceTree.${A9_BOARD_AP}.im4p" "$SSH_RD_IPSW_DIR/Firmware/all_flash/DeviceTree.${A9_BOARD_AP}.im4p"
      fi
    fi

    ensure_local_sshd_launcher
    ensure_local_photosposterfix
    ensure_local_posterfix
    ensure_local_notesfix
    ensure_local_bbvoice
    ensure_local_vpfix
    ensure_local_sn2400_charger
  fi

  local pm_args=(
    --root-dir "$ROOT_DIR"
    --target-model "$A9_MODEL"
    --kc-im4p "$A9_KC_PATH"
    --dt-n71map "$BUILD_DIR/DeviceTree.n71map.im4p"
    --dt-n71ap "$BUILD_DIR/DeviceTree.n71ap.im4p"
    --dt-n66map "$BUILD_DIR/n66_ios16/DeviceTree.n66map.im4p"
    --dt-n66ap "$BUILD_DIR/n66_ios16/DeviceTree.n66ap.im4p"
    --ipsw-dir "$IPSW_DIR"
    --host "$DEVICE_HOST"
    --port "$p_port"
  )
  [[ "$RESTORE_PMU" -eq 1 ]] && pm_args+=(--restore)
  [[ "$REBUILD_PMU" -eq 1 || "$FORCE" -eq 1 ]] && pm_args+=(--force)
  [[ "$SKIP_DOWNLOAD" -eq 1 ]] && pm_args+=(--skip-download)
  [[ -x "$BUILD_DIR/bin/ios16_sshd_launcher" ]] && pm_args+=(--launcher "$BUILD_DIR/bin/ios16_sshd_launcher")
  [[ -f "$BUILD_DIR/bin/libn71m_photosposterfix.dylib" ]] && pm_args+=(--photos-dylib "$BUILD_DIR/bin/libn71m_photosposterfix.dylib")
  [[ -f "$BUILD_DIR/bin/libn71m_posterfix.dylib" ]] && pm_args+=(--poster-dylib "$BUILD_DIR/bin/libn71m_posterfix.dylib")
  [[ -f "$BUILD_DIR/bin/libn71m_notesfix.dylib" ]] && pm_args+=(--notes-dylib "$BUILD_DIR/bin/libn71m_notesfix.dylib")
  [[ -f "$BUILD_DIR/bin/libn71m_bbvoice.dylib" ]] && pm_args+=(--bbvoice-dylib "$BUILD_DIR/bin/libn71m_bbvoice.dylib")
  [[ -f "$BUILD_DIR/bin/libn71m_vpfix.dylib" ]] && pm_args+=(--vpfix-dylib "$BUILD_DIR/bin/libn71m_vpfix.dylib")
  [[ -x "$BUILD_DIR/bin/sn2400_charger_daemon" ]] && pm_args+=(--charger-daemon "$BUILD_DIR/bin/sn2400_charger_daemon")
  telemetry_run_py "patch_pmu.py" "${pm_args[@]}"
  telemetry_send "install_success" "patch" "PATCH_DONE" "yigitzra1n.sh" "$LINENO" 0 "device_patched" ""
}

cmd_install_app() {
  TELEMETRY_STEP="INSTALL_APP"
  check_macos_host
  check_cli_tools
  ensure_python_venv
  local p_port=0
  if [[ "$PORT_EXPLICIT" -eq 1 ]]; then p_port="$DEVICE_PORT"; fi
  telemetry_run_py "install_yigitzra1n_app.py" \
    --root-dir "$ROOT_DIR" \
    --host "$DEVICE_HOST" \
    --port "$p_port"
}

_pick_a10_os_tag() {
  local board="$1"
  local ecid_raw="${2:-}"
  local ios_ver="${3:-}"
  if [[ "$ios_ver" == 26.* ]]; then
    echo "ios26"
    return 0
  elif [[ "$ios_ver" == 18.* ]]; then
    echo "ios18"
    return 0
  fi
  local tag=""
  tag="$(python3 -c '
import os, sys
from pathlib import Path

root, board, ecid_raw = Path(sys.argv[1]), sys.argv[2].lower(), sys.argv[3].strip()
def norm_ecid(s):
    s = s.strip()
    if not s:
        return ""
    if s.lower().startswith("0x"):
        return s[2:].upper().lstrip("0")
    if s.isdigit() and len(s) > 10:
        try:
            return format(int(s, 10), "X").lstrip("0")
        except Exception:
            pass
    return s.upper().lstrip("0")

want = norm_ecid(ecid_raw)
def marker_mtime(build_name, marker_name):
    broot = root / "build" / build_name / "boot"
    if not broot.is_dir():
        return -1.0
    best = -1.0
    for sub in broot.iterdir():
        if not sub.is_dir() or sub.name.startswith((".", "_")):
            continue
        if want and norm_ecid(sub.name) != want:
            continue
        mk = sub / marker_name
        if not mk.is_file():
            continue
        bf = sub / ".board"
        bval = bf.read_text(encoding="utf-8", errors="ignore").strip().lower() if bf.is_file() else ""
        if bval and bval != board:
            continue
        if not bval and build_name == "d111_ios26":
            continue
        best = max(best, mk.stat().st_mtime)
    return best

for mk in (".install_done", ".stage1_done"):
    t26 = marker_mtime("d111_ios26", mk)
    t18 = marker_mtime("d111_ios18", mk)
    if t26 >= 0 and t18 < 0:
        print("ios26"); sys.exit(0)
    if t18 >= 0 and t26 < 0:
        print("ios18"); sys.exit(0)
    if t26 >= 0 and t18 >= 0:
        print("ios26" if t26 >= t18 else "ios18"); sys.exit(0)

if (root / "build" / "d111_ios26").is_dir() and not (root / "build" / "d111_ios18").is_dir():
    print("ios26")
else:
    print("ios18")
' "$ROOT_DIR" "$board" "$ecid_raw" 2>/dev/null || true)"
  if [[ "$tag" == "ios26" || "$tag" == "ios18" ]]; then
    echo "$tag"
  elif [[ -d "$ROOT_DIR/build/d111_ios26" && ! -d "$ROOT_DIR/build/d111_ios18" ]]; then
    echo "ios26"
  else
    echo "ios18"
  fi
}

detect_v5_target() {
  if [[ "$TARGET_ID" != "auto" ]]; then
    echo "$TARGET_ID"
    return 0
  fi
  local irec=""
  if [[ "$(uname -s)" == "Darwin" && -x "$ROOT_DIR/tools/host_bin/macos-universal/irecovery" ]]; then
    irec="$ROOT_DIR/tools/host_bin/macos-universal/irecovery"
  elif [[ "$(uname -s)" == "Linux" && -x "$ROOT_DIR/tools/host_bin/linux-$(uname -m)/irecovery" ]]; then
    irec="$ROOT_DIR/tools/host_bin/linux-$(uname -m)/irecovery"
  elif [[ "$(uname -s)" == "Linux" && -x "$ROOT_DIR/tools/host_bin/linux-x86_64/irecovery" ]]; then
    irec="$ROOT_DIR/tools/host_bin/linux-x86_64/irecovery"
  fi
  [[ -n "$irec" ]] || irec="$(command -v irecovery 2>/dev/null || true)"
  if [[ -n "$irec" ]]; then
    local q=""
    q="$("$irec" -q 2>/dev/null || true)"
    if echo "$q" | grep -qi "CPID: 0x8010"; then
      local q_ecid=""
      q_ecid="$(echo "$q" | awk -F': ' 'toupper($1)=="ECID"{print $2; exit}' | tr -d '\r\n ')"
      if echo "$q" | grep -qiE "BDID: 0x0*e([[:space:]]|$)"; then
        echo "d111_$(_pick_a10_os_tag d111ap "$q_ecid")"
        return 0
      fi
      if echo "$q" | grep -qiE "BDID: 0x0*c([[:space:]]|$)"; then
        echo "d101_$(_pick_a10_os_tag d101ap "$q_ecid")"
        return 0
      fi
      if echo "$q" | grep -qiE "BDID: 0x0*a([[:space:]]|$)"; then
        echo "d11_$(_pick_a10_os_tag d11ap "$q_ecid")"
        return 0
      fi
      if echo "$q" | grep -qiE "BDID: 0x0*8([[:space:]]|$)"; then
        echo "d10_$(_pick_a10_os_tag d10ap "$q_ecid")"
        return 0
      fi
      echo "unsupported_a10"
      return 0
    fi
    if echo "$q" | grep -qiE "CPID: 0x800[03]"; then
      if echo "$q" | grep -qiE "BDID: 0x0*6([[:space:]]|$)"; then
        echo "n66_ios16"
        return 0
      fi
      if echo "$q" | grep -qiE "BDID: 0x0*4([[:space:]]|$)"; then
        echo "n71_ios16"
        return 0
      fi
      if echo "$q" | grep -qiE "BDID: 0x0*2([[:space:]]|$)"; then
        echo "unsupported:a9_bdid_0x02"
        return 0
      fi
      echo "n71_ios16"
      return 0
    fi
  fi
  local idev_info=""
  local -a _idev_cands=(/opt/homebrew/bin/ideviceinfo /usr/local/bin/ideviceinfo "$(command -v ideviceinfo 2>/dev/null || true)")
  if [[ "$(uname -s)" == "Darwin" ]]; then
    _idev_cands+=("$ROOT_DIR/tools/host_bin/macos-universal/ideviceinfo")
  fi
  for _cand in "${_idev_cands[@]}"; do
    if [[ -n "$_cand" && -x "$_cand" ]]; then
      idev_info="$_cand"
      break
    fi
  done
  if [[ -n "$idev_info" ]]; then
    local prod=""
    local ios_ver=""
    local ucid=""
    local idev_meta=""
    idev_meta="$(python3 -c '
import subprocess, sys
for extra in (["-s"], []):
    try:
        r = subprocess.run([sys.argv[1], *extra], capture_output=True, text=True, timeout=2.5)
        if r.returncode == 0 and r.stdout.strip():
            kv = {}
            for ln in r.stdout.splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    kv[k.strip()] = v.strip()
            if kv.get("ProductType"):
                print(kv.get("ProductType", "") + "|" + kv.get("ProductVersion", "") + "|" + kv.get("UniqueChipID", ""))
                break
    except Exception:
        pass
' "$idev_info" 2>/dev/null || true)"
    IFS='|' read -r prod ios_ver ucid <<< "$idev_meta"
    if [[ "$prod" == "iPhone9,4" ]]; then
      echo "d111_$(_pick_a10_os_tag d111ap "$ucid" "$ios_ver")"
      return 0
    elif [[ "$prod" == "iPhone9,3" ]]; then
      echo "d101_$(_pick_a10_os_tag d101ap "$ucid" "$ios_ver")"
      return 0
    elif [[ "$prod" == "iPhone9,2" ]]; then
      echo "d11_$(_pick_a10_os_tag d11ap "$ucid" "$ios_ver")"
      return 0
    elif [[ "$prod" == "iPhone9,1" ]]; then
      echo "d10_$(_pick_a10_os_tag d10ap "$ucid" "$ios_ver")"
      return 0
    elif [[ "$prod" == "iPhone8,2" ]]; then
      echo "n66_ios16"
      return 0
    elif [[ "$prod" == "iPhone8,1" ]]; then
      echo "n71_ios16"
      return 0
    elif [[ -n "$prod" ]]; then
      echo "unsupported:$prod"
      return 0
    fi
  fi
  if [[ -f "$ROOT_DIR/build/n66_ios16/hybrid_ipsw/098-68819-067.dmg" || -f "$ROOT_DIR/build/n66_ios16/kernelcache.release.n66.im4p" ]]; then
    if [[ ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
      echo "n66_ios16"
      return 0
    fi
  fi
  if [[ ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
    for _ov_b in d111 d101 d11 d10; do
      if [[ -f "$ROOT_DIR/build/d111_ios26/ygr_overlay_${_ov_b}ap.tar" || -f "$ROOT_DIR/build/d111_ios26/ygr_overlay_${_ov_b}.tar" ]]; then
        if [[ "$(_pick_a10_os_tag "${_ov_b}ap")" == "ios26" ]]; then
          echo "${_ov_b}_ios26"
          return 0
        fi
      fi
    done
  fi
  if [[ -f "$ROOT_DIR/build/d111_ios18/ygr_overlay_d111.tar" && ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
    echo "d111_ios18"
    return 0
  fi
  if [[ -f "$ROOT_DIR/build/d111_ios18/ygr_overlay_d101.tar" && ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
    echo "d101_ios18"
    return 0
  fi
  if [[ -f "$ROOT_DIR/build/d111_ios18/ygr_overlay_d11.tar" && ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
    echo "d11_ios18"
    return 0
  fi
  if [[ -f "$ROOT_DIR/build/d111_ios18/ygr_overlay_d10.tar" && ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
    echo "d10_ios18"
    return 0
  fi
  if [[ -d "$ROOT_DIR/build/d111_ios18/deps" && ! -f "$ROOT_DIR/build/hybrid_ipsw/098-68805-067.dmg" && ! -f "$ROOT_DIR/build/kernelcache.release.n71.im4p" ]]; then
    local _pb_b=""
    for _pb_f in "$ROOT_DIR"/build/d111_ios18/boot/*/.board; do
      [[ -f "$_pb_f" ]] && _pb_b="$(tr -d '[:space:]' < "$_pb_f" 2>/dev/null || true)"
    done
    if [[ "$_pb_b" == "d101ap" ]]; then
      echo "d101_ios18"
    elif [[ "$_pb_b" == "d11ap" ]]; then
      echo "d11_ios18"
    elif [[ "$_pb_b" == "d10ap" ]]; then
      echo "d10_ios18"
    else
      echo "d111_ios18"
    fi
    return 0
  fi
  echo "n71_ios16"
}

RESOLVED_TARGET="$(detect_v5_target)"
if [[ "$RESOLVED_TARGET" == unsupported* ]]; then
  echo "[!] Connected device ($RESOLVED_TARGET) is not supported by yigitzra1n v7 (supported: iPhone 6s N71/N71m, iPhone 6s Plus N66/N66m, iPhone 7 Plus D111/D11, iPhone 7 D101/D10)." >&2
  exit 1
fi
if [[ "$RESOLVED_TARGET" == "n66_ios16" ]]; then
  export YIGITZRA1N_TARGET_MODEL="n66"
  A9_MODEL="n66"
  A9_MODEL_LOW="n66"
  A9_MODEL_B_LOW="n66m"
  A9_LABEL="iPhone 6s Plus"
  A9_BOARDS_LABEL="N66AP / N66mAP"
  A9_BOARD_AP="n66ap"
  A9_BOARD_MAP="n66map"
  A9_IPSW_1588_GLOB="$IPSW_6SP_1588_GLOB"
  A9_IPSW_IP8_GLOB="$IPSW_IP8P_16716_GLOB"
  A9_OS_DMG="098-68819-067.dmg"
  A9_OUT_DIR="$BUILD_DIR/n66_ios16"
  HYBRID_DIR="$A9_OUT_DIR/hybrid_ipsw"
  SSH_RD_IPSW_DIR="$A9_OUT_DIR/ssh_ramdisk_ipsw"
  INSTALL_STATE_FILE="$A9_OUT_DIR/.install_state"
  A9_KC_NAME="kernelcache.release.n66"
  A9_KC_PATH="$A9_OUT_DIR/kernelcache.release.n66.im4p"
  A9_KC_REV_FILE="$A9_OUT_DIR/.kernel_rev"
  A9_KC_WANT_REV="n66_v8_m64_s2r_display_sn2400"
  A9_DT_REV_FILE="$A9_OUT_DIR/.n66ap_dt_rev"
  A9_DT_WANT_REV="n66_j71_v5_s2r_display_sn2400_usbchg"
  A9_IBOOT_SAMSUNG_KEY="f0b707909d366d044c07a350803a6b6b7a625eb74d16a59f3ff4229cf65d82bcdbb712ad3963548dbd6583abded281e8"
  export TELEMETRY_META="target=n66_ios16"
else
  export YIGITZRA1N_TARGET_MODEL="n71"
  A9_MODEL="n71"
  A9_MODEL_LOW="n71"
  A9_MODEL_B_LOW="n71m"
  A9_LABEL="iPhone 6s"
  A9_BOARDS_LABEL="N71AP / N71mAP"
  A9_BOARD_AP="n71ap"
  A9_BOARD_MAP="n71map"
  A9_IPSW_1588_GLOB="$IPSW_6S_1588_GLOB"
  A9_IPSW_IP8_GLOB="$IPSW_IP8_16716_GLOB"
  A9_OS_DMG="098-68805-067.dmg"
  A9_OUT_DIR="$BUILD_DIR"
  HYBRID_DIR="$BUILD_DIR/hybrid_ipsw"
  SSH_RD_IPSW_DIR="$BUILD_DIR/ssh_ramdisk_ipsw"
  INSTALL_STATE_FILE="$BUILD_DIR/.install_state"
  A9_KC_NAME="kernelcache.release.n71"
  A9_KC_PATH="$BUILD_DIR/kernelcache.release.n71.im4p"
  A9_KC_REV_FILE="$BUILD_DIR/.kernel_rev"
  A9_KC_WANT_REV="n71_v7_s2r_display_sn2400"
  A9_DT_REV_FILE="$BUILD_DIR/.n71ap_dt_rev"
  A9_DT_WANT_REV="n71_j71_v5_s2r_display_sn2400_usbchg"
  A9_IBOOT_SAMSUNG_KEY="5EC0997070B22C6CE066721686B7DFB3FFD2F42EED5ACF9BEC1AA86BB34BFB88E7AD4A5DFAB554D263049F00779EB22F"
fi
if [[ "$CMD" == "upgrade" ]]; then
  case "$RESOLVED_TARGET" in
    d111_ios18) RESOLVED_TARGET="d111_ios26" ;;
    d101_ios18) RESOLVED_TARGET="d101_ios26" ;;
    d11_ios18)  RESOLVED_TARGET="d11_ios26" ;;
    d10_ios18)  RESOLVED_TARGET="d10_ios26" ;;
    n71_ios16)
      if [[ "$TARGET_ID" == "auto" ]]; then
        _up_board=""
        for _up_f in "$ROOT_DIR"/build/d111_ios26/boot/*/.board "$ROOT_DIR"/build/d111_ios18/boot/*/.board; do
          [[ -f "$_up_f" ]] && _up_board="$(tr -d '[:space:]' < "$_up_f" 2>/dev/null || true)"
        done
        case "$_up_board" in
          d111ap) RESOLVED_TARGET="d111_ios26" ;;
          d101ap) RESOLVED_TARGET="d101_ios26" ;;
          d11ap)  RESOLVED_TARGET="d11_ios26" ;;
          d10ap)  RESOLVED_TARGET="d10_ios26" ;;
        esac
      fi
      ;;
  esac
fi
if [[ "$RESOLVED_TARGET" == "d111_ios18" || "$RESOLVED_TARGET" == "d101_ios18" || "$RESOLVED_TARGET" == "d11_ios18" || "$RESOLVED_TARGET" == "d10_ios18" || "$RESOLVED_TARGET" == "d111_ios26" || "$RESOLVED_TARGET" == "d101_ios26" || "$RESOLVED_TARGET" == "d11_ios26" || "$RESOLVED_TARGET" == "d10_ios26" ]]; then
  A10_BOARD="d111ap"
  A10_SHORT="d111"
  A10_LABEL="iPhone 7 Plus"
  A10_IOS_VER="18.7.12"
  A10_TAG="ios18"
  A10_TOOLS_DIR="$ROOT_DIR/targets/d111_ios18/tools"
  A10_PIPELINE_MOD="a10_pipeline"
  A10_PIPELINE_PY="$A10_TOOLS_DIR/a10_pipeline.py"
  A10_BUILD_DIR="$ROOT_DIR/build/d111_ios18"
  A10_EXTRA_ARGS=()
  if [[ "$RESOLVED_TARGET" == "d101_ios18" ]]; then
    A10_BOARD="d101ap"
    A10_SHORT="d101"
    A10_LABEL="iPhone 7 Intel (Experimental)"
    echo "[*] Experimental target: iPhone 7 Intel (D101AP · iPhone9,3)."
  elif [[ "$RESOLVED_TARGET" == "d11_ios18" ]]; then
    A10_BOARD="d11ap"
    A10_SHORT="d11"
    A10_LABEL="iPhone 7 Plus Qualcomm (Experimental)"
    echo "[*] Experimental target (untested on live hardware): iPhone 7 Plus Qualcomm (D11AP · iPhone9,2)."
  elif [[ "$RESOLVED_TARGET" == "d10_ios18" ]]; then
    A10_BOARD="d10ap"
    A10_SHORT="d10"
    A10_LABEL="iPhone 7 Qualcomm (Experimental)"
    echo "[*] Experimental target (untested on live hardware): iPhone 7 Qualcomm (D10AP · iPhone9,1)."
  elif [[ "$RESOLVED_TARGET" == "d111_ios26" ]]; then
    A10_BOARD="d111ap"
    A10_SHORT="d111"
    A10_LABEL="iPhone 7 Plus Intel (iOS 26.7.5)"
    A10_IOS_VER="26.7.5"
    A10_TAG="ios26"
    A10_TOOLS_DIR="$ROOT_DIR/targets/d111_ios26/tools"
    A10_PIPELINE_MOD="a10_pipeline_ios26"
    A10_PIPELINE_PY="$A10_TOOLS_DIR/a10_pipeline_ios26.py"
    A10_BUILD_DIR="$ROOT_DIR/build/d111_ios26"
    [[ -n "${YIGITZRA1N_IPSW_DIR:-}" ]] && A10_EXTRA_ARGS+=(--ipsw-dir "$YIGITZRA1N_IPSW_DIR")
    echo "[*] Target: iPhone 7 Plus Intel iOS 26.7.5 (D111AP · iPhone9,4)."
  elif [[ "$RESOLVED_TARGET" == "d101_ios26" ]]; then
    A10_BOARD="d101ap"
    A10_SHORT="d101"
    A10_LABEL="iPhone 7 Intel (iOS 26.7.5 · Experimental)"
    A10_IOS_VER="26.7.5"
    A10_TAG="ios26"
    A10_TOOLS_DIR="$ROOT_DIR/targets/d111_ios26/tools"
    A10_PIPELINE_MOD="a10_pipeline_ios26"
    A10_PIPELINE_PY="$A10_TOOLS_DIR/a10_pipeline_ios26.py"
    A10_BUILD_DIR="$ROOT_DIR/build/d111_ios26"
    [[ -n "${YIGITZRA1N_IPSW_DIR:-}" ]] && A10_EXTRA_ARGS+=(--ipsw-dir "$YIGITZRA1N_IPSW_DIR")
    echo "[*] Experimental target: iPhone 7 Intel iOS 26.7.5 (D101AP · iPhone9,3)."
  elif [[ "$RESOLVED_TARGET" == "d11_ios26" ]]; then
    A10_BOARD="d11ap"
    A10_SHORT="d11"
    A10_LABEL="iPhone 7 Plus Qualcomm (iOS 26.7.5 · Experimental)"
    A10_IOS_VER="26.7.5"
    A10_TAG="ios26"
    A10_TOOLS_DIR="$ROOT_DIR/targets/d111_ios26/tools"
    A10_PIPELINE_MOD="a10_pipeline_ios26"
    A10_PIPELINE_PY="$A10_TOOLS_DIR/a10_pipeline_ios26.py"
    A10_BUILD_DIR="$ROOT_DIR/build/d111_ios26"
    [[ -n "${YIGITZRA1N_IPSW_DIR:-}" ]] && A10_EXTRA_ARGS+=(--ipsw-dir "$YIGITZRA1N_IPSW_DIR")
    echo "[*] Experimental target: iPhone 7 Plus Qualcomm iOS 26.7.5 (D11AP · iPhone9,2)."
  elif [[ "$RESOLVED_TARGET" == "d10_ios26" ]]; then
    A10_BOARD="d10ap"
    A10_SHORT="d10"
    A10_LABEL="iPhone 7 Qualcomm (iOS 26.7.5 · Experimental)"
    A10_IOS_VER="26.7.5"
    A10_TAG="ios26"
    A10_TOOLS_DIR="$ROOT_DIR/targets/d111_ios26/tools"
    A10_PIPELINE_MOD="a10_pipeline_ios26"
    A10_PIPELINE_PY="$A10_TOOLS_DIR/a10_pipeline_ios26.py"
    A10_BUILD_DIR="$ROOT_DIR/build/d111_ios26"
    [[ -n "${YIGITZRA1N_IPSW_DIR:-}" ]] && A10_EXTRA_ARGS+=(--ipsw-dir "$YIGITZRA1N_IPSW_DIR")
    echo "[*] Experimental target: iPhone 7 Qualcomm iOS 26.7.5 (D10AP · iPhone9,1)."
  fi
  export YIGITZRA1N_DEVICE_SOC="t8010"
  export TELEMETRY_META="target=${RESOLVED_TARGET}"
  case "$CMD" in
    uninstall)
      echo "[!] 'uninstall' uses the A9 SSH RamDisk flow and is only for iPhone 6s / 6s Plus." >&2
      echo "    For $A10_LABEL (A10 / iOS ${A10_IOS_VER}), put the phone in DFU and restore stock iOS 15.8.8 via Finder, iTunes, or idevicerestore -e." >&2
      echo "    WARNING: restoring stock iOS erases all data on the device." >&2
      exit 1
      ;;
    ssh-ramdisk)
      echo "[!] 'ssh-ramdisk' uses the A9 SSH RamDisk flow and is only for iPhone 6s / 6s Plus." >&2
      exit 1
      ;;
    patch|patch-all|patch_all|patch-pmu|patch_pmu|patch-sileo|patch_sileo|patch-thermal|patch_thermal|fix-sileo|fix_sileo)
      echo "[!] '$CMD' applies A9 (iPhone 6s / 6s Plus) PMU & RootFS patches and is not used on $A10_LABEL (iOS ${A10_IOS_VER})." >&2
      echo "    On $A10_LABEL, install fixes from yigitzra1n.app -> Updates on the device, or run:" >&2
      echo "      ./yigitzra1n.sh prepare --target $RESOLVED_TARGET --force" >&2
      exit 1
      ;;
    doctor|prepare|install|upgrade|boot|update-os|patch)
      if [[ "$CMD" == "patch" && "$A10_TAG" == "ios26" ]]; then
        echo "[!] 'patch' over USB SSH is currently supported for iPhone 6s/6s Plus (iOS 16) and iPhone 7/7 Plus (iOS 18.7.12)." >&2
        exit 1
      fi
      if [[ "$CMD" == "prepare" || "$CMD" == "install" || "$CMD" == "upgrade" || "$CMD" == "boot" || "$CMD" == "update-os" || "$CMD" == "patch" ]]; then
        check_macos_host
        check_cli_tools
        ensure_python_venv
      fi
      local_py="$VENV_PY"
      [[ -x "$local_py" ]] || local_py="python3"
      if [[ "$(uname -s)" == "Linux" && ( "$CMD" == "install" || "$CMD" == "upgrade" || "$CMD" == "boot" ) ]]; then
        if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
          if ! _has_linux_pongo_udev; then
            _ensure_linux_udev_rules || true
          fi
        fi
        if [[ ( "$CMD" == "install" || "$CMD" == "upgrade" ) && ! -S /var/run/usbmuxd ]] && ! pgrep -x usbmuxd >/dev/null 2>&1; then
          if command -v systemctl >/dev/null 2>&1; then
            systemctl start usbmuxd >/dev/null 2>&1 || true
          fi
          if [[ ! -S /var/run/usbmuxd ]] && ! pgrep -x usbmuxd >/dev/null 2>&1 && [[ -t 0 ]]; then
            echo "[!] Linux usbmuxd is not running (/var/run/usbmuxd missing)."
            printf "    Start usbmuxd now with sudo? [Y/n]: "
            read -r _mux_ans
            if [[ -z "$_mux_ans" || "$_mux_ans" =~ ^[Yy] ]]; then
              sudo systemctl start usbmuxd || true
              sleep 1
            fi
          fi
          if [[ ! -S /var/run/usbmuxd ]] && ! pgrep -x usbmuxd >/dev/null 2>&1; then
            echo "[ERROR] Linux usbmuxd is not running (/var/run/usbmuxd missing)." >&2
            echo "        $A10_LABEL $CMD requires usbmuxd for USB transfer (iproxy)." >&2
            echo "        Start it first: sudo systemctl start usbmuxd   (or: sudo usbmuxd -f)" >&2
            exit 1
          fi
        fi
      fi
      if [[ "${FORCE:-0}" -ne 1 && ( "$CMD" == "install" || "$CMD" == "upgrade" || "$CMD" == "boot" ) ]]; then
        if [[ "$A10_TAG" == "ios26" ]]; then
          "$local_py" "$A10_PIPELINE_PY" doctor --board "$A10_BOARD" --check-ready "$CMD" ${A10_EXTRA_ARGS[@]+"${A10_EXTRA_ARGS[@]}"} || exit $?
        else
          _a10_pf_miss=()
          if [[ "$CMD" == "install" ]]; then
            for _pf in "$A10_BUILD_DIR/ygr_binpack.dmg" "$A10_BUILD_DIR/ygr_a10_stage1_rd.dmg" "$A10_BUILD_DIR/ygr_a10_installer_rd.dmg" "$A10_BUILD_DIR/ygr_overlay_${A10_SHORT}.tar"; do
              [[ -s "$_pf" ]] || _a10_pf_miss+=("$_pf")
            done
            if [[ "${#_a10_pf_miss[@]}" -gt 0 ]]; then
              echo "[ERROR] Missing prepared artifacts for $A10_LABEL install:" >&2
              printf '        - %s\n' "${_a10_pf_miss[@]}" >&2
              echo "        Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
              exit 1
            fi
          else
            [[ -s "$A10_BUILD_DIR/ygr_binpack.dmg" ]] || _a10_pf_miss+=("$A10_BUILD_DIR/ygr_binpack.dmg")
            [[ -s "$A10_BUILD_DIR/deps/built/custom_sep.im4p" ]] || _a10_pf_miss+=("$A10_BUILD_DIR/deps/built/custom_sep.im4p")
            if [[ "${#_a10_pf_miss[@]}" -gt 0 ]]; then
              echo "[ERROR] Missing prepared artifacts for $A10_LABEL boot:" >&2
              printf '        - %s\n' "${_a10_pf_miss[@]}" >&2
              echo "        Run './yigitzra1n.sh prepare --target $RESOLVED_TARGET' first." >&2
              exit 1
            fi
            _a10_boot_ok=0
            for _bd_m in "$A10_BUILD_DIR"/boot/*/.install_done; do
              [[ -f "$_bd_m" ]] || continue
              _bd_d="$(dirname "$_bd_m")"
              _bd_b="$(tr -d '[:space:]' < "$_bd_d/.board" 2>/dev/null || true)"
              if [[ -n "$_bd_b" && "$_bd_b" == "$A10_BOARD" && -s "$_bd_d/llb.img4" ]]; then
                _a10_boot_ok=1
                break
              fi
            done
            if [[ "$_a10_boot_ok" -eq 0 ]]; then
              echo "[ERROR] No completed installation found for $A10_LABEL (missing .install_done marker)." >&2
              echo "        Run './yigitzra1n.sh install --target $RESOLVED_TARGET' first (or pass --force if already installed on v6.2.2 or earlier)." >&2
              exit 1
            fi
          fi
        fi
      fi
      _a10_t0="$(date +%s)"
      if [[ "$CMD" == "install" ]]; then
        _a10_stage1_done=0
        _a10_qc_ok=1
        if [[ "$A10_BOARD" == "d10ap" || "$A10_BOARD" == "d11ap" ]]; then
          [[ -f "$A10_BUILD_DIR/deps/built/.qc_relink_v3" ]] || _a10_qc_ok=0
        fi
        if [[ "${FORCE:-0}" -ne 1 && "$_a10_qc_ok" -eq 1 ]]; then
          _a10_live_ecid=""
          _a10_live_ecid="$("$local_py" -c 'import importlib, sys; sys.path.insert(0, sys.argv[1]); mod = importlib.import_module(sys.argv[2]); print(mod.detect_connected_ecid(sys.argv[3]))' "$A10_TOOLS_DIR" "$A10_PIPELINE_MOD" "$A10_BOARD" 2>/dev/null | tr -d '\r\n' || true)"
          if [[ -n "$_a10_live_ecid" ]]; then
            _s1d="$A10_BUILD_DIR/boot/$_a10_live_ecid"
            _s1b="$(tr -d '[:space:]' < "$_s1d/.board" 2>/dev/null || true)"
            if [[ -f "$_s1d/.stage1_done" && -n "$_s1b" && "$_s1b" == "$A10_BOARD" && -f "$_s1d/llb.img4" && -f "$_s1d/preboot.tar" ]] && grep -qE '"(device_apticket|tss_device_nonc)"' "$_s1d/.bundle_meta.json" 2>/dev/null; then
              _a10_stage1_done=1
            fi
          else
            _s1_hits=0
            for _s1m in "$A10_BUILD_DIR"/boot/*/.stage1_done; do
              _s1d="$(dirname "$_s1m")"
              _s1b="$(tr -d '[:space:]' < "$_s1d/.board" 2>/dev/null || true)"
              if [[ -f "$_s1m" && -n "$_s1b" && "$_s1b" == "$A10_BOARD" && -f "$_s1d/llb.img4" && -f "$_s1d/preboot.tar" ]] && grep -qE '"(device_apticket|tss_device_nonc)"' "$_s1d/.bundle_meta.json" 2>/dev/null; then
                _s1_hits=$((_s1_hits + 1))
              fi
            done
            [[ "$_s1_hits" -eq 1 ]] && _a10_stage1_done=1
          fi
        fi
        if [[ "$_a10_stage1_done" -eq 1 ]]; then
          echo "[*] STEP 1/2 (Preboot Bootstrap) already completed — resuming directly at STEP 2/2 (pass --force to re-run STEP 1/2)."
        else
          TELEMETRY_STEP="A10_INSTALL_STAGE1"
          prompt_dfu "STEP 1/2: Preboot Bootstrap — $A10_LABEL (DFU Mode)"
          telemetry_run_py "$A10_PIPELINE_PY" install --board "$A10_BOARD" --stage 1 ${A10_EXTRA_ARGS[@]+"${A10_EXTRA_ARGS[@]}"}
          echo ""
          echo "[+] STEP 1/2 complete! Wait a few seconds for device reboot, then enter DFU for STEP 2/2."
          sleep 4
        fi
        TELEMETRY_STEP="A10_INSTALL_STAGE2"
        prompt_dfu "STEP 2/2: Install iOS ${A10_IOS_VER} & APFS Split — $A10_LABEL (DFU Mode)"
        telemetry_run_py "$A10_PIPELINE_PY" install --board "$A10_BOARD" --stage 2 ${A10_EXTRA_ARGS[@]+"${A10_EXTRA_ARGS[@]}"}
        _a10_dur=$(( $(date +%s) - _a10_t0 ))
        TELEMETRY_DURATION_S="$_a10_dur" telemetry_send "install_success" "install" "INSTALL_DONE" "yigitzra1n.sh" "$LINENO" 0 "installed_${A10_TAG}" ""
        telemetry_mark_reported
        exit 0
      elif [[ "$CMD" == "upgrade" ]]; then
        TELEMETRY_STEP="A10_UPGRADE_IOS26"
        prompt_dfu "Upgrade iOS 18 -> iOS 26.7.5 (Keep Data) — $A10_LABEL (DFU Mode)"
      elif [[ "$CMD" == "boot" ]]; then
        TELEMETRY_STEP="A10_BOOT"
        prompt_dfu "Tethered Boot — $A10_LABEL · iOS ${A10_IOS_VER} (DFU Mode)"
      elif [[ "$CMD" == "update-os" ]]; then
        TELEMETRY_STEP="A10_UPDATE_OS"
        prompt_dfu "Update SystemOS Cryptex (os.dmg) — $A10_LABEL (DFU Mode)"
      elif [[ "$CMD" == "prepare" ]]; then
        TELEMETRY_STEP="A10_PREPARE"
      elif [[ "$CMD" == "patch" ]]; then
        TELEMETRY_STEP="A10_PATCH"
      else
        TELEMETRY_STEP="DOCTOR"
      fi
      A10_ARGS=("$CMD" --board "$A10_BOARD")
      if [[ ( "$CMD" == "prepare" || "$CMD" == "upgrade" || "$CMD" == "boot" || "$CMD" == "patch" ) && "${FORCE:-0}" -eq 1 ]]; then
        A10_ARGS+=(--force)
      fi
      if [[ "${#A10_EXTRA_ARGS[@]}" -gt 0 ]]; then
        A10_ARGS+=("${A10_EXTRA_ARGS[@]}")
      fi
      if [[ -n "${BOOT_ARGS:-}" ]]; then
        A10_ARGS+=(--boot-args "$BOOT_ARGS")
      elif [[ "$CMD" == "boot" && "$A10_TAG" == "ios26" ]]; then
        if [[ "${QUIET:-1}" -eq 0 ]]; then
          A10_ARGS+=(--boot-args "-v wdt=-1 wlan.factory=1 fips_mode=0x40")
        else
          A10_ARGS+=(--boot-args "wdt=-1 wlan.factory=1 fips_mode=0x40")
        fi
      elif [[ "$CMD" == "boot" && "${QUIET:-1}" -eq 0 ]]; then
        A10_ARGS+=(--boot-args "-v wdt=-1 wlan.factory=1")
      fi
      telemetry_run_py "$A10_PIPELINE_PY" "${A10_ARGS[@]}"
      _a10_dur=$(( $(date +%s) - _a10_t0 ))
      if [[ "$CMD" == "prepare" ]]; then
        TELEMETRY_DURATION_S="$_a10_dur" telemetry_send "install_success" "prepare" "PREPARE_DONE" "yigitzra1n.sh" "$LINENO" 0 "prepared_${A10_TAG}" ""
      elif [[ "$CMD" == "upgrade" ]]; then
        TELEMETRY_DURATION_S="$_a10_dur" telemetry_send "install_success" "upgrade" "UPGRADE_DONE" "yigitzra1n.sh" "$LINENO" 0 "upgraded_${A10_TAG}" ""
      elif [[ "$CMD" == "boot" ]]; then
        TELEMETRY_DURATION_S="$_a10_dur" telemetry_send "install_success" "boot" "BOOT_DONE" "yigitzra1n.sh" "$LINENO" 0 "booted_${A10_TAG}" ""
      elif [[ "$CMD" == "patch" ]]; then
        TELEMETRY_DURATION_S="$_a10_dur" telemetry_send "install_success" "patch" "PATCH_DONE" "yigitzra1n.sh" "$LINENO" 0 "patched_${A10_TAG}" ""
      fi
      telemetry_mark_reported
      exit 0
      ;;
  esac
fi

case "$CMD" in
  doctor)       cmd_doctor ;;
  prepare)      cmd_prepare ;;
  install)      cmd_install ;;
  upgrade)
    echo "[!] 'upgrade' (iOS 18 -> iOS 26.7.5 Keep Data) is only for A10 devices (iPhone 7 / 7 Plus)." >&2
    echo "    Pass --target d111_ios26 (or connect your iPhone 7 / 7 Plus) to upgrade." >&2
    exit 1
    ;;
  boot)         cmd_boot ;;
  patch|patch-all|patch_all|patch-pmu|patch_pmu|patch-sileo|patch_sileo|patch-thermal|patch_thermal|fix-sileo|fix_sileo) cmd_patch ;;
  install-app|install_app) cmd_install_app ;;
  sideload)     cmd_sideload ;;
  panic-check)  cmd_panic_check ;;
  panic-send)   cmd_panic_send ;;
  export-block) cmd_export_block ;;
  import-block) cmd_import_block ;;
  ssh-ramdisk)  cmd_ssh_ramdisk ;;
  fetch-preboot) cmd_fetch_preboot ;;
  uninstall)    cmd_uninstall ;;
  message)      cmd_message ;;
  messages)     cmd_messages ;;
  id|client-id|whoami) cmd_id ;;
  clean)        cmd_clean ;;
  *) echo "[ERROR] Unknown command: $CMD" >&2; usage; exit 2 ;;
esac
