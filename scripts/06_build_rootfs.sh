#!/usr/bin/env bash
set -Eeuo pipefail

HOST_OS="$(uname -s)"
if [[ "$HOST_OS" == "Darwin" && "$(id -u)" -ne 0 ]]; then
  echo "[*] Re-running 06_build_rootfs.sh with sudo to preserve RootFS ownership..."
  exec sudo -E env \
    "IPSW_DIR=${IPSW_DIR:-}" \
    "TELEMETRY_MARKER_FILE=${TELEMETRY_MARKER_FILE:-}" \
    "TELEMETRY_CMD=${TELEMETRY_CMD:-prepare}" \
    "TELEMETRY_STEP=${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" \
    "YIGITZRA1N_TOOL_VERSION=${YIGITZRA1N_TOOL_VERSION:-}" \
    "YIGITZRA1N_DEVICE_SOC=${YIGITZRA1N_DEVICE_SOC:-}" \
    "YIGITZRA1N_NO_TELEMETRY=${YIGITZRA1N_NO_TELEMETRY:-0}" \
    "YIGITZRA1N_TARGET_MODEL=${YIGITZRA1N_TARGET_MODEL:-n71}" \
    "N66_IBOOT_KEY=${N66_IBOOT_KEY:-}" \
    "N66M_IBOOT_KEY=${N66M_IBOOT_KEY:-}" \
    bash "$0" "$@"
fi

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/config/firmware_urls.env"
source "$ROOT_DIR/scripts/telemetry.sh"
trap 'telemetry_trap_err "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" "06_build_rootfs.sh" "$LINENO" "$?" "${BASH_COMMAND:-}"' ERR

IPSW_DIR="${IPSW_DIR:-$ROOT_DIR/ipsw}"
BUILD_DIR="$ROOT_DIR/build"
TARGET_MODEL="${YIGITZRA1N_TARGET_MODEL:-n71}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      case "$2" in
        n66_ios16|n66ap_ios16|n66map_ios16|n66) TARGET_MODEL="n66" ;;
        n71_ios16|n71) TARGET_MODEL="n71" ;;
        *) echo "[ERROR] Unsupported A9 target for 06_build_rootfs.sh: $2" >&2; exit 2 ;;
      esac
      shift 2
      ;;
    *) echo "[ERROR] Unknown arg for 06_build_rootfs.sh: $1" >&2; exit 2 ;;
  esac
done

if [[ "$TARGET_MODEL" == "n66" ]]; then
  MODEL_A="N66"
  MODEL_B="N66m"
  MODEL_A_LOW="n66"
  MODEL_B_LOW="n66m"
  MODEL_AP="N66AP"
  MODEL_MAP="N66mAP"
  OS_DMG_NAME="098-68819-067.dmg"
  HYBRID_DIR="$BUILD_DIR/n66_ios16/hybrid_ipsw"
  SSH_RD_IPSW_DIR="$BUILD_DIR/n66_ios16/ssh_ramdisk_ipsw"
  KC_FILE="$BUILD_DIR/n66_ios16/kernelcache.release.n66.im4p"
  DT_MAP_FILE="$BUILD_DIR/n66_ios16/DeviceTree.n66map.im4p"
  DT_AP_FILE="$BUILD_DIR/n66_ios16/DeviceTree.n66ap.im4p"
  KC_NAME="kernelcache.release.n66"
  DEVICE_LABEL="iPhone 6s Plus"
  IPSW_1588_GLOB_SEL="$IPSW_6SP_1588_GLOB"
  IPSW_IP8_GLOB_SEL="$IPSW_IP8P_16716_GLOB"
  IP8_LABEL="iPhone 8 Plus"
  JETSAM_DONOR_BASE="D21"
else
  MODEL_A="N71"
  MODEL_B="N71m"
  MODEL_A_LOW="n71"
  MODEL_B_LOW="n71m"
  MODEL_AP="N71AP"
  MODEL_MAP="N71mAP"
  OS_DMG_NAME="098-68805-067.dmg"
  HYBRID_DIR="$BUILD_DIR/hybrid_ipsw"
  SSH_RD_IPSW_DIR="$BUILD_DIR/ssh_ramdisk_ipsw"
  KC_FILE="$BUILD_DIR/kernelcache.release.n71.im4p"
  DT_MAP_FILE="$BUILD_DIR/DeviceTree.n71map.im4p"
  DT_AP_FILE="$BUILD_DIR/DeviceTree.n71ap.im4p"
  KC_NAME="kernelcache.release.n71"
  DEVICE_LABEL="iPhone 6s"
  IPSW_1588_GLOB_SEL="$IPSW_6S_1588_GLOB"
  IPSW_IP8_GLOB_SEL="$IPSW_IP8_16716_GLOB"
  IP8_LABEL="iPhone 8"
  JETSAM_DONOR_BASE="D20"
fi
BIN_DIR="$BUILD_DIR/bin"
PROCURSUS_DIR="$ROOT_DIR/.cache/procursus"
VENV_PY="$ROOT_DIR/.venv/bin/python3"
[[ -x "$VENV_PY" ]] || VENV_PY="python3"

find_ipsw() {
  local pat="$1"
  local f
  f="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$pat" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
  [[ -n "$f" ]] || { echo "[ERROR] Missing IPSW matching $pat in $IPSW_DIR" >&2; exit 1; }
  echo "$f"
}

IPSW_1588="$(find_ipsw "$IPSW_1588_GLOB_SEL")"
IPSW_IPAD5="$(find_ipsw "$IPSW_IPAD5_16716_GLOB")"
IPSW_IP8="$(find_ipsw "$IPSW_IP8_GLOB_SEL")"

if [[ "$HOST_OS" == "Darwin" ]]; then
  HOST_BIN_DIR="$ROOT_DIR/tools/host_bin"
else
  HOST_BIN_DIR="$ROOT_DIR/tools/host_bin/linux-$(uname -m)"
  [[ -d "$HOST_BIN_DIR" ]] || HOST_BIN_DIR="$ROOT_DIR/tools/host_bin/linux-x86_64"
fi
[[ -d "$HOST_BIN_DIR" ]] || HOST_BIN_DIR="$ROOT_DIR/build/host_bin"

for req in \
  "$KC_FILE" \
  "$DT_MAP_FILE" \
  "$DT_AP_FILE" \
  "$BUILD_DIR/098-68700-067.dmg" \
  "$BUILD_DIR/098-68700-067.dmg.trustcache" \
  "$BIN_DIR/sn2400_charger_daemon" \
  "$BIN_DIR/libn71m_avgestalt.dylib" \
  "$BIN_DIR/libn71m_tipsmodel.dylib" \
  "$BIN_DIR/libn71m_pridefix.dylib" \
  "$BIN_DIR/libn71m_sirifix.dylib" \
  "$BIN_DIR/libn71m_notesfix.dylib" \
  "$BIN_DIR/libn71m_photosposterfix.dylib" \
  "$BIN_DIR/libn71m_posterfix.dylib" \
  "$BIN_DIR/libn71m_bbvoice.dylib" \
  "$BIN_DIR/libn71m_vpfix.dylib" \
  "$BIN_DIR/sleepd_stub" \
  "$BIN_DIR/ios16_sshd_launcher" \
  "$BIN_DIR/yigitzra1n_givemeroot" \
  "$BIN_DIR/dscpatch_n71" \
  "$HOST_BIN_DIR/img4" \
  "$HOST_BIN_DIR/iBootpatch2" \
  "$ROOT_DIR/scripts/patch_backboardd.py" \
  "$ROOT_DIR/scripts/gen_vpv4_d20_tunings.py" \
  "$ROOT_DIR/scripts/patch_virtualaudio_vspd.py" \
  "$ROOT_DIR/scripts/patch_clmigrator_n66.py" \
  "$ROOT_DIR/scripts/patch_jetsam_stability.py"; do
  [[ -f "$req" ]] || { echo "[ERROR] Missing build prerequisite: $req" >&2; exit 1; }
done

mkdir -p "$BUILD_DIR/.tmp"
fs_supports_apple_paths() {
  local dir="$1"
  mkdir -p "$dir" 2>/dev/null || return 1
  local probe_dir=""
  probe_dir="$(mktemp -d "$dir/.yg_fs_probe.XXXXXX" 2>/dev/null || true)"
  [[ -n "$probe_dir" ]] || return 1
  local ok=1
  if printf 'ok' > "$probe_dir/a*:?.txt" 2>/dev/null && \
     chmod 0755 "$probe_dir/a*:?.txt" 2>/dev/null && \
     ln -s "a*:?.txt" "$probe_dir/sym_link" 2>/dev/null; then
    ok=0
  fi
  rm -rf "$probe_dir" 2>/dev/null || true
  return "$ok"
}

dir_avail_gb() {
  df -Pk "$1" 2>/dev/null | awk 'NR==2 {print int($4/1024/1024)}'
}

WORK_LOOP_IMG=""
WORK_LOOP_MOUNTED=0

TMP_AVAIL_GB="$(dir_avail_gb /tmp || echo 0)"
REPO_AVAIL_GB="$(dir_avail_gb "$BUILD_DIR/.tmp" || echo 0)"
if [[ -n "${YIGITZRA1N_STAGE_ROOT:-}" ]]; then
  STAGE_ROOT="$YIGITZRA1N_STAGE_ROOT"
  mkdir -p "$STAGE_ROOT"
  echo "[*] Using custom staging at $STAGE_ROOT"
elif [[ "$HOST_OS" != "Darwin" ]]; then
  VARTMP_AVAIL_GB="$(dir_avail_gb /var/tmp || echo 0)"
  HOME_AVAIL_GB="$(dir_avail_gb "$HOME" || echo 0)"
  if (( TMP_AVAIL_GB >= 20 )) && fs_supports_apple_paths "/tmp"; then
    STAGE_ROOT="/tmp"
    echo "[*] Using fast /tmp staging (${TMP_AVAIL_GB} GB free on internal SSD)"
  elif (( VARTMP_AVAIL_GB >= 20 )) && fs_supports_apple_paths "/var/tmp"; then
    STAGE_ROOT="/var/tmp"
    echo "[*] Using /var/tmp staging (${VARTMP_AVAIL_GB} GB free)"
  elif (( HOME_AVAIL_GB >= 20 )) && fs_supports_apple_paths "$HOME/.cache"; then
    STAGE_ROOT="$HOME/.cache/yigitzra1n_stage"
    mkdir -p "$STAGE_ROOT"
    echo "[*] Using home staging at $STAGE_ROOT (${HOME_AVAIL_GB} GB free)"
  elif fs_supports_apple_paths "$BUILD_DIR/.tmp"; then
    STAGE_ROOT="$BUILD_DIR/.tmp"
    echo "[*] Using repo-volume staging at $STAGE_ROOT (${REPO_AVAIL_GB} GB free)"
  else
    STAGE_ROOT="$BUILD_DIR/.tmp"
    echo "[*] Repo volume ($STAGE_ROOT) is non-POSIX (e.g. Windows NTFS) — preparing Linux ext4 loop workspace..."
  fi
elif (( TMP_AVAIL_GB >= 20 )); then
  STAGE_ROOT="/tmp"
  echo "[*] Using fast /tmp staging (${TMP_AVAIL_GB} GB free on internal SSD)"
elif (( REPO_AVAIL_GB >= 20 )); then
  STAGE_ROOT="$BUILD_DIR/.tmp"
  echo "[*] Using repo-volume staging at $STAGE_ROOT (${REPO_AVAIL_GB} GB free)"
else
  STAGE_ROOT="$BUILD_DIR/.tmp"
  echo "[*] Using repo-volume staging at $STAGE_ROOT (/tmp has only ${TMP_AVAIL_GB} GB free)"
fi
export TMPDIR="$STAGE_ROOT"
STAGE_AVAIL_KB="$(df -Pk "$STAGE_ROOT" | awk 'NR==2 {print $4}')"
STAGE_AVAIL_GB=$(( STAGE_AVAIL_KB / 1024 / 1024 ))
if (( STAGE_AVAIL_GB < 14 )); then
  echo "[ERROR] Not enough free disk space at $STAGE_ROOT (${STAGE_AVAIL_GB} GB free, need >= 14 GB for RootFS build)." >&2
  telemetry_mark_reported
  telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" "06_build_rootfs.sh" "$LINENO" 28 "insufficient_disk_space" "RootFS staging $STAGE_ROOT has ${STAGE_AVAIL_GB} GB free (need >= 14 GB)"
  exit 1
fi
TMP_WORK="$(mktemp -d "$STAGE_ROOT/yigitzra1n_rootfs.XXXXXX")"
if [[ "$HOST_OS" != "Darwin" ]] && ! fs_supports_apple_paths "$TMP_WORK"; then
  if (( REPO_AVAIL_GB < 18 )); then
    echo "[ERROR] Non-POSIX filesystem (e.g., Windows NTFS) at $BUILD_DIR has only ${REPO_AVAIL_GB} GB free (need >= 18 GB for ext4 loop workspace). Free space or move yigitzra1n to a Linux ext4 directory." >&2
    rm -rf "$TMP_WORK"
    exit 1
  fi
  if ! command -v mkfs.ext4 >/dev/null 2>&1; then
    echo "[ERROR] Cannot build Apple RootFS on a Windows NTFS/FAT filesystem without mkfs.ext4. Move yigitzra1n to a native Linux ext4 folder or install e2fsprogs." >&2
    rm -rf "$TMP_WORK"
    exit 1
  fi
  WORK_LOOP_IMG="$BUILD_DIR/.tmp/work_ext4_$$.img"
  rm -f "$WORK_LOOP_IMG"
  FS_TYPE="$(df -PT "$BUILD_DIR/.tmp" 2>/dev/null | awk 'NR==2 {print $2}' || true)"
  echo "[*] Creating temporary 18 GB sparse ext4 workspace on ${FS_TYPE:-non-POSIX}..."
  truncate -s 18G "$WORK_LOOP_IMG"
  mkfs.ext4 -q -F "$WORK_LOOP_IMG"
  if [[ "$(id -u)" -eq 0 ]]; then
    mount -o loop "$WORK_LOOP_IMG" "$TMP_WORK"
  else
    sudo mount -o loop "$WORK_LOOP_IMG" "$TMP_WORK"
    sudo chown "$(id -u):$(id -g)" "$TMP_WORK"
  fi
  WORK_LOOP_MOUNTED=1
  export TMPDIR="$TMP_WORK"
fi
if [[ "$HOST_OS" == "Darwin" ]]; then
  TMP_MNT="$(mktemp -d /private/tmp/yigitzra1n_mnt.XXXXXX)"
else
  TMP_MNT="$(mktemp -d "$TMP_WORK/mnt.XXXXXX")"
fi
MNT_R16="$TMP_MNT/mnt_r16"
MNT_SYS="$TMP_MNT/mnt_sys"
MNT_APP="$TMP_MNT/mnt_app"
MNT_R15="$TMP_MNT/mnt_r15"
MNT_IP8="$TMP_MNT/mnt_ip8"
MNT_IP8_SYS="$TMP_MNT/mnt_ip8_sys"
MNT_IP8_APP="$TMP_MNT/mnt_ip8_app"

detach_mount_retry() {
  local m="$1"
  local real_m i
  [[ -d "$m" ]] || return 0
  real_m="$(cd "$m" 2>/dev/null && pwd -P || printf '%s' "$m")"
  mount | grep -Fq " on $real_m " || return 0
  sync
  for i in 1 2 3 4 5; do
    if hdiutil detach "$real_m" >/dev/null 2>&1; then
      return 0
    fi
    mount | grep -Fq " on $real_m " || return 0
    sleep 2
  done
  for i in 1 2; do
    if hdiutil detach -force "$real_m" >/dev/null 2>&1; then
      return 0
    fi
    mount | grep -Fq " on $real_m " || return 0
    sleep 1
  done
  diskutil unmount force "$real_m" >/dev/null 2>&1 || true
  hdiutil detach -force "$real_m" >/dev/null 2>&1 || true
  if mount | grep -Fq " on $real_m "; then
    echo "[ERROR] Failed to detach mounted image at $real_m (volume is still busy)." >&2
    return 1
  fi
  return 0
}

detach_if_mounted() {
  local m="$1"
  detach_mount_retry "$m" >/dev/null 2>&1 || true
}

cleanup() {
  for m in "$MNT_R16" "$MNT_SYS" "$MNT_APP" "$MNT_R15" "$MNT_IP8" "$MNT_IP8_SYS" "$MNT_IP8_APP"; do
    detach_if_mounted "$m"
  done
  rm -rf "$TMP_MNT"
  if [[ "${WORK_LOOP_MOUNTED:-0}" -eq 1 ]]; then
    sync || true
    if [[ "$(id -u)" -eq 0 ]]; then
      umount "$TMP_WORK" >/dev/null 2>&1 || umount -l "$TMP_WORK" >/dev/null 2>&1 || true
    else
      sudo umount "$TMP_WORK" >/dev/null 2>&1 || sudo umount -l "$TMP_WORK" >/dev/null 2>&1 || true
    fi
    rmdir "$TMP_WORK" >/dev/null 2>&1 || true
  else
    rm -rf "$TMP_WORK"
  fi
  if [[ -n "${WORK_LOOP_IMG:-}" ]]; then
    rm -f "$WORK_LOOP_IMG" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

extract_zip_entry() {
  local ipsw="$1"
  local member="$2"
  local out_path="$3"
  local label="${4:-$member}"
  mkdir -p "$(dirname "$out_path")"
  local err_file=""
  err_file="$(mktemp "${STAGE_ROOT:-/tmp}/.zip_err.XXXXXX")"
  local rc=0
  set +e
  "$VENV_PY" - "$ipsw" "$member" "$out_path" "$label" "$err_file" <<'PY'
import errno, os, shutil, sys, time, zipfile, zlib

ipsw, member, out_path, label, err_file = sys.argv[1:6]
try:
    with zipfile.ZipFile(ipsw, "r") as zf:
        info = zf.getinfo(member)
        total = info.file_size
        done = 0
        t0 = time.monotonic()
        last_print = 0.0
        chunk_sz = 8 * 1024 * 1024
        with zf.open(info, "r") as src, open(out_path, "wb") as dst:
            while True:
                buf = src.read(chunk_sz)
                if not buf:
                    break
                dst.write(buf)
                done += len(buf)
                now = time.monotonic()
                if now - last_print >= 0.25 or done == total:
                    elapsed = max(now - t0, 1e-3)
                    pct = (done * 100.0 / total) if total else 100.0
                    mb_done = done / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    speed = mb_done / elapsed
                    sys.stdout.write(
                        f"\r  [*] Extracting {label}: {pct:5.1f}% ({mb_done:6.1f} / {mb_tot:6.1f} MB) @ {speed:5.1f} MB/s"
                    )
                    sys.stdout.flush()
                    last_print = now
    sys.stdout.write("\n")
    sys.stdout.flush()
except Exception as e:
    sys.stdout.write("\n")
    sys.stdout.flush()
    try:
        free_gb = shutil.disk_usage(os.path.dirname(os.path.abspath(out_path))).free / (1024 ** 3)
    except Exception:
        free_gb = -1.0
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        reason = "disk_full_extract"
    elif isinstance(e, (zipfile.BadZipFile, zlib.error, EOFError, KeyError)):
        reason = "corrupted_ipsw_extract"
    else:
        reason = "extract_zip_failed"
    detail = f"extract {label} ({os.path.basename(ipsw)}): {type(e).__name__}: {e} [free={free_gb:.1f}GB]"
    try:
        with open(err_file, "w", encoding="utf-8") as ef:
            ef.write(f"{reason}\n{detail}")
    except Exception:
        pass
    print(f"[ERROR] Failed extracting {label} from {os.path.basename(ipsw)}: {type(e).__name__}: {e} (free disk: {free_gb:.1f} GB)", file=sys.stderr)
    if reason == "corrupted_ipsw_extract":
        print(f"        The IPSW file looks corrupted/incomplete. Delete it and re-run ./yigitzra1n.sh prepare:\n        {ipsw}", file=sys.stderr)
    elif reason == "disk_full_extract":
        print("        Disk is full. Free at least 15-20 GB and re-run ./yigitzra1n.sh prepare.", file=sys.stderr)
    sys.exit(1)
PY
  rc=$?
  set -e
  if [[ "$rc" -ne 0 ]]; then
    local reason="extract_zip_failed"
    local detail="extract $label failed (exit $rc)"
    if [[ -f "$err_file" ]]; then
      reason="$(sed -n '1p' "$err_file" 2>/dev/null || echo "extract_zip_failed")"
      detail="$(sed -n '2p' "$err_file" 2>/dev/null || echo "$detail")"
    fi
    rm -f "$err_file" 2>/dev/null || true
    telemetry_mark_reported
    telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" "06_build_rootfs.sh" "${BASH_LINENO[0]:-$LINENO}" "$rc" "$reason" "$detail"
    return "$rc"
  fi
  rm -f "$err_file" 2>/dev/null || true
}

mkdir -p "$HYBRID_DIR" "$MNT_R16" "$MNT_SYS" "$MNT_APP" "$MNT_R15" "$MNT_IP8" "$MNT_IP8_SYS" "$MNT_IP8_APP"

echo "=== [1/7] Staging 15.8.8 Firmware/, Restore.plist & Patched BuildManifest.plist ==="
rm -rf "$HYBRID_DIR/Firmware" "$HYBRID_DIR/BuildManifest.plist" "$HYBRID_DIR/Restore.plist"
unzip -q -o "$IPSW_1588" "BuildManifest.plist" "Restore.plist" "Firmware/*" -d "$HYBRID_DIR"
chmod -R u+w "$HYBRID_DIR"

"$VENV_PY" - "$HYBRID_DIR/BuildManifest.plist" <<'PY'
import plistlib, sys
p = sys.argv[1]
with open(p, "rb") as f:
    bm = plistlib.load(f)
for ident in bm.get("BuildIdentities", []):
    info = ident.get("Info", {})
    if "MinimumSystemPartition" in info:
        info["MinimumSystemPartition"] = 9000
    man = ident.get("Manifest", {})
    man.pop("Ap,SystemVolumeCanonicalMetadata", None)
    man.pop("SystemVolume", None)
with open(p, "wb") as f:
    plistlib.dump(bm, f, fmt=plistlib.FMT_XML)
print("[+] Patched BuildManifest.plist (MinimumSystemPartition=9000, SSV keys stripped)")
PY

cp -f "$KC_FILE" "$HYBRID_DIR/$KC_NAME"
cp -f "$KC_FILE" "$HYBRID_DIR/kernelcache.release.ipad6f"
cp -f "$DT_MAP_FILE" "$HYBRID_DIR/Firmware/all_flash/DeviceTree.${MODEL_B_LOW}ap.im4p"
if [[ -f "$DT_AP_FILE" ]]; then
  cp -f "$DT_AP_FILE" "$HYBRID_DIR/Firmware/all_flash/DeviceTree.${MODEL_A_LOW}ap.im4p"
fi
cp -f "$BUILD_DIR/098-68700-067.dmg" "$HYBRID_DIR/098-68700-067.dmg"
ln -sf "098-68700-067.dmg" "$HYBRID_DIR/098-68739-067.dmg" 2>/dev/null || cp -f "$BUILD_DIR/098-68700-067.dmg" "$HYBRID_DIR/098-68739-067.dmg"
cp -f "$BUILD_DIR/098-68700-067.dmg.trustcache" "$HYBRID_DIR/Firmware/098-68700-067.dmg.trustcache"
cp -f "$BUILD_DIR/098-68700-067.dmg.trustcache" "$HYBRID_DIR/Firmware/098-68739-067.dmg.trustcache"

echo "  [*] Staging iPad 5 16.7.16 SEP firmware (j72t->${MODEL_B_LOW}, j72s->${MODEL_A_LOW})..."
unzip -p "$IPSW_IPAD5" "Firmware/all_flash/sep-firmware.j72t.RELEASE.im4p" > "$HYBRID_DIR/Firmware/all_flash/sep-firmware.${MODEL_B_LOW}.RELEASE.im4p"
unzip -p "$IPSW_IPAD5" "Firmware/all_flash/sep-firmware.j72s.RELEASE.im4p" > "$HYBRID_DIR/Firmware/all_flash/sep-firmware.${MODEL_A_LOW}.RELEASE.im4p"

if [[ "$TARGET_MODEL" == "n66" ]]; then
  IBOOT_N66M="$HYBRID_DIR/Firmware/all_flash/iBoot.n66m.RELEASE.im4p"
  if [[ -f "$IBOOT_N66M" ]]; then
    if [[ -n "${N66M_IBOOT_KEY:-}" ]]; then
      echo "  [*] Decrypting & patching iBoot.n66m.RELEASE.im4p (iBootpatch2 -R)..."
      "$HOST_BIN_DIR/img4" -i "$IBOOT_N66M" -o "$TMP_WORK/iBoot.n66m.dec" -k "$N66M_IBOOT_KEY"
      "$HOST_BIN_DIR/iBootpatch2" -R -i "$TMP_WORK/iBoot.n66m.dec" -o "$TMP_WORK/iBoot.n66m.patched"
      "$HOST_BIN_DIR/img4" -i "$TMP_WORK/iBoot.n66m.patched" -o "$IBOOT_N66M" -A -T ibot
      rm -f "$TMP_WORK/iBoot.n66m.dec" "$TMP_WORK/iBoot.n66m.patched"
    else
      echo "  [!] Warning: N66M_IBOOT_KEY not set — leaving iBoot.n66m.RELEASE.im4p encrypted (use --ibec-sep PongoOS path until key is supplied)." >&2
    fi
  fi
  IBOOT_N66="$HYBRID_DIR/Firmware/all_flash/iBoot.n66.RELEASE.im4p"
  if [[ -f "$IBOOT_N66" ]]; then
    # Default 19H422 iBoot.n66 (Samsung A9 / N66AP) IV+key; overridable via N66_IBOOT_KEY env.
    N66_IBOOT_KEY="${N66_IBOOT_KEY:-f0b707909d366d044c07a350803a6b6b7a625eb74d16a59f3ff4229cf65d82bcdbb712ad3963548dbd6583abded281e8}"
    echo "  [*] Decrypting & patching iBoot.n66.RELEASE.im4p (Samsung A9 / iBootpatch2 -R)..."
    "$HOST_BIN_DIR/img4" -i "$IBOOT_N66" -o "$TMP_WORK/iBoot.n66.dec" -k "$N66_IBOOT_KEY"
    "$HOST_BIN_DIR/iBootpatch2" -R -i "$TMP_WORK/iBoot.n66.dec" -o "$TMP_WORK/iBoot.n66.patched"
    "$HOST_BIN_DIR/img4" -i "$TMP_WORK/iBoot.n66.patched" -o "$IBOOT_N66" -A -T ibot
    rm -f "$TMP_WORK/iBoot.n66.dec" "$TMP_WORK/iBoot.n66.patched"
  fi
else
  N71M_IBOOT_KEY="A1404DD7773E15B3B28A8EB218957B5D81F041FFD5043ABCBA3E893CE920E829AE42BDA3BCD0C81DF3E2E09E7069CE5F"
  IBOOT_N71M="$HYBRID_DIR/Firmware/all_flash/iBoot.n71m.RELEASE.im4p"
  if [[ -f "$IBOOT_N71M" ]]; then
    echo "  [*] Decrypting & patching iBoot.n71m.RELEASE.im4p (iBootpatch2 -R)..."
    "$HOST_BIN_DIR/img4" -i "$IBOOT_N71M" -o "$TMP_WORK/iBoot.n71m.dec" -k "$N71M_IBOOT_KEY"
    "$HOST_BIN_DIR/iBootpatch2" -R -i "$TMP_WORK/iBoot.n71m.dec" -o "$TMP_WORK/iBoot.n71m.patched"
    "$HOST_BIN_DIR/img4" -i "$TMP_WORK/iBoot.n71m.patched" -o "$IBOOT_N71M" -A -T ibot
    rm -f "$TMP_WORK/iBoot.n71m.dec" "$TMP_WORK/iBoot.n71m.patched"
  fi

  N71_IBOOT_KEY="5EC0997070B22C6CE066721686B7DFB3FFD2F42EED5ACF9BEC1AA86BB34BFB88E7AD4A5DFAB554D263049F00779EB22F"
  IBOOT_N71="$HYBRID_DIR/Firmware/all_flash/iBoot.n71.RELEASE.im4p"
  if [[ -f "$IBOOT_N71" ]]; then
    echo "  [*] Decrypting & patching iBoot.n71.RELEASE.im4p (Samsung A9 / iBootpatch2 -R)..."
    "$HOST_BIN_DIR/img4" -i "$IBOOT_N71" -o "$TMP_WORK/iBoot.n71.dec" -k "$N71_IBOOT_KEY"
    "$HOST_BIN_DIR/iBootpatch2" -R -i "$TMP_WORK/iBoot.n71.dec" -o "$TMP_WORK/iBoot.n71.patched"
    "$HOST_BIN_DIR/img4" -i "$TMP_WORK/iBoot.n71.patched" -o "$IBOOT_N71" -A -T ibot
    rm -f "$TMP_WORK/iBoot.n71.dec" "$TMP_WORK/iBoot.n71.patched"
  fi
fi

if [[ -f "$BUILD_DIR/ssh_ramdisk.im4p" && -f "$BUILD_DIR/ssh_ramdisk.trustcache" ]]; then
  rm -rf "$SSH_RD_IPSW_DIR"
  mkdir -p "$SSH_RD_IPSW_DIR"
  cp -a "$HYBRID_DIR/BuildManifest.plist" "$HYBRID_DIR/Restore.plist" "$HYBRID_DIR/Firmware" "$SSH_RD_IPSW_DIR/"
  cp -f "$HYBRID_DIR/$KC_NAME" "$SSH_RD_IPSW_DIR/$KC_NAME"
  cp -f "$HYBRID_DIR/kernelcache.release.ipad6f" "$SSH_RD_IPSW_DIR/kernelcache.release.ipad6f"
  cp -f "$BUILD_DIR/ssh_ramdisk.im4p" "$SSH_RD_IPSW_DIR/098-68700-067.dmg"
  ln -sf "098-68700-067.dmg" "$SSH_RD_IPSW_DIR/098-68739-067.dmg" 2>/dev/null || cp -f "$BUILD_DIR/ssh_ramdisk.im4p" "$SSH_RD_IPSW_DIR/098-68739-067.dmg"
  cp -f "$BUILD_DIR/ssh_ramdisk.trustcache" "$SSH_RD_IPSW_DIR/Firmware/098-68700-067.dmg.trustcache"
  cp -f "$BUILD_DIR/ssh_ramdisk.trustcache" "$SSH_RD_IPSW_DIR/Firmware/098-68739-067.dmg.trustcache"
  touch "$SSH_RD_IPSW_DIR/$OS_DMG_NAME"
  echo "[+] Staged SSH RamDisk boot directory: $SSH_RD_IPSW_DIR"
fi

echo "=== [2/7] Resolving RootFS & Cryptex DMG paths from the 3 Stock IPSWs ==="
resolve_ipsw_dmgs() {
  "$VENV_PY" - "$1" <<'PY'
import plistlib, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as zf:
    bm = plistlib.loads(zf.read("BuildManifest.plist"))
    ident = bm["BuildIdentities"][0]
    man = ident["Manifest"]
    os_dmg = man["OS"]["Info"]["Path"]
    sys_cx = man.get("Cryptex1,SystemOS", {}).get("Info", {}).get("Path", "")
    app_cx = man.get("Cryptex1,AppOS", {}).get("Info", {}).get("Path", "")
    print(f"{os_dmg}|{sys_cx}|{app_cx}")
PY
}

IFS='|' read -r IPAD_OS IPAD_SYS IPAD_APP <<< "$(resolve_ipsw_dmgs "$IPSW_IPAD5")"
IFS='|' read -r I15_OS _ _ <<< "$(resolve_ipsw_dmgs "$IPSW_1588")"
IFS='|' read -r IP8_OS IP8_SYS IP8_APP <<< "$(resolve_ipsw_dmgs "$IPSW_IP8")"

mkdir -p "$TMP_WORK/dmgs"

if [[ "$HOST_OS" != "Darwin" ]]; then
  OUT_DMG="$HYBRID_DIR/$OS_DMG_NAME"
  "$VENV_PY" "$ROOT_DIR/scripts/linux_build_rootfs.py" \
    --root "$ROOT_DIR" --build-dir "$BUILD_DIR" --hybrid-dir "$HYBRID_DIR" \
    --bin-dir "$BIN_DIR" --host-bin-dir "$HOST_BIN_DIR" \
    --procursus-dir "$PROCURSUS_DIR" --venv-py "$VENV_PY" \
    --work-dir "$TMP_WORK" \
    --target-model "$TARGET_MODEL" \
    --os-dmg-name "$OS_DMG_NAME" \
    --ipsw-1588 "$IPSW_1588" --ipsw-ipad5 "$IPSW_IPAD5" --ipsw-ip8 "$IPSW_IP8" \
    --ipad-os "$IPAD_OS" --ipad-sys "$IPAD_SYS" --ipad-app "$IPAD_APP" \
    --i15-os "$I15_OS" --ip8-os "$IP8_OS" --ip8-sys "$IP8_SYS" --ip8-app "$IP8_APP"
else

echo "=== [3/7] Creating Writable Hybrid RootFS Sparseimage (8.5 GB) & Merging iPad 5 Cryptexes ==="
extract_zip_entry "$IPSW_IPAD5" "$IPAD_OS" "$TMP_WORK/dmgs/ipad5_os.dmg" "iPad 5 RootFS ($IPAD_OS)"
SPARSE="$TMP_WORK/hybrid_rootfs.sparseimage"
echo "  [*] Converting iPad 5 RootFS to writable sparseimage..."
hdiutil convert "$TMP_WORK/dmgs/ipad5_os.dmg" -format UDSP -o "$SPARSE"
rm -f "$TMP_WORK/dmgs/ipad5_os.dmg"
hdiutil resize -size 8500m "$SPARSE" >/dev/null

hdiutil attach -owners on -readwrite -noverify -noautoopen -nobrowse -mountpoint "$MNT_R16" "$SPARSE" >/dev/null

extract_zip_entry "$IPSW_IPAD5" "$IPAD_SYS" "$TMP_WORK/dmgs/ipad5_sys.dmg" "iPad 5 Cryptex SystemOS ($IPAD_SYS)"
extract_zip_entry "$IPSW_IPAD5" "$IPAD_APP" "$TMP_WORK/dmgs/ipad5_app.dmg" "iPad 5 Cryptex AppOS ($IPAD_APP)"
hdiutil attach -readonly -noverify -noautoopen -nobrowse -mountpoint "$MNT_SYS" "$TMP_WORK/dmgs/ipad5_sys.dmg" >/dev/null
hdiutil attach -readonly -noverify -noautoopen -nobrowse -mountpoint "$MNT_APP" "$TMP_WORK/dmgs/ipad5_app.dmg" >/dev/null

echo "  [*] Merging SystemOS + AppOS Cryptexes into Hybrid RootFS..."
rm -rf "$MNT_R16/System/Cryptexes/OS" "$MNT_R16/System/Cryptexes/App"
mkdir -p "$MNT_R16/System/Cryptexes/OS" "$MNT_R16/System/Cryptexes/App"
chown root:wheel "$MNT_R16/System/Cryptexes/OS" "$MNT_R16/System/Cryptexes/App"
chmod 755 "$MNT_R16/System/Cryptexes/OS" "$MNT_R16/System/Cryptexes/App"
ditto --norsrc --noextattr --noacl --noqtn "$MNT_SYS/" "$MNT_R16/System/Cryptexes/OS/"
ditto --norsrc --noextattr --noacl --noqtn "$MNT_APP/" "$MNT_R16/System/Cryptexes/App/"

detach_if_mounted "$MNT_SYS"
detach_if_mounted "$MNT_APP"
rm -f "$TMP_WORK/dmgs/ipad5_sys.dmg" "$TMP_WORK/dmgs/ipad5_app.dmg"

echo "  [*] Patching dyld_shared_cache_arm64.05 (${MODEL_AP}/${MODEL_MAP} -> J128AP Mav13 PCIe profile)..."
DSC_DIR="$MNT_R16/System/Cryptexes/OS/System/Library/Caches/com.apple.dyld"
DSC05="$DSC_DIR/dyld_shared_cache_arm64.05"
if [[ "$TARGET_MODEL" == "n66" ]]; then
  "$BIN_DIR/dscpatch_n71" "$DSC05" "$TMP_WORK/dyld_shared_cache_arm64.05.patched" --n66
else
  "$BIN_DIR/dscpatch_n71" "$DSC05" "$TMP_WORK/dyld_shared_cache_arm64.05.patched"
fi
mv -f "$TMP_WORK/dyld_shared_cache_arm64.05.patched" "$DSC05"
chown root:wheel "$DSC05"
chmod 755 "$DSC05"

if [[ "$TARGET_MODEL" == "n66" ]]; then
  for _dsc_spec in "09:atc" "13:mav13" "31:pool31"; do
    _dsc_num="${_dsc_spec%%:*}"
    _dsc_mode="${_dsc_spec##*:}"
    _dsc_file="$DSC_DIR/dyld_shared_cache_arm64.${_dsc_num}"
    if [[ -f "$_dsc_file" ]]; then
      echo "  [*] Patching dyld_shared_cache_arm64.${_dsc_num} (${_dsc_mode}, n66)..."
      "$BIN_DIR/dscpatch_n71" "$_dsc_file" "$TMP_WORK/dyld_shared_cache_arm64.${_dsc_num}.patched" "$_dsc_mode"
      mv -f "$TMP_WORK/dyld_shared_cache_arm64.${_dsc_num}.patched" "$_dsc_file"
      chown root:wheel "$_dsc_file"
      chmod 755 "$_dsc_file"
    else
      echo "  [!] DSC${_dsc_num} not found at $_dsc_file — skipping ${_dsc_mode} patch"
    fi
  done
fi

if [[ ! -e "$MNT_R16/System/Library/Caches/com.apple.dyld" ]]; then
  ln -s ../../Cryptexes/OS/System/Library/Caches/com.apple.dyld "$MNT_R16/System/Library/Caches/com.apple.dyld"
fi

copy_if_exists() {
  local src="$1"
  local dst="$2"
  if [[ -e "$src" ]]; then
    mkdir -p "$(dirname "$dst")"
    ditto --norsrc --noextattr --noacl --noqtn "$src" "$dst"
  fi
}

echo "=== [4/7] Copying ${DEVICE_LABEL} 15.8.8 Hardware Firmware, Thermal Profile, Camera ISP Profiles, Audio Tunings & AOP ==="
extract_zip_entry "$IPSW_1588" "$I15_OS" "$TMP_WORK/dmgs/i15_os.dmg" "${DEVICE_LABEL} 15.8.8 RootFS ($I15_OS)"
hdiutil attach -readonly -noverify -noautoopen -nobrowse -mountpoint "$MNT_R15" "$TMP_WORK/dmgs/i15_os.dmg" >/dev/null
rsync -aq --ignore-existing "$MNT_R15/usr/share/firmware/" "$MNT_R16/usr/share/firmware/" >/dev/null 2>&1
if [[ "$TARGET_MODEL" == "n66" ]]; then
  _n66_mt_src="$MNT_R15/usr/share/firmware/multitouch/N66.mtprops"
  if [[ -f "$_n66_mt_src" ]]; then
    mkdir -p "$MNT_R16/usr/share/firmware/multitouch"
    for _mt_dst in J71s.mtprops J71t.mtprops N66AP.mtprops N66mAP.mtprops; do
      cp -f "$_n66_mt_src" "$MNT_R16/usr/share/firmware/multitouch/$_mt_dst"
      chown root:wheel "$MNT_R16/usr/share/firmware/multitouch/$_mt_dst"
      chmod 644 "$MNT_R16/usr/share/firmware/multitouch/$_mt_dst"
    done
  fi
fi
if [[ -d "$MNT_R15/usr/lib/bbmasks" ]]; then
  mkdir -p "$MNT_R16/usr/lib/bbmasks"
  rsync -aq --ignore-existing "$MNT_R15/usr/lib/bbmasks/" "$MNT_R16/usr/lib/bbmasks/" >/dev/null 2>&1
fi
copy_if_exists "$MNT_R15/System/Library/ThermalMonitor/${MODEL_AP}-Info.plist" "$MNT_R16/System/Library/ThermalMonitor/${MODEL_AP}-Info.plist"
copy_if_exists "$MNT_R15/System/Library/ThermalMonitor/${MODEL_MAP}-Info.plist" "$MNT_R16/System/Library/ThermalMonitor/${MODEL_MAP}-Info.plist"
mkdir -p "$MNT_R16/usr/local/share/backups"
for tm_board in "$MODEL_AP" "$MODEL_MAP"; do
  tm_p="$MNT_R16/System/Library/ThermalMonitor/${tm_board}-Info.plist"
  if [[ -f "$tm_p" ]]; then
    cp -f "$tm_p" "$MNT_R16/usr/local/share/backups/${tm_board}-Info.plist.orig"
    chown root:wheel "$tm_p" "$MNT_R16/usr/local/share/backups/${tm_board}-Info.plist.orig"
    chmod 644 "$tm_p" "$MNT_R16/usr/local/share/backups/${tm_board}-Info.plist.orig"
  fi
done
copy_if_exists "$MNT_R15/System/Library/Frameworks/MediaToolbox.framework/$MODEL_A" "$MNT_R16/System/Library/Frameworks/MediaToolbox.framework/$MODEL_A"
copy_if_exists "$MNT_R15/System/Library/Frameworks/MediaToolbox.framework/$MODEL_B" "$MNT_R16/System/Library/Frameworks/MediaToolbox.framework/$MODEL_B"
copy_if_exists "$MNT_R15/System/Library/PrivateFrameworks/ACTFramework.framework/$MODEL_A" "$MNT_R16/System/Library/PrivateFrameworks/ACTFramework.framework/$MODEL_A"
copy_if_exists "$MNT_R15/System/Library/PrivateFrameworks/ACTFramework.framework/$MODEL_B" "$MNT_R16/System/Library/PrivateFrameworks/ACTFramework.framework/$MODEL_B"
copy_if_exists "$MNT_R15/System/Library/LaunchDaemons/com.apple.jetsamproperties.${MODEL_A}.plist" "$MNT_R16/System/Library/LaunchDaemons/com.apple.jetsamproperties.${MODEL_A}.plist"
copy_if_exists "$MNT_R15/System/Library/LaunchDaemons/com.apple.jetsamproperties.${MODEL_B}.plist" "$MNT_R16/System/Library/LaunchDaemons/com.apple.jetsamproperties.${MODEL_B}.plist"
if [[ -d "$MNT_R15/System/Library/ProductDocuments/RegulatoryImages" ]]; then
  mkdir -p "$MNT_R16/System/Library/ProductDocuments/RegulatoryImages"
  rsync -aqm --ignore-existing --include="*${MODEL_A}*" --exclude='*' \
    "$MNT_R15/System/Library/ProductDocuments/RegulatoryImages/" \
    "$MNT_R16/System/Library/ProductDocuments/RegulatoryImages/" >/dev/null 2>&1 || true
fi
copy_if_exists "$MNT_R15/System/Library/PrivateFrameworks/CMCapture.framework/$MODEL_A" "$MNT_R16/System/Library/PrivateFrameworks/CMCapture.framework/$MODEL_A"
copy_if_exists "$MNT_R15/System/Library/PrivateFrameworks/CMCapture.framework/$MODEL_B" "$MNT_R16/System/Library/PrivateFrameworks/CMCapture.framework/$MODEL_B"
for cam_model in "$MODEL_A" "$MODEL_B"; do
  if [[ -f "$MNT_R16/System/Library/PrivateFrameworks/CMCapture.framework/$cam_model/AVCaptureSession.plist" ]]; then
    "$VENV_PY" "$ROOT_DIR/scripts/patch_cmcapture_plist.py" \
      "$MNT_R16/System/Library/PrivateFrameworks/CMCapture.framework/$cam_model/AVCaptureSession.plist"
  fi
  if [[ -f "$MNT_R16/System/Library/PrivateFrameworks/CMCapture.framework/$cam_model/CameraSetup.plist" ]]; then
    "$VENV_PY" "$ROOT_DIR/scripts/patch_cmcapture_plist.py" \
      "$MNT_R16/System/Library/PrivateFrameworks/CMCapture.framework/$cam_model/CameraSetup.plist"
  fi
done
mkdir -p "$MNT_R16/usr/local/share/yigitzra1n"
: > "$MNT_R16/usr/local/share/yigitzra1n/.cam_v1_ready"
chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n" "$MNT_R16/usr/local/share/yigitzra1n/.cam_v1_ready"
chmod 644 "$MNT_R16/usr/local/share/yigitzra1n/.cam_v1_ready"
copy_if_exists "$MNT_R15/Library/Audio/Tunings/$MODEL_A" "$MNT_R16/Library/Audio/Tunings/$MODEL_A"
if [[ -d "$MNT_R16/Library/Audio/Tunings/$MODEL_A" ]]; then
  "$VENV_PY" "$ROOT_DIR/scripts/gen_vpv4_d20_tunings.py" "$MNT_R16/Library/Audio/Tunings/$MODEL_A" "$MODEL_A_LOW"
fi
if [[ -d "$MNT_R16/Library/Audio/Tunings/$MODEL_A" && ! -e "$MNT_R16/Library/Audio/Tunings/$MODEL_B" ]]; then
  ln -sfn "$MODEL_A" "$MNT_R16/Library/Audio/Tunings/$MODEL_B"
fi

mkdir -p "$MNT_R16/usr/local/share/firmware" "$MNT_R16/usr/local/share/backups" "$MNT_R16/usr/local/libexec" "$MNT_R16/usr/local/bin"

"$VENV_PY" - "$HYBRID_DIR/Firmware/AOP/aopfw-s8000aop.im4p" "$MNT_R16/usr/local/share/firmware/s8000aop.bin" <<'PY'
import pyimg4, sys
im = pyimg4.IM4P(open(sys.argv[1], "rb").read())
raw = bytes(im.payload.data)
if raw.startswith(b"complzss") and len(raw) >= 0x180:
    import lzss
    cmp_len = int.from_bytes(raw[0x10:0x14], "big")
    data = bytes(lzss.decompress(raw[0x180 : (0x180 + cmp_len) if cmp_len > 0 else len(raw)]))
else:
    if im.payload.compression != pyimg4.Compression.NONE:
        im.payload.decompress()
    data = bytes(im.payload.data)
open(sys.argv[2], "wb").write(data)
print(f"[+] Extracted s8000aop.bin ({len(data)} B)")
PY
chown root:wheel "$MNT_R16/usr/local/share/firmware/s8000aop.bin"
chmod 644 "$MNT_R16/usr/local/share/firmware/s8000aop.bin"

echo "=== [5/7] Integrating ${IP8_LABEL} (16.7.16) iPhone UI Layer, Carrier Bundles, Keyboard, Wallpapers & Ringtones ==="
extract_zip_entry "$IPSW_IP8" "$IP8_OS" "$TMP_WORK/dmgs/ip8_os.dmg" "${IP8_LABEL} RootFS ($IP8_OS)"
hdiutil attach -readonly -noverify -noautoopen -nobrowse -mountpoint "$MNT_IP8" "$TMP_WORK/dmgs/ip8_os.dmg" >/dev/null
if [[ -n "$IP8_SYS" ]]; then
  extract_zip_entry "$IPSW_IP8" "$IP8_SYS" "$TMP_WORK/dmgs/ip8_sys.dmg" "iPhone 8 Cryptex SystemOS ($IP8_SYS)"
  hdiutil attach -readonly -noverify -noautoopen -nobrowse -mountpoint "$MNT_IP8_SYS" "$TMP_WORK/dmgs/ip8_sys.dmg" >/dev/null
fi
if [[ -n "$IP8_APP" ]]; then
  extract_zip_entry "$IPSW_IP8" "$IP8_APP" "$TMP_WORK/dmgs/ip8_app.dmg" "iPhone 8 Cryptex AppOS ($IP8_APP)"
  hdiutil attach -readonly -noverify -noautoopen -nobrowse -mountpoint "$MNT_IP8_APP" "$TMP_WORK/dmgs/ip8_app.dmg" >/dev/null
fi
for app in MobilePhone.app FTMInternal-4.app Passbook.app Calculator.app Compass.app Health.app MobileNotes.app CarPlaySettings.app CarPlaySplashScreen.app CarPlayWallpaper.app; do
  for app_dir in "$MNT_IP8/Applications" "$MNT_IP8/var/staged_system_apps" "$MNT_IP8_APP/Applications"; do
    if [[ -d "$app_dir/$app" ]]; then
      copy_if_exists "$app_dir/$app" "$MNT_R16/Applications/$app"
      break
    fi
  done
done
if [[ -d "$MNT_R16/Applications/MobileNotes.app" ]]; then
  rm -rf "$MNT_R16/var/staged_system_apps/MobileNotes.app" "$MNT_R16/private/var/staged_system_apps/MobileNotes.app"
fi

copy_if_exists "$MNT_IP8/System/Library/CoreServices/AegirProxyApp.app" "$MNT_R16/System/Library/CoreServices/AegirProxyApp.app"
copy_if_exists "$MNT_IP8/System/Library/CoreServices/CarPlay.app" "$MNT_R16/System/Library/CoreServices/CarPlay.app"
copy_if_exists "$MNT_IP8/System/Library/CoreServices/CarPlayTemplateUIHost.app" "$MNT_R16/System/Library/CoreServices/CarPlayTemplateUIHost.app"
copy_if_exists "$MNT_IP8/System/Library/LaunchDaemons/com.apple.CarPlayApp.plist" "$MNT_R16/System/Library/LaunchDaemons/com.apple.CarPlayApp.plist"
copy_if_exists "$MNT_IP8/System/Library/LaunchDaemons/com.apple.carkitd.plist" "$MNT_R16/System/Library/LaunchDaemons/com.apple.carkitd.plist"
if [[ -d "$MNT_IP8/private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets" ]]; then
  copy_if_exists "$MNT_IP8/private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets" \
                 "$MNT_R16/private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets"
fi
if [[ -d "$MNT_IP8/System/Library/PrivateFrameworks/NanoUniverse.framework" ]]; then
  echo "  [*] Merging iPhone 16.7.16 NanoUniverse.framework (Astronomy textures & default.metallib)..."
  mkdir -p "$MNT_R16/System/Library/PrivateFrameworks/NanoUniverse.framework"
  rsync -aq "$MNT_IP8/System/Library/PrivateFrameworks/NanoUniverse.framework/" \
    "$MNT_R16/System/Library/PrivateFrameworks/NanoUniverse.framework/" >/dev/null 2>&1
  chown -R root:wheel "$MNT_R16/System/Library/PrivateFrameworks/NanoUniverse.framework"
fi
if [[ -d "$MNT_IP8/System/Library/PrivateFrameworks/ClockKitUI.framework" ]]; then
  echo "  [*] Merging iPhone 16.7.16 ClockKitUI.framework (default.metallib for XRSRGB->P3 snapshot shader)..."
  mkdir -p "$MNT_R16/System/Library/PrivateFrameworks/ClockKitUI.framework"
  rsync -aq "$MNT_IP8/System/Library/PrivateFrameworks/ClockKitUI.framework/" \
    "$MNT_R16/System/Library/PrivateFrameworks/ClockKitUI.framework/" >/dev/null 2>&1
  chown -R root:wheel "$MNT_R16/System/Library/PrivateFrameworks/ClockKitUI.framework"
fi
for vt_dir in com_apple_MobileAsset_VoiceTriggerAssets com_apple_MobileAsset_VoiceTriggerHSAssets; do
  if [[ -d "$MNT_IP8/System/Library/PreinstalledAssetsV2/RequiredByOs/$vt_dir" ]]; then
    echo "  [*] Staging iPhone 16.7.16 $vt_dir..."
    copy_if_exists "$MNT_IP8/System/Library/PreinstalledAssetsV2/RequiredByOs/$vt_dir" \
                   "$MNT_R16/System/Library/PreinstalledAssetsV2/RequiredByOs/$vt_dir"
    chown -R root:wheel "$MNT_R16/System/Library/PreinstalledAssetsV2/RequiredByOs/$vt_dir"
  fi
done
if [[ -f "$MNT_IP8/usr/sbin/fairplayd.H2" && -f "$MNT_IP8/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist" ]]; then
  echo "  [*] Switching FairPlay daemon from iPad (fairplayd.A2) to iPhone 16.7.16 (fairplayd.H2)..."
  rm -f "$MNT_R16/usr/sbin/fairplayd.A2" "$MNT_R16/System/Library/LaunchDaemons/com.apple.fairplayd.A2.plist"
  copy_if_exists "$MNT_IP8/usr/sbin/fairplayd.H2" "$MNT_R16/usr/sbin/fairplayd.H2"
  copy_if_exists "$MNT_IP8/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist" "$MNT_R16/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist"
  chown root:wheel "$MNT_R16/usr/sbin/fairplayd.H2" "$MNT_R16/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist"
  chmod 555 "$MNT_R16/usr/sbin/fairplayd.H2"
  chmod 644 "$MNT_R16/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist"
fi
copy_if_exists "$MNT_IP8/System/Library/CoreServices/SpringBoard.app/Assets.car" "$MNT_R16/System/Library/CoreServices/SpringBoard.app/Assets.car"
for f in "$MNT_IP8"/System/Library/CoreServices/SpringBoard.app/DefaultIconState*iphone*.plist; do
  [[ -f "$f" ]] && cp -f "$f" "$MNT_R16/System/Library/CoreServices/SpringBoard.app/"
done

copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/SpringBoardHome.framework/Assets.car" "$MNT_R16/System/Library/PrivateFrameworks/SpringBoardHome.framework/Assets.car"
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/ControlCenterServices.framework/ModuleAllowedList.plist" "$MNT_R16/System/Library/PrivateFrameworks/ControlCenterServices.framework/ModuleAllowedList.plist"
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/ControlCenterUI.framework/DefaultModuleSettings~iphone.plist" "$MNT_R16/System/Library/PrivateFrameworks/ControlCenterUI.framework/DefaultModuleSettings~iphone.plist"
copy_if_exists "$MNT_IP8/System/Library/PreferenceBundles/CompassSettings.bundle" "$MNT_R16/System/Library/PreferenceBundles/CompassSettings.bundle"
copy_if_exists "$MNT_IP8/System/Library/PreferenceBundles/MobilePhoneSettings.bundle" "$MNT_R16/System/Library/PreferenceBundles/MobilePhoneSettings.bundle"
copy_if_exists "$MNT_IP8/System/Library/PreferenceBundles/HealthSettings.bundle" "$MNT_R16/System/Library/PreferenceBundles/HealthSettings.bundle"
copy_if_exists "$MNT_IP8/System/Library/PreferenceBundles/CarKitSettings.bundle" "$MNT_R16/System/Library/PreferenceBundles/CarKitSettings.bundle"

copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/TextInputUI.framework/Assets.car" "$MNT_R16/System/Library/PrivateFrameworks/TextInputUI.framework/Assets.car"
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat" "$MNT_R16/System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat"
if [[ -f "$MNT_R16/System/Library/Fonts/CoreAddition/AppleColorEmoji-160px.ttc" && ! -e "$MNT_R16/System/Library/Fonts/Core/AppleColorEmoji.ttc" ]]; then
  ln -sfn "../CoreAddition/AppleColorEmoji-160px.ttc" "$MNT_R16/System/Library/Fonts/Core/AppleColorEmoji.ttc"
  chown -h root:wheel "$MNT_R16/System/Library/Fonts/Core/AppleColorEmoji.ttc"
fi
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/UIKitCore.framework/Artwork.bundle/Assets.car" "$MNT_R16/System/Library/PrivateFrameworks/UIKitCore.framework/Artwork.bundle/Assets.car"
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/Assets.car" "$MNT_R16/System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/Assets.car"

for cc_bundle in ContinuousExposeModule.bundle LowPowerModule.bundle SilenceCallsCCWidget.bundle; do
  copy_if_exists "$MNT_IP8/System/Library/ControlCenter/Bundles/$cc_bundle/Assets.car" \
                 "$MNT_R16/System/Library/ControlCenter/Bundles/$cc_bundle/Assets.car"
done

copy_if_exists "$MNT_IP8/Library/Wallpaper/DefaultWallpapers~iphone.plist" "$MNT_R16/Library/Wallpaper/DefaultWallpapers~iphone.plist"
copy_if_exists "$MNT_IP8/Library/Wallpaper/Collections/Collections~iphone.plist" "$MNT_R16/Library/Wallpaper/Collections/Collections~iphone.plist"
copy_if_exists "$MNT_IP8/Library/Wallpaper/Collections/iOS_16~iphone.wallpaperCollection" "$MNT_R16/Library/Wallpaper/Collections/iOS_16~iphone.wallpaperCollection"
copy_if_exists "$MNT_IP8/Library/Wallpaper/Collections/Clownfish~iphone.wallpaperCollection" "$MNT_R16/Library/Wallpaper/Collections/Clownfish~iphone.wallpaperCollection"
copy_if_exists "$MNT_IP8/Library/Wallpaper/Collections/Stripe.wallpaperCollection/Wallpapers" "$MNT_R16/Library/Wallpaper/Collections/Stripe.wallpaperCollection/Wallpapers"
if [[ "$TARGET_MODEL" == "n66" ]]; then
  rsync -aqm --ignore-existing --include='*/' --include='*414w-736h@3x*' --exclude='*' \
    "$MNT_IP8/Library/Wallpaper/Collections/" "$MNT_R16/Library/Wallpaper/Collections/" >/dev/null 2>&1 || true
  rsync -aqm --include='*/' --include='*@3x*' --exclude='*' \
    "$MNT_IP8/System/Library/PrivateFrameworks/MobileIcons.framework/" \
    "$MNT_R16/System/Library/PrivateFrameworks/MobileIcons.framework/" >/dev/null 2>&1 || true
  rsync -aqm --include='*@3x.png' --exclude='*' \
    "$MNT_IP8/System/Library/PrivateFrameworks/Settings/GeneralSettingsUI.framework/" \
    "$MNT_R16/System/Library/PrivateFrameworks/Settings/GeneralSettingsUI.framework/" >/dev/null 2>&1 || true
  copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/Preferences.framework/iconCache@3x.artwork" \
                 "$MNT_R16/System/Library/PrivateFrameworks/Preferences.framework/iconCache@3x.artwork"
fi
rsync -aqm --ignore-existing --include='*/' --include='*736h*' --include='*667h*' --include='*568h*' --include='*~iphone*' --exclude='*' \
  "$MNT_IP8/System/Library/ProceduralWallpaper/" "$MNT_R16/System/Library/ProceduralWallpaper/" >/dev/null 2>&1 || true

copy_if_exists "$MNT_IP8/Library/Ringtones/Reflection.m4r" "$MNT_R16/Library/Ringtones/Reflection.m4r"
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Synchronized/Reflection.plist" "$MNT_R16/System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Synchronized/Reflection.plist"
copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/ToneKit.framework/TKRingtones.plist" "$MNT_R16/System/Library/PrivateFrameworks/ToneKit.framework/TKRingtones.plist"

if [[ -d "$MNT_IP8/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework" && -d "$MNT_IP8_SYS/System/Library/Caches/com.apple.dyld" ]]; then
  WF_DST="$MNT_R16/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework"
  copy_if_exists "$MNT_IP8/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework" "$WF_DST"
  rm -rf "$WF_DST/_CodeSignature"
  "$VENV_PY" "$ROOT_DIR/scripts/build_watchfaces_support.py" \
    --ip8-cache-dir "$MNT_IP8_SYS/System/Library/Caches/com.apple.dyld" \
    --r16-cache-dir "$MNT_R16/System/Cryptexes/OS/System/Library/Caches/com.apple.dyld" \
    --out "$WF_DST/WatchFacesWallpaperSupport"
  chown -R root:wheel "$WF_DST"
  chmod 755 "$WF_DST/WatchFacesWallpaperSupport"
fi

if [[ -d "$MNT_IP8/System/Library/Health/FeedItemPlugins" && -d "$MNT_IP8_SYS/System/Library/Caches/com.apple.dyld" ]]; then
  echo "  [*] Building standalone Health.app support (34 iPhone 16.7.16 dylibs + resources + healthappd)..."
  "$VENV_PY" "$ROOT_DIR/scripts/build_health_support.py" \
    --ip8-rootfs "$MNT_IP8" \
    --ip8-cache-dir "$MNT_IP8_SYS/System/Library/Caches/com.apple.dyld" \
    --ipad-rootfs "$MNT_R16" \
    --ipad-cache-dir "$MNT_R16/System/Cryptexes/OS/System/Library/Caches/com.apple.dyld" \
    --out-root "$MNT_R16"
  chown -R root:wheel \
    "$MNT_R16/System/Library/Health/FeedItemPlugins" \
    "$MNT_R16/System/Library/Health/Plugins/HealthAppPlugin.bundle" \
    "$MNT_R16/System/Library/Health/Assets/ActivitySharingAssets.bundle" \
    "$MNT_R16/System/Library/LaunchDaemons/com.apple.healthappd.plist" \
    "$MNT_R16/Library/LaunchDaemons/com.apple.healthappd.plist" \
    "$MNT_R16/System/Library/PrivateFrameworks/Health"*.framework \
    "$MNT_R16/System/Library/PrivateFrameworks/RespiratoryHealthUI.framework" \
    "$MNT_R16/System/Library/PrivateFrameworks/Sleep"*.framework \
    "$MNT_R16/System/Library/PrivateFrameworks/CompanionHealthDaemon.framework" 2>/dev/null || true
fi

echo "  [*] Syncing ${IP8_LABEL} UI assets and Carrier Bundles quietly in background..."
(
  rsync -aqm --ignore-existing --include='*/' --include='*~iphone*' --include='*736h*' --include='*667h*' --include='*568h*' --exclude='*' \
    "$MNT_IP8/System/Library/PrivateFrameworks/" "$MNT_R16/System/Library/PrivateFrameworks/" >/dev/null 2>&1 || true
) &
RSYNC_PID_PF=$!
(
  rsync -aqm --ignore-existing --include='*/' --include='*~iphone*' --include='*736h*' --include='*667h*' --include='*568h*' --exclude='*' \
    "$MNT_IP8/System/Library/Frameworks/" "$MNT_R16/System/Library/Frameworks/" >/dev/null 2>&1 || true
) &
RSYNC_PID_FW=$!
RSYNC_PID_CB=""
wait "$RSYNC_PID_PF" "$RSYNC_PID_FW"

echo "  [*] Staging ${IP8_LABEL} Carrier Bundles and CountryBundles deterministically..."
for cb_rel in "System/Library/Carrier Bundles/iPhone" "System/Library/CountryBundles/iPhone"; do
  cb_src="$MNT_IP8/$cb_rel"
  cb_dst="$MNT_R16/$cb_rel"
  cb_stage="$TMP_WORK/cb_stage/$cb_rel"
  if [[ -L "$cb_src" || ! -d "$cb_src" ]]; then
    echo "[-] ERROR: Missing required donor directory: $cb_src" >&2
    exit 1
  fi
  rm -rf "$cb_stage"
  mkdir -p "$cb_stage"
  rsync -a --delete "$cb_src/" "$cb_stage/"
  if [[ -L "$cb_dst" ]]; then
    rm -f "$cb_dst"
  fi
  mkdir -p "$cb_dst"
  rsync -a --delete "$cb_stage/" "$cb_dst/"
done
"$VENV_PY" "$ROOT_DIR/scripts/validate_carrier_bundles.py" --donor-root "$MNT_IP8" --target-root "$MNT_R16"

echo "  [*] Replacing iPad-only (~ipad) .loctable files & Cellular UI assets with iPhone 8 16.7.16 versions..."
"$VENV_PY" "$ROOT_DIR/scripts/fix_loctables_iphone.py" "$MNT_IP8" "$MNT_R16"

echo "  [*] Upgrading ${MODEL_A}/${MODEL_B}/J71s/J71t PosterKit & daemon jetsam limits (preserving clean iOS 16.7.16 Carrier Bundle signatures)..."
"$VENV_PY" - "$MNT_R15" "$MNT_IP8" "$MNT_R16" "$MODEL_A" "$MODEL_B" "$JETSAM_DONOR_BASE" <<'PY'
import os, pathlib, plistlib, sys

m15, mip8, m16 = map(pathlib.Path, sys.argv[1:4])
model_a, model_b, donor_base = sys.argv[4], sys.argv[5], sys.argv[6]

EXTRA_JETSAM_UPGRADES = {
    "Daemon": {
        "com.apple.contacts.donation-agent": {
            "ActiveHardMemoryLimit": 24,
            "ActiveSoftMemoryLimit": 24,
            "InactiveHardMemoryLimit": 16,
        },
        "com.apple.assetsd": {
            "InactiveHardMemoryLimit": 40,
        },
        "com.apple.biometrickitd.mesa": {
            "InactiveHardMemoryLimit": 12,
        },
        "com.apple.security.TrustedPeersHelper": {
            "ActiveSoftMemoryLimit": 32,
            "InactiveHardMemoryLimit": 24,
        },
    },
    "Extension": {
        "com.apple.PridePoster.PridePosterExtension": {
            "ActiveHardMemoryLimit": 80,
            "InactiveHardMemoryLimit": 48,
        },
        "com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster": {
            "ActiveHardMemoryLimit": 80,
            "InactiveHardMemoryLimit": 48,
        },
    },
}

d_base_p = mip8 / f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{donor_base}.plist"
if not d_base_p.is_file():
    d_base_p = mip8 / "System/Library/LaunchDaemons/com.apple.jetsamproperties.D20.plist"
j72_p = m16 / "System/Library/LaunchDaemons/com.apple.jetsamproperties.J72t.plist"
target_models = []
for m in (model_a, model_b, "J71s", "J71t"):
    if m not in target_models:
        target_models.append(m)
if d_base_p.is_file():
    base_j = plistlib.loads(d_base_p.read_bytes())
    v4_base = base_j.setdefault("Version4", {})
    if j72_p.is_file():
        j72 = plistlib.loads(j72_p.read_bytes()).get("Version4", {})
        for sec in ("Daemon", "App", "XPCService", "Extension"):
            b_ovr = v4_base.setdefault(sec, {}).setdefault("Override", {})
            j_ovr = j72.get(sec, {}).get("Override", {})
            for k, v in j_ovr.items():
                if k not in b_ovr:
                    b_ovr[k] = v
    for model in target_models:
        jp = m16 / f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model}.plist"
        merged = plistlib.loads(plistlib.dumps(base_j, fmt=plistlib.FMT_BINARY))
        v4_m = merged.setdefault("Version4", {})
        if jp.is_file():
            old15 = plistlib.loads(jp.read_bytes()).get("Version4", {})
            for sec in ("Daemon", "App", "XPCService", "Extension"):
                m_ovr = v4_m.setdefault(sec, {}).setdefault("Override", {})
                o_ovr = old15.get(sec, {}).get("Override", {})
                for k, v in o_ovr.items():
                    if k not in m_ovr and isinstance(v, dict):
                        entry = dict(v)
                        pr = entry.get("JetsamPriority")
                        if isinstance(pr, int) and 1 <= pr <= 21:
                            entry["JetsamPriority"] = pr * 10
                        m_ovr[k] = entry
        for sec, entries in EXTRA_JETSAM_UPGRADES.items():
            m_ovr = v4_m.setdefault(sec, {}).setdefault("Override", {})
            for proc_id, limits in entries.items():
                cur = m_ovr.get(proc_id)
                if not isinstance(cur, dict):
                    cur = {}
                    m_ovr[proc_id] = cur
                for lk, target in limits.items():
                    old = cur.get(lk)
                    if isinstance(old, int) and (old < 0 or old >= target):
                        continue
                    cur[lk] = target
        jp.write_bytes(plistlib.dumps(merged, fmt=plistlib.FMT_BINARY))
        os.chown(jp, 0, 0)
        os.chmod(jp, 0o644)
print(f"[+] Upgraded {'/'.join(target_models)} jetsam plists to iOS 16.7.16 {d_base_p.stem.split('.')[-1]}+J72t base")
PY
"$VENV_PY" "$ROOT_DIR/scripts/patch_jetsam_stability.py" \
  "$MNT_R16/System/Library/LaunchDaemons/com.apple.jetsamproperties.${MODEL_A}.plist" \
  "$MNT_R16/System/Library/LaunchDaemons/com.apple.jetsamproperties.${MODEL_B}.plist" \
  "$MNT_R16/System/Library/LaunchDaemons/com.apple.jetsamproperties.J71s.plist" \
  "$MNT_R16/System/Library/LaunchDaemons/com.apple.jetsamproperties.J71t.plist"

"$VENV_PY" - "$MNT_IP8/System/Library/xpc/launchd.plist" "$TMP_WORK/ip8_poster_appex.plist" <<'PY'
import plistlib, sys

ip8_ld, out_p = sys.argv[1], sys.argv[2]
with open(ip8_ld, "rb") as f:
    exts = plistlib.load(f).get("AppExtensions", {})
picked = {
    k: v for k, v in exts.items()
    if k in (
        "/System/Library/CoreServices/AegirProxyApp.app/PlugIns/AegirPoster.appex",
        "/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/ExtragalacticPoster.appex",
    )
}
with open(out_p, "wb") as f:
    plistlib.dump(picked, f, fmt=plistlib.FMT_BINARY)
print(f"[+] Extracted {len(picked)} iPhone 16.7.16 poster AppExtension entries for launchd.plist")
PY

detach_if_mounted "$MNT_R15"
rm -f "$TMP_WORK/dmgs/i15_os.dmg"
detach_if_mounted "$MNT_IP8"
detach_if_mounted "$MNT_IP8_SYS"
detach_if_mounted "$MNT_IP8_APP"
rm -f "$TMP_WORK/dmgs/ip8_os.dmg" "$TMP_WORK/dmgs/ip8_sys.dmg" "$TMP_WORK/dmgs/ip8_app.dmg"

echo "=== [6/7] Installing Daemons, Dylibs, Signed Procursus OpenSSH & Patching launchd.plist ==="
mkdir -p "$MNT_R16/usr/local/bin" "$MNT_R16/usr/local/libexec"
cp -f "$BIN_DIR/sn2400_charger_daemon" "$MNT_R16/usr/local/libexec/sn2400_charger_daemon"
cp -f "$BIN_DIR/ios16_sshd_launcher" "$MNT_R16/usr/local/libexec/ios16_sshd_launcher"
cp -f "$BIN_DIR/sleepd_stub" "$MNT_R16/usr/libexec/sleepd_stub"
cp -f "$BIN_DIR/libn71m_avgestalt.dylib" "$MNT_R16/usr/lib/libn71m_avgestalt.dylib"
cp -f "$BIN_DIR/libn71m_tipsmodel.dylib" "$MNT_R16/usr/lib/libn71m_tipsmodel.dylib"
cp -f "$BIN_DIR/libn71m_pridefix.dylib" "$MNT_R16/usr/lib/libn71m_pridefix.dylib"
cp -f "$BIN_DIR/libn71m_sirifix.dylib" "$MNT_R16/usr/lib/libn71m_sirifix.dylib"
cp -f "$BIN_DIR/libn71m_notesfix.dylib" "$MNT_R16/usr/lib/libn71m_notesfix.dylib"
cp -f "$BIN_DIR/libn71m_photosposterfix.dylib" "$MNT_R16/usr/lib/libn71m_photosposterfix.dylib"
cp -f "$BIN_DIR/libn71m_posterfix.dylib" "$MNT_R16/usr/lib/libn71m_posterfix.dylib"
cp -f "$BIN_DIR/libn71m_bbvoice.dylib" "$MNT_R16/usr/lib/libn71m_bbvoice.dylib"
cp -f "$BIN_DIR/libn71m_vpfix.dylib" "$MNT_R16/usr/lib/libn71m_vpfix.dylib"
if [[ -f "$BIN_DIR/libyigitzra1n_sb.dylib" ]]; then
  cp -f "$BIN_DIR/libyigitzra1n_sb.dylib" "$MNT_R16/usr/lib/libyigitzra1n_sb.dylib"
  chown root:wheel "$MNT_R16/usr/lib/libyigitzra1n_sb.dylib"
  chmod 755 "$MNT_R16/usr/lib/libyigitzra1n_sb.dylib"
fi
chown root:wheel \
  "$MNT_R16/usr/local/libexec/sn2400_charger_daemon" \
  "$MNT_R16/usr/local/libexec/ios16_sshd_launcher" \
  "$MNT_R16/usr/libexec/sleepd_stub" \
  "$MNT_R16/usr/lib/libn71m_avgestalt.dylib" \
  "$MNT_R16/usr/lib/libn71m_tipsmodel.dylib" \
  "$MNT_R16/usr/lib/libn71m_pridefix.dylib" \
  "$MNT_R16/usr/lib/libn71m_sirifix.dylib" \
  "$MNT_R16/usr/lib/libn71m_notesfix.dylib" \
  "$MNT_R16/usr/lib/libn71m_photosposterfix.dylib" \
  "$MNT_R16/usr/lib/libn71m_posterfix.dylib" \
  "$MNT_R16/usr/lib/libn71m_bbvoice.dylib" \
  "$MNT_R16/usr/lib/libn71m_vpfix.dylib"
chmod 755 \
  "$MNT_R16/usr/local/libexec/sn2400_charger_daemon" \
  "$MNT_R16/usr/local/libexec/ios16_sshd_launcher" \
  "$MNT_R16/usr/libexec/sleepd_stub" \
  "$MNT_R16/usr/lib/libn71m_avgestalt.dylib" \
  "$MNT_R16/usr/lib/libn71m_tipsmodel.dylib" \
  "$MNT_R16/usr/lib/libn71m_pridefix.dylib" \
  "$MNT_R16/usr/lib/libn71m_sirifix.dylib" \
  "$MNT_R16/usr/lib/libn71m_notesfix.dylib" \
  "$MNT_R16/usr/lib/libn71m_photosposterfix.dylib" \
  "$MNT_R16/usr/lib/libn71m_posterfix.dylib" \
  "$MNT_R16/usr/lib/libn71m_bbvoice.dylib" \
  "$MNT_R16/usr/lib/libn71m_vpfix.dylib"

"$VENV_PY" "$ROOT_DIR/scripts/build_statusbar_overrides.py" \
  --carrier yigitzra1n \
  --keep-real-bars \
  --out "$MNT_R16/usr/local/share/yigitzra1n/statusBarOverrides"
chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n/statusBarOverrides"
chmod 644 "$MNT_R16/usr/local/share/yigitzra1n/statusBarOverrides"

"$VENV_PY" - "$MNT_R16/usr/local/share/yigitzra1n/client_id" "$MNT_R16/usr/local/share/yigitzra1n/forum_tokens.json" <<'PY' || true
import hashlib, json, os, pathlib, re, subprocess, sys
out = subprocess.check_output(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], text=True, stderr=subprocess.DEVNULL, timeout=2.0)
m = re.search(r'"IOPlatformSerialNumber"\s*=\s*"([^"]+)"', out) or re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
if m:
    cid = hashlib.pbkdf2_hmac("sha256", m.group(1).strip().encode("utf-8"), b"yigitzra1n:one-way-anon-client:v1", 200_000).hex()[:16]
    p = pathlib.Path(sys.argv[1])
    p.write_text(cid + "\n", encoding="utf-8")
    homes = []
    su = os.environ.get("SUDO_USER", "").strip()
    if su:
        homes.append(pathlib.Path(os.path.expanduser(f"~{su}")))
    homes.append(pathlib.Path.home())
    for h in homes:
        tf = h / ".config" / "yigitzra1n" / "forum_device_tokens.json"
        if tf.is_file():
            try:
                obj = json.loads(tf.read_text(encoding="utf-8"))
                tok = str(obj.get(cid, "")).strip().lower()
                if re.fullmatch(r"[0-9a-f]{64}", tok):
                    pathlib.Path(sys.argv[2]).write_text(json.dumps({cid: tok}, sort_keys=True), encoding="utf-8")
                    break
            except Exception:
                pass
PY
if [[ -f "$MNT_R16/usr/local/share/yigitzra1n/client_id" ]]; then
  chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n/client_id"
  chmod 644 "$MNT_R16/usr/local/share/yigitzra1n/client_id"
fi
if [[ -f "$MNT_R16/usr/local/share/yigitzra1n/forum_tokens.json" ]]; then
  chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n/forum_tokens.json"
  chmod 600 "$MNT_R16/usr/local/share/yigitzra1n/forum_tokens.json"
fi

if [[ -d "$BUILD_DIR/yigitzra1n.app" && -f "$BUILD_DIR/yigitzra1n.app/yigitzra1n" ]]; then
  rm -rf "$MNT_R16/Applications/yigitzra1n.app"
  ditto --norsrc --noextattr --noacl --noqtn "$BUILD_DIR/yigitzra1n.app" "$MNT_R16/Applications/yigitzra1n.app"
  chown -R root:wheel "$MNT_R16/Applications/yigitzra1n.app"
  chmod 755 "$MNT_R16/Applications/yigitzra1n.app" "$MNT_R16/Applications/yigitzra1n.app/yigitzra1n" "$MNT_R16/Applications/yigitzra1n.app/yigitzra1n-helper"
  echo "[+] Installed yigitzra1n.app into /Applications/yigitzra1n.app"
fi

patch_offline_macho() {
  local target="$1"
  local bkp="$2"
  local dylib="$3"
  local bid="$4"
  local weak_flag="${5:-}"
  local req_ent_flag="${6:-}"
  if [[ ! -f "$target" ]]; then
    if [[ "$req_ent_flag" == "--require-ent" ]]; then
      echo "[-] ERROR: Required binary missing: $target" >&2
      exit 1
    fi
    return 0
  fi
  local orig_copy="$MNT_R16/usr/local/share/backups/$bkp"
  cp -p "$target" "$orig_copy"
  : > "$TMP_WORK/$bkp.ent.plist"
  "$VENV_PY" "$ROOT_DIR/scripts/verify_macho_sig.py" --dump-xml-ent "$orig_copy" > "$TMP_WORK/$bkp.ent.plist" 2>/dev/null || true
  if [[ ! -s "$TMP_WORK/$bkp.ent.plist" ]]; then
    codesign -d --entitlements :- "$target" 2>/dev/null > "$TMP_WORK/$bkp.ent.plist" || true
  fi
  if [[ -s "$TMP_WORK/$bkp.ent.plist" ]]; then
    if ! "$VENV_PY" -c 'import plistlib, sys; d = plistlib.loads(open(sys.argv[1], "rb").read()); assert isinstance(d, dict)' "$TMP_WORK/$bkp.ent.plist" 2>/dev/null; then
      : > "$TMP_WORK/$bkp.ent.plist"
    fi
  fi
  if [[ "$req_ent_flag" == "--require-ent" ]]; then
    if [[ ! -s "$TMP_WORK/$bkp.ent.plist" ]]; then
      echo "[-] ERROR: Failed extracting required XML entitlements from $target" >&2
      telemetry_mark_reported
      telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" "06_build_rootfs.sh" "$LINENO" 1 "extract_entitlements_failed" "${bkp}: missing XML entitlements"
      exit 1
    fi
  fi
  if [[ "$weak_flag" == "--weak" ]]; then
    "$VENV_PY" "$ROOT_DIR/scripts/inject_dylib.py" --weak "$target" "$dylib" "$TMP_WORK/$bkp.patched"
  else
    "$VENV_PY" "$ROOT_DIR/scripts/inject_dylib.py" "$target" "$dylib" "$TMP_WORK/$bkp.patched"
  fi
  if [[ -s "$TMP_WORK/$bkp.ent.plist" ]]; then
    codesign -f -s - --pagesize 4096 -i "$bid" --entitlements "$TMP_WORK/$bkp.ent.plist" --generate-entitlement-der "$TMP_WORK/$bkp.patched"
  else
    codesign -f -s - --pagesize 4096 -i "$bid" "$TMP_WORK/$bkp.patched"
  fi
  local verr=""
  local vrc=0
  if [[ "$req_ent_flag" == "--require-ent" ]]; then
    verr="$("$VENV_PY" "$ROOT_DIR/scripts/verify_macho_sig.py" --orig "$orig_copy" --signed "$TMP_WORK/$bkp.patched" --expect-id "$bid" --require-adhoc --require-ent 2>&1)" || vrc=$?
  else
    verr="$("$VENV_PY" "$ROOT_DIR/scripts/verify_macho_sig.py" --orig "$orig_copy" --signed "$TMP_WORK/$bkp.patched" --expect-id "$bid" --require-adhoc 2>&1)" || vrc=$?
  fi
  if [[ -n "$verr" ]]; then
    echo "$verr"
  fi
  if [[ "$vrc" -ne 0 ]]; then
    telemetry_mark_reported
    telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" "06_build_rootfs.sh" "$LINENO" "$vrc" "verify_macho_sig_failed" "${bkp}: ${verr}"
    exit "$vrc"
  fi
  rm -f "$target"
  mv "$TMP_WORK/$bkp.patched" "$target"
  chown root:wheel "$target"
  chmod 755 "$target"
}

patch_offline_macho "$MNT_R16/Applications/Camera.app/Camera" "Camera.orig" "/usr/lib/libn71m_avgestalt.dylib" "com.apple.camera"
patch_offline_macho "$MNT_R16/Applications/Preferences.app/Preferences" "Preferences.orig" "/usr/lib/libn71m_avgestalt.dylib" "com.apple.Preferences"
patch_offline_macho "$MNT_R16/usr/libexec/tipsd" "tipsd.orig" "/usr/lib/libn71m_tipsmodel.dylib" "com.apple.tipsd"
patch_offline_macho "$MNT_R16/System/Library/PrivateFrameworks/PridePoster.framework/PlugIns/PridePosterExtension.appex/PridePosterExtension" "PridePosterExtension.orig" "/usr/lib/libn71m_pridefix.dylib" "com.apple.PridePoster.PridePosterExtension"
patch_offline_macho "$MNT_R16/System/Library/CoreServices/AegirProxyApp.app/PlugIns/AegirPoster.appex/AegirPoster" "AegirPoster.orig" "/usr/lib/libn71m_pridefix.dylib" "com.apple.NanoUniverse.AegirProxyApp.AegirPoster"
patch_offline_macho "$MNT_R16/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/ExtragalacticPoster.appex/ExtragalacticPoster" "ExtragalacticPoster.orig" "/usr/lib/libn71m_pridefix.dylib" "com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster"
patch_offline_macho "$MNT_R16/var/staged_system_apps/MobileNotes.app/MobileNotes" "MobileNotes.orig" "/usr/lib/libn71m_notesfix.dylib" "com.apple.mobilenotes" "--weak"
patch_offline_macho "$MNT_R16/Applications/MobileNotes.app/MobileNotes" "MobileNotes.orig" "/usr/lib/libn71m_notesfix.dylib" "com.apple.mobilenotes" "--weak"
patch_offline_macho "$MNT_R16/System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd" "corespeechd.orig" "/usr/lib/libn71m_sirifix.dylib" "com.apple.corespeechd"
patch_offline_macho "$MNT_R16/System/Library/PrivateFrameworks/PhotosUIPrivate.framework/PlugIns/PhotosPosterProvider.appex/PhotosPosterProvider" "PhotosPosterProvider.orig" "/usr/lib/libn71m_photosposterfix.dylib" "com.apple.PhotosUIPrivate.PhotosPosterProvider" "--weak"
patch_offline_macho "$MNT_R16/Applications/PosterBoard.app/PosterBoard" "PosterBoard.orig" "/usr/lib/libn71m_posterfix.dylib" "com.apple.PosterBoard" "--weak"
patch_offline_macho "$MNT_R16/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter" "CommCenter.orig" "/usr/lib/libn71m_bbvoice.dylib" "com.apple.coretelephony" "--weak" "--require-ent"
patch_offline_macho "$MNT_R16/usr/sbin/mediaserverd" "mediaserverd.orig" "/usr/lib/libn71m_vpfix.dylib" "com.apple.mediaserverd" "--weak"
if [[ -f "$MNT_R16/usr/lib/libyigitzra1n_sb.dylib" ]]; then
  patch_offline_macho "$MNT_R16/System/Library/CoreServices/SpringBoard.app/SpringBoard" "SpringBoard.orig" "/usr/lib/libyigitzra1n_sb.dylib" "com.apple.springboard" "--weak"
fi
if [[ -f "$MNT_R16/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio" ]]; then
  echo "  [*] Patching VirtualAudio.plugin (Siri & Dictation vspd built-in mic power fix)..."
  VA_BIN="$MNT_R16/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
  cp -p "$VA_BIN" "$MNT_R16/usr/local/share/backups/VirtualAudio.orig"
  : > "$TMP_WORK/VirtualAudio.ent.plist"
  "$VENV_PY" "$ROOT_DIR/scripts/verify_macho_sig.py" --dump-xml-ent "$VA_BIN" > "$TMP_WORK/VirtualAudio.ent.plist" 2>/dev/null || true
  if [[ ! -s "$TMP_WORK/VirtualAudio.ent.plist" ]]; then
    codesign -d --entitlements :- "$VA_BIN" 2>/dev/null > "$TMP_WORK/VirtualAudio.ent.plist" || true
  fi
  if [[ -s "$TMP_WORK/VirtualAudio.ent.plist" ]]; then
    if ! "$VENV_PY" -c 'import plistlib, sys; d = plistlib.loads(open(sys.argv[1], "rb").read()); assert isinstance(d, dict)' "$TMP_WORK/VirtualAudio.ent.plist" 2>/dev/null; then
      : > "$TMP_WORK/VirtualAudio.ent.plist"
    fi
  fi
  cp -p "$VA_BIN" "$TMP_WORK/VirtualAudio.patched"
  if [[ "$TARGET_MODEL" == "n66" ]]; then
    "$VENV_PY" "$ROOT_DIR/scripts/patch_virtualaudio_vspd.py" --n66-haptics "$TMP_WORK/VirtualAudio.patched"
  else
    "$VENV_PY" "$ROOT_DIR/scripts/patch_virtualaudio_vspd.py" "$TMP_WORK/VirtualAudio.patched"
  fi
  if [[ -s "$TMP_WORK/VirtualAudio.ent.plist" ]]; then
    codesign -f -s - --pagesize 4096 -i "com.apple.audio.CoreAudio.VirtualAudio" --entitlements "$TMP_WORK/VirtualAudio.ent.plist" --generate-entitlement-der "$TMP_WORK/VirtualAudio.patched"
  else
    codesign -f -s - --pagesize 4096 -i "com.apple.audio.CoreAudio.VirtualAudio" "$TMP_WORK/VirtualAudio.patched"
  fi
  rm -f "$VA_BIN"
  mv "$TMP_WORK/VirtualAudio.patched" "$VA_BIN"
  chown root:wheel "$VA_BIN"
  chmod 755 "$VA_BIN"
fi
"$VENV_PY" "$ROOT_DIR/scripts/patch_pmu.py" --root-dir "$ROOT_DIR" --write-initial-manifest "$MNT_R16/usr/local/share/yigitzra1n/patches.json"
chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n/patches.json"
chmod 644 "$MNT_R16/usr/local/share/yigitzra1n/patches.json"

if [[ -f "$MNT_R16/usr/libexec/backboardd" ]]; then
  echo "  [*] Patching backboardd (UI-sensor bs_map -> bs_compactMap)..."
  cp -p "$MNT_R16/usr/libexec/backboardd" "$MNT_R16/usr/local/share/backups/backboardd.orig"
  : > "$TMP_WORK/backboardd.ent.plist"
  "$VENV_PY" "$ROOT_DIR/scripts/verify_macho_sig.py" --dump-xml-ent "$MNT_R16/usr/libexec/backboardd" > "$TMP_WORK/backboardd.ent.plist" 2>/dev/null || true
  if [[ ! -s "$TMP_WORK/backboardd.ent.plist" ]]; then
    codesign -d --entitlements :- "$MNT_R16/usr/libexec/backboardd" 2>/dev/null > "$TMP_WORK/backboardd.ent.plist" || true
  fi
  if [[ -s "$TMP_WORK/backboardd.ent.plist" ]]; then
    if ! "$VENV_PY" -c 'import plistlib, sys; d = plistlib.loads(open(sys.argv[1], "rb").read()); assert isinstance(d, dict)' "$TMP_WORK/backboardd.ent.plist" 2>/dev/null; then
      : > "$TMP_WORK/backboardd.ent.plist"
    fi
  fi
  "$VENV_PY" "$ROOT_DIR/scripts/patch_backboardd.py" "$MNT_R16/usr/libexec/backboardd" "$TMP_WORK/backboardd.patched"
  if [[ -s "$TMP_WORK/backboardd.ent.plist" ]]; then
    codesign -f -s - -i "com.apple.backboardd" --entitlements "$TMP_WORK/backboardd.ent.plist" --generate-entitlement-der "$TMP_WORK/backboardd.patched"
  else
    codesign -f -s - -i "com.apple.backboardd" "$TMP_WORK/backboardd.patched"
  fi
  rm -f "$MNT_R16/usr/libexec/backboardd"
  mv "$TMP_WORK/backboardd.patched" "$MNT_R16/usr/libexec/backboardd"
  chown root:wheel "$MNT_R16/usr/libexec/backboardd"
  chmod 755 "$MNT_R16/usr/libexec/backboardd"
fi

echo "  [*] Keeping stock securityd untouched (real SEP active)"

if [[ -f "$MNT_R16/usr/libexec/locationd" ]]; then
  cp -p "$MNT_R16/usr/libexec/locationd" "$MNT_R16/usr/local/share/backups/locationd.orig"
  "$VENV_PY" "$ROOT_DIR/scripts/patch_locationd.py" \
    --in "$MNT_R16/usr/libexec/locationd" \
    --out "$TMP_WORK/locationd.patched"
  rm -f "$MNT_R16/usr/libexec/locationd"
  mv "$TMP_WORK/locationd.patched" "$MNT_R16/usr/libexec/locationd"
  chown root:wheel "$MNT_R16/usr/libexec/locationd"
  chmod 755 "$MNT_R16/usr/libexec/locationd"
fi

if [[ -f "$MNT_R16/usr/libexec/watchdogd" ]]; then
  cp -p "$MNT_R16/usr/libexec/watchdogd" "$MNT_R16/usr/local/share/backups/watchdogd.orig"
  "$VENV_PY" "$ROOT_DIR/scripts/patch_watchdogd.py" \
    --in "$MNT_R16/usr/libexec/watchdogd" \
    --out "$TMP_WORK/watchdogd.patched"
  rm -f "$MNT_R16/usr/libexec/watchdogd"
  mv "$TMP_WORK/watchdogd.patched" "$MNT_R16/usr/libexec/watchdogd"
  chown root:wheel "$MNT_R16/usr/libexec/watchdogd"
  chmod 755 "$MNT_R16/usr/libexec/watchdogd"
fi

if [[ "$TARGET_MODEL" == "n66" ]]; then
  CLM_BIN="$MNT_R16/System/Library/DataClassMigrators/CoreLocationMigrator.migrator/CoreLocationMigrator"
  if [[ -f "$CLM_BIN" ]]; then
    echo "  [*] Patching CoreLocationMigrator (CLCompassDatabaseSilo deadlock fix for n66)..."
    cp -p "$CLM_BIN" "$MNT_R16/usr/local/share/backups/CoreLocationMigrator.orig"
    codesign -d --entitlements - --xml "$CLM_BIN" > "$TMP_WORK/CoreLocationMigrator.ent.plist" 2>/dev/null || true
    cp -p "$CLM_BIN" "$TMP_WORK/CoreLocationMigrator.patched"
    "$VENV_PY" "$ROOT_DIR/scripts/patch_clmigrator_n66.py" "$TMP_WORK/CoreLocationMigrator.patched"
    if [[ -s "$TMP_WORK/CoreLocationMigrator.ent.plist" ]]; then
      codesign -f -s - --pagesize 4096 -i "com.apple.locationd.migrator" --entitlements "$TMP_WORK/CoreLocationMigrator.ent.plist" --generate-entitlement-der "$TMP_WORK/CoreLocationMigrator.patched"
    else
      codesign -f -s - --pagesize 4096 -i "com.apple.locationd.migrator" "$TMP_WORK/CoreLocationMigrator.patched"
    fi
    rm -f "$CLM_BIN"
    mv "$TMP_WORK/CoreLocationMigrator.patched" "$CLM_BIN"
    chown root:wheel "$CLM_BIN"
    chmod 755 "$CLM_BIN"
  fi
fi

echo "  [*] Keeping stock Apple-signed mobileactivationd untouched (official Albert + Mav13 activation)"

ZSTD_BIN=""
for _z in /opt/homebrew/bin/zstd /usr/local/bin/zstd "$(command -v zstd 2>/dev/null || true)"; do
  if [[ -n "$_z" && -x "$_z" ]] && "$_z" --version >/dev/null 2>&1; then
    ZSTD_BIN="$_z"
    break
  fi
done
ZSTD_BIN="${ZSTD_BIN:-zstd}"
BS_ZST="$PROCURSUS_DIR/bootstrap-iphoneos-arm64.tar.zst"
if [[ -f "$BS_ZST" ]]; then
  SSH_STAGE="$TMP_WORK/ssh_stage"
  mkdir -p "$SSH_STAGE"
  "$ZSTD_BIN" -dc "$BS_ZST" | tar -C "$SSH_STAGE" -xf -
  if [[ -d "$SSH_STAGE/var/jb" ]]; then
    TELEMETRY_CMD="${TELEMETRY_CMD:-prepare}" TELEMETRY_STEP="${TELEMETRY_STEP:-PREPARE_7_ROOTFS}" \
      telemetry_run_py "stage_procursus_debs.py" \
      --stage-root "$SSH_STAGE/var/jb" \
      --deb-dir "$PROCURSUS_DIR/debs" \
      --fallback-ent "$ROOT_DIR/entitlements/sshd_launcher.entitlements.plist"

    if [[ -d "$SSH_STAGE/var/jb/Applications/Sileo.app" ]]; then
      rm -rf "$MNT_R16/Applications/Sileo.app"
      ditto --norsrc --noextattr --noacl --noqtn "$SSH_STAGE/var/jb/Applications/Sileo.app" "$MNT_R16/Applications/Sileo.app"
      chown -R root:wheel "$MNT_R16/Applications/Sileo.app"
      chmod 755 "$MNT_R16/Applications/Sileo.app" "$MNT_R16/Applications/Sileo.app/Sileo" 2>/dev/null || true
      if [[ -f "$BIN_DIR/yigitzra1n_givemeroot" ]]; then
        cp -f "$BIN_DIR/yigitzra1n_givemeroot" "$MNT_R16/Applications/Sileo.app/giveMeRoot"
      fi
      if [[ -f "$MNT_R16/Applications/Sileo.app/giveMeRoot" ]]; then
        chown root:wheel "$MNT_R16/Applications/Sileo.app/giveMeRoot"
        chmod 4755 "$MNT_R16/Applications/Sileo.app/giveMeRoot"
      fi
      rm -rf "$SSH_STAGE/var/jb/Applications/Sileo.app"
      ln -sfn "/Applications/Sileo.app" "$SSH_STAGE/var/jb/Applications/Sileo.app"
      echo "[+] Installed Sileo.app into /Applications/Sileo.app (giveMeRoot setuid) + /var/jb/Applications symlink"
    fi

    rm -rf "$MNT_R16/usr/local/procursus"
    mkdir -p "$MNT_R16/usr/local/procursus"
    ditto --norsrc --noextattr --noacl --noqtn "$SSH_STAGE/var/jb" "$MNT_R16/usr/local/procursus"
    rm -f "$MNT_R16/usr/local/procursus/Library/LaunchDaemons/com.openssh.sshd.plist"
    mkdir -p "$MNT_R16/usr/local/procursus/etc/ssh"
    cat > "$MNT_R16/usr/local/procursus/etc/ssh/sshd_config_ios16" <<'SSHCFG'
Port 22
ListenAddress 127.0.0.1
ListenAddress ::1
HostKey /var/jb/etc/ssh/ssh_host_rsa_key
HostKey /var/jb/etc/ssh/ssh_host_ecdsa_key
HostKey /var/jb/etc/ssh/ssh_host_ed25519_key
PermitRootLogin yes
PasswordAuthentication yes
UsePAM no
StrictModes no
Subsystem sftp /var/jb/usr/libexec/sftp-server
SSHCFG
    chmod 644 "$MNT_R16/usr/local/procursus/etc/ssh/sshd_config_ios16"
    chown -R root:wheel "$MNT_R16/usr/local/procursus"
    mkdir -p "$MNT_R16/usr/local/procursus/var/mobile/Library/Caches" "$MNT_R16/usr/local/procursus/var/mobile/Library/Preferences" "$MNT_R16/usr/local/procursus/etc/apt/sources.list.d"
    cat > "$MNT_R16/usr/local/procursus/etc/apt/sources.list.d/sileo.sources" <<'SRCS'
Types: deb
URIs: https://havoc.app/
Suites: ./
Components:

Types: deb
URIs: https://repo.chariz.com/
Suites: ./
Components:

Types: deb
URIs: https://ellekit.space/
Suites: ./
Components:
Trusted: yes

Types: deb
URIs: https://opa334.github.io/
Suites: ./
Components:
Trusted: yes

Types: deb
URIs: http://apt.thebigboss.org/repofiles/cydia/
Suites: stable
Components: main
Trusted: yes

Types: deb
URIs: https://www.tigisoftware.com/
Suites: ./
Components:
Trusted: yes
SRCS
    chown root:wheel "$MNT_R16/usr/local/procursus/etc/apt/sources.list.d/sileo.sources"
    chmod 644 "$MNT_R16/usr/local/procursus/etc/apt/sources.list.d/sileo.sources"
    if [[ -f "$MNT_R16/usr/local/procursus/etc/apt/preferences.d/procursus" ]]; then
      sed -i '' 's/Pin-Priority: 1001/Pin-Priority: 500/' "$MNT_R16/usr/local/procursus/etc/apt/preferences.d/procursus" 2>/dev/null || true
    fi
    : > "$MNT_R16/usr/local/procursus/.yigitzra1n_repos_ready"
    : > "$MNT_R16/usr/local/procursus/.yigitzra1n_repos_v2_ready"
    mkdir -p "$MNT_R16/usr/local/procursus/var/lib/apt/lists/partial" "$MNT_R16/usr/local/procursus/var/lib/apt/sileolists/partial" "$MNT_R16/usr/local/procursus/var/cache/apt/archives/partial" "$MNT_R16/usr/local/procursus/var/tmp"
    chown -R 501:501 "$MNT_R16/usr/local/procursus/var/lib/apt/sileolists"
    chmod 755 "$MNT_R16/usr/local/procursus/var/lib/apt/lists" "$MNT_R16/usr/local/procursus/var/lib/apt/sileolists" "$MNT_R16/usr/local/procursus/var/lib/apt/sileolists/partial"
    chmod 1777 "$MNT_R16/usr/local/procursus/var/cache/apt/archives" "$MNT_R16/usr/local/procursus/var/cache/apt/archives/partial" "$MNT_R16/usr/local/procursus/var/tmp" 2>/dev/null || true
    chown -R 501:501 "$MNT_R16/usr/local/procursus/var/mobile"
    chmod 755 "$MNT_R16/usr/local/procursus/var/mobile" "$MNT_R16/usr/local/procursus/var/mobile/Library" "$MNT_R16/usr/local/procursus/var/mobile/Library/Caches" "$MNT_R16/usr/local/procursus/var/mobile/Library/Preferences"
    chmod 600 "$MNT_R16/usr/local/procursus/etc/master.passwd" 2>/dev/null || true
    chmod 755 "$MNT_R16/usr/local/procursus/var/empty" 2>/dev/null || true

    ln -sf "/var/jb/usr/bin/bash" "$MNT_R16/bin/sh"
    ln -sf "/var/jb/usr/bin/bash" "$MNT_R16/bin/bash"
    ln -sf "/var/jb/usr/libexec/sftp-server" "$MNT_R16/usr/libexec/sftp-server"
    ln -sfn "/var/jb/etc/apt" "$MNT_R16/private/etc/apt"
    for tool in env apt apt-get apt-cache apt-key apt-mark dpkg dpkg-deb plutil uicache sbreload; do
      [[ -e "$MNT_R16/usr/bin/$tool" ]] || ln -sf "/var/jb/usr/bin/$tool" "$MNT_R16/usr/bin/$tool"
    done
    cat > "$MNT_R16/private/etc/profile" <<'PROF'
export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PROF
    chown root:wheel "$MNT_R16/private/etc/profile"
    chmod 644 "$MNT_R16/private/etc/profile"
    if [[ -f "$BIN_DIR/ygr_login_shim" ]]; then
      cp -p "$BIN_DIR/ygr_login_shim" "$MNT_R16/usr/local/share/yigitzra1n/ygr_login_shim"
      chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n/ygr_login_shim"
      chmod 755 "$MNT_R16/usr/local/share/yigitzra1n/ygr_login_shim"
      if [[ -f "$MNT_R16/usr/local/procursus/usr/bin/login" && ! -f "$MNT_R16/usr/local/procursus/usr/bin/login.real" ]]; then
        mv -f "$MNT_R16/usr/local/procursus/usr/bin/login" "$MNT_R16/usr/local/procursus/usr/bin/login.real"
        cp -p "$BIN_DIR/ygr_login_shim" "$MNT_R16/usr/local/procursus/usr/bin/login"
        chown root:wheel "$MNT_R16/usr/local/procursus/usr/bin/login" "$MNT_R16/usr/local/procursus/usr/bin/login.real"
        chmod 755 "$MNT_R16/usr/local/procursus/usr/bin/login" "$MNT_R16/usr/local/procursus/usr/bin/login.real"
      fi
    fi
    if [[ -f "$BIN_DIR/ygr_sudo_shim" ]]; then
      cp -p "$BIN_DIR/ygr_sudo_shim" "$MNT_R16/usr/local/share/yigitzra1n/ygr_sudo_shim"
      chown root:wheel "$MNT_R16/usr/local/share/yigitzra1n/ygr_sudo_shim"
      chmod 755 "$MNT_R16/usr/local/share/yigitzra1n/ygr_sudo_shim"
      if [[ -f "$MNT_R16/usr/local/procursus/usr/bin/sudo" && ! -f "$MNT_R16/usr/local/procursus/usr/bin/sudo.real" ]]; then
        mv -f "$MNT_R16/usr/local/procursus/usr/bin/sudo" "$MNT_R16/usr/local/procursus/usr/bin/sudo.real"
        cp -p "$BIN_DIR/ygr_sudo_shim" "$MNT_R16/usr/local/procursus/usr/bin/sudo"
        chown root:wheel "$MNT_R16/usr/local/procursus/usr/bin/sudo" "$MNT_R16/usr/local/procursus/usr/bin/sudo.real"
        chmod 755 "$MNT_R16/usr/local/procursus/usr/bin/sudo" "$MNT_R16/usr/local/procursus/usr/bin/sudo.real"
      fi
    fi
    echo "[+] Embedded signed Procursus OpenSSH + Sileo + uikittools & RootFS symlinks"
  fi
fi

rm -f \
  "$MNT_R16/System/Library/LaunchDaemons/com.apple.CommCenter-noncellular.plist" \
  "$MNT_R16/System/Library/LaunchDaemons/com.apple.dietapplecamerad.plist"
cp -p "$MNT_R16/System/Library/xpc/launchd.plist" "$MNT_R16/usr/local/share/backups/launchd.plist.orig"
"$VENV_PY" - "$MNT_R16/System/Library/xpc/launchd.plist" "$MNT_R16/System/Library/LaunchDaemons/com.openssh.sshd.plist" "$TMP_WORK/ip8_poster_appex.plist" "$MNT_R16" <<'PY'
import os, pathlib, plistlib, sys

ld_path, ssh_path, extra_appex_path, mnt_root = sys.argv[1], sys.argv[2], sys.argv[3], pathlib.Path(sys.argv[4])
with open(ld_path, "rb") as f:
    d = plistlib.load(f)

if os.path.isfile(extra_appex_path):
    with open(extra_appex_path, "rb") as f:
        extra_exts = plistlib.load(f)
    if isinstance(extra_exts, dict) and extra_exts:
        d.setdefault("AppExtensions", {}).update(extra_exts)
        print(f"[+] Registered {len(extra_exts)} poster AppExtension(s) in launchd.plist")

daemons = d.setdefault("LaunchDaemons", {})

for ck_rel in (
    "/System/Library/LaunchDaemons/com.apple.CarPlayApp.plist",
    "/System/Library/LaunchDaemons/com.apple.carkitd.plist",
):
    ck_file = mnt_root / ck_rel.lstrip("/")
    if ck_file.is_file() and ck_rel not in daemons:
        try:
            ck_obj = plistlib.loads(ck_file.read_bytes())
            if isinstance(ck_obj, dict) and ck_obj.get("Label"):
                daemons[ck_rel] = ck_obj
                print(f"[+] Registered {ck_obj['Label']} in launchd.plist")
        except Exception:
            pass

for stale_key in (
    "/System/Library/LaunchDaemons/com.apple.CommCenter-noncellular.plist",
    "/System/Library/LaunchDaemons/com.apple.dietapplecamerad.plist",
):
    daemons.pop(stale_key, None)

for sec_name in ("LaunchDaemons", "LaunchAgents"):
    sec_map = d.get(sec_name)
    if not isinstance(sec_map, dict):
        continue
    for k, entry in sec_map.items():
        if not isinstance(entry, dict):
            continue
        lbl = str(entry.get("Label") or "")
        if lbl == "com.apple.webinspectord" or k.endswith("/com.apple.webinspectord.plist"):
            entry["Disabled"] = True
            entry["ThrottleInterval"] = 300
            entry.pop("KeepAlive", None)
        elif lbl == "com.apple.proximitycontrold" or k.endswith("/com.apple.proximitycontrold.plist"):
            entry["Disabled"] = True
            entry.pop("KeepAlive", None)

sshd_dict = {
    "Label": "com.openssh.sshd",
    "ProgramArguments": ["/usr/local/libexec/ios16_sshd_launcher"],
    "ProcessType": "Interactive",
    "LowPriorityIO": False,
    "LowPriorityBackgroundIO": False,
    "RunAtLoad": True,
    "KeepAlive": True,
    "EnablePressuredExit": False,
    "EnableTransactions": False,
    "StandardErrorPath": "/var/log/sshd.err",
    "UserName": "root",
}
daemons["/System/Library/LaunchDaemons/com.openssh.sshd.plist"] = sshd_dict

daemons["/System/Library/LaunchDaemons/com.apple.sleepd.plist"] = {
    "Label": "com.apple.sleepd",
    "ProgramArguments": ["/usr/libexec/sleepd_stub"],
    "MachServices": {
        "com.apple.private.alloy.sleep.classd-idswake": True,
        "com.apple.sleepd.sleepserver": True,
    },
    "POSIXSpawnType": "Interactive",
    "RunAtLoad": True,
    "KeepAlive": {"Crashed": True},
    "EnablePressuredExit": False,
    "EnableTransactions": False,
    "UserName": "mobile",
}

daemons["/System/Library/LaunchDaemons/com.apple.sn2400charger.plist"] = {
    "Label": "com.apple.sn2400charger",
    "ProgramArguments": ["/usr/local/libexec/sn2400_charger_daemon", "--aop-clock-only", "--allow-deep-sleep"],
    "RunAtLoad": True,
    "KeepAlive": True,
    "UserName": "root",
}

wfl = daemons.get("/System/Library/LaunchDaemons/com.apple.wifiFirmwareLoader.plist")
if isinstance(wfl, dict):
    wfl["RunAtLoad"] = True

fp_h2_path = "/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist"
if "/System/Library/LaunchDaemons/com.apple.fairplayd.A2.plist" in daemons:
    fp_entry = dict(daemons.pop("/System/Library/LaunchDaemons/com.apple.fairplayd.A2.plist"))
    fp_entry["Label"] = "com.apple.fairplayd.H2"
    fp_entry["Program"] = "/usr/sbin/fairplayd.H2"
    fp_entry.pop("ProgramArguments", None)
    fp_entry["CFBundleIdentifier"] = "com.apple.fairplayd.H2"
    fp_entry["CFBundleName"] = "fairplayd.H2"
    daemons[fp_h2_path] = fp_entry

with open(ld_path, "wb") as f:
    plistlib.dump(d, f, fmt=plistlib.FMT_BINARY)
with open(ssh_path, "wb") as f:
    plistlib.dump(sshd_dict, f, fmt=plistlib.FMT_BINARY)
print("[+] Patched launchd.plist (native ios16_sshd_launcher :22, sleepd_stub, sn2400_charger_daemon, wifiFirmwareLoader)")
PY
chown root:wheel "$MNT_R16/System/Library/xpc/launchd.plist" "$MNT_R16/System/Library/LaunchDaemons/com.openssh.sshd.plist"
chmod 644 "$MNT_R16/System/Library/xpc/launchd.plist" "$MNT_R16/System/Library/LaunchDaemons/com.openssh.sshd.plist"
for _sys_dir in "" "Applications" "Library" "Library/LaunchDaemons" "System" "System/Library" "System/Library/CoreServices" "System/Library/LaunchDaemons" "System/Library/PreferenceBundles" "System/Library/PrivateFrameworks" "private" "private/var"; do
  _dp="$MNT_R16${_sys_dir:+/$_sys_dir}"
  if [[ -d "$_dp" ]]; then
    chown root:wheel "$_dp"
  fi
done

echo "=== [7/7] Detaching, Converting to UDZO DMG & Running asr imagescan ==="
detach_mount_retry "$MNT_R16"
OUT_DMG="$HYBRID_DIR/$OS_DMG_NAME"
rm -f "$OUT_DMG"
echo "  [*] Compressing Hybrid RootFS to UDZO DMG (writing to $OUT_DMG)..."
hdiutil convert "$SPARSE" -format UDZO -o "$OUT_DMG"
rm -f "$SPARSE"
echo "  [*] Running asr imagescan..."
asr imagescan --source "$OUT_DMG"
fi

if [[ -f "$BUILD_DIR/.install_state" ]]; then
  if ls "$BUILD_DIR/engine/block"/*restore-*.bin >/dev/null 2>&1 || ls "$BUILD_DIR/engine/block/archive"/*.prerestore >/dev/null 2>&1; then
    printf 'STEP1_DONE\n' > "$BUILD_DIR/.install_state"
  else
    rm -f "$BUILD_DIR/.install_state"
  fi
fi

if [[ -n "${SUDO_USER:-}" ]]; then
  SUDO_GRP="$(id -gn "$SUDO_USER" 2>/dev/null || echo staff)"
  chown -R "${SUDO_USER}:${SUDO_GRP}" "$HYBRID_DIR" "$SSH_RD_IPSW_DIR" "$BIN_DIR" "$BUILD_DIR/.tmp" 2>/dev/null || true
fi

echo "[+] Hybrid RootFS & restore directory ready: $HYBRID_DIR"
ls -lh "$OUT_DMG"
