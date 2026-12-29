#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/scripts/telemetry.sh"
trap 'telemetry_trap_err "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_3_BUILD}" "build_all.sh" "$LINENO" "$?" "${BASH_COMMAND:-}"' ERR
BUILD_DIR="$ROOT_DIR/build"
BIN_DIR="$BUILD_DIR/bin"
HOST_OS="$(uname -s)"
HOST_ARCH="$(uname -m)"
HOST_TOOL_DIR="$ROOT_DIR/tools/host_bin"
if [[ "$HOST_OS" == "Linux" && -d "$ROOT_DIR/tools/host_bin/linux-$HOST_ARCH" ]]; then
  HOST_TOOL_DIR="$ROOT_DIR/tools/host_bin/linux-$HOST_ARCH"
elif [[ "$HOST_OS" == "Linux" && -d "$ROOT_DIR/tools/host_bin/linux-x86_64" ]]; then
  HOST_TOOL_DIR="$ROOT_DIR/tools/host_bin/linux-x86_64"
fi
if [[ "$HOST_OS" == "Linux" && -d "$HOST_TOOL_DIR" ]]; then
  if [[ ":$PATH:" != *":$HOST_TOOL_DIR:"* ]]; then
    export PATH="$HOST_TOOL_DIR:$PATH"
  fi
  if [[ ":${LD_LIBRARY_PATH:-}:" != *":$HOST_TOOL_DIR:"* ]]; then
    export LD_LIBRARY_PATH="$HOST_TOOL_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  fi
fi
mkdir -p "$BUILD_DIR/.tmp" "$BIN_DIR"

CURRENT_STEP="build_init"

is_up_to_date() {
  [[ "${YIGITZRA1N_FORCE_REBUILD:-0}" == "1" ]] && return 1
  local out_file="$1"
  shift
  [[ -s "$out_file" ]] || return 1
  local dep
  for dep in "$0" "$@"; do
    [[ -n "$dep" && -e "$dep" && "$dep" -nt "$out_file" ]] && return 1
  done
  return 0
}

sign_ios_bin() {
  local target="$1"
  local ent="${2:-}"
  local ident="${3:-$(basename "$target")}"
  if [[ "$HOST_OS" == "Darwin" ]]; then
    if [[ -n "$ent" ]]; then
      codesign -f -s - --entitlements "$ent" --generate-entitlement-der "$target"
    else
      codesign -f -s - "$target"
    fi
  else
    local ldid_bin
    ldid_bin="$(command -v ldid 2>/dev/null || printf '%s' "$HOST_TOOL_DIR/ldid")"
    if [[ -n "$ent" ]]; then
      "$ldid_bin" -Cadhoc -I"$ident" -S"$ent" -Hsha256 "$target"
    else
      "$ldid_bin" -Cadhoc -I"$ident" -S -Hsha256 "$target"
    fi
  fi
}

run_logged() {
  local line_no="$1"
  shift
  local logf="$BUILD_DIR/.tmp/build_step.log"
  local rc=0
  set +e
  "$@" >"$logf" 2>&1
  rc=$?
  set -e
  if [[ "$HOST_OS" == "Darwin" && "$rc" -ne 0 && "$1" == "clang" ]]; then
    local can_classic=1
    local arg
    for arg in "$@"; do
      if [[ "$arg" == "-c" || "$arg" == "-Wl,-ld_classic" ]]; then
        can_classic=0
        break
      fi
    done
    if [[ "$can_classic" -eq 1 ]]; then
      local log_classic="$BUILD_DIR/.tmp/build_step_classic.log"
      local rc2=0
      set +e
      "$@" -Wl,-ld_classic >"$log_classic" 2>&1
      rc2=$?
      set -e
      if [[ "$rc2" -eq 0 ]]; then
        cat "$log_classic"
        rm -f "$logf" "$log_classic"
        return 0
      fi
      rm -f "$log_classic"
    fi
  fi
  if [[ "$rc" -ne 0 ]]; then
    cat "$logf" >&2 || true
    local err_tail=""
    err_tail="$(python3 - "$logf" <<'PY' 2>/dev/null || true
import pathlib, re, sys
lines = [l.strip() for l in pathlib.Path(sys.argv[1]).read_text(errors="ignore").splitlines() if l.strip()]
picked = [l for l in lines if re.search(r"(fatal error:|error:|ld:|Undefined symbols)", l)]
tail = picked[-3:] if picked else lines[-4:]
print(" | ".join(tail)[:210])
PY
)"
    telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_3_BUILD}" "build_all.sh" "$line_no" "$rc" "build_step_failed" "${CURRENT_STEP}: ${err_tail:-exit $rc}"
    telemetry_mark_reported
    exit "$rc"
  fi
  if [[ -s "$logf" ]]; then
    cat "$logf"
  fi
  return 0
}

CURRENT_STEP="1/20 fast_dns.dylib"
if [[ "$HOST_OS" == "Darwin" ]]; then
  if is_up_to_date "$BIN_DIR/fast_dns.dylib" "$ROOT_DIR/src/fast_dns.c"; then
    echo "[1/20] fast_dns.dylib up to date."
  else
    echo "[1/20] Building fast_dns.dylib (macOS local DNS + TSS RootTicket hash interposer)..."
    run_logged "$LINENO" clang -O2 -dynamiclib -Wall -Wextra \
      "$ROOT_DIR/src/fast_dns.c" -lcurl \
      -o "$BIN_DIR/fast_dns.dylib"
    codesign -f -s - "$BIN_DIR/fast_dns.dylib" 2>/dev/null || true
  fi
else
  echo "[1/20] Skipping fast_dns.dylib on Linux (static turdus_merula uses local_server TSS proxy)..."
fi

CURRENT_STEP="2/20 hw_init_probe.bin"
if is_up_to_date "$BIN_DIR/hw_init_probe.bin" "$ROOT_DIR/src/hw_init_probe.c"; then
  echo "[2/20] hw_init_probe.bin up to date."
else
  echo "[2/20] Building hw_init_probe.bin (PongoOS ARM64 kext bundle: Touch+WLAN+BT+CamLDO+SN2400+BootLogo)..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    run_logged "$LINENO" clang -target arm64-apple-darwin -Os -mkernel -ffreestanding -fno-stack-protector \
      -Wall -Wextra -Wl,-kext -Wl,-undefined,dynamic_lookup -nostdlib \
      "$ROOT_DIR/src/hw_init_probe.c" \
      -o "$BIN_DIR/hw_init_probe.bin"
  else
    APPLE_LD="$(command -v arm64-apple-darwin-ld 2>/dev/null || printf '%s' "$HOST_TOOL_DIR/arm64-apple-darwin-ld")"
    APPLE_LD_FLAG="-fuse-ld=$APPLE_LD"
    if clang --help 2>/dev/null | grep -q -- '--ld-path'; then
      APPLE_LD_FLAG="--ld-path=$APPLE_LD"
    fi
    run_logged "$LINENO" clang -target arm64-apple-darwin "$APPLE_LD_FLAG" -Os -mkernel -ffreestanding -fno-stack-protector \
      -Wall -Wextra -Wl,-kext -Wl,-undefined,dynamic_lookup -nostdlib \
      "$ROOT_DIR/src/hw_init_probe.c" \
      -o "$BIN_DIR/hw_init_probe.bin"
  fi
fi

IOS_SDK=""
if ! IOS_SDK="$(python3 "$ROOT_DIR/scripts/prepare_ios_sdk.py" "$ROOT_DIR")"; then
  echo "[!] No iPhoneOS SDK found." >&2
  telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_3_BUILD}" "build_all.sh" "$LINENO" 1 "missing_iphoneos_sdk" "Neither iPhoneOS SDK nor CommandLineTools SDK found"
  telemetry_mark_reported
  exit 1
fi
echo "[*] Using iOS SDK: $IOS_SDK"

if [[ "$HOST_OS" == "Darwin" ]]; then
  CLANG=(clang -isysroot "$IOS_SDK" -target arm64-apple-ios15.0 -O2 -Wall -Wextra)
else
  CLANG=(clang -isysroot "$IOS_SDK" -target arm64-apple-ios15.0 -fuse-ld=lld -Wl,-headerpad_max_install_names -O2 -Wall -Wextra)
fi

CURRENT_STEP="3/20 sn2400_charger_daemon"
if is_up_to_date "$BIN_DIR/sn2400_charger_daemon" "$ROOT_DIR/src/sn2400_charger_daemon.c" "$ROOT_DIR/entitlements/sn2400_charger_daemon.entitlements.plist"; then
  echo "[3/20] sn2400_charger_daemon up to date."
else
  echo "[3/20] Building sn2400_charger_daemon (v11: boot clock, D2255 rails, AOP, 500mA default, 1000mA opt-in)..."
  run_logged "$LINENO" "${CLANG[@]}" -framework CoreFoundation \
    "$ROOT_DIR/src/sn2400_charger_daemon.c" \
    -o "$BIN_DIR/sn2400_charger_daemon"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/sn2400_charger_daemon" "$ROOT_DIR/entitlements/sn2400_charger_daemon.entitlements.plist"
fi

CURRENT_STEP="4/20 libn71m_avgestalt.dylib"
if is_up_to_date "$BIN_DIR/libn71m_avgestalt.dylib" "$ROOT_DIR/src/libn71m_avgestalt.m"; then
  echo "[4/20] libn71m_avgestalt.dylib up to date."
else
  echo "[4/20] Building libn71m_avgestalt.dylib (Camera & Preferences N71/N71m capability fix)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -framework Foundation \
    -install_name /usr/lib/libn71m_avgestalt.dylib \
    "$ROOT_DIR/src/libn71m_avgestalt.m" \
    -o "$BIN_DIR/libn71m_avgestalt.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_avgestalt.dylib"
fi

CURRENT_STEP="5/20 libn71m_tipsmodel.dylib"
if is_up_to_date "$BIN_DIR/libn71m_tipsmodel.dylib" "$ROOT_DIR/src/libn71m_tipsmodel.m"; then
  echo "[5/20] libn71m_tipsmodel.dylib up to date."
else
  echo "[5/20] Building libn71m_tipsmodel.dylib (Tips.app / tipsd A1905 model hook)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -framework Foundation \
    -install_name /usr/lib/libn71m_tipsmodel.dylib \
    "$ROOT_DIR/src/libn71m_tipsmodel.m" \
    -o "$BIN_DIR/libn71m_tipsmodel.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_tipsmodel.dylib"
fi

CURRENT_STEP="6/20 sleepd_stub"
if is_up_to_date "$BIN_DIR/sleepd_stub" "$ROOT_DIR/src/sleepd_stub.c" "$ROOT_DIR/entitlements/sleepd_stub.entitlements.plist"; then
  echo "[6/20] sleepd_stub up to date."
else
  echo "[6/20] Building sleepd_stub..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/sleepd_stub.c" -o "$BIN_DIR/sleepd_stub"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/sleepd_stub" "$ROOT_DIR/entitlements/sleepd_stub.entitlements.plist"
fi

CURRENT_STEP="7/20 ios16_sshd_launcher"
if is_up_to_date "$BIN_DIR/ios16_sshd_launcher" "$ROOT_DIR/src/ios16_sshd_launcher.c" "$ROOT_DIR/src/ygr_sudo_crypt.h" "$ROOT_DIR/src/ygr_sudo_proto.h" "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"; then
  echo "[7/20] ios16_sshd_launcher up to date."
else
  echo "[7/20] Building ios16_sshd_launcher (native Mach-O OpenSSH bootstrapper, zero /bin/sh dependency)..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/ios16_sshd_launcher.c" -o "$BIN_DIR/ios16_sshd_launcher"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/ios16_sshd_launcher" "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"
fi

CURRENT_STEP="8/20 ssh_rd_init"
if is_up_to_date "$BIN_DIR/ssh_rd_init" "$ROOT_DIR/src/ssh_rd_init.c" "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"; then
  echo "[8/20] ssh_rd_init up to date."
else
  echo "[8/20] Building ssh_rd_init (native Mach-O Maintenance SSH RamDisk supervisor)..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/ssh_rd_init.c" -o "$BIN_DIR/ssh_rd_init"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/ssh_rd_init" "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"
fi

CURRENT_STEP="9/20 rd_reset_apfs"
if is_up_to_date "$BIN_DIR/rd_reset_apfs" "$ROOT_DIR/src/rd_reset_apfs.c" "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"; then
  echo "[9/20] rd_reset_apfs up to date."
else
  echo "[9/20] Building rd_reset_apfs (native SSH RamDisk unmount + APFS container reset helper)..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/rd_reset_apfs.c" -o "$BIN_DIR/rd_reset_apfs"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/rd_reset_apfs" "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"
fi

CURRENT_STEP="10/20 yigitzra1n_givemeroot"
if is_up_to_date "$BIN_DIR/yigitzra1n_givemeroot" "$ROOT_DIR/src/yigitzra1n_givemeroot.c" "$ROOT_DIR/entitlements/givemeroot.entitlements.plist"; then
  echo "[10/20] yigitzra1n_givemeroot up to date."
else
  echo "[10/20] Building yigitzra1n_givemeroot (Sileo root bridge for nosuid RootFS)..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/yigitzra1n_givemeroot.c" -o "$BIN_DIR/yigitzra1n_givemeroot"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/yigitzra1n_givemeroot" "$ROOT_DIR/entitlements/givemeroot.entitlements.plist"
fi

CURRENT_STEP="10b/20 ygr_login_shim"
if is_up_to_date "$BIN_DIR/ygr_login_shim" "$ROOT_DIR/src/ygr_login_shim.c" "$ROOT_DIR/entitlements/ygr_login_shim.entitlements.plist"; then
  echo "[10b/20] ygr_login_shim up to date."
else
  echo "[10b/20] Building ygr_login_shim (nosuid RootFS terminal/readline C-locale fix)..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/ygr_login_shim.c" -o "$BIN_DIR/ygr_login_shim"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/ygr_login_shim" "$ROOT_DIR/entitlements/ygr_login_shim.entitlements.plist"
fi

CURRENT_STEP="10c/20 ygr_sudo_shim"
if is_up_to_date "$BIN_DIR/ygr_sudo_shim" "$ROOT_DIR/src/ygr_sudo_shim.c" "$ROOT_DIR/src/ygr_sudo_proto.h" "$ROOT_DIR/entitlements/ygr_sudo_shim.entitlements.plist"; then
  echo "[10c/20] ygr_sudo_shim up to date."
else
  echo "[10c/20] Building ygr_sudo_shim (password-verified sudo bridge for nosuid RootFS)..."
  run_logged "$LINENO" "${CLANG[@]}" "$ROOT_DIR/src/ygr_sudo_shim.c" -o "$BIN_DIR/ygr_sudo_shim"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/ygr_sudo_shim" "$ROOT_DIR/entitlements/ygr_sudo_shim.entitlements.plist"
fi

CURRENT_STEP="11/20 bbupdaterpatch_n71"
if is_up_to_date "$BIN_DIR/bbupdaterpatch_n71" "$ROOT_DIR/src/bbupdaterpatch_n71.c"; then
  echo "[11/20] bbupdaterpatch_n71 up to date."
else
  echo "[11/20] Building bbupdaterpatch_n71 (host RamDisk Mav13 telephony profile patcher)..."
  run_logged "$LINENO" clang -O2 -Wall -Wextra \
    "$ROOT_DIR/src/bbupdaterpatch_n71.c" \
    -o "$BIN_DIR/bbupdaterpatch_n71"
  if [[ "$HOST_OS" == "Darwin" ]]; then
    codesign -f -s - "$BIN_DIR/bbupdaterpatch_n71" 2>/dev/null || true
  fi
fi

CURRENT_STEP="12/20 dscpatch_n71"
if is_up_to_date "$BIN_DIR/dscpatch_n71" "$ROOT_DIR/src/dscpatch_n71.c"; then
  echo "[12/20] dscpatch_n71 up to date."
else
  echo "[12/20] Building dscpatch_n71 (host ARM64 DSC Mav13 telephony profile + SHA256 CD patcher)..."
  if [[ "$HOST_OS" == "Darwin" ]]; then
    run_logged "$LINENO" clang -O2 -Wall -Wextra \
      "$ROOT_DIR/src/dscpatch_n71.c" \
      -o "$BIN_DIR/dscpatch_n71"
    codesign -f -s - "$BIN_DIR/dscpatch_n71" 2>/dev/null || true
  else
    run_logged "$LINENO" clang -O2 -Wall -Wextra \
      "$ROOT_DIR/src/dscpatch_n71.c" -lcrypto \
      -o "$BIN_DIR/dscpatch_n71"
  fi
fi

CURRENT_STEP="13/20 libn71m_pridefix.dylib"
if is_up_to_date "$BIN_DIR/libn71m_pridefix.dylib" "$ROOT_DIR/src/libn71m_pridefix.m"; then
  echo "[13/20] libn71m_pridefix.dylib up to date."
else
  echo "[13/20] Building libn71m_pridefix.dylib (A9 Metal non-uniform threadgroup guard for PridePosterExtension)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -framework Foundation \
    -install_name /usr/lib/libn71m_pridefix.dylib \
    "$ROOT_DIR/src/libn71m_pridefix.m" \
    -o "$BIN_DIR/libn71m_pridefix.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_pridefix.dylib"
fi

CURRENT_STEP="14/20 libn71m_sirifix.dylib"
if is_up_to_date "$BIN_DIR/libn71m_sirifix.dylib" "$ROOT_DIR/src/libn71m_sirifix.m"; then
  echo "[14/20] libn71m_sirifix.dylib up to date."
else
  echo "[14/20] Building libn71m_sirifix.dylib (corespeechd ADAMSRSensorWriter weak-SensorKit NULL guard)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -framework Foundation \
    -install_name /usr/lib/libn71m_sirifix.dylib \
    "$ROOT_DIR/src/libn71m_sirifix.m" \
    -o "$BIN_DIR/libn71m_sirifix.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_sirifix.dylib"
fi

CURRENT_STEP="15/20 libn71m_notesfix.dylib"
if is_up_to_date "$BIN_DIR/libn71m_notesfix.dylib" "$ROOT_DIR/src/libn71m_notesfix.m"; then
  echo "[15/20] libn71m_notesfix.dylib up to date."
else
  echo "[15/20] Building libn71m_notesfix.dylib (MobileNotes Coherence CRAssetManager createDirectoryAtURL fallback)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -framework Foundation \
    -install_name /usr/lib/libn71m_notesfix.dylib \
    "$ROOT_DIR/src/libn71m_notesfix.m" \
    -o "$BIN_DIR/libn71m_notesfix.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_notesfix.dylib"
fi

CURRENT_STEP="16/20 libyigitzra1n_sb.dylib"
if is_up_to_date "$BIN_DIR/libyigitzra1n_sb.dylib" "$ROOT_DIR/src/libyigitzra1n_sb.m"; then
  echo "[16/20] libyigitzra1n_sb.dylib up to date."
else
  echo "[16/20] Building libyigitzra1n_sb.dylib (SpringBoard Dynamic Island, DynamicSplit status bar & AOD LCD tweak)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -fobjc-arc -framework Foundation \
    -Wl,-no_warn_inits \
    -install_name /usr/lib/libyigitzra1n_sb.dylib \
    "$ROOT_DIR/src/libyigitzra1n_sb.m" \
    -o "$BIN_DIR/libyigitzra1n_sb.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libyigitzra1n_sb.dylib"
fi

CURRENT_STEP="17/20 libn71m_photosposterfix.dylib"
if is_up_to_date "$BIN_DIR/libn71m_photosposterfix.dylib" "$ROOT_DIR/src/libn71m_photosposterfix.m"; then
  echo "[17/20] libn71m_photosposterfix.dylib up to date."
else
  echo "[17/20] Building libn71m_photosposterfix.dylib (A9 Photos wallpaper HEIC -> JPEG/PNG archiver fix)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -fobjc-arc -framework Foundation \
    -Wl,-no_warn_inits \
    -install_name /usr/lib/libn71m_photosposterfix.dylib \
    "$ROOT_DIR/src/libn71m_photosposterfix.m" \
    -o "$BIN_DIR/libn71m_photosposterfix.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_photosposterfix.dylib"
fi

CURRENT_STEP="17b/20 libn71m_posterfix.dylib"
if is_up_to_date "$BIN_DIR/libn71m_posterfix.dylib" "$ROOT_DIR/src/libn71m_posterfix.m"; then
  echo "[17b/20] libn71m_posterfix.dylib up to date."
else
  echo "[17b/20] Building libn71m_posterfix.dylib (PosterBoard floating-layer alpha fix)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -fobjc-arc -framework Foundation -framework CoreFoundation \
    -Wl,-no_warn_inits \
    -install_name /usr/lib/libn71m_posterfix.dylib \
    "$ROOT_DIR/src/libn71m_posterfix.m" \
    -o "$BIN_DIR/libn71m_posterfix.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_posterfix.dylib"
fi

CURRENT_STEP="18/20 libn71m_bbvoice.dylib"
if is_up_to_date "$BIN_DIR/libn71m_bbvoice.dylib" "$ROOT_DIR/src/libn71m_bbvoice.c"; then
  echo "[18/20] libn71m_bbvoice.dylib up to date."
else
  echo "[18/20] Building libn71m_bbvoice.dylib (CommCenter Mav13 hybrid Voice/SMS + LTE bearer fix)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib \
    -Wl,-no_warn_inits \
    -install_name /usr/lib/libn71m_bbvoice.dylib \
    "$ROOT_DIR/src/libn71m_bbvoice.c" \
    -o "$BIN_DIR/libn71m_bbvoice.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_bbvoice.dylib"
fi

CURRENT_STEP="19/20 libn71m_vpfix.dylib"
if is_up_to_date "$BIN_DIR/libn71m_vpfix.dylib" "$ROOT_DIR/src/libn71m_vpfix.c"; then
  echo "[19/20] libn71m_vpfix.dylib up to date."
else
  echo "[19/20] Building libn71m_vpfix.dylib (mediaserverd libAudioDSP VoiceProcessorV4 4-mic gain/AEC fix)..."
  run_logged "$LINENO" "${CLANG[@]}" -dynamiclib -framework CoreFoundation \
    -Wl,-no_warn_inits \
    -install_name /usr/lib/libn71m_vpfix.dylib \
    "$ROOT_DIR/src/libn71m_vpfix.c" \
    -o "$BIN_DIR/libn71m_vpfix.dylib"
  run_logged "$LINENO" sign_ios_bin "$BIN_DIR/libn71m_vpfix.dylib"
fi

CURRENT_STEP="20/20 yigitzra1n.app"
LOCAL_PREBUILT_APP_ZIP="$ROOT_DIR/tools/prebuilt/yigitzra1n-app.zip"
if [[ "$HOST_OS" == "Darwin" && "${YIGITZRA1N_FORCE_CLT_SDK:-0}" != "1" ]] && \
   is_up_to_date "$BUILD_DIR/yigitzra1n.app/yigitzra1n" "$ROOT_DIR/scripts/build_yigitzra1n_app.py" "$ROOT_DIR/VERSION" "$ROOT_DIR/src/yigitzra1n_app/"* && \
   [[ -x "$BUILD_DIR/yigitzra1n.app/yigitzra1n-helper" ]]; then
  echo "[20/20] yigitzra1n.app up to date."
elif [[ "$HOST_OS" == "Darwin" && "${YIGITZRA1N_FORCE_CLT_SDK:-0}" != "1" ]] && \
     python3 "$ROOT_DIR/scripts/build_yigitzra1n_app.py" --root "$ROOT_DIR" --out-app "$BUILD_DIR/yigitzra1n.app" --zip-out "$BUILD_DIR/yigitzra1n-app.zip" >/dev/null 2>&1; then
  echo "[20/20] Built yigitzra1n.app from source with Xcode iPhoneOS SDK"
elif [[ -f "$LOCAL_PREBUILT_APP_ZIP" ]]; then
  echo "[20/20] Using bundled prebuilt yigitzra1n.app ($LOCAL_PREBUILT_APP_ZIP)..."
  python3 - "$LOCAL_PREBUILT_APP_ZIP" "$BUILD_DIR" <<'PY'
import pathlib, shutil, sys, tempfile, zipfile
zp = pathlib.Path(sys.argv[1])
dst = pathlib.Path(sys.argv[2]) / "yigitzra1n.app"
with tempfile.TemporaryDirectory() as td:
    with zipfile.ZipFile(zp, "r") as zf:
        zf.extractall(td)
    src = pathlib.Path(td) / "yigitzra1n.app"
    if not (src / "yigitzra1n").is_file() or not (src / "yigitzra1n-helper").is_file():
        raise SystemExit("Invalid bundled yigitzra1n-app.zip")
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
for name in ("yigitzra1n", "yigitzra1n-helper"):
    p = dst / name
    if p.is_file():
        p.chmod(0o755)
print(f"[+] Extracted bundled yigitzra1n.app -> {dst}")
PY
else
  echo "[20/20] Preparing yigitzra1n.app (checking GitHub Releases for latest prebuilt yigitzra1n-app.zip)..."
  python3 - "$BUILD_DIR" <<'PY' || echo "[!] Warning: could not fetch prebuilt yigitzra1n-app.zip (continuing with existing/none)"
import json, pathlib, shutil, tempfile, urllib.request, zipfile, sys
build_dir = pathlib.Path(sys.argv[1])
dst = build_dir / "yigitzra1n.app"
stamp_file = build_dir / ".yigitzra1n_app_release_stamp"
req = urllib.request.Request(
    "https://api.github.com/repos/yigitocak0-sys/yigitzra1n/releases?per_page=10",
    headers={"User-Agent": "yigitzra1n-builder", "Accept": "application/vnd.github+json"},
)
with urllib.request.urlopen(req, timeout=15) as r:
    rels = json.loads(r.read().decode("utf-8"))
dl_url = ""
remote_stamp = ""
remote_tag = ""
for rel in rels:
    for a in rel.get("assets", []):
        if a.get("name") == "yigitzra1n-app.zip":
            dl_url = a.get("browser_download_url", "")
            remote_tag = rel.get("tag_name", "")
            remote_stamp = f"{remote_tag}|{a.get('id', 0)}|{a.get('updated_at', '')}|{a.get('size', 0)}"
            break
    if dl_url:
        break
if not dl_url:
    raise SystemExit(1)
local_stamp = stamp_file.read_text(encoding="utf-8").strip() if stamp_file.is_file() else ""
if (dst / "yigitzra1n").is_file() and (dst / "yigitzra1n-helper").is_file() and local_stamp == remote_stamp:
    print(f"[=] Reusing up-to-date prebuilt yigitzra1n.app ({remote_tag})")
    raise SystemExit(0)
zp = build_dir / "yigitzra1n-app.zip"
with urllib.request.urlopen(urllib.request.Request(dl_url, headers={"User-Agent": "yigitzra1n-builder"}), timeout=30) as r:
    zp.write_bytes(r.read())
with tempfile.TemporaryDirectory() as td:
    with zipfile.ZipFile(zp, "r") as zf:
        zf.extractall(td)
    src = pathlib.Path(td) / "yigitzra1n.app"
    if not (src / "yigitzra1n").is_file():
        raise SystemExit(1)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
stamp_file.write_text(remote_stamp + "\n", encoding="utf-8")
print(f"[+] Fetched prebuilt yigitzra1n.app ({remote_tag}) -> {dst}")
PY
fi

for f in sn2400_charger_daemon libn71m_avgestalt.dylib libn71m_tipsmodel.dylib libn71m_pridefix.dylib libn71m_sirifix.dylib libn71m_notesfix.dylib libn71m_photosposterfix.dylib libn71m_posterfix.dylib libn71m_bbvoice.dylib libn71m_vpfix.dylib libyigitzra1n_sb.dylib sleepd_stub ios16_sshd_launcher ssh_rd_init rd_reset_apfs hw_init_probe.bin fast_dns.dylib yigitzra1n_givemeroot ygr_login_shim ygr_sudo_shim bbupdaterpatch_n71 dscpatch_n71; do
  if [[ -f "$BIN_DIR/$f" ]]; then
    ln -sf "bin/$f" "$BUILD_DIR/$f"
  fi
done

if [[ -d "$HOST_TOOL_DIR" ]]; then
  mkdir -p "$BUILD_DIR/host_bin"
  for hb in "$HOST_TOOL_DIR"/*; do
    [[ -f "$hb" ]] || continue
    cp -f "$hb" "$BUILD_DIR/host_bin/"
  done
  chmod 755 "$BUILD_DIR/host_bin"/* 2>/dev/null || true
fi

echo ""
echo "[+] All binaries built and signed in $BIN_DIR:"
ls -lh "$BIN_DIR"
