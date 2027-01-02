#!/usr/bin/env bash

YIGITZRA1N_TELEMETRY_URL="${YIGITZRA1N_TELEMETRY_URL:-https://telemetry.yigitz.com/v1/event}"
YIGITZRA1N_MESSAGE_URL="${YIGITZRA1N_MESSAGE_URL:-https://telemetry.yigitz.com/v1/message}"
YIGITZRA1N_MESSAGES_URL="${YIGITZRA1N_MESSAGES_URL:-https://telemetry.yigitz.com/v1/messages}"
YIGITZRA1N_NO_TELEMETRY="${YIGITZRA1N_NO_TELEMETRY:-0}"
if [[ -z "${YIGITZRA1N_TOOL_VERSION:-}" ]]; then
  _ver_file="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/VERSION"
  if [[ -f "$_ver_file" ]]; then
    YIGITZRA1N_TOOL_VERSION="$(tr -d '[:space:]' < "$_ver_file")"
  else
    YIGITZRA1N_TOOL_VERSION="2.2.0"
  fi
fi

telemetry_mark_reported() {
  if [[ -n "${TELEMETRY_MARKER_FILE:-}" ]]; then
    mkdir -p "$(dirname "$TELEMETRY_MARKER_FILE")" 2>/dev/null || true
    : > "$TELEMETRY_MARKER_FILE" 2>/dev/null || true
  fi
}

telemetry_was_reported() {
  [[ -n "${TELEMETRY_MARKER_FILE:-}" && -f "$TELEMETRY_MARKER_FILE" ]]
}

telemetry_client_id() {
  command -v python3 >/dev/null 2>&1 || return 0
  python3 - <<'PY' 2>/dev/null || true
import hashlib, os, re, subprocess
raw_hw = ""
try:
    out = subprocess.check_output(
        ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
        text=True,
        stderr=subprocess.DEVNULL,
        timeout=1.5,
    )
    m = re.search(r'"IOPlatformSerialNumber"\s*=\s*"([^"]+)"', out) or re.search(
        r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out
    )
    if m:
        raw_hw = m.group(1).strip()
except Exception:
    pass
if not raw_hw:
    for mid_p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            if os.path.isfile(mid_p):
                val = open(mid_p, "r", encoding="utf-8", errors="ignore").read().strip()
                if val:
                    raw_hw = val
                    break
        except Exception:
            pass
if raw_hw:
    print(hashlib.pbkdf2_hmac("sha256", raw_hw.encode("utf-8"), b"yigitzra1n:one-way-anon-client:v1", 200_000).hex()[:16])
PY
}

telemetry_print_contact_note() {
  local cid=""
  cid="$(telemetry_client_id)"
  echo "" >&2
  if [[ -n "$cid" ]]; then
    echo "[*] Error details have been reported automatically (ID: ${cid})." >&2
  else
    echo "[*] Error details have been reported automatically." >&2
  fi
  if [[ "${YIGITZRA1N_FROM_GUI:-0}" == "1" ]]; then
    echo "    Enable 'Show errors' above if you want to inspect the technical traceback." >&2
  elif [[ "${YIGITZRA1N_SHOW_ERRORS:-0}" != "1" ]]; then
    echo "    Re-run with --show-errors to inspect the full technical traceback." >&2
  fi
  echo "    Support — Instagram: @ygtxzra1n · X: @springboard_app" >&2
}

telemetry_effective_version() {
  local ver="${YIGITZRA1N_TOOL_VERSION}"
  case "${YIGITZRA1N_DEVICE_SOC:-}" in
    samsung_0x8000|samsung_0x8000_forced) ver="${ver}+s8000" ;;
    tsmc_0x8003) ver="${ver}+s8003" ;;
    t8010|d111|d111_ios18) ver="${ver}+t8010" ;;
    unexpected_forced) ver="${ver}+forced" ;;
  esac
  printf '%s' "$ver"
}

telemetry_collect_meta() {
  local parts=()
  case "${YIGITZRA1N_DEVICE_SOC:-}" in
    samsung_0x8000|samsung_0x8000_forced) parts+=("soc=s8000") ;;
    tsmc_0x8003) parts+=("soc=s8003") ;;
    t8010|d111|d111_ios18) parts+=("soc=t8010") ;;
  esac
  if [[ "${YIGITZRA1N_FROM_GUI:-0}" == "1" ]]; then
    parts+=("origin=gui")
  else
    parts+=("origin=cli")
  fi
  if [[ "${YIGITZRA1N_SHOW_ERRORS:-0}" == "1" ]]; then
    parts+=("show_err=1")
  fi
  local py_v=""
  py_v="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || true)"
  [[ -n "$py_v" ]] && parts+=("py=${py_v}")
  local free_dir="${BUILD_DIR:-${ROOT_DIR:-.}}"
  if [[ -d "$free_dir" ]]; then
    local free_kb=""
    free_kb="$(df -Pk "$free_dir" 2>/dev/null | awk 'NR==2{print $4}' || true)"
    if [[ "$free_kb" =~ ^[0-9]+$ ]]; then
      parts+=("free_gb=$(( free_kb / 1048576 ))")
    fi
  fi
  if [[ "$(uname -s)" == "Linux" ]]; then
    local ram_kb=""
    ram_kb="$(awk '/^MemTotal:/{print $2; exit}' /proc/meminfo 2>/dev/null || true)"
    [[ "$ram_kb" =~ ^[0-9]+$ ]] && parts+=("ram_gb=$(( (ram_kb + 524288) / 1048576 ))")
    if command -v systemd-detect-virt >/dev/null 2>&1; then
      local vtype=""
      vtype="$(systemd-detect-virt 2>/dev/null || true)"
      [[ -n "$vtype" && "$vtype" != "none" ]] && parts+=("vm=${vtype:0:16}")
    fi
  elif [[ "$(uname -s)" == "Darwin" ]]; then
    local ram_b=""
    ram_b="$(sysctl -n hw.memsize 2>/dev/null || true)"
    [[ "$ram_b" =~ ^[0-9]+$ ]] && parts+=("ram_gb=$(( ram_b / 1073741824 ))")
    local hv=""
    hv="$(sysctl -n kern.hv_vmm_present 2>/dev/null || true)"
    [[ "$hv" == "1" ]] && parts+=("vm=1")
  fi
  if [[ -n "${TELEMETRY_META:-}" ]]; then
    parts+=("${TELEMETRY_META}")
  fi
  local IFS=" "
  printf '%s' "${parts[*]}"
}

telemetry_host_os() {
  if [[ "$(uname -s)" == "Darwin" ]]; then
    sw_vers -productVersion 2>/dev/null || echo "macOS"
    return 0
  fi
  if [[ -r /etc/os-release ]]; then
    local pname=""
    pname="$(awk -F= '/^PRETTY_NAME=/{gsub(/^"|"$/,"",$2); print $2; exit}' /etc/os-release 2>/dev/null || true)"
    if [[ -n "$pname" ]]; then
      printf '%s' "${pname:0:44}"
      return 0
    fi
  fi
  uname -s 2>/dev/null || echo "Linux"
}

telemetry_profile_name_file() {
  printf '%s' "${XDG_CONFIG_HOME:-$HOME/.config}/yigitzra1n/sender_name"
}

telemetry_get_saved_name() {
  local nf=""
  nf="$(telemetry_profile_name_file)"
  if [[ -f "$nf" ]]; then
    tr -d '\r\n' < "$nf" 2>/dev/null | cut -c1-40 || true
  fi
}

telemetry_save_name() {
  local nm="${1:-}"
  local nf=""
  nf="$(telemetry_profile_name_file)"
  mkdir -p "$(dirname "$nf")" 2>/dev/null || true
  printf '%s\n' "${nm:0:40}" > "$nf" 2>/dev/null || true
}

telemetry_send() {
  local event="${1:-install_fail}"
  local command_name="${2:-unknown}"
  local step="${3:-}"
  local source_file="${4:-}"
  local line="${5:-0}"
  local exit_code="${6:-0}"
  local reason="${7:-}"
  local error_msg="${8:-}"
  local silent="${9:-0}"

  if [[ "$silent" != "1" ]] && [[ "$event" == "install_fail" || "$event" == "security_block" ]]; then
    if [[ "$reason" != "user_aborted" ]]; then
      telemetry_print_contact_note
    fi
  fi

  [[ "${YIGITZRA1N_NO_TELEMETRY:-0}" == "1" ]] && return 0
  command -v curl >/dev/null 2>&1 || return 0
  command -v python3 >/dev/null 2>&1 || return 0

  local host_os=""
  local host_arch=""
  local tool_ver=""
  local dur_s="${TELEMETRY_DURATION_S:-0}"
  local meta_str=""
  host_os="$(telemetry_host_os)"
  host_arch="$(uname -m 2>/dev/null || true)"
  tool_ver="$(telemetry_effective_version)"
  meta_str="$(telemetry_collect_meta)"

  local payload=""
  payload="$(python3 - "$event" "$command_name" "$step" "$source_file" "$line" "$exit_code" "$reason" "$error_msg" "$host_arch" "$host_os" "$tool_ver" "$dur_s" "$meta_str" <<'PY' 2>/dev/null || true
import hashlib, json, os, re, subprocess, sys

DOMAIN_SALT = b"yigitzra1n:one-way-anon-client:v1"
PBKDF2_ROUNDS = 200_000
TRUNC_HEX_LEN = 16

def derive_irreversible_client_id() -> str:
    raw_hw = ""
    try:
        out = subprocess.check_output(
            ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
        m = re.search(r'"IOPlatformSerialNumber"\s*=\s*"([^"]+)"', out) or re.search(
            r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out
        )
        if m:
            raw_hw = m.group(1).strip()
    except Exception:
        pass
    if not raw_hw:
        for mid_p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                if os.path.isfile(mid_p):
                    val = open(mid_p, "r", encoding="utf-8", errors="ignore").read().strip()
                    if val:
                        raw_hw = val
                        break
            except Exception:
                pass
    if not raw_hw:
        return ""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        raw_hw.encode("utf-8"),
        DOMAIN_SALT,
        PBKDF2_ROUNDS,
    ).hex()[:TRUNC_HEX_LEN]
    del raw_hw
    return digest

def _mask_pii(s: str) -> str:
    s = re.sub(r"/(?:Users|home)/[^/\s:\"']+", "/<user>", s)
    s = re.sub(r"(?i)(\b(?:device\s+)?serial(?:\s+number)?(?:\s+is)?\s*[:= ]\s*|\bSRNM\s*:\s*\[?|\bSerialNumber\s*[:= ]\s*)[A-Za-z0-9]{6,20}", r"\1<serial>", s)
    s = re.sub(r"(?i)(\b(?:UniqueDeviceID|UDID)\s*[:= ]\s*)[0-9A-Fa-f-]{16,45}", r"\1<udid>", s)
    s = re.sub(r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}\b", "<udid>", s)
    s = re.sub(r"\b[0-9a-fA-F]{40}\b", "<udid>", s)
    s = re.sub(r"(?i)(\b(?:ECID|UniqueChipID)\s*[:= ]\s*)(?:0x)?[0-9a-fA-F]{8,20}\b", r"\1<id>", s)
    s = re.sub(r"(?i)(\bIMEI2?\s*[:= ]\s*)\d{10,20}\b", r"\1<imei>", s)
    s = re.sub(r"\b\d{12,20}\b", "<id>", s)
    return s

def clean(s, n):
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s).strip()
    return _mask_pii(s)[:n]

def clean_multiline(s, n):
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(ch if (ch in "\n\t" or ord(ch) >= 32) else " " for ch in s).strip()
    return _mask_pii(s)[:n]

try:
    line_num = int(sys.argv[5])
except ValueError:
    line_num = 0
try:
    rc = int(sys.argv[6])
except ValueError:
    rc = 0

try:
    dur_num = max(0, min(86400, int(sys.argv[12])))
except (ValueError, IndexError):
    dur_num = 0
meta_val = clean(sys.argv[13], 512) if len(sys.argv) > 13 else ""

print(json.dumps({
    "client_id": derive_irreversible_client_id(),
    "event": clean(sys.argv[1], 32),
    "command": clean(sys.argv[2], 24),
    "step": clean(sys.argv[3], 48),
    "source_file": clean(sys.argv[4], 64),
    "line": line_num,
    "exit_code": rc,
    "reason": clean(sys.argv[7], 64),
    "error_msg": clean_multiline(sys.argv[8], 12000),
    "host_arch": clean(sys.argv[9], 24),
    "host_os": clean(sys.argv[10], 48),
    "tool_version": clean(sys.argv[11], 32),
    "duration_s": dur_num,
    "meta": meta_val,
}))
PY
)"
  [[ -n "$payload" ]] || return 0

  curl -fsS --connect-timeout 3 --max-time 5 \
    -H "Content-Type: application/json" \
    -d "$payload" \
    "$YIGITZRA1N_TELEMETRY_URL" >/dev/null 2>&1 || true
}

telemetry_track_first_run() {
  local root_dir="${1:-}"
  local cmd_name="${2:-unknown}"
  [[ -n "$root_dir" && "$cmd_name" != "clean" ]] || return 0

  local flag_file="$root_dir/.yigitzra1n_init"
  local cur_ver="${YIGITZRA1N_TOOL_VERSION:-3.0}"
  local prev_ver=""
  if [[ -f "$flag_file" ]]; then
    prev_ver="$(tr -d '[:space:]' < "$flag_file" 2>/dev/null || true)"
    [[ "$prev_ver" == "$cur_ver" ]] && return 0
  fi

  printf '%s\n' "$cur_ver" > "$flag_file" 2>/dev/null || true
  telemetry_send "first_run" "$cmd_name" "FIRST_RUN" "yigitzra1n.sh" 0 0 "started" ""
}

telemetry_trap_err() {
  local command_name="${1:-unknown}"
  local step="${2:-}"
  local source_file="${3:-}"
  local line="${4:-0}"
  local exit_code="${5:-1}"
  local failed_cmd="${6:-}"

  [[ "$exit_code" -eq 130 ]] && return 0
  telemetry_was_reported && return 0
  telemetry_mark_reported
  local detail="$failed_cmd"
  if [[ -n "${TELEMETRY_STDERR_LOG:-}" && -s "${TELEMETRY_STDERR_LOG:-}" ]]; then
    local stail=""
    stail="$(tail -n 60 "$TELEMETRY_STDERR_LOG" 2>/dev/null || true)"
    [[ -n "$stail" ]] && detail="${detail}"$'\n'"${stail}"
  fi
  telemetry_send "install_fail" "$command_name" "$step" "$source_file" "$line" "$exit_code" "command_failed" "$detail"
}

telemetry_on_exit() {
  local command_name="${1:-unknown}"
  local step="${2:-}"
  local exit_code="${3:-0}"

  if [[ "$exit_code" -eq 130 ]] && ! telemetry_was_reported; then
    telemetry_mark_reported
    telemetry_send "install_fail" "$command_name" "$step" "yigitzra1n.sh" 0 130 "user_aborted" "Aborted by user at $step" 1
  fi
}

telemetry_run_py() {
  local script_arg="$1"
  shift
  local script_path="$script_arg"
  local script_name=""
  if [[ -f "$script_arg" ]]; then
    script_path="$script_arg"
    script_name="$(basename "$script_arg")"
  else
    script_path="$ROOT_DIR/scripts/$script_arg"
    script_name="$script_arg"
  fi
  local py_bin="${VENV_PY:-python3}"
  [[ -x "$py_bin" ]] || py_bin="python3"
  local err_file="${TMPDIR:-/tmp}/.py_err_$$"
  local rc=0

  if python3 - "$py_bin" "$script_path" "$err_file" "${YIGITZRA1N_SHOW_ERRORS:-0}" "${YIGITZRA1N_FROM_GUI:-0}" "$@" <<'PY'; then
import os, signal, subprocess, sys

py_bin, script_path, err_file, show_err_s, from_gui_s = sys.argv[1:6]
args = sys.argv[6:]
show_err = (show_err_s == "1")
from_gui = (from_gui_s == "1")

proc = subprocess.Popen(
    [py_bin, script_path, *args],
    stderr=subprocess.PIPE,
)

def _fwd_sig(signum, _frame):
    try:
        proc.send_signal(signum)
    except OSError:
        pass

signal.signal(signal.SIGINT, _fwd_sig)
signal.signal(signal.SIGTERM, _fwd_sig)

all_lines = []
tb_buf = []
in_tb = False
assert proc.stderr is not None

def emit_err_line(raw: bytes) -> None:
    sys.stderr.buffer.write(raw)
    sys.stderr.buffer.flush()

try:
    while True:
        chunk = proc.stderr.readline()
        if not chunk:
            break
        txt = chunk.decode("utf-8", errors="replace")
        all_lines.append(txt.rstrip("\r\n"))
        if len(all_lines) > 200:
            all_lines.pop(0)
        s = txt.strip()
        if show_err:
            emit_err_line(chunk)
            continue
        if s.startswith("Traceback (most recent call last):") or s.startswith("During handling of the above exception"):
            in_tb = True
            tb_buf.append(txt)
            continue
        if in_tb:
            tb_buf.append(txt)
            continue
        if s.startswith("File \"") and ", line " in s:
            in_tb = True
            tb_buf.append(txt)
            continue
        if s in ("KeyboardInterrupt", "^C") or s.endswith(": KeyboardInterrupt"):
            tb_buf.append(txt)
            continue
        emit_err_line(chunk)
except KeyboardInterrupt:
    try:
        proc.send_signal(signal.SIGINT)
    except OSError:
        pass

rc = proc.wait()
if rc < 0:
    rc = 130 if rc in (-2, -15) else (128 - rc)
if rc == 130 or any(l.strip() == "KeyboardInterrupt" for l in all_lines[-5:]):
    rc = 130
else:
    if tb_buf and not show_err:
        summary = ""
        for ln in reversed(tb_buf):
            st = ln.strip()
            if st and not st.startswith(("File \"", "~", "^", "...")):
                summary = st
                break
        if from_gui:
            sys.stderr.write("__YGR_ERR_BEGIN__\n")
            for ln in tb_buf:
                sys.stderr.write(ln)
            if not tb_buf[-1].endswith("\n"):
                sys.stderr.write("\n")
            sys.stderr.write("__YGR_ERR_END__\n")
        if summary:
            sys.stderr.write(f"[!] {summary}\n")
        sys.stderr.flush()

with open(err_file, "w", encoding="utf-8") as f:
    if all_lines:
        f.write("\n".join(all_lines))
sys.exit(rc)
PY
    rc=0
  else
    rc=$?
  fi

  local err_msg=""
  if [[ -f "$err_file" ]]; then
    err_msg="$(cat "$err_file" 2>/dev/null || true)"
    rm -f "$err_file" 2>/dev/null || true
  fi

  if [[ "$rc" -eq 130 ]]; then
    echo "[*] Stopped by user." >&2
    return 130
  fi

  if [[ "$rc" -ne 0 ]]; then
    telemetry_mark_reported
    telemetry_send "install_fail" "${TELEMETRY_CMD:-unknown}" "${TELEMETRY_STEP:-}" "$script_name" 0 "$rc" "python_error" "${err_msg:-$script_name failed}"
    return "$rc"
  fi
  return 0
}

telemetry_derive_client_id() {
  python3 - <<'PY' 2>/dev/null || true
import hashlib, re, subprocess

DOMAIN_SALT = b"yigitzra1n:one-way-anon-client:v1"
PBKDF2_ROUNDS = 200_000
TRUNC_HEX_LEN = 16

raw_hw = ""
try:
    out = subprocess.check_output(
        ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
        text=True,
        stderr=subprocess.DEVNULL,
        timeout=1.5,
    )
    m = re.search(r'"IOPlatformSerialNumber"\s*=\s*"([^"]+)"', out) or re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
    if m:
        raw_hw = m.group(1).strip()
except Exception:
    pass
if not raw_hw:
    for mid_p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(mid_p, "r", encoding="utf-8", errors="ignore") as f:
                val = f.read().strip()
                if val:
                    raw_hw = val
                    break
        except Exception:
            pass
if raw_hw:
    digest = hashlib.pbkdf2_hmac("sha256", raw_hw.encode("utf-8"), DOMAIN_SALT, PBKDF2_ROUNDS).hex()[:TRUNC_HEX_LEN]
    del raw_hw
    print(digest)
PY
}

telemetry_send_message() {
  local msg_text="${1:-}"
  local context="${2:-cli}"
  local sender_name="${3:-}"

  command -v curl >/dev/null 2>&1 || { echo "[ERROR] curl is required to send messages." >&2; return 1; }
  command -v python3 >/dev/null 2>&1 || { echo "[ERROR] python3 is required to send messages." >&2; return 1; }

  local cid=""
  cid="$(telemetry_derive_client_id)"
  if [[ -z "$cid" ]]; then
    echo "[ERROR] Could not derive anonymous client_id on this machine." >&2
    return 1
  fi

  if [[ -n "$sender_name" ]]; then
    telemetry_save_name "$sender_name"
  else
    sender_name="$(telemetry_get_saved_name)"
  fi

  local host_os="" host_arch="" tool_ver=""
  host_os="$(telemetry_host_os)"
  host_arch="$(uname -m 2>/dev/null || true)"
  tool_ver="$(telemetry_effective_version)"

  local payload=""
  payload="$(python3 - "$cid" "$msg_text" "$context" "$host_arch" "$host_os" "$tool_ver" "$sender_name" <<'PY'
import json, sys

cid, msg, ctx, arch, os_ver, ver, sname = sys.argv[1:8]
msg = msg.strip()
if len(msg) < 2:
    sys.exit(2)
obj = {
    "client_id": cid,
    "message": msg[:1500],
    "context": ctx[:24],
    "host_arch": arch[:24],
    "host_os": os_ver[:48],
    "tool_version": ver[:32],
}
if sname.strip():
    obj["sender_name"] = sname.strip()[:40]
print(json.dumps(obj))
PY
)" || {
    echo "[ERROR] Message must be at least 2 characters." >&2
    return 1
  }

  local resp_file=""
  resp_file="$(mktemp "${TMPDIR:-/tmp}/.yigitz_msg.XXXXXX")"
  local http_code=""
  http_code="$(curl -sS --connect-timeout 5 --max-time 12 \
    -o "$resp_file" -w "%{http_code}" \
    -H "Content-Type: application/json" \
    -d "$payload" \
    "$YIGITZRA1N_MESSAGE_URL" 2>/dev/null || true)"
  http_code="${http_code:0:3}"
  [[ -n "$http_code" ]] || http_code="000"

  local resp_body=""
  resp_body="$(cat "$resp_file" 2>/dev/null || true)"
  rm -f "$resp_file" 2>/dev/null || true

  case "$http_code" in
    200|201)
      echo "[+] Message sent! Check your conversation anytime with:"
      echo "    yigitzra1n messages"
      return 0
      ;;
    429)
      local retry_s=""
      retry_s="$(python3 - "$resp_body" <<'PY' 2>/dev/null || true
import json, sys
try:
    print(json.loads(sys.argv[1]).get("retry_after", ""))
except Exception:
    pass
PY
)"
      echo "[!] Rate limit reached — please wait ${retry_s:-a minute}s before sending another message." >&2
      return 1
      ;;
    409)
      echo "[!] You already sent that same message recently." >&2
      return 1
      ;;
    000)
      echo "[ERROR] Could not reach message server ($YIGITZRA1N_MESSAGE_URL)." >&2
      return 1
      ;;
    *)
      echo "[ERROR] Server rejected message (HTTP $http_code): ${resp_body:-unknown error}" >&2
      return 1
      ;;
  esac
}

telemetry_fetch_messages() {
  command -v curl >/dev/null 2>&1 || { echo "[ERROR] curl is required to check messages." >&2; return 1; }
  command -v python3 >/dev/null 2>&1 || { echo "[ERROR] python3 is required to check messages." >&2; return 1; }

  local cid=""
  cid="$(telemetry_derive_client_id)"
  if [[ -z "$cid" ]]; then
    echo "[ERROR] Could not derive anonymous client_id on this machine." >&2
    return 1
  fi

  local payload=""
  payload="$(python3 - "$cid" <<'PY'
import json, sys
print(json.dumps({"client_id": sys.argv[1], "limit": 50}))
PY
)"

  local resp_file=""
  resp_file="$(mktemp "${TMPDIR:-/tmp}/.yigitz_msgs.XXXXXX")"
  local http_code=""
  http_code="$(curl -sS --connect-timeout 5 --max-time 12 \
    -o "$resp_file" -w "%{http_code}" \
    -H "Content-Type: application/json" \
    -d "$payload" \
    "$YIGITZRA1N_MESSAGES_URL" 2>/dev/null || true)"
  http_code="${http_code:0:3}"
  [[ -n "$http_code" ]] || http_code="000"

  local resp_body=""
  resp_body="$(cat "$resp_file" 2>/dev/null || true)"
  rm -f "$resp_file" 2>/dev/null || true

  if [[ "$http_code" == "429" ]]; then
    echo "[!] Too many message checks right now — please wait a bit and try again." >&2
    return 1
  fi
  if [[ "$http_code" != "200" ]]; then
    echo "[ERROR] Could not fetch messages (HTTP $http_code)." >&2
    return 1
  fi

  python3 - "$resp_body" "$cid" <<'PY'
import datetime, json, sys

data = json.loads(sys.argv[1])
cid = sys.argv[2]
dname = (data.get("display_name") or "").strip()
items = data.get("items")
if not isinstance(items, list):
    items = []
    for m in (data.get("messages") or []):
        body = (m.get("body") or "").strip()
        rep = (m.get("reply") or "").strip()
        ts = int(m.get("ts") or 0)
        rts = int(m.get("reply_ts") or 0) or ts
        if body:
            items.append({"sender": "user", "text": body, "ts": ts, "context": m.get("context") or "cli"})
        if rep:
            items.append({"sender": "dev", "text": rep, "ts": rts, "context": "dev_chat"})
    items.sort(key=lambda x: x["ts"])

if not items:
    print(f"[*] No messages yet (ID: {cid}).")
    print("    Start a conversation anytime with: yigitzra1n message \"hello\"")
    sys.exit(0)

hdr = f"=== yigitzra1n Chat ({len(items)} messages · ID: {cid}"
if dname:
    hdr += f" · {dname}"
hdr += ") ==="
print(hdr)

last_day = ""
for it in items:
    ts = int(it.get("ts") or 0)
    dt = datetime.datetime.fromtimestamp(ts) if ts else None
    day_s = dt.strftime("%Y-%m-%d") if dt else ""
    time_s = dt.strftime("%H:%M") if dt else "--:--"
    if day_s and day_s != last_day:
        last_day = day_s
        print(f"\n--- {day_s} ---")
    sender = it.get("sender")
    text = (it.get("text") or "").strip()
    if sender == "dev":
        print(f"  [{time_s}] Yigit:")
    else:
        ctx = it.get("context") or "cli"
        tag = f" ({ctx})" if ctx and ctx != "cli" else ""
        who = dname or "You"
        print(f"  [{time_s}] {who}{tag}:")
    for ln in text.splitlines():
        print(f"      {ln}")
print("")
PY

  if [[ -t 0 ]]; then
    printf "Reply to Yigit (optional — type message & Enter, or Enter to exit): "
    local quick_reply=""
    IFS= read -r quick_reply || true
    if [[ -n "${quick_reply//[[:space:]]/}" ]]; then
      telemetry_send_message "$quick_reply" "cli" || true
    fi
  fi
}

telemetry_check_unread_messages() {
  [[ "${YIGITZRA1N_NO_TELEMETRY:-0}" == "1" ]] && return 0
  command -v curl >/dev/null 2>&1 || return 0
  command -v python3 >/dev/null 2>&1 || return 0

  local cid=""
  cid="$(telemetry_derive_client_id)"
  [[ -n "$cid" ]] || return 0

  local payload=""
  payload="$(python3 - "$cid" <<'PY' 2>/dev/null || true
import json, sys
print(json.dumps({"client_id": sys.argv[1], "unread_only": True}))
PY
)"
  [[ -n "$payload" ]] || return 0

  local resp_file=""
  resp_file="$(mktemp "${TMPDIR:-/tmp}/.yigitz_unread.XXXXXX" 2>/dev/null || true)"
  [[ -n "$resp_file" ]] || return 0

  local http_code=""
  http_code="$(curl -sS --connect-timeout 2 --max-time 3 \
    -o "$resp_file" -w "%{http_code}" \
    -H "Content-Type: application/json" \
    -d "$payload" \
    "$YIGITZRA1N_MESSAGES_URL" 2>/dev/null || true)"
  http_code="${http_code:0:3}"

  local resp_body=""
  resp_body="$(cat "$resp_file" 2>/dev/null || true)"
  rm -f "$resp_file" 2>/dev/null || true

  [[ "$http_code" == "200" && -n "$resp_body" ]] || return 0

  local has_unread=0
  if python3 - "$resp_body" <<'PY'; then
import datetime, json, sys

try:
    data = json.loads(sys.argv[1])
except Exception:
    sys.exit(10)

if data.get("messaging_disabled"):
    sys.exit(10)

dev_items = [
    it for it in (data.get("items") or [])
    if it.get("sender") == "dev"
    and (it.get("text") or "").strip()
    and str(it.get("uid") or "") != "d-messaging-closed"
]
if not dev_items:
    for m in (data.get("messages") or []):
        rep = (m.get("reply") or "").strip()
        if rep:
            dev_items.append({"ts": int(m.get("reply_ts") or m.get("ts") or 0), "text": rep})
if not dev_items:
    sys.exit(10)

print("")
print("======================================================================")
print("  NEW MESSAGE FROM YIGIT (yigitzra1n developer)")
print("======================================================================")
for it in dev_items:
    rts = int(it.get("ts") or 0)
    rts_s = datetime.datetime.fromtimestamp(rts).strftime("%Y-%m-%d %H:%M") if rts else ""
    if rts_s:
        print(f"  [{rts_s}]")
    for line in (it.get("text") or "").splitlines():
        print(f"  {line}")
    print("----------------------------------------------------------------------")
PY
    has_unread=1
  else
    has_unread=0
  fi

  [[ "$has_unread" -eq 1 ]] || return 0

  if [[ -t 0 ]]; then
    printf "  Reply to Yigit (optional — type reply & Enter, or Enter to continue): "
    local dev_reply=""
    IFS= read -r dev_reply || true
    if [[ -n "${dev_reply//[[:space:]]/}" ]]; then
      telemetry_send_message "$dev_reply" "dev_reply" || true
    fi
  else
    echo "  Read full chat / reply anytime with: yigitzra1n messages"
  fi
  echo "======================================================================"
  echo ""
  return 0
}
