#!/usr/bin/env python3
from __future__ import annotations
import argparse
import glob
import json
import os
import platform
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
import pyimg4

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
from pyimg4_compat import decompress_im4p_payload

ROOT_DIR = Path(__file__).resolve().parent.parent
IS_LINUX = platform.system() != "Darwin"
os.umask(0o022)
if IS_LINUX:
    _env_tmp = os.environ.get("TMPDIR", "").strip()
    if _env_tmp and os.path.isdir(_env_tmp) and os.access(_env_tmp, os.W_OK):
        _DEFAULT_TMP = Path(_env_tmp)
    else:
        _DEFAULT_TMP = ROOT_DIR / "build/.tmp"
        _DEFAULT_TMP.mkdir(parents=True, exist_ok=True)
        os.environ["TMPDIR"] = str(_DEFAULT_TMP)
    tempfile.tempdir = str(_DEFAULT_TMP)
else:
    _DEFAULT_TMP = Path("/tmp")

RESTORED_EXTERNAL_PATCHES = [
    (0x030558, "fc6fbca9f65701a9", "00008052c0035fd6", "install_root_hash -> return 0"),
    (0x035E7C, "f3020034", "17000014", "seal_system_volume skip apfs_sealvolume"),
]

ALPINE_SHA512 = "$6$V7qMYJaNbVKOeh4P$iybXGZgLR3X57uggElv.cYndy9mDF0fKvu6NB57tb3Krbo/eE6/tP7.Vvf04JZ2Ni2/0x1Wwy0NaUrrEYZPpz0"

SSH_ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>platform-application</key><true/>
    <key>com.apple.private.security.no-sandbox</key><true/>
    <key>com.apple.private.security.container-required</key><false/>
    <key>com.apple.private.security.disk-device-access</key><true/>
    <key>com.apple.private.usbdevice.setdescription</key><true/>
    <key>com.apple.USBCEntitlement</key><true/>
    <key>com.apple.unencrypted.data-volume</key><true/>
    <key>com.apple.private.vfs.snapshot</key><true/>
    <key>com.apple.security.network.server</key><true/>
    <key>com.apple.security.network.client</key><true/>
    <key>com.apple.security.iokit-user-client-class</key>
    <array>
        <string>AppleAPFSUserClient</string>
        <string>AppleNVMePassThroughUC</string>
        <string>AppleNVMeEANUC</string>
    </array>
    <key>task_for_pid-allow</key><true/>
</dict>
</plist>
"""

def find_tool(name: str) -> str:
    host_dirs = (
        [
            str(ROOT_DIR / f"tools/host_bin/linux-{platform.machine()}"),
            str(ROOT_DIR / "tools/host_bin/linux-x86_64"),
            *sorted(glob.glob("/usr/lib/llvm-*/bin"), reverse=True),
            "/usr/local/bin",
            "/usr/bin",
        ]
        if IS_LINUX
        else [
            "/opt/homebrew/bin",
            "/usr/local/bin",
        ]
    )
    for d in host_dirs:
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    found = shutil.which(name)
    if found and os.access(found, os.X_OK):
        return found
    raise RuntimeError(f"Required tool not found: {name}")


def find_otool() -> str:
    return shutil.which("otool") or find_tool("llvm-otool")


def _extract_macho_entitlements_xml(binary_path: Path) -> bytes:
    try:
        raw = binary_path.read_bytes()
    except OSError:
        return b""
    magic = b"\xfa\xde\x71\x71"
    pos = len(raw)
    while True:
        idx = raw.rfind(magic, 0, pos)
        if idx == -1:
            return b""
        if idx + 8 <= len(raw):
            _, length = struct.unpack(">II", raw[idx : idx + 8])
            if 16 <= length <= 1048576 and idx + length <= len(raw):
                xml_bytes = raw[idx + 8 : idx + length].strip(b"\x00 \t\r\n")
                if b"<plist" in xml_bytes:
                    return xml_bytes
        pos = idx


def read_entitlements_xml(binary_path: Path) -> bytes:
    if not IS_LINUX:
        for cmd in (
            ["codesign", "-d", "--entitlements", "-", "--xml", str(binary_path)],
            ["codesign", "-d", "--entitlements", ":-", str(binary_path)],
        ):
            r = subprocess.run(cmd, capture_output=True)
            if r.returncode == 0 and r.stdout:
                out = r.stdout
                if out.startswith(b"\xfa\xde\x71\x71") and len(out) > 8:
                    out = out[8:]
                xi = out.find(b"<?xml")
                if xi >= 0:
                    out = out[xi:]
                out = out.strip(b"\x00 \t\r\n")
                if b"<plist" in out:
                    return out
        fallback = _extract_macho_entitlements_xml(binary_path)
        if fallback:
            return fallback
        raise RuntimeError(f"Could not extract XML entitlements from {binary_path}")
    ldid_bin = find_tool("ldid")
    r = subprocess.run([ldid_bin, "-e", str(binary_path)], capture_output=True)
    return r.stdout if r.returncode == 0 else b""


def sign_binary(binary_path: Path, ent_path: Path = None) -> bytes:
    if not IS_LINUX:
        cmd = ["codesign", "-f", "-s", "-"]
        if ent_path is not None:
            cmd += ["--entitlements", str(ent_path)]
        cmd.append(str(binary_path))
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        proc = subprocess.run(["codesign", "-dvvv", str(binary_path)], capture_output=True, text=True)
        info = proc.stdout + "\n" + proc.stderr
    else:
        ldid_bin = find_tool("ldid")
        cmd = [ldid_bin, "-Cadhoc", f"-S{ent_path}" if ent_path is not None else "-S", "-Hsha256", str(binary_path)]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc = subprocess.run([ldid_bin, "-h", str(binary_path)], capture_output=True, text=True)
        info = proc.stdout + "\n" + proc.stderr

    m = re.search(r"CandidateCDHash sha256=([0-9a-fA-F]{40})", info) or re.search(r"^CDHash=([0-9a-fA-F]{40})$", info, re.M)
    if not m:
        raise RuntimeError(f"Could not parse SHA-256 CDHash for {binary_path}:\n{info}")
    return bytes.fromhex(m.group(1))

def append_to_trustcache_v1(raw_tc: bytes, extra_hashes: list) -> bytes:
    ver = struct.unpack_from("<I", raw_tc, 0)[0]
    if ver != 1:
        raise ValueError(f"Expected TrustCache v1, got v{ver}")
    uuid = raw_tc[4:20]
    cnt = struct.unpack_from("<I", raw_tc, 20)[0]
    entries = {}
    off = 24
    for _ in range(cnt):
        cdh = raw_tc[off : off + 20]
        htype, flags = raw_tc[off + 20], raw_tc[off + 21]
        entries[cdh] = (htype, flags)
        off += 22
    for cdh in extra_hashes:
        assert len(cdh) == 20
        entries.setdefault(cdh, (2, 0))
    out = bytearray(struct.pack("<I16sI", 1, uuid, len(entries)))
    for cdh in sorted(entries.keys()):
        htype, flags = entries[cdh]
        out += cdh + bytes([htype, flags])
    return bytes(out)

def find_erase_ramdisk_in_ipsw(ipsw_path: Path):
    with zipfile.ZipFile(ipsw_path, "r") as zf:
        bm = plistlib.loads(zf.read("BuildManifest.plist"))
        for ident in bm.get("BuildIdentities", []):
            info = ident.get("Info", {})
            if info.get("RestoreBehavior") == "Erase":
                rd = ident["Manifest"]["RestoreRamDisk"]["Info"]["Path"]
                tc = f"Firmware/{rd}.trustcache"
                if rd in zf.namelist() and tc in zf.namelist():
                    return rd, tc
    raise RuntimeError(f"Could not locate Erase RestoreRamDisk inside {ipsw_path}")

def patch_restored_external(bin_path: Path) -> bytes:
    ent_xml = read_entitlements_xml(bin_path)
    ent_path = bin_path.with_suffix(".ent.plist")
    ent_path.write_bytes(ent_xml)

    buf = bytearray(bin_path.read_bytes())
    for off, orig_hex, repl_hex, desc in RESTORED_EXTERNAL_PATCHES:
        orig = bytes.fromhex(orig_hex)
        repl = bytes.fromhex(repl_hex)
        cur = bytes(buf[off : off + len(orig)])
        if cur == repl:
            continue
        if cur != orig:
            raise RuntimeError(
                f"restored_external mismatch @ 0x{off:x} ({desc}): got={cur.hex()} expected={orig.hex()}"
            )
        buf[off : off + len(repl)] = repl
    bin_path.write_bytes(buf)

    cdhash = sign_binary(bin_path, ent_path)
    ent_path.unlink(missing_ok=True)
    return cdhash

def attach_dmg_rw(dmg_path: Path, mnt_dir: Path) -> None:
    mnt_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "hdiutil", "attach", "-readwrite", "-noverify", "-noautoopen",
            "-mountpoint", str(mnt_dir), str(dmg_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )

def detach_dmg(mnt_dir: Path) -> None:
    subprocess.run(["hdiutil", "detach", "-force", str(mnt_dir)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def is_macho(p: Path) -> bool:
    if p.is_symlink() or not p.is_file():
        return False
    try:
        with p.open("rb") as f:
            magic = f.read(4)
        return magic in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe")
    except OSError:
        return False

def patch_sshd_disable_seatbelt(sshd_path: Path) -> bool:
    if not sshd_path.is_file():
        return False
    dis = subprocess.check_output([find_otool(), "-tvV", str(sshd_path)], text=True)
    patch_vas = []
    for ln in dis.splitlines():
        if "symbol stub for: _sandbox_init" in ln and "\tbl\t" in ln:
            va_str = ln.strip().split()[0]
            patch_vas.append(int(va_str, 16))
    if not patch_vas:
        return False
    buf = bytearray(sshd_path.read_bytes())
    patched = 0
    for va in patch_vas:
        foff = va - 0x100000000
        if 0 <= foff <= len(buf) - 4:
            insn = struct.unpack_from("<I", buf, foff)[0]
            if (insn >> 26) == 0x25:
                struct.pack_into("<I", buf, foff, 0x52800000)
                patched += 1
    if patched:
        sshd_path.write_bytes(buf)
        print(f"[+] Patched {patched} _sandbox_init call(s) in {sshd_path.name} (iOS pure-computation fix)")
        return True
    return False

def configure_procursus_users_and_shells(jb_root: Path) -> None:
    patch_sshd_disable_seatbelt(jb_root / "usr/sbin/sshd")
    (jb_root / "var/empty").mkdir(parents=True, exist_ok=True)
    os.chmod(jb_root / "var/empty", 0o755)
    (jb_root / "var/root").mkdir(parents=True, exist_ok=True)
    os.chmod(jb_root / "var/root", 0o700)
    (jb_root / "etc/ssh").mkdir(parents=True, exist_ok=True)

    mp_path = jb_root / "etc/master.passwd"
    pw_path = jb_root / "etc/passwd"
    if mp_path.is_file():
        has_sshd = False
        new_mp = []
        new_pw = []
        for ln in mp_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip() or ln.startswith("#"):
                new_mp.append(ln)
                continue
            parts = ln.split(":")
            if parts[0] in ("root", "mobile"):
                parts[1] = ALPINE_SHA512
                parts[9] = "/var/jb/usr/bin/bash"
            if parts[0] == "sshd":
                has_sshd = True
            new_mp.append(":".join(parts))
            new_pw.append(f"{parts[0]}:*:{parts[2]}:{parts[3]}:{parts[7]}:{parts[8]}:{parts[9]}")
        if not has_sshd:
            new_mp.append("sshd:*:75:75::0:0:sshd Privilege separation:/var/jb/var/empty:/var/jb/usr/bin/false")
            new_pw.append("sshd:*:75:75:sshd Privilege separation:/var/jb/var/empty:/var/jb/usr/bin/false")
        mp_path.write_text("\n".join(new_mp) + "\n", encoding="utf-8")
        os.chmod(mp_path, 0o600)
        pw_path.write_text("\n".join(new_pw) + "\n", encoding="utf-8")
        os.chmod(pw_path, 0o644)

    for stale_db in ("pwd.db", "spwd.db"):
        (jb_root / "etc" / stale_db).unlink(missing_ok=True)

    shells_path = jb_root / "etc/shells"
    existing = shells_path.read_text(encoding="utf-8").splitlines() if shells_path.is_file() else []
    for sh in ("/var/jb/usr/bin/bash", "/var/jb/bin/bash", "/var/jb/bin/sh", "/bin/bash", "/bin/sh"):
        if sh not in existing:
            existing.append(sh)
    shells_path.write_text("\n".join(existing) + "\n", encoding="utf-8")

def build_restore_ramdisk(raw_rd: bytes, raw_tc: bytes, out_rd: Path, out_tc: Path) -> None:
    bb_patcher = ROOT_DIR / "build/bin/bbupdaterpatch_n71"
    if not bb_patcher.is_file():
        raise FileNotFoundError(
            f"Missing compiled bbupdaterpatch_n71 binary at {bb_patcher}. Run ./scripts/build_all.sh first."
        )

    with tempfile.TemporaryDirectory(prefix="rd_restore_") as tmp_s:
        tmp = Path(tmp_s)
        dmg = tmp / "rd_erase.dmg"
        dmg.write_bytes(raw_rd)

        if not IS_LINUX:
            mnt = tmp / "mnt"
            attach_dmg_rw(dmg, mnt)
            try:
                re_path = mnt / "usr/local/bin/restored_external"
                assert re_path.is_file(), f"Missing {re_path}"
                local_re = tmp / "restored_external"
                shutil.copy2(re_path, local_re)
                cdhash_re = patch_restored_external(local_re)
                re_path.unlink()
                shutil.copy2(local_re, re_path)
                os.chmod(re_path, 0o755)

                tel_path = mnt / "usr/lib/libTelephonyUtilDynamic.dylib"
                assert tel_path.is_file(), f"Missing {tel_path}"
                local_tel_in = tmp / "libTelephonyUtilDynamic.in.dylib"
                local_tel_out = tmp / "libTelephonyUtilDynamic.dylib"
                shutil.copy2(tel_path, local_tel_in)
                subprocess.run([str(bb_patcher), str(local_tel_in), str(local_tel_out)], check=True)
                cdhash_tel = sign_binary(local_tel_out, None)
                tel_path.unlink()
                shutil.copy2(local_tel_out, tel_path)
                os.chmod(tel_path, 0o755)
            finally:
                detach_dmg(mnt)
        else:
            apfs_tool = find_tool("apfs-tool")
            def run_apfs(*apfs_args: str, check: bool = True, capture: bool = False):
                return subprocess.run(
                    [apfs_tool, str(dmg), "-q", *apfs_args],
                    check=check,
                    stdout=subprocess.DEVNULL if capture else None,
                    stderr=subprocess.DEVNULL if capture else None,
                )

            run_apfs("unseal", check=False, capture=True)
            local_re = tmp / "restored_external"
            run_apfs("extract", "/usr/local/bin/restored_external", str(local_re))
            cdhash_re = patch_restored_external(local_re)
            os.chmod(local_re, 0o755)

            local_tel_in = tmp / "libTelephonyUtilDynamic.in.dylib"
            local_tel_out = tmp / "libTelephonyUtilDynamic.dylib"
            run_apfs("extract", "/usr/lib/libTelephonyUtilDynamic.dylib", str(local_tel_in))
            subprocess.run([str(bb_patcher), str(local_tel_in), str(local_tel_out)], check=True)
            cdhash_tel = sign_binary(local_tel_out, None)
            os.chmod(local_tel_out, 0o755)

            run_apfs("rm", "/usr/local/bin/restored_external", check=False, capture=True)
            run_apfs("add", "-p", str(local_re), "/usr/local/bin/restored_external")
            run_apfs("chown", "0:0", "/usr/local/bin/restored_external")
            run_apfs("rm", "/usr/lib/libTelephonyUtilDynamic.dylib", check=False, capture=True)
            run_apfs("add", "-p", str(local_tel_out), "/usr/lib/libTelephonyUtilDynamic.dylib")
            run_apfs("chown", "0:0", "/usr/lib/libTelephonyUtilDynamic.dylib")
            run_apfs("verify")

        rd_im4p = pyimg4.IM4P(fourcc="rdsk", payload=dmg.read_bytes())
        out_rd.parent.mkdir(parents=True, exist_ok=True)
        out_rd.write_bytes(rd_im4p.output())

        new_tc_raw = append_to_trustcache_v1(raw_tc, [cdhash_re, cdhash_tel])
        tc_im4p = pyimg4.IM4P(fourcc="rtsc", payload=new_tc_raw)
        out_tc.parent.mkdir(parents=True, exist_ok=True)
        out_tc.write_bytes(tc_im4p.output())

        print(f"[+] Built Restore RamDisk   : {out_rd} ({out_rd.stat().st_size} B)")
        print(
            f"[+] Built Restore TrustCache: {out_tc} "
            f"(restored_external={cdhash_re.hex()}, libTelephonyUtilDynamic={cdhash_tel.hex()})"
        )

def extract_deb_to(deb_path: Path, dest_dir: Path, zstd_bin: str) -> None:
    deb_abs = deb_path.resolve()
    with tempfile.TemporaryDirectory(prefix="deb_x_") as td:
        subprocess.run(["ar", "x", str(deb_abs)], cwd=td, check=True)
        for cand in Path(td).glob("data.tar.*"):
            if cand.suffix == ".zst":
                p1 = subprocess.Popen([zstd_bin, "-dc", str(cand)], stdout=subprocess.PIPE)
                p2 = subprocess.Popen(["tar", "-C", str(dest_dir), "-xf", "-"], stdin=p1.stdout)
                p1.stdout.close()
                p2.communicate()
                if p2.returncode != 0:
                    raise RuntimeError(f"tar extract failed for {deb_path}")
            elif cand.suffix == ".xz":
                subprocess.run(["tar", "-C", str(dest_dir), "-xJf", str(cand)], check=True)
            elif cand.suffix == ".gz":
                subprocess.run(["tar", "-C", str(dest_dir), "-xzf", str(cand)], check=True)
            else:
                subprocess.run(["tar", "-C", str(dest_dir), "-xf", str(cand)], check=True)
            return

def collect_minimal_ssh_closure(stage: Path) -> list:
    jb = stage / "var/jb"
    roots = [
        "usr/sbin/sshd",
        "usr/bin/ssh-keygen",
        "usr/libexec/sftp-server",
        "usr/sbin/pwd_mkdb",
        "usr/bin/bash",
        "usr/bin/ls",
        "usr/bin/dd",
        "usr/bin/sync",
        "usr/bin/cat",
        "usr/bin/cp",
        "usr/bin/mv",
        "usr/bin/rm",
        "usr/bin/chmod",
        "usr/bin/chown",
        "usr/bin/mkdir",
        "usr/bin/kill",
    ]
    needed = set()
    queue = [jb / r for r in roots if (jb / r).exists()]
    while queue:
        cur = queue.pop()
        rel = cur.relative_to(jb)
        if rel in needed:
            continue
        needed.add(rel)
        if cur.is_symlink():
            tgt = os.readlink(cur)
            next_p = (cur.parent / tgt).resolve() if not tgt.startswith("/") else (stage / tgt.lstrip("/"))
            if next_p.exists() and jb in next_p.parents:
                queue.append(next_p)
            continue
        otool_bin = find_otool()
        out = subprocess.run([otool_bin, "-L", str(cur)], capture_output=True, text=True).stdout
        for ln in out.splitlines()[1:]:
            dep = ln.strip().split(" ")[0]
            if dep.startswith("@rpath/"):
                cand = jb / "usr/lib" / dep[len("@rpath/"):]
                if cand.exists():
                    queue.append(cand)
            elif dep.startswith("/var/jb/"):
                cand = stage / dep.lstrip("/")
                if cand.exists():
                    queue.append(cand)
    for cfg_rel in ("etc/master.passwd", "etc/passwd", "etc/group", "etc/shells", "etc/ssh/moduli"):
        if (jb / cfg_rel).exists():
            needed.add(Path(cfg_rel))
    return sorted(needed)

def build_ramdisk_compat_dylibs(tmp_dir: Path, ent_none: bool = True) -> list:
    from prepare_ios_sdk import resolve_ios_sdk
    sdk = resolve_ios_sdk(Path(__file__).resolve().parent.parent)

    stubs = [
        (
            "libsandbox.1.dylib",
            "/usr/lib/libsandbox.1.dylib",
            "int sandbox_init(const char *p, unsigned long long f, char **e) { (void)p; (void)f; (void)e; return 0; }\n"
            "void sandbox_free_error(char *e) { (void)e; }\n",
        ),
        (
            "libresolv.9.dylib",
            "/usr/lib/libresolv.9.dylib",
            "int res_9_init(void) { return -1; }\n"
            "int res_9_query(const char *d, int c, int t, unsigned char *a, int l) { (void)d; (void)c; (void)t; (void)a; (void)l; return -1; }\n"
            "int res_9_dn_expand(const unsigned char *m, const unsigned char *e, const unsigned char *s, char *d, int l) { (void)m; (void)e; (void)s; (void)d; (void)l; return -1; }\n",
        ),
    ]
    built = []
    for fname, install_name, code in stubs:
        c_path = tmp_dir / f"{fname}.c"
        d_path = tmp_dir / fname
        c_path.write_text(code, encoding="utf-8")
        clang_cmd = [
            "clang", "-isysroot", sdk, "-target", "arm64-apple-ios15.0",
        ]
        if IS_LINUX:
            clang_cmd.append("-fuse-ld=lld")
        clang_cmd.extend([
            "-dynamiclib", "-Os", "-Wall", "-Wextra",
            "-install_name", install_name,
            "-compatibility_version", "1.0", "-current_version", "1.0",
            str(c_path), "-o", str(d_path),
        ])
        subprocess.run(clang_cmd, check=True)
        cdh = sign_binary(d_path, None)
        built.append((fname, d_path, cdh))
    return built

def build_ssh_ramdisk(
    raw_rd: bytes, raw_tc: bytes, procursus_dir: Path, ssh_rd_init_bin: Path, out_rd: Path, out_tc: Path
) -> None:
    zstd_bin = find_tool("zstd")
    bs_zst = procursus_dir / "bootstrap-iphoneos-arm64.tar.zst"
    deb_dir = procursus_dir / "debs"
    if not bs_zst.is_file():
        raise FileNotFoundError(
            f"Missing Procursus bootstrap at {bs_zst}. Run ./scripts/01_fetch_assets.sh first."
        )
    if not ssh_rd_init_bin.is_file():
        raise FileNotFoundError(
            f"Missing compiled ssh_rd_init binary at {ssh_rd_init_bin}. Run ./scripts/build_all.sh first."
        )

    with tempfile.TemporaryDirectory(prefix="rd_ssh_") as tmp_s:
        tmp = Path(tmp_s)
        dmg = tmp / "ssh_rd.dmg"
        dmg.write_bytes(raw_rd)

        stage = tmp / "stage"
        stage.mkdir()
        p1 = subprocess.Popen([zstd_bin, "-dc", str(bs_zst)], stdout=subprocess.PIPE)
        p2 = subprocess.Popen(["tar", "-C", str(stage), "-xf", "-"], stdin=p1.stdout)
        p1.stdout.close()
        p2.communicate()
        assert p2.returncode == 0, "Failed extracting Procursus bootstrap"

        if deb_dir.is_dir():
            for deb in sorted(deb_dir.glob("*.deb")):
                extract_deb_to(deb, stage, zstd_bin)

        jb_full = stage / "var/jb"
        assert jb_full.is_dir(), "Expected var/jb inside Procursus bootstrap"
        configure_procursus_users_and_shells(jb_full)

        jb_min = tmp / "jb_min"
        jb_min.mkdir()
        for rel in collect_minimal_ssh_closure(stage):
            src = jb_full / rel
            dst = jb_min / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_symlink():
                dst.symlink_to(os.readlink(src))
            else:
                shutil.copy2(src, dst)
        (jb_min / "var/empty").mkdir(parents=True, exist_ok=True)
        os.chmod(jb_min / "var/empty", 0o755)
        (jb_min / "var/root").mkdir(parents=True, exist_ok=True)
        os.chmod(jb_min / "var/root", 0o700)
        (jb_min / "etc/ssh").mkdir(parents=True, exist_ok=True)

        ent_file = tmp / "ssh_ent.plist"
        ent_file.write_text(SSH_ENTITLEMENTS, encoding="utf-8")
        machos_to_sign = [p for p in jb_min.rglob("*") if is_macho(p)]
        def _sign_jb_item(p: Path) -> bytes:
            if p.suffix == ".dylib" or ".dylib." in p.name:
                return sign_binary(p, None)
            return sign_binary(p, ent_file)
        import concurrent.futures as _cf
        with _cf.ThreadPoolExecutor(max_workers=min(8, max(2, os.cpu_count() or 4))) as _ex:
            cdhashes = list(_ex.map(_sign_jb_item, machos_to_sign))

        local_init = tmp / "ssh_rd_init"
        shutil.copy2(ssh_rd_init_bin, local_init)
        cdhashes.append(sign_binary(local_init, ent_file))

        rd_reset_src = ssh_rd_init_bin.parent / "rd_reset_apfs"
        local_reset = None
        if rd_reset_src.is_file():
            local_reset = tmp / "rd_reset_apfs"
            shutil.copy2(rd_reset_src, local_reset)
            cdhashes.append(sign_binary(local_reset, ent_file))

        compat_dylibs = build_ramdisk_compat_dylibs(tmp)
        for _fname, _dpath, _cdh in compat_dylibs:
            cdhashes.append(_cdh)

        if not IS_LINUX:
            mnt_new = tmp / "mnt_new"
            attach_dmg_rw(dmg, mnt_new)
            try:
                usr_lib = mnt_new / "usr/lib"
                usr_lib.mkdir(parents=True, exist_ok=True)
                for fname, dpath, _cdh in compat_dylibs:
                    dst_lib = usr_lib / fname
                    if not dst_lib.exists():
                        shutil.copy2(dpath, dst_lib)
                        os.chmod(dst_lib, 0o755)
                fw_dir = mnt_new / "usr/standalone/firmware"
                if fw_dir.is_dir():
                    keep_fw = {"S3E", "BFH", "storagetunables"}
                    for entry in list(fw_dir.iterdir()):
                        if entry.name in keep_fw:
                            continue
                        if entry.is_dir():
                            shutil.rmtree(entry, ignore_errors=True)
                        else:
                            entry.unlink(missing_ok=True)
                shutil.rmtree(mnt_new / "usr/standalone/update", ignore_errors=True)
                for lproj in (mnt_new / "System/Library").rglob("*.lproj"):
                    if lproj.is_dir() and lproj.name not in ("en.lproj", "English.lproj", "Base.lproj"):
                        shutil.rmtree(lproj, ignore_errors=True)

                dst_jb = mnt_new / "var/jb"
                dst_jb.parent.mkdir(parents=True, exist_ok=True)
                if dst_jb.exists():
                    shutil.rmtree(dst_jb)
                subprocess.run(["cp", "-a", str(jb_min), str(dst_jb)], check=True)
                assert (dst_jb / "usr/sbin/sshd").stat().st_size > 100_000, "sshd truncated in SSH RamDisk"
                assert (dst_jb / "usr/lib/libcrypto.3.dylib").stat().st_size > 1_000_000, "libcrypto.3.dylib truncated in SSH RamDisk"

                (mnt_new / "bin").mkdir(parents=True, exist_ok=True)
                for sh_name in ("sh", "bash"):
                    sp = mnt_new / "bin" / sh_name
                    if not sp.exists() and not sp.is_symlink():
                        sp.symlink_to("/var/jb/usr/bin/bash")
                (mnt_new / "usr/libexec").mkdir(parents=True, exist_ok=True)
                sftp_link = mnt_new / "usr/libexec/sftp-server"
                if not sftp_link.exists() and not sftp_link.is_symlink():
                    sftp_link.symlink_to("/var/jb/usr/libexec/sftp-server")

                re_path = mnt_new / "usr/local/bin/restored_external"
                if re_path.is_file():
                    re_path.unlink()

                shutil.copy2(local_init, re_path)
                os.chmod(re_path, 0o755)
                init_dst = mnt_new / "usr/local/bin/ssh_rd_init"
                shutil.copy2(local_init, init_dst)
                os.chmod(init_dst, 0o755)
                if local_reset is not None:
                    rst_dst = mnt_new / "usr/local/bin/rd_reset_apfs"
                    shutil.copy2(local_reset, rst_dst)
                    os.chmod(rst_dst, 0o755)
            finally:
                detach_dmg(mnt_new)
        else:
            apfs_tool = find_tool("apfs-tool")
            subprocess.run([apfs_tool, str(dmg), "-q", "unseal"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            all_paths = {}
            inv_json = tmp / "rd_inv.json"
            inv_res = subprocess.run([apfs_tool, str(dmg), "-q", "inventory", str(inv_json), "--metadata-only"], capture_output=True, text=True)
            if inv_res.returncode == 0 and inv_json.is_file():
                inv = json.loads(inv_json.read_text(encoding="utf-8"))
                for node in inv.get("nodes", []):
                    is_dir = ("content" not in node) and ("symlink" not in node)
                    kind = "symlink" if "symlink" in node else ("file" if "content" in node else "dir")
                    for rel_p in node.get("paths", []):
                        if not rel_p:
                            continue
                        p_str = rel_p if rel_p.startswith("/") else "/" + rel_p
                        all_paths[p_str] = kind
            else:
                fw_ls = subprocess.run([apfs_tool, str(dmg), "-q", "ls", "/usr/standalone/firmware"], capture_output=True, text=True)
                for ln in fw_ls.stdout.splitlines():
                    parts = ln.split(None, 6)
                    nm = parts[6].strip().split(" -> ", 1)[0].rstrip("/") if (len(parts) == 7 and parts[0].isdigit()) else ""
                    if nm and nm not in (".", ".."):
                        all_paths[f"/usr/standalone/firmware/{nm}"] = "dir"
                for check_p in ("/private/var/jb", "/var/jb", "/usr/local/bin/restored_external", "/bin/sh", "/bin/bash", "/usr/libexec/sftp-server", "/usr/lib/libsandbox.1.dylib", "/usr/lib/libresolv.9.dylib"):
                    st_chk = subprocess.run([apfs_tool, str(dmg), "-q", "stat", check_p], capture_output=True)
                    if st_chk.returncode == 0:
                        all_paths[check_p] = "exists"

            keep_fw = {"S3E", "BFH", "storagetunables"}
            keep_lproj = {"en.lproj", "English.lproj", "Base.lproj"}
            rm_targets = []
            for p_str, kind in sorted(all_paths.items()):
                if p_str.startswith("/usr/standalone/firmware/") and p_str.count("/") == 4:
                    if p_str.rsplit("/", 1)[1] not in keep_fw:
                        rm_targets.append(p_str)
                elif p_str.startswith("/System/Library/") and p_str.endswith(".lproj") and kind == "dir":
                    bname = p_str.rsplit("/", 1)[1]
                    if bname not in keep_lproj and ".lproj/" not in p_str:
                        rm_targets.append(p_str)

            for rm_p in rm_targets:
                subprocess.run([apfs_tool, str(dmg), "-q", "rm", "-r", rm_p], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([apfs_tool, str(dmg), "-q", "rm", "-r", "/usr/standalone/update"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for rm_old in ("/private/var/jb", "/usr/local/bin/restored_external"):
                if rm_old in all_paths:
                    subprocess.run([apfs_tool, str(dmg), "-q", "rm", "-r", rm_old], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            overlay = tmp / "rd_overlay"
            (overlay / "usr/lib").mkdir(parents=True, exist_ok=True)
            for fname, dpath, _cdh in compat_dylibs:
                if f"/usr/lib/{fname}" not in all_paths:
                    dst_lib = overlay / "usr/lib" / fname
                    shutil.copy2(dpath, dst_lib)
                    os.chmod(dst_lib, 0o755)

            shutil.copytree(jb_min, overlay / "private/var/jb", symlinks=True)
            assert (overlay / "private/var/jb/usr/sbin/sshd").stat().st_size > 100_000, "sshd truncated in SSH RamDisk"
            assert (overlay / "private/var/jb/usr/lib/libcrypto.3.dylib").stat().st_size > 1_000_000, "libcrypto.3.dylib truncated in SSH RamDisk"

            (overlay / "bin").mkdir(parents=True, exist_ok=True)
            for sh_name in ("sh", "bash"):
                if f"/bin/{sh_name}" not in all_paths:
                    (overlay / "bin" / sh_name).symlink_to("/var/jb/usr/bin/bash")
            (overlay / "usr/libexec").mkdir(parents=True, exist_ok=True)
            if "/usr/libexec/sftp-server" not in all_paths:
                (overlay / "usr/libexec/sftp-server").symlink_to("/var/jb/usr/libexec/sftp-server")

            (overlay / "usr/local/bin").mkdir(parents=True, exist_ok=True)
            for dst_name, src_bin in (
                ("restored_external", local_init),
                ("ssh_rd_init", local_init),
                *( [("rd_reset_apfs", local_reset)] if local_reset is not None else [] ),
            ):
                dst_p = overlay / "usr/local/bin" / dst_name
                shutil.copy2(src_bin, dst_p)
                os.chmod(dst_p, 0o755)

            for dp, _dns, fns in os.walk(overlay, followlinks=False):
                dp_p = Path(dp)
                rel_d = dp_p.relative_to(overlay).as_posix()
                if rel_d == "private/var/jb/var/root":
                    os.chmod(dp_p, 0o700)
                else:
                    dm = os.lstat(dp_p).st_mode & 0o7777
                    os.chmod(dp_p, (dm & ~0o022) | 0o755)
                for fn in fns:
                    fp = dp_p / fn
                    if fp.is_symlink():
                        continue
                    rel_f = fp.relative_to(overlay).as_posix()
                    if rel_f.endswith("etc/master.passwd"):
                        os.chmod(fp, 0o600)
                    else:
                        fm = os.lstat(fp).st_mode & 0o7777
                        os.chmod(fp, (fm & ~0o022) | 0o444)

            subprocess.run([apfs_tool, str(dmg), "-q", "addall", "-O", "0:0", str(overlay), "/"], check=True)
            subprocess.run([apfs_tool, str(dmg), "-q", "verify"], check=True)

        rd_im4p = pyimg4.IM4P(fourcc="rdsk", payload=dmg.read_bytes())
        out_rd.parent.mkdir(parents=True, exist_ok=True)
        out_rd.write_bytes(rd_im4p.output())

        new_tc_raw = append_to_trustcache_v1(raw_tc, cdhashes)
        tc_im4p = pyimg4.IM4P(fourcc="rtsc", payload=new_tc_raw)
        out_tc.parent.mkdir(parents=True, exist_ok=True)
        out_tc.write_bytes(tc_im4p.output())

        print(f"[+] Built SSH RamDisk       : {out_rd} ({out_rd.stat().st_size} B)")
        print(f"[+] Built SSH TrustCache    : {out_tc} (+{len(cdhashes)} signed Mach-O CDHashes)")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ipsw-ipad5", required=True, help="Stock iPad 5 16.7.16 IPSW")
    ap.add_argument("--out-restore-rd", required=True, help="Output Restore RamDisk IM4P (098-68700-067.dmg)")
    ap.add_argument("--out-restore-tc", required=True, help="Output Restore TrustCache IM4P")
    ap.add_argument("--procursus-dir", default="", help="Procursus cache dir for SSH RamDisk")
    ap.add_argument("--ssh-rd-init", default=str(ROOT_DIR / "build/bin/ssh_rd_init"), help="Compiled native Mach-O ssh_rd_init")
    ap.add_argument("--out-ssh-rd", default="", help="Output SSH RamDisk IM4P")
    ap.add_argument("--out-ssh-tc", default="", help="Output SSH RamDisk TrustCache IM4P")
    args = ap.parse_args()

    ipsw = Path(args.ipsw_ipad5)
    rd_member, tc_member = find_erase_ramdisk_in_ipsw(ipsw)
    print(f"[*] Using stock Erase RamDisk: {rd_member} + {tc_member}")

    with zipfile.ZipFile(ipsw, "r") as zf:
        im_rd = pyimg4.IM4P(zf.read(rd_member))
        raw_rd = decompress_im4p_payload(im_rd.payload)

        im_tc = pyimg4.IM4P(zf.read(tc_member))
        raw_tc = decompress_im4p_payload(im_tc.payload)

    build_restore_ramdisk(raw_rd, raw_tc, Path(args.out_restore_rd), Path(args.out_restore_tc))

    if args.out_ssh_rd and args.out_ssh_tc:
        if not args.procursus_dir:
            raise ValueError("--procursus-dir is required when building SSH RamDisk")
        build_ssh_ramdisk(
            raw_rd, raw_tc, Path(args.procursus_dir), Path(args.ssh_rd_init),
            Path(args.out_ssh_rd), Path(args.out_ssh_tc),
        )

if __name__ == "__main__":
    main()
