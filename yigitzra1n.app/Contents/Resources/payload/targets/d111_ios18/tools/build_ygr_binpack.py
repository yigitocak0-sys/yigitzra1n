#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host

def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

def build_yigitzra1n_boot_jp2(bootlogo_h: str, out_jp2: str, canvas_w: int = 2732, canvas_h: int = 2048) -> None:
    txt = open(bootlogo_h, "r", encoding="utf-8").read()
    m_w = re.search(r"#define\s+BOOTLOGO_W\s+(\d+)u?", txt)
    m_h = re.search(r"#define\s+BOOTLOGO_H\s+(\d+)u?", txt)
    if not m_w or not m_h:
        raise ValueError(f"Could not parse BOOTLOGO_W/H from {bootlogo_h}")
    logo_w, logo_h = int(m_w.group(1)), int(m_h.group(1))
    arr_m = re.search(r"g_bootlogo_rle\s*\[[^\]]*\]\s*=\s*\{([^}]+)\}", txt, re.S)
    if not arr_m:
        raise ValueError(f"Could not parse g_bootlogo_rle array from {bootlogo_h}")
    raw_bytes = [int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]+|\d+", arr_m.group(1))]
    pixels = bytearray(logo_w * logo_h)
    pos = 0
    for i in range(0, len(raw_bytes) - 1, 2):
        cnt, luma = raw_bytes[i], raw_bytes[i + 1]
        end = min(pos + cnt, len(pixels))
        if luma:
            pixels[pos:end] = bytes([luma]) * (end - pos)
        pos = end

    target_w = 960
    target_h = max(1, round(logo_h * (target_w / logo_w)))

    ox = (canvas_w - target_w) // 2
    oy = (canvas_h - target_h) // 2
    scaled = bytearray(target_w * target_h)
    sx_ratio = (logo_w - 1) / max(1, target_w - 1)
    sy_ratio = (logo_h - 1) / max(1, target_h - 1)
    for y in range(target_h):
        fy = y * sy_ratio
        y0 = int(fy)
        y1 = min(logo_h - 1, y0 + 1)
        wy = fy - y0
        row0 = y0 * logo_w
        row1 = y1 * logo_w
        out_row = y * target_w
        for x in range(target_w):
            fx = x * sx_ratio
            x0 = int(fx)
            x1 = min(logo_w - 1, x0 + 1)
            wx = fx - x0
            v00 = pixels[row0 + x0]
            v10 = pixels[row0 + x1]
            v01 = pixels[row1 + x0]
            v11 = pixels[row1 + x1]
            val = (
                v00 * (1.0 - wx) * (1.0 - wy)
                + v10 * wx * (1.0 - wy)
                + v01 * (1.0 - wx) * wy
                + v11 * wx * wy
            )
            scaled[out_row + x] = min(255, max(0, int(round(val))))

    black_scanline = b"\x00" + (b"\x00" * (canvas_w * 3))
    left_pad = b"\x00" * (ox * 3)
    right_pad = b"\x00" * ((canvas_w - ox - target_w) * 3)
    scanlines = bytearray()
    for y in range(canvas_h):
        if oy <= y < oy + target_h:
            ly = y - oy
            row_vals = scaled[ly * target_w : (ly + 1) * target_w]
            rgb_row = bytearray(target_w * 3)
            rgb_row[0::3] = row_vals
            rgb_row[1::3] = row_vals
            rgb_row[2::3] = row_vals
            scanlines += b"\x00" + left_pad + rgb_row + right_pad
        else:
            scanlines += black_scanline

    ihdr = struct.pack(">IIBBBBB", canvas_w, canvas_h, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(scanlines), 6))
        + _png_chunk(b"IEND", b"")
    )
    if not a10_host.IS_MACOS:
        prebuilt_jp2 = os.path.join(a10_host.ASSETS_DIR, "ygr_boot.jp2")
        if os.path.isfile(prebuilt_jp2):
            shutil.copy2(prebuilt_jp2, out_jp2)
            return
    with tempfile.TemporaryDirectory() as td:
        tmp_png = os.path.join(td, "ygr_boot.png")
        with open(tmp_png, "wb") as f:
            f.write(png_bytes)
        if shutil.which("sips"):
            subprocess.check_call(
                ["sips", "-s", "format", "jp2", tmp_png, "--out", out_jp2],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif shutil.which("opj_compress"):
            subprocess.check_call(["opj_compress", "-i", tmp_png, "-o", out_jp2], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            raise RuntimeError("Neither sips, opj_compress, nor assets/ygr_boot.jp2 available to produce boot.jp2")

def build_empty_loader_dmg(out_dmg: str) -> None:
    if os.path.exists(out_dmg):
        os.remove(out_dmg)
    with tempfile.TemporaryDirectory() as td:
        if a10_host.IS_MACOS:
            empty_dir = os.path.join(td, "yigitzra1nApps")
            os.makedirs(empty_dir, exist_ok=True)
            subprocess.check_call([
                "hdiutil", "create",
                "-volname", "yigitzra1nApps",
                "-srcfolder", empty_dir,
                "-size", "2m",
                "-layout", "NONE",
                "-fs", "HFSX",
                "-format", "ULFO",
                "-ov", out_dmg,
            ], stdout=subprocess.DEVNULL)
        else:
            raw = os.path.join(td, "empty.hfsx")
            subprocess.check_call(["dd", "if=/dev/zero", f"of={raw}", "bs=1M", "count=2"], stderr=subprocess.DEVNULL)
            mkfs = a10_host.find_host_bin("mkfs.hfsplus") or "mkfs.hfsplus"
            subprocess.check_call([mkfs, "-s", "-v", "yigitzra1nApps", raw], stdout=subprocess.DEVNULL)
            dmg_bin = a10_host.find_host_bin("dmg")
            if not dmg_bin:
                raise RuntimeError("Missing dmg binary in tools/host_bin/linux-x86_64")
            subprocess.check_call([dmg_bin, "build", raw, out_dmg], env=a10_host.tool_env(), stdout=subprocess.DEVNULL)

def repair_and_verify_hfsx(rw_dmg: str) -> None:
    if a10_host.IS_MACOS:
        attach_out = subprocess.check_output(["hdiutil", "attach", "-nomount", rw_dmg], text=True)
        dev = attach_out.strip().splitlines()[0].split()[0]
        try:
            subprocess.run(["/sbin/fsck_hfs", "-fy", dev], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            chk = subprocess.run(["/sbin/fsck_hfs", "-fn", dev], capture_output=True, text=True)
            if chk.returncode != 0:
                raise RuntimeError(f"fsck_hfs verification failed (rc={chk.returncode}):\n{chk.stdout}\n{chk.stderr}")
        finally:
            subprocess.run(["hdiutil", "detach", dev, "-force"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        fsck = a10_host.find_host_bin("fsck.hfsplus") or "fsck.hfsplus"
        subprocess.run([fsck, "-fy", rw_dmg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        chk = subprocess.run([fsck, "-fn", rw_dmg], capture_output=True, text=True)
        if chk.returncode != 0:
            raise RuntimeError(f"fsck.hfsplus verification failed (rc={chk.returncode}):\n{chk.stdout}\n{chk.stderr}")

TRY_UICACHE_GUARD_LINE = 'if [ -z "$1" ] || [ ! -e "$1" ]; then'


def _patch_try_uicache_script(text: str) -> str:
    """Idempotently guard try_uicache.sh against missing targets and infinite busy loops."""
    lines = text.splitlines(keepends=False)
    out: list[str] = []
    guard_present = TRY_UICACHE_GUARD_LINE in text
    cap_present = "ygr_loop_cap" in text

    guard_block = [
        "# ygr_guard: exit immediately on missing target path (prevents Load Avg 438 spin)",
        TRY_UICACHE_GUARD_LINE,
        "  exit 0",
        "fi",
    ]

    inserted_guard = guard_present
    start_idx = 0
    if lines and lines[0].startswith("#!"):
        out.append(lines[0])
        start_idx = 1
    if not inserted_guard:
        out.extend(guard_block)
        inserted_guard = True

    loop_idx = 0
    pending_loop_var: str | None = None
    in_heredoc_delim: str | None = None
    for line in lines[start_idx:]:
        stripped = line.strip()
        if in_heredoc_delim is not None:
            out.append(line)
            if stripped == in_heredoc_delim:
                in_heredoc_delim = None
            continue
        hd_m = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line)
        if hd_m and not stripped.startswith("#"):
            in_heredoc_delim = hd_m.group(1)

        if not cap_present and not stripped.startswith("#"):
            if pending_loop_var is not None:
                out.append(line)
                if re.match(r"^\s*do(\s|$)", line):
                    indent = re.match(r"^(\s*)", line).group(1) + "  "
                    out.append(f"{indent}{pending_loop_var}=$(({pending_loop_var} + 1)) # ygr_loop_cap")
                    out.append(f'{indent}if [ "${pending_loop_var}" -gt 30 ]; then exit 0; fi')
                    out.append(f"{indent}sleep 1")
                    pending_loop_var = None
                continue
            wl_m = re.match(r"^(\s*)while\b(.*)$", line)
            if wl_m:
                loop_idx += 1
                var_name = f"_ygr_tries_{loop_idx}"
                indent = wl_m.group(1)
                out.append(f"{indent}{var_name}=0")
                out.append(line)
                if re.search(r"(^|[;\s])do(\s|$)", wl_m.group(2)):
                    body_indent = indent + "  "
                    out.append(f"{body_indent}{var_name}=$(({var_name} + 1)) # ygr_loop_cap")
                    out.append(f'{body_indent}if [ "${var_name}" -gt 30 ]; then exit 0; fi')
                    out.append(f"{body_indent}sleep 1")
                else:
                    pending_loop_var = var_name
                continue
        out.append(line)

    return "\n".join(out) + "\n"


def _patch_try_uicache_in_dmg(rw_dmg: str, hfsplus_bin: str, td: str) -> None:
    """Patch usr/libexec/try_uicache.sh inside rw_dmg and fail-closed verify the guard."""
    rel = "usr/libexec/try_uicache.sh"
    tmp_in = os.path.join(td, "try_uicache.sh.orig")
    tmp_out = os.path.join(td, "try_uicache.sh")
    tmp_chk = os.path.join(td, "try_uicache.sh.chk")
    ext = subprocess.run(
        [hfsplus_bin, rw_dmg, "extract", rel, tmp_in],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if ext.returncode != 0 or not os.path.isfile(tmp_in) or os.path.getsize(tmp_in) == 0:
        return
    orig_text = open(tmp_in, "r", encoding="utf-8", errors="replace").read()
    has_while = any(
        re.match(r"^\s*while\b", ln) and not ln.strip().startswith("#")
        for ln in orig_text.splitlines()
    )
    patched_text = _patch_try_uicache_script(orig_text)
    with open(tmp_out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(patched_text)
    os.chmod(tmp_out, 0o755)
    subprocess.run([hfsplus_bin, rw_dmg, "rm", rel], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.check_call([hfsplus_bin, rw_dmg, "add", tmp_out, rel], stdout=subprocess.DEVNULL)
    subprocess.check_call([hfsplus_bin, rw_dmg, "chmod", "0755", rel], stdout=subprocess.DEVNULL)
    subprocess.check_call([hfsplus_bin, rw_dmg, "chown", "0:0", rel], stdout=subprocess.DEVNULL)
    subprocess.check_call([hfsplus_bin, rw_dmg, "extract", rel, tmp_chk], stdout=subprocess.DEVNULL)
    chk_text = open(tmp_chk, "r", encoding="utf-8", errors="replace").read()
    if TRY_UICACHE_GUARD_LINE not in chk_text:
        raise RuntimeError(f"Failed to verify try_uicache.sh guard inside {rw_dmg}")
    if has_while and "ygr_loop_cap" not in chk_text:
        raise RuntimeError(f"Failed to verify try_uicache.sh loop cap inside {rw_dmg}")
    print("OK patched & verified usr/libexec/try_uicache.sh guard inside binpack")


def build_ygr_binpack(
    base_binpack: str,
    out_dmg: str,
    hfsplus_bin: str,
    ygr_daemon_bin: str | None = None,
    bootlogo_h: str | None = None,
) -> None:
    if not os.path.isfile(hfsplus_bin):
        raise FileNotFoundError(f"Missing hfsplus binary: {hfsplus_bin}")
    if bootlogo_h is None:
        cand = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../src/bootlogo_data.h"))
        if os.path.isfile(cand):
            bootlogo_h = cand
    with tempfile.TemporaryDirectory() as td:
        rw_dmg = os.path.join(td, "binpack_rw.dmg")
        if a10_host.IS_MACOS:
            subprocess.check_call([
                "hdiutil", "convert", base_binpack, "-format", "UDRW", "-o", rw_dmg,
            ], stdout=subprocess.DEVNULL)
        else:
            dmg_bin = a10_host.find_host_bin("dmg")
            if not dmg_bin:
                raise RuntimeError("Missing dmg binary in tools/host_bin/linux-x86_64")
            subprocess.check_call([dmg_bin, "extract", base_binpack, rw_dmg], env=a10_host.tool_env(), stdout=subprocess.DEVNULL)

        empty_loader = os.path.join(td, "empty_loader.dmg")
        build_empty_loader_dmg(empty_loader)
        for ldmg in ("loader.dmg", "tvloader.dmg"):
            subprocess.run([hfsplus_bin, rw_dmg, "rm", ldmg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "add", empty_loader, ldmg], stdout=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "chmod", "0644", ldmg], stdout=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "chown", "0:0", ldmg], stdout=subprocess.DEVNULL)

        if bootlogo_h and os.path.isfile(bootlogo_h):
            ygr_jp2 = os.path.join(td, "boot.jp2")
            build_yigitzra1n_boot_jp2(bootlogo_h, ygr_jp2)
            subprocess.run([hfsplus_bin, rw_dmg, "rm", "usr/share/boot.jp2"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "add", ygr_jp2, "usr/share/boot.jp2"], stdout=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "chmod", "0644", "usr/share/boot.jp2"], stdout=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "chown", "0:0", "usr/share/boot.jp2"], stdout=subprocess.DEVNULL)

        if ygr_daemon_bin and os.path.isfile(ygr_daemon_bin):
            subprocess.run([hfsplus_bin, rw_dmg, "mkdir", "usr/libexec"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([hfsplus_bin, rw_dmg, "chown", "0:0", "usr/libexec"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([hfsplus_bin, rw_dmg, "rm", "usr/libexec/ygr_a10_daemon"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "add", ygr_daemon_bin, "usr/libexec/ygr_a10_daemon"], stdout=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "chmod", "0755", "usr/libexec/ygr_a10_daemon"], stdout=subprocess.DEVNULL)
            subprocess.check_call([hfsplus_bin, rw_dmg, "chown", "0:0", "usr/libexec/ygr_a10_daemon"], stdout=subprocess.DEVNULL)

        _patch_try_uicache_in_dmg(rw_dmg, hfsplus_bin, td)

        repair_and_verify_hfsx(rw_dmg)

        os.makedirs(os.path.dirname(os.path.abspath(out_dmg)), exist_ok=True)
        tmp_out = out_dmg + ".tmp.dmg"
        if os.path.exists(tmp_out):
            os.remove(tmp_out)
        if a10_host.IS_MACOS:
            subprocess.check_call([
                "hdiutil", "convert", rw_dmg, "-format", "UDZO", "-imagekey", "zlib-level=9", "-o", tmp_out,
            ], stdout=subprocess.DEVNULL)
        else:
            dmg_bin = a10_host.find_host_bin("dmg")
            if not dmg_bin:
                raise RuntimeError("Missing dmg binary in tools/host_bin/linux-x86_64")
            subprocess.check_call([dmg_bin, "build", rw_dmg, tmp_out], env=a10_host.tool_env(), stdout=subprocess.DEVNULL)
        os.replace(tmp_out, out_dmg)
        print(
            f"OK built ygr_binpack.dmg: "
            f"{out_dmg} ({os.path.getsize(out_dmg)/1048576:.2f} MB)"
        )

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="Path to upstream binpack.dmg")
    ap.add_argument("--out", required=True, help="Output path for ygr_binpack.dmg")
    ap.add_argument("--hfsplus", required=True, help="Path to hfsplus binary")
    ap.add_argument("--daemon", default=None, help="Optional path to compiled ygr_a10_daemon")
    ap.add_argument("--bootlogo-h", default=None, help="Optional path to src/bootlogo_data.h")
    args = ap.parse_args()
    build_ygr_binpack(args.base, args.out, args.hfsplus, args.daemon, args.bootlogo_h)
