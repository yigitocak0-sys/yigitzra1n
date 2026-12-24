#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import a10_host

TARGET_DIR = os.path.dirname(SCRIPT_DIR)
V5_ROOT = os.path.dirname(os.path.dirname(TARGET_DIR))
SPLIT_SRC = os.path.join(TARGET_DIR, "src", "apfs_split")
INST_SRC = os.path.join(TARGET_DIR, "src", "installer")

DEFAULT_RESTORED_UPDATE_PLIST = {
    "EnablePressuredExit": False,
    "EnvironmentVariables": {
        "ACTIVITY_LOG_STDERR": "1",
        "OS_ACTIVITY_DT_MODE": "1",
        "OS_ACTIVITY_MODE": "info",
        "OS_LOG_FAULT_REPORTS": "always",
    },
    "KeepAlive": True,
    "Label": "com.apple.restored_update",
    "POSIXSpawnType": "Interactive",
    "ProgramArguments": ["/usr/local/bin/ygr_a10_installer"],
    "RunAtLoad": True,
    "StandardErrorPath": "/dev/console",
    "StandardOutPath": "/dev/console",
    "Umask": 0,
}

def _write_restored_update_plist(dst_path: str, existing_path: str | None = None) -> None:
    pl = dict(DEFAULT_RESTORED_UPDATE_PLIST)
    if existing_path and os.path.isfile(existing_path) and os.path.getsize(existing_path) > 0:
        try:
            with open(existing_path, "rb") as f:
                loaded = plistlib.load(f)
            if isinstance(loaded, dict):
                pl = loaded
        except Exception:
            pass
    pl.pop("Program", None)
    pl.pop("Disabled", None)
    pl["Label"] = "com.apple.restored_update"
    pl["ProgramArguments"] = ["/usr/local/bin/ygr_a10_installer"]
    pl["RunAtLoad"] = True
    pl["KeepAlive"] = True
    pl["StandardOutPath"] = "/dev/console"
    pl["StandardErrorPath"] = "/dev/console"
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    with open(dst_path, "wb") as f:
        plistlib.dump(pl, f)

def _resolve_sdk() -> str:
    return subprocess.check_output(
        [sys.executable, os.path.join(V5_ROOT, "scripts", "prepare_ios_sdk.py"), V5_ROOT], text=True
    ).strip()

def compile_ios_bin(src_c: str, out_bin: str, ident: str, ents: str, ios_ver: str = "17.0") -> None:
    sdk = _resolve_sdk()
    cmd = a10_host.apple_clang_cmd(sdk, ios_ver=ios_ver) + [
        "-o", out_bin, src_c,
    ]
    subprocess.check_call(cmd, env=a10_host.tool_env())
    a10_host.sign_macho(out_bin, ident, ent_plist=ents, der=True)
    print(f"OK compiled & signed {os.path.basename(out_bin)} (ios{ios_ver}, {os.path.getsize(out_bin)} bytes)")

def _macho_load_dylibs(path: str) -> list[str]:
    try:
        with open(path, "rb") as f:
            hdr = f.read(32)
            if len(hdr) < 32:
                return []
            magic = struct.unpack_from("<I", hdr, 0)[0]
            if magic == 0xBEBAFECA:
                nfat = struct.unpack_from(">I", hdr, 4)[0]
                f.seek(8)
                off_arch = 0
                for _ in range(min(nfat, 16)):
                    ent = f.read(20)
                    if len(ent) < 20:
                        break
                    cputype, _, aoff, _, _ = struct.unpack(">5I", ent)
                    if cputype == 0x0100000C:
                        off_arch = aoff
                        break
                if not off_arch:
                    return []
                f.seek(off_arch)
                hdr = f.read(32)
                if len(hdr) < 32:
                    return []
                magic = struct.unpack_from("<I", hdr, 0)[0]
            else:
                off_arch = 0
            if magic != 0xFEEDFACF:
                return []
            ncmds, sizeofcmds = struct.unpack_from("<2I", hdr, 16)
            f.seek(off_arch + 32)
            cmds = f.read(sizeofcmds)
    except OSError:
        return []
    out: list[str] = []
    pos = 0
    want = {0xC, 0x80000018, 0x8000001F, 0x20}
    for _ in range(ncmds):
        if pos + 8 > len(cmds):
            break
        cmd, cmdsize = struct.unpack_from("<2I", cmds, pos)
        if cmdsize < 8 or pos + cmdsize > len(cmds):
            break
        if cmd in want and cmdsize >= 24:
            str_off = struct.unpack_from("<I", cmds, pos + 8)[0]
            if str_off < cmdsize:
                raw = cmds[pos + str_off : pos + cmdsize].split(b"\x00", 1)[0]
                dep = raw.decode("utf-8", errors="ignore").lstrip("/")
                if dep:
                    out.append(dep)
        pos += cmdsize
    return out

def _prune_stage2_linux(stage: str) -> None:
    roots = [
        "sbin/launchd", "usr/lib/dyld", "usr/libexec/xpcproxy",
        "usr/local/bin/ygr_a10_installer", "usr/local/bin/ygr_apfs_split",
        "sbin/mount", "sbin/mount_apfs", "sbin/mount_tmpfs", "sbin/umount", "sbin/newfs_apfs",
        "sbin/reboot", "sbin/halt", "sbin/fsck", "sbin/fsck_apfs",
        "usr/sbin/nvram", "usr/sbin/syslogd", "usr/libexec/seputil",
        "usr/libexec/PurpleReverseProxy",
        "bin/cat", "bin/ln", "bin/mkdir", "bin/mv", "bin/rm",
        "System/Library/Filesystems/apfs.fs/apfs_invert",
        "System/Library/Filesystems/apfs.fs/apfs.util",
        "System/Library/Filesystems/apfs.fs/apfs_migrator",
        "System/Library/PrivateFrameworks/APFS.framework/APFS",
        "System/Library/PrivateFrameworks/CoreServicesInternal.framework/CoreServicesInternal",
        "System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",
        "System/Library/Frameworks/IOKit.framework/Versions/A/IOKit",
        "System/Library/Extensions/IOUSBDeviceFamily.kext/PlugIns/IOUSBDeviceLib.plugin/IOUSBDeviceLib",
        "System/Library/Extensions/IOUSBHostFamily.kext/PlugIns/IOUSBLib.bundle/IOUSBLib",
        "usr/lib/libobjc-trampolines.dylib",
        "usr/lib/system/liblaunch.dylib",
        "usr/lib/libReverseProxyDevice.dylib",
        "usr/lib/libimage4.dylib",
    ]
    keep: set[str] = set()
    queue = [r for r in roots if os.path.lexists(os.path.join(stage, r))]
    while queue:
        rel = queue.pop(0)
        if rel in keep:
            continue
        keep.add(rel)
        fp = os.path.join(stage, rel)
        if os.path.islink(fp):
            tgt = os.readlink(fp)
            nxt = tgt.lstrip("/") if tgt.startswith("/") else os.path.normpath(os.path.join(os.path.dirname(rel), tgt))
            if os.path.lexists(os.path.join(stage, nxt)):
                queue.append(nxt)
            continue
        for dep in _macho_load_dylibs(fp):
            if dep.startswith(("@loader_path/", "@executable_path/")):
                suffix = dep.split("/", 1)[1]
                dep = os.path.normpath(os.path.join(os.path.dirname(rel), suffix)).lstrip("/")
            if dep not in keep and os.path.lexists(os.path.join(stage, dep)):
                queue.append(dep)

    keep_prefixes = ("private/etc/", "etc/", "cores/", "usr/local/bin/", "System/Library/LaunchDaemons/", "System/Library/xpc/")
    keep_exts = (".plist", ".strings", ".cfg")
    kept_bundles: set[str] = set()
    for krel in keep:
        parts = krel.split("/")
        for idx, seg in enumerate(parts[:-1]):
            if seg.endswith((".xpc", ".plugin", ".bundle", ".appex")):
                kept_bundles.add("/".join(parts[: idx + 1]))
    drop_ld = {
        "System/Library/LaunchDaemons/com.apple.diskimagesiod.plist",
        "System/Library/LaunchDaemons/com.apple.diskimagesiod.ram.plist",
    }
    pruned_bytes = 0
    for root_d, _, files in os.walk(stage):
        for fn in files:
            fp = os.path.join(root_d, fn)
            rel = os.path.relpath(fp, stage).replace("\\", "/")
            if rel in drop_ld:
                try:
                    os.remove(fp)
                except OSError:
                    pass
                continue
            if rel in keep or rel.startswith(keep_prefixes):
                continue
            if os.path.islink(fp):
                continue
            in_dead_bundle = False
            parts = rel.split("/")
            for idx, seg in enumerate(parts[:-1]):
                if seg.endswith(".lproj"):
                    in_dead_bundle = True
                    break
                if seg.endswith((".xpc", ".plugin", ".bundle", ".appex")) and "/".join(parts[: idx + 1]) not in kept_bundles:
                    in_dead_bundle = True
                    break
            if not in_dead_bundle and rel.endswith(keep_exts):
                continue
            try:
                sz = os.path.getsize(fp)
                os.remove(fp)
                pruned_bytes += sz
            except OSError:
                pass
    for root_d, dirs, files in os.walk(stage, topdown=False):
        if root_d == stage:
            continue
        rel = os.path.relpath(root_d, stage).replace("\\", "/")
        if rel in ("cores", "mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9", "dev", "tmp", "var", "private/var", "private/etc"):
            continue
        try:
            if not os.listdir(root_d):
                os.rmdir(root_d)
        except OSError:
            pass
    print(f"  [apfs->hfsx] pruned {pruned_bytes/1048576:.1f} MB unused ramdisk files (kept {len(keep)} essential Mach-O deps)", flush=True)

def _build_installer_ramdisk_linux(apple_dmg: str, hfsplus_bin: str, bins_to_stage: list[tuple[str, str]], out_dmg: str, td: str) -> None:
    env = a10_host.tool_env()
    with open(apple_dmg, "rb") as f:
        hdr = f.read(4096)
    is_hfs = hdr[0x400:0x402] in (b"HX", b"H+")

    work_dmg = os.path.join(td, "ygr_inst_linux.dmg")

    def hfs(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run([hfsplus_bin, work_dmg, *args], env=env, check=check, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if is_hfs:
        shutil.copyfile(apple_dmg, work_dmg)
        for rm_dir in ("usr/standalone/firmware", "usr/lib/updaters"):
            hfs("rmall", rm_dir, check=False)
        hfs("rm", "usr/local/bin/restored_update", check=False)

        hfs("mkdir", "usr/local", check=False)
        hfs("mkdir", "usr/local/bin", check=False)
        for name, src in bins_to_stage:
            dst = f"usr/local/bin/{name}"
            hfs("rm", dst, check=False)
            hfs("add", src, dst)
            hfs("chmod", "0755", dst)
            hfs("chown", "0:0", dst)
        v6_mark = os.path.join(td, ".ygr_rd_v6")
        open(v6_mark, "w", encoding="utf-8").write("v6\n")
        hfs("rm", "usr/local/bin/.ygr_rd_v5", check=False)
        hfs("rm", "usr/local/bin/.ygr_rd_v6", check=False)
        hfs("add", v6_mark, "usr/local/bin/.ygr_rd_v6")
        hfs("chmod", "0644", "usr/local/bin/.ygr_rd_v6")
        hfs("chown", "0:0", "usr/local/bin/.ygr_rd_v6")

        for d in ("cores", "cores/usr", "cores/usr/lib", "mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9"):
            hfs("mkdir", d, check=False)
            hfs("chown", "0:0", d, check=False)

        for lp, target in [
            ("cores/ploosh", "/sbin/launchd"),
            ("cores/usr/lib/dyld", "/usr/lib/dyld"),
            ("usr/libexec/init_data_protection", "seputil"),
            ("private/xarts", "/mnt7"),
        ]:
            hfs("rm", lp, check=False)
            hfs("symlink", lp, target)

        ru_rel = "System/Library/LaunchDaemons/com.apple.restored_update.plist"
        ru_tmp = os.path.join(td, "com.apple.restored_update.plist")
        ru_orig = os.path.join(td, "com.apple.restored_update.orig.plist")
        ext_ok = hfs("extract", ru_rel, ru_orig, check=False).returncode == 0 and os.path.isfile(ru_orig) and os.path.getsize(ru_orig) > 0
        _write_restored_update_plist(ru_tmp, ru_orig if ext_ok else None)
        hfs("rm", ru_rel, check=False)
        hfs("add", ru_tmp, ru_rel)
        hfs("chmod", "0644", ru_rel)
        hfs("chown", "0:0", ru_rel)
    else:
        stage = os.path.join(td, "stage")
        os.makedirs(stage, exist_ok=True)
        excl_prefixes = ("usr/standalone/firmware", "usr/lib/updaters", "usr/appleinternal", "AppleInternal", ".fseventsd")
        excl_exact = {"usr/local/bin/restored_update"}

        def _keep(rel: str) -> bool:
            if rel in excl_exact:
                return False
            for pref in excl_prefixes:
                if rel == pref or rel.startswith(pref + "/"):
                    return False
            return True

        n_files, n_links = a10_host.extract_apfs_subset_linux(apple_dmg, stage, matcher=_keep)
        print(f"  [apfs->hfsx] extracted {n_files} files + {n_links} symlinks from APFS ramdisk", flush=True)

        for name, src in bins_to_stage:
            dst = os.path.join(stage, "usr", "local", "bin", name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            os.chmod(dst, 0o755)
        with open(os.path.join(stage, "usr", "local", "bin", ".ygr_rd_v6"), "w", encoding="utf-8") as mf:
            mf.write("v6\n")

        os.makedirs(os.path.join(stage, "cores", "usr", "lib"), exist_ok=True)
        for lp, target in [
            (os.path.join(stage, "cores", "ploosh"), "/sbin/launchd"),
            (os.path.join(stage, "cores", "usr", "lib", "dyld"), "/usr/lib/dyld"),
            (os.path.join(stage, "usr", "libexec", "init_data_protection"), "seputil"),
            (os.path.join(stage, "private", "xarts"), "/mnt7"),
        ]:
            if os.path.lexists(lp):
                os.remove(lp)
            os.symlink(target, lp)
        for mdir in ("mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9", "dev", "private/var/run", "private/var/tmp", "private/var/db"):
            os.makedirs(os.path.join(stage, mdir), exist_ok=True)

        ru_plist = os.path.join(stage, "System", "Library", "LaunchDaemons", "com.apple.restored_update.plist")
        _write_restored_update_plist(ru_plist, ru_plist if os.path.isfile(ru_plist) else None)
        os.chmod(ru_plist, 0o644)

        _prune_stage2_linux(stage)

        os.chmod(stage, 0o755)
        exec_files: set[str] = set()
        for root, dirs, files in os.walk(stage):
            for dn in dirs:
                dp = os.path.join(root, dn)
                if os.path.islink(dp):
                    continue
                drel = os.path.relpath(dp, stage).replace("\\", "/")
                if drel in ("tmp", "private/var/tmp"):
                    os.chmod(dp, 0o1777)
                elif drel == "dev":
                    os.chmod(dp, 0o555)
                else:
                    os.chmod(dp, 0o755)
            for fn in files:
                fp = os.path.join(root, fn)
                if os.path.islink(fp):
                    continue
                frel = os.path.relpath(fp, stage).replace("\\", "/")
                if frel == "private/etc/master.passwd":
                    os.chmod(fp, 0o600)
                    continue
                is_exec = False
                try:
                    with open(fp, "rb") as bf:
                        mag = bf.read(4)
                    if mag in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"#!\x20/", b"#!/b", b"#!/u"):
                        is_exec = True
                except OSError:
                    pass
                if is_exec:
                    os.chmod(fp, 0o755)
                    exec_files.add(frel)
                else:
                    os.chmod(fp, 0o644)

        total_blocks = 0
        for root, dirs, files in os.walk(stage):
            total_blocks += (len(dirs) + 1) * 4096
            for fn in files:
                fp = os.path.join(root, fn)
                if os.path.islink(fp):
                    total_blocks += 4096
                    continue
                try:
                    sz = os.path.getsize(fp)
                    total_blocks += ((sz + 4095) // 4096) * 4096
                except OSError:
                    pass

        long_hold = os.path.join(td, "long_hold")
        os.makedirs(long_hold, exist_ok=True)
        deferred_dirs: list[str] = []
        deferred_links: list[tuple[str, str]] = []
        deferred_files: list[tuple[str, str, str]] = []
        for root, dirs, files in os.walk(stage, topdown=False):
            for fn in files:
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, stage).replace("\\", "/")
                tar_rel = "./" + rel
                if os.path.islink(fp):
                    lt = os.readlink(fp)
                    if len(tar_rel.encode("utf-8")) > 99 or len(lt.encode("utf-8")) > 99:
                        deferred_links.append((rel, lt))
                        os.remove(fp)
                elif len(tar_rel.encode("utf-8")) > 99:
                    hold_p = os.path.join(long_hold, f"f_{len(deferred_files)}")
                    shutil.move(fp, hold_p)
                    m_str = "0755" if rel in exec_files else ("0600" if rel == "private/etc/master.passwd" else "0644")
                    deferred_files.append((rel, hold_p, m_str))
            for dn in dirs:
                dp = os.path.join(root, dn)
                rel = os.path.relpath(dp, stage).replace("\\", "/")
                tar_rel = "./" + rel
                if os.path.islink(dp):
                    lt = os.readlink(dp)
                    if len(tar_rel.encode("utf-8")) > 99 or len(lt.encode("utf-8")) > 99:
                        deferred_links.append((rel, lt))
                        os.remove(dp)
                elif len(tar_rel.encode("utf-8")) > 99:
                    deferred_dirs.append(rel)
                    try:
                        os.rmdir(dp)
                    except OSError:
                        pass

        stage_tar = os.path.join(td, "stage.tar")
        a10_host.tar_create(stage_tar, stage, ustar=True)
        size_mb = min(125, int(total_blocks / 1048576) + 8)
        subprocess.check_call(["dd", "if=/dev/zero", f"of={work_dmg}", "bs=1M", f"count={size_mb}"], stderr=subprocess.DEVNULL)
        mkfs = a10_host.find_host_bin("mkfs.hfsplus") or "mkfs.hfsplus"
        subprocess.check_call([mkfs, "-s", "-v", "ygrinst18", work_dmg], env=env, stdout=subprocess.DEVNULL)
        r_ut = subprocess.run([hfsplus_bin, work_dmg, "untar", stage_tar], env=env, capture_output=True, text=True)
        if r_ut.returncode != 0:
            raise RuntimeError(f"hfsplus untar failed (rc={r_ut.returncode}):\n{r_ut.stdout[-600:]}\n{r_ut.stderr[-600:]}")

        def _ensure_hfs_parents(rel_p: str) -> None:
            parts = rel_p.strip("/").split("/")[:-1]
            cur = ""
            for seg in parts:
                cur = f"{cur}/{seg}" if cur else seg
                hfs("mkdir", cur, check=False)
                hfs("chmod", "0755", cur, check=False)
                hfs("chown", "0:0", cur, check=False)

        for drel in sorted(deferred_dirs, key=lambda x: x.count("/")):
            _ensure_hfs_parents(drel + "/_")
        for frel, hold_p, m_str in deferred_files:
            _ensure_hfs_parents(frel)
            hfs("rm", frel, check=False)
            hfs("add", hold_p, frel)
            hfs("chmod", m_str, frel)
            hfs("chown", "0:0", frel)
        for lrel, lt in deferred_links:
            _ensure_hfs_parents(lrel)
            hfs("rm", lrel, check=False)
            hfs("symlink", lrel, lt)
            hfs("chown", "0:0", lrel, check=False)

        for fix_d in (
            "/", "System", "System/Library", "System/Library/LaunchDaemons", "System/Library/xpc",
            "bin", "cores", "cores/usr", "cores/usr/lib", "private", "private/etc", "private/var",
            "private/var/run", "private/var/db", "sbin", "usr", "usr/bin", "usr/sbin", "usr/lib",
            "usr/libexec", "usr/local", "usr/local/bin", "mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9",
        ):
            hfs("chmod", "0755", fix_d, check=False)
            hfs("chown", "0:0", fix_d, check=False)
        hfs("chmod", "0555", "dev", check=False)
        hfs("chown", "0:80", "var", check=False)
        hfs("chown", "0:80", "private/var", check=False)
        hfs("mkdir", "tmp", check=False)
        hfs("chmod", "1777", "tmp", check=False)
        hfs("mkdir", "private/var/tmp", check=False)
        hfs("chmod", "1777", "private/var/tmp", check=False)
        for name, _ in bins_to_stage:
            hfs("chmod", "0755", f"usr/local/bin/{name}")

    fsck = a10_host.find_host_bin("fsck.hfsplus") or "fsck.hfsplus"
    for _ in range(3):
        subprocess.run([fsck, "-fy", work_dmg], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        chk = subprocess.run([fsck, "-fn", work_dmg], env=env, capture_output=True, text=True)
        if chk.returncode == 0:
            break
    else:
        raise RuntimeError(f"fsck.hfsplus failed on installer ramdisk (rc={chk.returncode}):\n{chk.stdout}\n{chk.stderr}")

    with open(work_dmg, "rb") as f:
        if f.read(4) != b"\x00\x00\x00\x00":
            raise RuntimeError("HFSX boot block non-zero!")
    if not is_hfs and os.path.getsize(work_dmg) > 126 * 1024 * 1024:
        raise RuntimeError(
            f"Stage 2 ramdisk exceeds 126 MiB upload budget ({os.path.getsize(work_dmg)} bytes)"
        )

    if not is_hfs:
        root_ls = subprocess.run([hfsplus_bin, work_dmg, "ls", "/"], env=env, capture_output=True, text=True)
        for ln in root_ls.stdout.splitlines():
            s = ln.strip()
            if not s or s.startswith(("/:", "Total ")):
                continue
            cols = s.split()
            if cols and cols[0] == "040775":
                raise RuntimeError(f"Ramdisk verification failed: group-writable root entry: {s}")
            if cols and cols[-1].endswith((".plist", ".strings", ".lproj", ".xpc")):
                raise RuntimeError(f"Ramdisk verification failed: truncated tar entry spilled into root: {s}")

    ru_verify = os.path.join(td, "verify_ru.plist")
    if hfs("extract", "System/Library/LaunchDaemons/com.apple.restored_update.plist", ru_verify, check=False).returncode != 0 or not os.path.isfile(ru_verify):
        raise RuntimeError("Ramdisk verification failed: com.apple.restored_update.plist unreadable after build")
    with open(ru_verify, "rb") as vf:
        vpl = plistlib.load(vf)
    if vpl.get("ProgramArguments") != ["/usr/local/bin/ygr_a10_installer"] or "Program" in vpl or vpl.get("Disabled"):
        raise RuntimeError(f"Ramdisk verification failed: invalid launchd plist {vpl!r}")

    os.makedirs(os.path.dirname(os.path.abspath(out_dmg)), exist_ok=True)
    shutil.move(work_dmg, out_dmg)
    print(f"OK built installer ramdisk: {out_dmg} ({os.path.getsize(out_dmg)/1048576:.1f} MB)")

def build_hfsx(stage_dir: str, out_dmg: str, size_mb: int) -> int:
    if os.path.exists(out_dmg):
        os.remove(out_dmg)
    subprocess.check_call(["dd", "if=/dev/zero", f"of={out_dmg}", "bs=1m", f"count={size_mb}"], stderr=subprocess.DEVNULL)
    dev = subprocess.check_output(
        ["hdiutil", "attach", "-nomount", "-imagekey", "diskimage-class=CRawDiskImage", out_dmg], text=True
    ).splitlines()[0].split()[0]
    try:
        rdev = dev.replace("/dev/disk", "/dev/rdisk", 1)
        subprocess.check_call(["newfs_hfs", "-s", "-v", "ygrinst18", rdev], stdout=subprocess.DEVNULL)
    finally:
        subprocess.check_call(["hdiutil", "detach", dev], stdout=subprocess.DEVNULL)

    mnt = out_dmg + ".mnt"
    os.makedirs(mnt, exist_ok=True)
    dev = subprocess.check_output(
        ["hdiutil", "attach", "-nobrowse", "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, out_dmg], text=True
    ).splitlines()[0].split()[0]
    try:
        subprocess.check_call(["ditto", "--hfsCompression", "--noextattr", "--noqtn", "--noacl", stage_dir, mnt])
        used_kb = int(subprocess.check_output(["df", "-k", mnt], text=True).splitlines()[1].split()[2])
        subprocess.check_call(["sync"])
    finally:
        subprocess.check_call(["hdiutil", "detach", dev], stdout=subprocess.DEVNULL)
        os.rmdir(mnt)
    return used_kb

def build_installer_ramdisk(rd_im4p: str, img4_bin: str, hfsplus_bin: str, out_dmg: str, target_ios: str = "17.0", include_split: bool = True) -> None:
    ents = os.path.join(SPLIT_SRC, "ygr_split.entitlements.plist")
    with tempfile.TemporaryDirectory() as td:
        inst_bin = os.path.join(td, "ygr_a10_installer")
        compile_ios_bin(os.path.join(INST_SRC, "ygr_a10_installer.c"), inst_bin, "com.yigitzra1n.a10installer", ents, ios_ver=target_ios)
        bins_to_stage = [("ygr_a10_installer", inst_bin)]
        if include_split:
            split_bin = os.path.join(td, "ygr_apfs_split")
            compile_ios_bin(
                os.path.join(SPLIT_SRC, "ygr_split.c"), split_bin, "com.yigitzra1n.apfssplit", ents,
                ios_ver=target_ios,
            )
            bins_to_stage.append(("ygr_apfs_split", split_bin))

        apple_dmg = os.path.join(td, "apple_rd.dmg")
        subprocess.check_call([img4_bin, "-i", rd_im4p, "-o", apple_dmg], env=a10_host.tool_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if a10_host.IS_LINUX:
            _build_installer_ramdisk_linux(apple_dmg, hfsplus_bin, bins_to_stage, out_dmg, td)
            return

        mnt = os.path.join(td, "mnt_src")
        stage = os.path.join(td, "stage")
        os.makedirs(mnt)
        os.makedirs(stage)

        dev = subprocess.check_output(
            ["hdiutil", "attach", "-readonly", "-nobrowse", "-owners", "on",
             "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, apple_dmg], text=True
        ).splitlines()[0].split()[0]
        try:
            rd_tar = os.path.join(td, "rd.tar")
            subprocess.check_call([
                "tar", "--no-mac-metadata", "--no-xattrs", "--no-acls",
                "-cf", rd_tar, "-C", mnt,
                "--exclude", "./usr/standalone/firmware",
                "--exclude", "./usr/lib/updaters",
                "--exclude", "./usr/local/bin/restored_update",
                "--exclude", "./private/etc/master.passwd",
                "--exclude", "./.fseventsd",
                ".",
            ])
        finally:
            subprocess.check_call(["hdiutil", "detach", dev, "-force"], stdout=subprocess.DEVNULL)

        dev2 = subprocess.check_output(
            ["hdiutil", "attach", "-readonly", "-nobrowse",
             "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, apple_dmg], text=True
        ).splitlines()[0].split()[0]
        master_passwd = os.path.join(td, "master.passwd")
        try:
            shutil.copyfile(os.path.join(mnt, "private", "etc", "master.passwd"), master_passwd)
        finally:
            subprocess.check_call(["hdiutil", "detach", dev2, "-force"], stdout=subprocess.DEVNULL)

        subprocess.check_call(["tar", "-xf", rd_tar, "-C", stage])
        mp_dst = os.path.join(stage, "private", "etc", "master.passwd")
        os.makedirs(os.path.dirname(mp_dst), exist_ok=True)
        shutil.copyfile(master_passwd, mp_dst)
        os.chmod(mp_dst, 0o600)

        for name, src in bins_to_stage:
            dst = os.path.join(stage, "usr", "local", "bin", name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            os.chmod(dst, 0o755)
        with open(os.path.join(stage, "usr", "local", "bin", ".ygr_rd_v6"), "w", encoding="utf-8") as mf:
            mf.write("v6\n")

        os.makedirs(os.path.join(stage, "cores", "usr", "lib"), exist_ok=True)
        for lp, target in [
            (os.path.join(stage, "cores", "ploosh"), "/sbin/launchd"),
            (os.path.join(stage, "cores", "usr", "lib", "dyld"), "/usr/lib/dyld"),
            (os.path.join(stage, "usr", "libexec", "init_data_protection"), "seputil"),
            (os.path.join(stage, "private", "xarts"), "/mnt7"),
        ]:
            if os.path.lexists(lp):
                os.remove(lp)
            os.symlink(target, lp)
        for mdir in ("mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9"):
            os.makedirs(os.path.join(stage, mdir), exist_ok=True)

        ru_plist = os.path.join(stage, "System", "Library", "LaunchDaemons", "com.apple.restored_update.plist")
        _write_restored_update_plist(ru_plist, ru_plist if os.path.isfile(ru_plist) else None)
        os.chmod(ru_plist, 0o644)

        tmp_dmg = os.path.join(td, "ygr_inst.dmg")
        used_kb = build_hfsx(stage, tmp_dmg, 270)
        final_mb = int(used_kb / 1024 * 1.12) + 14
        build_hfsx(stage, tmp_dmg, final_mb)

        with open(tmp_dmg, "rb") as f:
            assert f.read(4) == b"\x00\x00\x00\x00", "HFSX boot block non-zero!"

        for root, dirs, files in os.walk(stage):
            for name in dirs + files:
                rel = os.path.relpath(os.path.join(root, name), stage)
                subprocess.check_call([hfsplus_bin, tmp_dmg, "chown", "0:0", rel], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.call([hfsplus_bin, tmp_dmg, "chown", "0:80", "var"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        os.makedirs(os.path.dirname(os.path.abspath(out_dmg)), exist_ok=True)
        shutil.move(tmp_dmg, out_dmg)
        print(f"OK built installer ramdisk: {out_dmg} ({os.path.getsize(out_dmg)/1048576:.1f} MB)")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rd-im4p", required=True)
    ap.add_argument("--img4", default=a10_host.find_host_bin("img4") or os.path.join(V5_ROOT, "tools", "host_bin", "img4"))
    ap.add_argument("--hfsplus", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--target-ios", default="17.0")
    ap.add_argument("--no-split", action="store_true")
    args = ap.parse_args()
    build_installer_ramdisk(args.rd_im4p, args.img4, args.hfsplus, args.out, target_ios=args.target_ios, include_split=not args.no_split)
