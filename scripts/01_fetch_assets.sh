#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/config/firmware_urls.env"
source "$ROOT_DIR/scripts/telemetry.sh"
export TELEMETRY_MARKER_FILE="${TELEMETRY_MARKER_FILE:-$ROOT_DIR/build/.tmp/.telemetry_reported}"
[[ "${TELEMETRY_PARENT:-0}" == "1" ]] || rm -f "$TELEMETRY_MARKER_FILE" 2>/dev/null || true

FETCH_STEP="FETCH_INIT"
trap 'telemetry_trap_err "${TELEMETRY_CMD:-prepare}" "$FETCH_STEP" "01_fetch_assets.sh" "$LINENO" "$?" "${BASH_COMMAND:-}"' ERR

IPSW_DIR="${IPSW_DIR:-$ROOT_DIR/ipsw}"
CACHE_DIR="$ROOT_DIR/.cache"
ENGINE_DIR="$CACHE_DIR/engine"
PROCURSUS_DIR="$CACHE_DIR/procursus"
SKIP_DOWNLOAD=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ipsw-dir) IPSW_DIR="$2"; shift 2 ;;
    --skip-download) SKIP_DOWNLOAD=1; shift ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$IPSW_DIR" "$ENGINE_DIR" "$PROCURSUS_DIR"

fetch_with_resume() {
  local url="$1"
  local part="$2"
  local label="$3"
  local attempt=1
  local rc=0

  while (( attempt <= 3 )); do
    local -a extra_flags=()
    if (( attempt >= 2 )); then
      extra_flags=(-4 --http1.1)
    fi
    set +e
    curl -fL -C - ${extra_flags[@]+"${extra_flags[@]}"} --connect-timeout 15 --retry 5 --retry-delay 3 --retry-connrefused --progress-bar -o "$part" "$url"
    rc=$?
    set -e
    if [[ "$rc" -eq 0 ]]; then
      return 0
    fi
    if [[ "$rc" -eq 23 ]]; then
      local target_dir=""
      target_dir="$(dirname "$part")"
      local df_line=""
      df_line="$(df -h "$target_dir" 2>/dev/null | awk 'NR==2{print $4 " free / " $2 " total (" $5 " used) on " $1}' || true)"
      local free_kb=""
      free_kb="$(df -Pk "$target_dir" 2>/dev/null | awk 'NR==2{print $4}' || true)"
      local dir_w="no"
      [[ -w "$target_dir" ]] && dir_w="yes"
      local part_w="n/a"
      if [[ -e "$part" ]]; then
        [[ -w "$part" ]] && part_w="yes" || part_w="no"
      fi
      echo "[ERROR] $label write failed (curl exit 23 — local disk/write error)." >&2
      echo "        Path      : $part" >&2
      echo "        Disk space: ${df_line:-unavailable}" >&2
      echo "        Writable  : dir=$dir_w, partial_file=$part_w" >&2
      if [[ "$free_kb" =~ ^[0-9]+$ ]] && (( free_kb < 2097152 )); then
        echo "        Cause     : Very low free disk space (< 2 GB). Free up space (IPSWs require ~15-20 GB) and retry." >&2
      elif [[ "$dir_w" != "yes" || "$part_w" == "no" ]]; then
        echo "        Cause     : Write permission denied on target directory or partial file. Check ownership/chmod or read-only filesystem." >&2
      else
        echo "        Cause     : Possible disk full, quota exceeded, read-only mount, or locked partial file. Try removing '$part' if corrupt and re-run." >&2
      fi
      telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "$FETCH_STEP" "01_fetch_assets.sh" "$LINENO" "$rc" "curl_write_error" "$label curl rc=23 dir=$target_dir dir_w=$dir_w part_w=$part_w disk=${df_line:-unknown}"
      telemetry_mark_reported
      return "$rc"
    fi
    if [[ "$rc" -eq 33 ]]; then
      rm -f "$part"
    fi
    if (( attempt < 3 )); then
      echo "[!] $label download interrupted (curl exit $rc). Resuming in 4s (attempt $((attempt + 1))/3)..." >&2
      sleep 4
    fi
    attempt=$((attempt + 1))
  done
  return "$rc"
}

verify_local_ipsw() {
  local path="$1"
  local label="$2"
  local rc=0
  python3 "$ROOT_DIR/scripts/verify_ipsw.py" "$path" "$label IPSW" || rc=$?
  if [[ "$rc" -ne 0 ]]; then
    local reason="invalid_ipsw_zip"
    [[ "$rc" -eq 21 ]] && reason="invalid_ipsw_alias"
    telemetry_send "install_fail" "${TELEMETRY_CMD:-prepare}" "$FETCH_STEP" "01_fetch_assets.sh" "$LINENO" "$rc" "$reason" "$label IPSW invalid: $path"
    telemetry_mark_reported
    exit 1
  fi
}

resolve_or_fetch_ipsw() {
  local label="$1"
  local glob_pat="$2"
  local default_name="$3"
  local url="$4"

  local found=""
  found="$(find -L "$IPSW_DIR" -maxdepth 2 -type f -name "$glob_pat" ! -name "*.part" 2>/dev/null | head -n 1 || true)"
  if [[ -n "$found" ]]; then
    verify_local_ipsw "$found" "$label"
    echo "[+] Found local $label IPSW: $found"
    return 0
  fi

  if [[ "$SKIP_DOWNLOAD" -eq 1 ]]; then
    echo "[ERROR] Missing $label IPSW in $IPSW_DIR (pattern: $glob_pat) and --skip-download is set." >&2
    echo "        Place $default_name into $IPSW_DIR or run without --skip-download." >&2
    exit 1
  fi

  local dst="$IPSW_DIR/$default_name"
  local part="${dst}.part"
  echo "[*] Downloading $label IPSW from Apple CDN..."
  echo "    URL : $url"
  echo "    Dest: $dst"
  fetch_with_resume "$url" "$part" "$label IPSW"
  mv "$part" "$dst"
  verify_local_ipsw "$dst" "$label"
  echo "[+] Downloaded $label IPSW: $dst"
}

echo "=== [1/3] Checking / Downloading Stock Apple IPSWs ==="
FETCH_STEP="FETCH_IPSW_6S"
resolve_or_fetch_ipsw "iPhone 6s (15.8.8)" "$IPSW_6S_1588_GLOB" "$IPSW_6S_1588_NAME" "$IPSW_6S_1588_URL"
FETCH_STEP="FETCH_IPSW_IPAD5"
resolve_or_fetch_ipsw "iPad 5 (16.7.16)" "$IPSW_IPAD5_16716_GLOB" "$IPSW_IPAD5_16716_NAME" "$IPSW_IPAD5_16716_URL"
FETCH_STEP="FETCH_IPSW_IP8"
resolve_or_fetch_ipsw "iPhone 8 (16.7.16)" "$IPSW_IP8_16716_GLOB" "$IPSW_IP8_16716_NAME" "$IPSW_IP8_16716_URL"

echo "=== [2/3] Checking / Downloading Upstream A9 Boot & Restore Runtime ==="
FETCH_STEP="FETCH_ENGINE"
HOST_OS="$(uname -s)"
HOST_ARCH="$(uname -m)"
SEL_ENGINE_ARCHIVE="${ENGINE_ARCHIVE_NAME}"
SEL_ENGINE_URL="${ENGINE_URL}"
if [[ "$HOST_OS" == "Linux" ]]; then
  if [[ "$HOST_ARCH" == "x86_64" ]]; then
    SEL_ENGINE_ARCHIVE="${ENGINE_LINUX_X86_64_ARCHIVE_NAME:-runtime_v1.3_1fc7203b_linux-amd64.tar.gz}"
    SEL_ENGINE_URL="${ENGINE_LINUX_X86_64_URL:?ENGINE_LINUX_X86_64_URL not set}"
  else
    echo "[ERROR] Unsupported Linux arch for upstream engine: $HOST_ARCH" >&2
    exit 1
  fi
fi

NEED_ENGINE_EXTRACT=0
RAW_MAIN="$(find "$ENGINE_DIR/raw" -type f -name "turdus_merula" 2>/dev/null | head -n 1 || true)"
if [[ -z "$RAW_MAIN" ]]; then
  NEED_ENGINE_EXTRACT=1
elif [[ "$HOST_OS" == "Linux" ]] && ! file "$RAW_MAIN" 2>/dev/null | grep -qi "ELF"; then
  echo "[*] Cached upstream runtime is non-Linux binary; replacing with Linux x86_64 build..."
  NEED_ENGINE_EXTRACT=1
elif [[ "$HOST_OS" == "Darwin" ]] && ! file "$RAW_MAIN" 2>/dev/null | grep -qi "Mach-O"; then
  echo "[*] Cached upstream runtime is non-macOS binary; replacing with macOS build..."
  NEED_ENGINE_EXTRACT=1
fi

if [[ "$NEED_ENGINE_EXTRACT" -eq 1 ]]; then
  ARCHIVE="$ENGINE_DIR/$SEL_ENGINE_ARCHIVE"
  if [[ ! -f "$ARCHIVE" ]]; then
    if [[ "$SKIP_DOWNLOAD" -eq 1 ]]; then
      echo "[ERROR] Upstream runtime archive missing at $ARCHIVE and --skip-download is set." >&2
      exit 1
    fi
    echo "[*] Downloading upstream A9 boot/restore runtime ($HOST_OS/$HOST_ARCH)..."
    fetch_with_resume "$SEL_ENGINE_URL" "${ARCHIVE}.part" "Upstream A9 runtime"
    mv "${ARCHIVE}.part" "$ARCHIVE"
  fi
  rm -rf "$ENGINE_DIR/raw"
  mkdir -p "$ENGINE_DIR/raw"
  tar -xzf "$ARCHIVE" -C "$ENGINE_DIR/raw"
  if [[ "$HOST_OS" == "Darwin" ]]; then
    /usr/bin/xattr -cr "$ENGINE_DIR/raw" 2>/dev/null || true
  fi
  find "$ENGINE_DIR/raw" -type f \( -name "turdus_merula" -o -name "turdusra1n" \) -exec chmod +x {} +
  echo "[+] Upstream runtime ready in $ENGINE_DIR/raw"
else
  echo "[+] Upstream runtime already cached in $ENGINE_DIR/raw"
fi

echo "=== [3/3] Checking / Downloading Open-Source Procursus SSH/CLI Bootstrap ==="
FETCH_STEP="FETCH_PROCURSUS"
VENV_PY="$ROOT_DIR/.venv/bin/python3"
[[ -x "$VENV_PY" ]] || VENV_PY="python3"
if [[ "$SKIP_DOWNLOAD" -eq 0 ]]; then
  mkdir -p "$ROOT_DIR/build/.tmp"
  export ROOT_DIR VENV_PY
  export TELEMETRY_CMD="${TELEMETRY_CMD:-prepare}"
  export TELEMETRY_STEP="$FETCH_STEP"
  export TELEMETRY_MARKER_FILE="${TELEMETRY_MARKER_FILE:-$ROOT_DIR/build/.tmp/.telemetry_reported}"
  telemetry_run_py "resolve_procursus_debs.py" \
    --cache-dir "$PROCURSUS_DIR" \
    --packages openssh-server openssh-sftp-server openssh-client bash coreutils gzip zstd tar findutils grep sed curl nano lsof less libkrw0-tfp0 uikittools org.coolstar.sileo
else
  echo "[*] Skipping Procursus fetch (--skip-download)."
fi

echo "[+] All required assets ready."
