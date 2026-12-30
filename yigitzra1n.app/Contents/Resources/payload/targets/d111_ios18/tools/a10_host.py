#!/usr/bin/env python3
from __future__ import annotations
import glob
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
HOST_ARCH = platform.machine()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TARGET_DIR = os.path.dirname(SCRIPT_DIR)
V5_ROOT = os.path.dirname(os.path.dirname(TARGET_DIR))
BUILD_DIR = os.path.join(V5_ROOT, "build", "d111_ios18")
HOST_BIN_ROOT = os.path.join(V5_ROOT, "tools", "host_bin")
ASSETS_DIR = os.path.join(TARGET_DIR, "assets")

def host_bin_dirs() -> list[str]:
    deps_dir = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(BUILD_DIR, "deps")
    boot_bin = os.path.join(deps_dir, "boot_tools", "bin")
    if IS_MACOS:
        return [
            os.path.join(HOST_BIN_ROOT, "macos-universal"),
            HOST_BIN_ROOT,
            boot_bin,
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
        ]
    linux_dir = os.path.join(HOST_BIN_ROOT, f"linux-{HOST_ARCH}")
    if not os.path.isdir(linux_dir):
        linux_dir = os.path.join(HOST_BIN_ROOT, "linux-x86_64")
    home = os.path.expanduser("~")
    llvm_dirs = sorted(glob.glob("/usr/lib/llvm-*/bin"), reverse=True)
    return [
        linux_dir,
        boot_bin,
        os.path.join(home, ".cache", "yigitzra1n", "bin"),
        os.path.join(home, ".local", "share", "yigitzra1n", "host_bin"),
        HOST_BIN_ROOT,
        *llvm_dirs,
        "/usr/local/bin",
        "/usr/bin",
        "/usr/sbin",
        "/sbin",
    ]

def find_host_bin(name: str) -> str:
    def _blocked_snap(path: str) -> bool:
        return name == "ipsw" and (path.startswith("/snap/") or "/snap/" in path or "/var/lib/snapd/" in path)

    seen: set[str] = set()
    search_dirs = list(host_bin_dirs()) + [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    for d in search_dirs:
        if d in seen:
            continue
        seen.add(d)
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK) and not _blocked_snap(p):
            return p
    return ""

def work_tmp_root() -> str:
    d = os.environ.get("YIGITZRA1N_TMPDIR") or os.path.join(V5_ROOT, "build", ".tmp")
    os.makedirs(d, exist_ok=True)
    return d

def tool_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    e = os.environ.copy()
    dirs = [d for d in host_bin_dirs() if os.path.isdir(d)]
    e["PATH"] = ":".join(dirs) + (":" + e["PATH"] if e.get("PATH") else "")
    if IS_LINUX:
        e["TMPDIR"] = work_tmp_root()
        linux_dir = os.path.join(HOST_BIN_ROOT, "linux-x86_64")
        if os.path.isdir(linux_dir):
            prev = e.get("LD_LIBRARY_PATH", "")
            e["LD_LIBRARY_PATH"] = f"{linux_dir}:{prev}".rstrip(":")
    if extra:
        e.update(extra)
    return e

def _linux_apple_ld_flag() -> list[str]:
    ld = find_host_bin("arm64-apple-darwin-ld")
    if not ld:
        raise RuntimeError("Missing arm64-apple-darwin-ld in tools/host_bin/linux-x86_64")
    try:
        out = subprocess.run(["clang", "--help"], capture_output=True, text=True).stdout
        if "--ld-path" in out:
            return [f"--ld-path={ld}"]
    except Exception:
        pass
    return [f"-fuse-ld={ld}"]

def apple_clang_cmd(ios_sdk: str, ios_ver: str = "15.0") -> list[str]:
    if IS_LINUX and "iPhoneOS15." in os.path.basename(ios_sdk.rstrip("/")):
        try:
            if int(ios_ver.split(".", 1)[0]) >= 16:
                ios_ver = "15.0"
        except Exception:
            ios_ver = "15.0"
    cmd = [
        "clang",
        "-isysroot", ios_sdk,
        "-target", f"arm64-apple-ios{ios_ver}",
        "-O2",
        "-Wno-everything",
    ]
    if IS_LINUX:
        if shutil.which("ld.lld") or shutil.which("ld64.lld") or shutil.which("lld"):
            cmd.extend(["-fuse-ld=lld", "-Wl,-headerpad_max_install_names"])
        else:
            cmd.extend(_linux_apple_ld_flag())
            cmd.extend(["-Wl,-headerpad_max_install_names", f"-F{ios_sdk}/System/Library/Frameworks", f"-L{ios_sdk}/usr/lib"])
    return cmd

def apple_kext_cmd() -> list[str]:
    cmd = [
        "clang",
        "-target", "arm64-apple-darwin",
        "-Os",
        "-mkernel",
        "-ffreestanding",
        "-fno-stack-protector",
        "-Wall",
        "-Wextra",
        "-Wl,-kext",
        "-Wl,-undefined,dynamic_lookup",
        "-nostdlib",
    ]
    if IS_LINUX:
        cmd.extend(_linux_apple_ld_flag())
    return cmd

def sign_macho(path: str, ident: str, ent_plist: str | None = None, der: bool = False) -> None:
    import plistlib
    os.chmod(path, os.stat(path).st_mode | 0o200)
    has_ent = False
    if ent_plist is not None:
        if not os.path.isfile(ent_plist):
            raise FileNotFoundError(f"Missing requested entitlement plist: {ent_plist}")
        with open(ent_plist, "rb") as ef:
            if not isinstance(plistlib.load(ef), dict):
                raise ValueError(f"Invalid entitlement plist dictionary: {ent_plist}")
        has_ent = True
    if IS_MACOS:
        subprocess.call(["/usr/bin/xattr", "-cr", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cmd = ["codesign", "-f", "-s", "-", "--pagesize", "4096", "-i", ident]
        if has_ent:
            cmd += ["--entitlements", ent_plist]
            if der:
                cmd.append("--generate-entitlement-der")
        cmd.append(path)
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        ldid = find_host_bin("ldid")
        if not ldid:
            raise RuntimeError("Missing ldid in tools/host_bin/linux-x86_64")
        cmd = [ldid, "-Cadhoc", f"-I{ident}", f"-S{ent_plist}" if has_ent else "-S", "-Hsha256", path]
        subprocess.check_call(cmd, env=tool_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if has_ent and der:
        check_path = path
        if os.path.isdir(check_path):
            stem = os.path.splitext(os.path.basename(check_path.rstrip("/")))[0]
            for cand in (
                os.path.join(check_path, stem),
                os.path.join(check_path, "Contents", "MacOS", stem),
            ):
                if os.path.isfile(cand):
                    check_path = cand
                    break
        if os.path.isfile(check_path):
            raw_signed = open(check_path, "rb").read()
            if b"\xfa\xde\x71\x72" not in raw_signed:
                raise RuntimeError(f"Signed Mach-O {check_path} is missing DER entitlements blob (0xfade7172)")

def _extract_macho_xml_entitlements(bin_path: str) -> bytes:
    import struct
    raw = open(bin_path, "rb").read()
    if len(raw) < 32 or struct.unpack_from("<I", raw, 0)[0] != 0xFEEDFACF:
        return b""
    ncmds = struct.unpack_from("<I", raw, 16)[0]
    off = 32
    cs_off = cs_sz = 0
    for _ in range(ncmds):
        if off + 8 > len(raw):
            break
        cmd, cmdsize = struct.unpack_from("<2I", raw, off)
        if cmd == 0x1D and cmdsize >= 16:
            cs_off, cs_sz = struct.unpack_from("<2I", raw, off + 8)
            break
        off += cmdsize
    if cs_off == 0 or cs_off + 12 > len(raw):
        return b""
    sb = raw[cs_off : cs_off + cs_sz]
    if len(sb) < 12 or struct.unpack_from(">I", sb, 0)[0] != 0xFADE0CC0:
        return b""
    count = struct.unpack_from(">I", sb, 8)[0]
    for i in range(count):
        if 12 + (i + 1) * 8 > len(sb):
            break
        stype, boff = struct.unpack_from(">2I", sb, 12 + i * 8)
        if stype == 5 and boff + 8 <= len(sb):
            bmagic, blen = struct.unpack_from(">2I", sb, boff)
            if bmagic == 0xFADE7171 and blen > 8 and boff + blen <= len(sb):
                return sb[boff + 8 : boff + blen].rstrip(b"\x00")
    return b""

def dump_entitlements_macho(bin_path: str, out_plist: str) -> bool:
    import plistlib
    candidates = []
    direct = _extract_macho_xml_entitlements(bin_path)
    if direct:
        candidates.append(direct)
    if IS_MACOS:
        r = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", bin_path], capture_output=True)
        if r.stdout:
            candidates.append(r.stdout)
    else:
        ldid = find_host_bin("ldid")
        if not ldid:
            raise RuntimeError("Missing ldid in tools/host_bin/linux-x86_64")
        r = subprocess.run([ldid, "-e", bin_path], capture_output=True, env=tool_env())
        if r.returncode == 0 and r.stdout:
            candidates.append(r.stdout)
    for data in candidates:
        idx = data.find(b"<?xml")
        if idx < 0:
            idx = data.find(b"<plist")
        if idx < 0:
            continue
        end = data.find(b"</plist>", idx)
        xml_bytes = (data[idx : end + len(b"</plist>")] + b"\n") if end >= 0 else data[idx:]
        try:
            plistlib.loads(xml_bytes)
        except Exception:
            continue
        with open(out_plist, "wb") as f:
            f.write(xml_bytes)
        return True
    return False

def tar_create(out_tar: str, src_dir: str, files_from: str | None = None, excludes: list[str] | None = None, ustar: bool = False) -> None:
    out_abs = os.path.abspath(out_tar)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    tmp_tar = f"{out_abs}.tmp.{os.getpid()}"
    if os.path.lexists(tmp_tar):
        os.remove(tmp_tar)
    if IS_MACOS:
        cmd = ["tar", "--no-mac-metadata", "--uid", "0", "--gid", "0", "--uname", "root", "--gname", "wheel"]
    else:
        cmd = ["tar", "--numeric-owner", "--owner=0", "--group=0"]
        if ustar:
            cmd.append("--format=ustar")
    cmd += ["-cf", tmp_tar, "-C", src_dir]
    if excludes:
        for ex in excludes:
            cmd += ["--exclude", ex]
    if files_from:
        cmd += ["-T", files_from]
    else:
        cmd.append(".")
    try:
        subprocess.check_call(cmd)
        if not os.path.isfile(tmp_tar) or os.path.getsize(tmp_tar) == 0:
            raise RuntimeError(f"tar did not produce a non-empty archive at {tmp_tar}")
        os.replace(tmp_tar, out_abs)
    except Exception:
        if os.path.lexists(tmp_tar):
            try:
                os.remove(tmp_tar)
            except OSError:
                pass
        raise

def _is_udif_dmg(path: str) -> bool:
    sz = os.path.getsize(path)
    if sz < 512:
        return False
    with open(path, "rb") as f:
        f.seek(sz - 512)
        return f.read(4) == b"koly"

def extract_apfs_subset_linux(dmg_path: str, dest_dir: str, rel_paths: list[str] | None = None, matcher=None) -> tuple[int, int]:
    apfs_tool = find_host_bin("apfs-tool")
    if not apfs_tool:
        raise RuntimeError("Missing apfs-tool in tools/host_bin/linux-x86_64")
    env = tool_env()

    with tempfile.TemporaryDirectory(prefix="ygr_apfs_", dir=work_tmp_root()) as td:
        raw_img = dmg_path
        if _is_udif_dmg(dmg_path):
            dmg_bin = find_host_bin("dmg")
            if not dmg_bin:
                raise RuntimeError("Missing dmg tool in tools/host_bin/linux-x86_64")
            raw_img = os.path.join(td, "raw.apfs")
            subprocess.check_call([dmg_bin, "extract", dmg_path, raw_img], env=env, stdout=subprocess.DEVNULL)

        inv_json = os.path.join(td, "inv.json")
        subprocess.check_call([apfs_tool, raw_img, "-q", "inventory", inv_json, "--metadata-only"], env=env)
        with open(inv_json, "r", encoding="utf-8") as f:
            inv = json.load(f)

        nodes: dict[str, dict] = {}
        for node in inv.get("nodes", []):
            nid = node["id"]
            is_link = "symlink" in node
            is_reg = "content" in node
            is_dir = not is_link and not is_reg
            info = {
                "id": nid,
                "is_dir": is_dir,
                "is_reg": is_reg,
                "is_link": is_link,
                "symlink": node.get("symlink", ""),
            }
            for p in node.get("paths", []):
                rel = p.lstrip("/")
                if rel:
                    nodes[rel] = info
        del inv

        if rel_paths is not None:
            wanted = [r.strip("/") for r in rel_paths if r.strip("/") in nodes]
        elif matcher is not None:
            wanted = [r for r in nodes if matcher(r)]
        else:
            wanted = list(nodes.keys())

        os.makedirs(dest_dir, exist_ok=True)
        req_files = []
        seen_ids = set()
        link_cnt = 0
        for rel in sorted(set(wanted)):
            info = nodes[rel]
            out_p = os.path.join(dest_dir, rel)
            if info["is_dir"]:
                os.makedirs(out_p, exist_ok=True)
            elif info["is_link"]:
                os.makedirs(os.path.dirname(out_p), exist_ok=True)
                if os.path.lexists(out_p):
                    os.remove(out_p)
                os.symlink(info["symlink"], out_p)
                link_cnt += 1
            elif info["is_reg"]:
                os.makedirs(os.path.dirname(out_p), exist_ok=True)
                key = (info["id"], rel)
                if key not in seen_ids:
                    seen_ids.add(key)
                    req_files.append({"id": info["id"], "path": rel})

        if req_files:
            batch_size = 4000
            for i in range(0, len(req_files), batch_size):
                req_file = os.path.join(td, f"req_{i}.json")
                with open(req_file, "w", encoding="utf-8") as rf:
                    json.dump({"files": req_files[i : i + batch_size]}, rf)
                subprocess.check_call(
                    [apfs_tool, raw_img, "-q", "extractfiles", dest_dir, "--request", req_file],
                    env=env, stdout=subprocess.DEVNULL,
                )
        return len(req_files), link_cnt
