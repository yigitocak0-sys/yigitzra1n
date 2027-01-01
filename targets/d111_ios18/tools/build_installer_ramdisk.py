#!/usr/bin/env python3
from __future__ import annotations
import argparse
import hashlib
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

def current_ramdisk_stamp(include_split: bool = True) -> str:
    h = hashlib.sha256()
    srcs = [
        os.path.join(INST_SRC, "ygr_a10_installer.c"),
        os.path.join(SPLIT_SRC, "ygr_split.entitlements.plist"),
        os.path.abspath(__file__),
    ]
    if include_split:
        srcs.append(os.path.join(SPLIT_SRC, "ygr_split.c"))
    for sp in srcs:
        h.update(os.path.basename(sp).encode("utf-8") + b"\0")
        with open(sp, "rb") as sf:
            h.update(sf.read())
        h.update(b"\0")
    return f"v7:{h.hexdigest()[:24]}\n"

def _write_restored_update_plist(dst_path: str, existing_path: str | None = None) -> None:
    _ = existing_path
    pl = {
        "EnablePressuredExit": False,
        "EnvironmentVariables": dict(DEFAULT_RESTORED_UPDATE_PLIST["EnvironmentVariables"]),
        "KeepAlive": True,
        "Label": "com.apple.restored_update",
        "POSIXSpawnType": "Interactive",
        "ProgramArguments": ["/usr/local/bin/ygr_a10_installer"],
        "RunAtLoad": True,
        "StandardErrorPath": "/dev/console",
        "StandardOutPath": "/dev/console",
        "Umask": 0,
    }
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
            if magic in (0xBEBAFECA, 0xBFBAFECA):
                is_64 = magic == 0xBFBAFECA
                nfat = struct.unpack_from(">I", hdr, 4)[0]
                f.seek(8)
                off_arch = 0
                for _ in range(min(nfat, 16)):
                    ent = f.read(32 if is_64 else 20)
                    if len(ent) < (32 if is_64 else 20):
                        break
                    if is_64:
                        cputype, _, aoff, _, _, _ = struct.unpack(">2I2Q2I", ent)
                    else:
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
    want = {0xC, 0x80000018, 0x8000001F, 0x20, 0x80000023}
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
    mandatory_roots = [
        "sbin/launchd", "usr/lib/dyld", "usr/libexec/xpcproxy",
        "usr/local/bin/ygr_a10_installer", "usr/local/bin/ygr_apfs_split",
        "sbin/mount", "sbin/mount_apfs", "sbin/umount", "sbin/newfs_apfs",
        "sbin/reboot", "usr/sbin/nvram",
        "System/Library/Filesystems/apfs.fs/apfs_invert",
        "System/Library/Filesystems/apfs.fs/apfs.util",
    ]
    missing_mandatory = [r for r in mandatory_roots if not os.path.lexists(os.path.join(stage, r))]
    if missing_mandatory:
        raise RuntimeError("Stage 2 ramdisk missing mandatory binaries: " + ", ".join(missing_mandatory))
    roots = mandatory_roots + [
        "sbin/mount_tmpfs", "sbin/mount_hfs", "sbin/fsck_hfs", "sbin/newfs_hfs",
        "sbin/halt", "sbin/fsck", "sbin/fsck_apfs",
        "usr/sbin/syslogd", "usr/libexec/seputil",
        "bin/cat", "bin/ln", "bin/mkdir", "bin/mv", "bin/rm",
        "System/Library/Filesystems/hfs.fs/fsck_hfs",
        "System/Library/Filesystems/hfs.fs/mount_hfs",
        "System/Library/Filesystems/hfs.fs/hfs.util",
        "System/Library/Filesystems/hfs.fs/newfs_hfs",
        "System/Library/Filesystems/apfs.fs/apfs_migrator",
        "System/Library/PrivateFrameworks/APFS.framework/APFS",
        "System/Library/PrivateFrameworks/CoreServicesInternal.framework/CoreServicesInternal",
        "System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",
        "System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
        "System/Library/Frameworks/IOKit.framework/IOKit",
        "System/Library/Frameworks/IOKit.framework/Versions/A/IOKit",
        "System/Library/Extensions/IOUSBDeviceFamily.kext/PlugIns/IOUSBDeviceLib.plugin/IOUSBDeviceLib",
        "System/Library/Extensions/IOUSBHostFamily.kext/PlugIns/IOUSBLib.bundle/IOUSBLib",
        "System/Library/PrivateFrameworks/MobileDevice.framework/MobileDevice",
        "System/Library/PrivateFrameworks/MobileDevice.framework/Versions/A/MobileDevice",
        "System/Library/PrivateFrameworks/LockdownMode.framework/LockdownMode",
        "usr/libexec/PurpleReverseProxy",
        "usr/local/bin/PurpleReverseProxy",
        "usr/libexec/usbmuxd",
        "usr/sbin/usbmuxd",
        "usr/local/bin/usbmuxd",
        "usr/lib/liblockdown.dylib",
        "usr/lib/libusbmuxd.dylib",
        "usr/lib/libdl.dylib",
        "usr/lib/system/libdyld.dylib",
        "usr/lib/libSystem.B.dylib",
        "usr/lib/libobjc-trampolines.dylib",
        "usr/lib/system/liblaunch.dylib",
        "usr/lib/libimage4.dylib",
    ]
    ld_dir = os.path.join(stage, "System/Library/LaunchDaemons")
    if os.path.isdir(ld_dir):
        ld_need = ("purplereverseproxy", "usbmux", "lockdown", "restored", "usb", "syslog")
        for fn in os.listdir(ld_dir):
            if not fn.endswith(".plist"):
                continue
            if not any(tok in fn.lower() for tok in ld_need):
                continue
            try:
                with open(os.path.join(ld_dir, fn), "rb") as plf:
                    pl = plistlib.load(plf)
            except Exception:
                continue
            if not isinstance(pl, dict):
                continue
            prog = pl.get("Program")
            pargs = pl.get("ProgramArguments")
            if isinstance(prog, str) and prog.startswith("/"):
                roots.append(prog.lstrip("/"))
            if isinstance(pargs, list) and pargs and isinstance(pargs[0], str) and pargs[0].startswith("/"):
                roots.append(pargs[0].lstrip("/"))
    keep: set[str] = {
        "usr/local/bin/.ygr_rd_v7",
    }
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

    keep_prefixes = (
        "private/etc/",
        "etc/",
        "cores/",
        "System/Library/LaunchDaemons/",
        "System/Library/xpc/",
        "System/Library/Extensions/IOUSBDeviceFamily.kext/PlugIns/",
        "System/Library/Extensions/IOUSBHostFamily.kext/PlugIns/",
    )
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
        for fn in files:
            fp = os.path.join(root_d, fn)
            if os.path.islink(fp):
                rel = os.path.relpath(fp, stage).replace("\\", "/")
                if rel == "private/xarts":
                    continue
                tgt = os.readlink(fp)
                nxt = tgt.lstrip("/") if tgt.startswith("/") else os.path.normpath(os.path.join(os.path.dirname(rel), tgt))
                if not os.path.lexists(os.path.join(stage, nxt)):
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
        if root_d == stage:
            continue
        rel = os.path.relpath(root_d, stage).replace("\\", "/")
        if rel in (
            "cores", "mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9",
            "dev", "tmp", "var", "private/var", "private/var/run", "private/var/tmp", "private/var/db", "private/etc",
            "usr/bin", "usr/local/lib",
        ):
            continue
        try:
            if not os.listdir(root_d):
                os.rmdir(root_d)
        except OSError:
            pass
    print(f"  [apfs->hfsx] pruned {pruned_bytes/1048576:.1f} MB unused ramdisk files (kept {len(keep)} essential Mach-O deps)", flush=True)

def _fix_and_verify_hfsx_catalog_modes(dmg_path: str) -> None:
    with open(dmg_path, "r+b") as f:
        f.seek(1024)
        vh = f.read(512)
        sig, ver = struct.unpack_from(">2sH", vh, 0)
        if sig not in (b"HX", b"H+") or ver not in (4, 5):
            raise RuntimeError(f"Unexpected HFS volume signature {sig!r} v{ver}")
        block_size = struct.unpack_from(">I", vh, 40)[0]
        cat_fork = vh[272:352]
        cat_lsize, _, cat_total_blks = struct.unpack_from(">QII", cat_fork, 0)
        extents: list[tuple[int, int]] = []
        mapped_blks = 0
        for j in range(8):
            sb, bc = struct.unpack_from(">II", cat_fork, 16 + j * 8)
            if bc:
                extents.append((sb, bc))
                mapped_blks += bc
        if mapped_blks != cat_total_blks or cat_lsize == 0:
            raise RuntimeError(f"Catalog fork has unmapped overflow extents ({mapped_blks} != {cat_total_blks})")

        def cat_to_phys(cat_off: int) -> int:
            blk_idx = cat_off // block_size
            in_blk = cat_off % block_size
            acc = 0
            for sb, bc in extents:
                if blk_idx < acc + bc:
                    return (sb + (blk_idx - acc)) * block_size + in_blk
                acc += bc
            raise RuntimeError(f"Catalog offset out of range: {cat_off}")

        cat_buf = bytearray()
        for sb, bc in extents:
            f.seek(sb * block_size)
            cat_buf.extend(f.read(bc * block_size))

        _, _, _, first_leaf, last_leaf, node_size = struct.unpack_from(">HIIIIH", cat_buf, 14)
        actual_all: dict[int, int] = {}
        actual_sub: dict[int, int] = {}
        idx = first_leaf
        prev = 0
        while idx:
            n_off = idx * node_size
            node = cat_buf[n_off : n_off + node_size]
            if node[8] != 0xFF or struct.unpack_from(">I", node, 4)[0] != prev:
                raise RuntimeError(f"Corrupt HFSX catalog leaf chain at node {idx}")
            nrecs = struct.unpack_from(">H", node, 10)[0]
            for j in range(nrecs):
                rec_off = struct.unpack_from(">H", node, node_size - 2 * (j + 1))[0]
                key_len = struct.unpack_from(">H", node, rec_off)[0]
                parent_cnid = struct.unpack_from(">I", node, rec_off + 2)[0]
                val_off = rec_off + 2 + key_len
                if val_off & 1:
                    val_off += 1
                kind = struct.unpack_from(">H", node, val_off)[0]
                if kind in (1, 2):
                    actual_all[parent_cnid] = actual_all.get(parent_cnid, 0) + 1
                    if kind == 1:
                        actual_sub[parent_cnid] = actual_sub.get(parent_cnid, 0) + 1
            prev = idx
            idx = struct.unpack_from(">I", node, 0)[0]
        if prev != last_leaf:
            raise RuntimeError(f"HFSX catalog pre-scan incomplete ({prev}/{last_leaf})")

        idx = first_leaf
        prev = 0
        patched = 0
        saw_root = False
        while idx:
            n_off = idx * node_size
            node = cat_buf[n_off : n_off + node_size]
            nrecs = struct.unpack_from(">H", node, 10)[0]
            for j in range(nrecs):
                rec_off = struct.unpack_from(">H", node, node_size - 2 * (j + 1))[0]
                key_len = struct.unpack_from(">H", node, rec_off)[0]
                val_off = rec_off + 2 + key_len
                if val_off & 1:
                    val_off += 1
                kind = struct.unpack_from(">H", node, val_off)[0]
                if kind not in (1, 2):
                    continue
                cnid = struct.unpack_from(">I", node, val_off + 8)[0]
                uid, gid, af, of, mode = struct.unpack_from(">IIBBH", node, val_off + 32)
                new_uid, new_gid, new_mode = uid, gid, mode
                if kind == 1:
                    if cnid == 2:
                        saw_root = True
                        new_uid, new_gid, new_mode = 0, 0, 0o040755
                    elif (mode & 0o170000) != 0o040000 or (mode & 0o7777) == 0:
                        new_mode = 0o040755
                    flags = struct.unpack_from(">H", node, val_off + 2)[0]
                    valence = struct.unpack_from(">I", node, val_off + 4)[0]
                    fcount = struct.unpack_from(">I", node, val_off + 84)[0]
                    want_val = actual_all.get(cnid, 0)
                    want_fc = actual_sub.get(cnid, 0)
                    want_flags = flags | 0x0010 if (cnid == 2 or (flags & 0x0010) or want_fc > 0) else flags
                    if (flags != want_flags) or (valence != want_val):
                        hdr_patch = struct.pack(">HI", want_flags, want_val)
                        f.seek(cat_to_phys(n_off + val_off + 2))
                        f.write(hdr_patch)
                        cat_buf[n_off + val_off + 2 : n_off + val_off + 8] = hdr_patch
                        patched += 1
                    if ((want_flags & 0x0010) and fcount != want_fc) or (not (want_flags & 0x0010) and fcount != 0):
                        fc_patch = struct.pack(">I", want_fc if (want_flags & 0x0010) else 0)
                        f.seek(cat_to_phys(n_off + val_off + 84))
                        f.write(fc_patch)
                        cat_buf[n_off + val_off + 84 : n_off + val_off + 88] = fc_patch
                        patched += 1
                elif kind == 2:
                    finfo_tc = bytes(node[val_off + 48 : val_off + 56])
                    if (mode & 0o170000) == 0o120000 or finfo_tc == b"slnkrhap":
                        new_mode = 0o120755
                    elif (mode & 0o170000) != 0o100000 or (mode & 0o7777) == 0:
                        new_mode = 0o100644
                if (new_uid, new_gid, new_mode) != (uid, gid, mode):
                    raw_bsd = struct.pack(">IIBBH", new_uid, new_gid, af, of, new_mode)
                    phys = cat_to_phys(n_off + val_off + 32)
                    f.seek(phys)
                    f.write(raw_bsd)
                    cat_buf[n_off + val_off + 32 : n_off + val_off + 44] = raw_bsd
                    patched += 1
            prev = idx
            idx = struct.unpack_from(">I", node, 0)[0]
        if prev != last_leaf or not saw_root:
            raise RuntimeError(f"HFSX catalog traversal incomplete (saw_root={saw_root}, last={prev}/{last_leaf})")
        f.flush()
        os.fsync(f.fileno())

        idx = first_leaf
        root_mode = 0
        zero_modes = 0
        while idx:
            n_off = idx * node_size
            phys_node = cat_to_phys(n_off)
            f.seek(phys_node)
            node = f.read(node_size)
            nrecs = struct.unpack_from(">H", node, 10)[0]
            for j in range(nrecs):
                rec_off = struct.unpack_from(">H", node, node_size - 2 * (j + 1))[0]
                key_len = struct.unpack_from(">H", node, rec_off)[0]
                val_off = rec_off + 2 + key_len
                if val_off & 1:
                    val_off += 1
                kind = struct.unpack_from(">H", node, val_off)[0]
                if kind in (1, 2):
                    cnid = struct.unpack_from(">I", node, val_off + 8)[0]
                    mode = struct.unpack_from(">H", node, val_off + 42)[0]
                    if mode == 0:
                        zero_modes += 1
                    if cnid == 2:
                        root_mode = mode
            idx = struct.unpack_from(">I", node, 0)[0]
        if root_mode != 0o040755 or zero_modes != 0:
            raise RuntimeError(f"HFSX root/catalog mode verification failed: root={oct(root_mode)} zero_modes={zero_modes}")
        if patched:
            print(f"  [apfs->hfsx] normalized {patched} HFSX catalog BSD mode records (root CNID=2 -> 040755)", flush=True)

def _make_decmpfs_type4_rf(raw: bytes) -> tuple[bytes, bytes]:
    import zlib
    chunk_sz = 65536
    chunks: list[bytes] = []
    for i in range(0, len(raw), chunk_sz):
        blk = raw[i : i + chunk_sz]
        comp = zlib.compress(blk, 6)
        chunks.append((b"\xff" + blk) if len(comp) >= len(blk) else comp)
    num = len(chunks)
    cur = 4 + num * 8
    tbl = bytearray(struct.pack("<I", num))
    body = bytearray()
    for comp in chunks:
        tbl.extend(struct.pack("<II", cur, len(comp)))
        body.extend(comp)
        cur += len(comp)
    cmp_stream = bytes(tbl) + bytes(body)
    data_len = 4 + len(cmp_stream)
    data_off = 0x100
    map_off = data_off + data_len
    rsrc_map = (
        b"\x00" * 24
        + struct.pack(">HHH4sI", 0x1C, 0x32, 0, b"cmpf", 0xA)
        + struct.pack("<Q", 0xFFFF0100)
        + b"\x00" * 4
    )
    hdr = struct.pack(">IIII", data_off, map_off, data_len, 50) + b"\x00" * (0x100 - 16)
    return struct.pack("<4sIQ", b"fpmc", 4, len(raw)), hdr + struct.pack(">I", len(cmp_stream)) + cmp_stream + rsrc_map

def _apply_hfsx_decmpfs_type4(dmg_path: str, payloads_by_rel: dict[str, tuple[bytes, bytes, str]]) -> None:
    import zlib
    if not payloads_by_rel:
        return
    with open(dmg_path, "r+b") as f:
        f.seek(1024)
        vh = bytearray(f.read(512))
        sig, ver = struct.unpack_from(">2sH", vh, 0)
        if sig not in (b"HX", b"H+") or ver not in (4, 5):
            raise RuntimeError(f"Unexpected HFS volume signature {sig!r} v{ver}")
        bsize = struct.unpack_from(">I", vh, 40)[0]
        total_blks = struct.unpack_from(">I", vh, 44)[0]
        free_blks = struct.unpack_from(">I", vh, 48)[0]

        def fork_extents(buf: bytes | bytearray, off: int) -> list[tuple[int, int]]:
            _, _, tb = struct.unpack_from(">QII", buf, off)
            exts: list[tuple[int, int]] = []
            mapped = 0
            for j in range(8):
                sb, bc = struct.unpack_from(">II", buf, off + 16 + j * 8)
                if bc:
                    exts.append((sb, bc))
                    mapped += bc
            if mapped != tb:
                raise RuntimeError(f"Fork has unmapped overflow extents ({mapped} != {tb})")
            return exts

        def read_fork(exts: list[tuple[int, int]]) -> bytearray:
            out = bytearray()
            for sb, bc in exts:
                f.seek(sb * bsize)
                out.extend(f.read(bc * bsize))
            return out

        def write_fork(exts: list[tuple[int, int]], buf: bytearray) -> None:
            pos = 0
            for sb, bc in exts:
                n = bc * bsize
                f.seek(sb * bsize)
                f.write(buf[pos : pos + n])
                pos += n

        alloc_exts = fork_extents(vh, 112)
        cat_exts = fork_extents(vh, 272)
        attr_exts = fork_extents(vh, 352)
        if not attr_exts:
            raise RuntimeError("HFSX volume missing Attributes B-tree fork")

        bitmap = read_fork(alloc_exts)
        cat_buf = read_fork(cat_exts)
        attr_buf = read_fork(attr_exts)

        _, _, _, c_fl, c_ll, c_nsz = struct.unpack_from(">HIIIIH", cat_buf, 14)
        a_nsz = struct.unpack_from(">H", attr_buf, 32)[0]
        a_tot = struct.unpack_from(">I", attr_buf, 36)[0]
        a_fl = struct.unpack_from(">I", attr_buf, 24)[0]
        map_off = struct.unpack_from(">H", attr_buf, a_nsz - 6)[0]
        if map_off < 120 or map_off >= a_nsz - 6:
            raise RuntimeError(f"Unexpected Attributes B-tree map record offset: {map_off}")

        def alloc_run(n_blks: int) -> int:
            run = 0
            start = 0
            for b in range(total_blks):
                used = (bitmap[b >> 3] >> (7 - (b & 7))) & 1
                if not used:
                    if run == 0:
                        start = b
                    run += 1
                    if run == n_blks:
                        for x in range(start, start + n_blks):
                            bitmap[x >> 3] |= 1 << (7 - (x & 7))
                        return start
                else:
                    run = 0
            raise RuntimeError(f"HFSX out of contiguous space for {n_blks} blocks")

        records: list[tuple[int, str, int, bytes]] = []
        idx = a_fl
        while idx:
            no = idx * a_nsz
            nrecs = struct.unpack_from(">H", attr_buf, no + 10)[0]
            for j in range(nrecs):
                ro = struct.unpack_from(">H", attr_buf, no + a_nsz - 2 * (j + 1))[0]
                kl = struct.unpack_from(">H", attr_buf, no + ro)[0]
                _, fid, sblk, anl = struct.unpack_from(">HIIH", attr_buf, no + ro + 2)
                an = bytes(attr_buf[no + ro + 14 : no + ro + 14 + anl * 2]).decode("utf-16be", "ignore")
                vo = ro + 2 + kl + ((ro + 2 + kl) & 1)
                alen = struct.unpack_from(">I", attr_buf, no + vo + 12)[0]
                records.append((fid, an, sblk, bytes(attr_buf[no + ro : no + vo + 16 + alen])))
            idx = struct.unpack_from(">I", attr_buf, no)[0]

        entries: dict[tuple[int, str], tuple[int, int, int, int]] = {}
        children: dict[int, list[tuple[str, int, int]]] = {}
        idx = c_fl
        prev = 0
        while idx:
            no = idx * c_nsz
            if cat_buf[no + 8] != 0xFF or struct.unpack_from(">I", cat_buf, no + 4)[0] != prev:
                raise RuntimeError(f"Corrupt HFSX catalog leaf chain at node {idx}")
            nrecs = struct.unpack_from(">H", cat_buf, no + 10)[0]
            for j in range(nrecs):
                ro = struct.unpack_from(">H", cat_buf, no + c_nsz - 2 * (j + 1))[0]
                kl = struct.unpack_from(">H", cat_buf, no + ro)[0]
                parent = struct.unpack_from(">I", cat_buf, no + ro + 2)[0]
                nl = struct.unpack_from(">H", cat_buf, no + ro + 6)[0]
                nm = bytes(cat_buf[no + ro + 8 : no + ro + 8 + nl * 2]).decode("utf-16be", "ignore")
                vo = ro + 2 + kl + ((ro + 2 + kl) & 1)
                kind = struct.unpack_from(">H", cat_buf, no + vo)[0]
                if kind in (1, 2):
                    cnid = struct.unpack_from(">I", cat_buf, no + vo + 8)[0]
                    entries[(parent, nm)] = (kind, cnid, no, vo)
                    if kind == 1:
                        children.setdefault(parent, []).append((nm, cnid, kind))
            prev = idx
            idx = struct.unpack_from(">I", cat_buf, no)[0]
        if prev != c_ll:
            raise RuntimeError(f"HFSX catalog scan incomplete ({prev}/{c_ll})")

        anb = "com.apple.decmpfs".encode("utf-16be")
        applied: list[tuple[str, int, int, int, str]] = []
        for rel, (aval, rf, orig_sha) in sorted(payloads_by_rel.items()):
            parts = rel.strip("/").split("/")
            cur = 2
            for seg in parts[:-1]:
                hit = entries.get((cur, seg))
                if not hit or hit[0] != 1:
                    raise RuntimeError(f"Missing parent directory for decmpfs target: {rel}")
                cur = hit[1]
            fhit = entries.get((cur, parts[-1]))
            if not fhit or fhit[0] != 2:
                raise RuntimeError(f"Missing file record for decmpfs target: {rel}")
            _, cnid, no, vo = fhit
            nb = (len(rf) + bsize - 1) // bsize
            sb = alloc_run(nb)
            free_blks -= nb
            f.seek(sb * bsize)
            f.write(rf + b"\x00" * (nb * bsize - len(rf)))
            flags = struct.unpack_from(">H", cat_buf, no + vo + 2)[0]
            struct.pack_into(">H", cat_buf, no + vo + 2, flags | 0x0004)
            cat_buf[no + vo + 41] |= 0x20
            cat_buf[no + vo + 88 : no + vo + 168] = b"\x00" * 80
            rf_fork = bytearray(80)
            struct.pack_into(">QIIII", rf_fork, 0, len(rf), 0, nb, sb, nb)
            cat_buf[no + vo + 168 : no + vo + 248] = rf_fork
            rec = (
                struct.pack(">HHIIH", 12 + len(anb), 0, cnid, 0, len("com.apple.decmpfs"))
                + anb
                + struct.pack(">IIII", 0x10, 0, 0, len(aval))
                + aval
            )
            records = [r for r in records if not (r[0] == cnid and r[1] == "com.apple.decmpfs")]
            records.append((cnid, "com.apple.decmpfs", 0, rec))
            applied.append((rel, sb, len(rf), struct.unpack_from("<Q", aval, 8)[0], orig_sha))

        records.sort(key=lambda r: (r[0], r[1].encode("utf-16be"), r[2]))
        leaf = bytearray(a_nsz)
        struct.pack_into(">IIBBH", leaf, 0, 0, 0, 0xFF, 1, len(records))
        pos = 14
        offs: list[int] = []
        for _, _, _, rec in records:
            if pos + len(rec) + (len(offs) + 2) * 2 > a_nsz:
                raise RuntimeError("Attributes B-tree leaf node overflow")
            offs.append(pos)
            leaf[pos : pos + len(rec)] = rec
            pos += len(rec)
            if pos & 1:
                pos += 1
        offs.append(pos)
        for j, o in enumerate(offs):
            struct.pack_into(">H", leaf, a_nsz - 2 * (j + 1), o)
        attr_buf[a_nsz : a_nsz * 2] = leaf
        struct.pack_into(">HIIIIH", attr_buf, 14, 1, 1, len(records), 1, 1, a_nsz)
        struct.pack_into(">II", attr_buf, 36, a_tot, a_tot - 2)
        attr_buf[map_off] |= 0xC0

        struct.pack_into(">I", vh, 48, free_blks)
        write_fork(alloc_exts, bitmap)
        write_fork(cat_exts, cat_buf)
        write_fork(attr_exts, attr_buf)
        f.seek(1024)
        f.write(vh)
        f.seek(-1024, os.SEEK_END)
        f.write(vh)
        f.flush()
        os.fsync(f.fileno())

        for rel, sb, rf_len, want_sz, want_sha in applied:
            f.seek(sb * bsize)
            rf = f.read(rf_len)
            doff, moff, dlen, mlen = struct.unpack_from(">IIII", rf, 0)
            if doff != 0x100 or mlen != 50 or moff != doff + dlen:
                raise RuntimeError(f"decmpfs RF header verify failed for {rel}")
            cs_len = struct.unpack_from(">I", rf, doff)[0]
            cs = rf[doff + 4 : doff + 4 + cs_len]
            nchk = struct.unpack_from("<I", cs, 0)[0]
            h = hashlib.sha256()
            got_sz = 0
            for ci in range(nchk):
                coff, clen = struct.unpack_from("<II", cs, 4 + ci * 8)
                blk = cs[coff : coff + clen]
                raw_blk = blk[1:] if blk[:1] == b"\xff" else zlib.decompress(blk)
                h.update(raw_blk)
                got_sz += len(raw_blk)
            if got_sz != want_sz or h.hexdigest() != want_sha:
                raise RuntimeError(f"decmpfs content verify failed for {rel}: size={got_sz}/{want_sz}")
    print(f"  [apfs->hfsx] applied decmpfs type 4 (zlib) to {len(applied)} large Mach-O files", flush=True)

def _build_installer_ramdisk_linux(apple_dmg: str, hfsplus_bin: str, bins_to_stage: list[tuple[str, str]], out_dmg: str, td: str, stamp_txt: str) -> None:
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
        v7_mark = os.path.join(td, ".ygr_rd_v7")
        open(v7_mark, "w", encoding="utf-8").write(stamp_txt)
        hfs("rm", "usr/local/bin/.ygr_rd_v5", check=False)
        hfs("rm", "usr/local/bin/.ygr_rd_v6", check=False)
        hfs("rm", "usr/local/bin/.ygr_rd_v7", check=False)
        hfs("add", v7_mark, "usr/local/bin/.ygr_rd_v7")
        hfs("chmod", "0644", "usr/local/bin/.ygr_rd_v7")
        hfs("chown", "0:0", "usr/local/bin/.ygr_rd_v7")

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
        with open(os.path.join(stage, "usr", "local", "bin", ".ygr_rd_v7"), "w", encoding="utf-8") as mf:
            mf.write(stamp_txt)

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
        for mdir in (
            "mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9", "dev",
            "private/var/run", "private/var/tmp", "private/var/db", "usr/bin", "usr/local/lib",
        ):
            os.makedirs(os.path.join(stage, mdir), exist_ok=True)

        ru_plist = os.path.join(stage, "System", "Library", "LaunchDaemons", "com.apple.restored_update.plist")
        _write_restored_update_plist(ru_plist, ru_plist if os.path.isfile(ru_plist) else None)
        os.chmod(ru_plist, 0o644)

        _prune_stage2_linux(stage)

        decmpfs_payloads: dict[str, tuple[bytes, bytes, str]] = {}
        decmpfs_targets = (
            "System/Library/Frameworks/Foundation.framework/Foundation",
            "System/Library/Frameworks/Network.framework/Network",
            "System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",
            "usr/lib/swift/libswiftCore.dylib",
            "System/Library/Frameworks/CFNetwork.framework/CFNetwork",
        )
        rf_extra_bytes = 0
        for drel in decmpfs_targets:
            dp = os.path.join(stage, drel)
            if os.path.isfile(dp) and not os.path.islink(dp):
                raw_d = open(dp, "rb").read()
                if len(raw_d) > 65536:
                    aval, rf = _make_decmpfs_type4_rf(raw_d)
                    if len(rf) + 8192 < len(raw_d):
                        decmpfs_payloads[drel] = (aval, rf, hashlib.sha256(raw_d).hexdigest())
                        rf_extra_bytes += ((len(rf) + 4095) // 4096) * 4096
                        open(dp, "wb").close()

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
                is_exec = frel in decmpfs_payloads
                if not is_exec:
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
            total_blocks += 4096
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
        size_mb = (total_blocks + rf_extra_bytes + 1048575) // 1048576 + 10
        if size_mb > 125:
            raise RuntimeError(f"Stage 2 ramdisk needs {size_mb} MiB (exceeds 125 MiB PongoOS upload budget)")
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

        hfs("mkdir", "private/var", check=False)
        hfs("mkdir", "private/var/run", check=False)
        hfs("mkdir", "private/var/db", check=False)
        hfs("mkdir", "usr/bin", check=False)
        hfs("mkdir", "usr/local/lib", check=False)
        for fix_d in (
            "/", "System", "System/Library", "System/Library/LaunchDaemons", "System/Library/xpc",
            "bin", "cores", "cores/usr", "cores/usr/lib", "private", "private/etc", "private/var",
            "private/var/run", "private/var/db", "sbin", "usr", "usr/bin", "usr/sbin", "usr/lib",
            "usr/libexec", "usr/local", "usr/local/bin", "usr/local/lib",
            "mnt1", "mnt2", "mnt5", "mnt6", "mnt7", "mnt8", "mnt9",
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
    for _ in range(2):
        subprocess.run([fsck, "-fy", work_dmg], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not is_hfs:
        _fix_and_verify_hfsx_catalog_modes(work_dmg)
    for _ in range(3):
        chk = subprocess.run([fsck, "-fn", work_dmg], env=env, capture_output=True, text=True)
        if chk.returncode == 0:
            break
        subprocess.run([fsck, "-fy", work_dmg], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not is_hfs:
            _fix_and_verify_hfsx_catalog_modes(work_dmg)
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

    if not is_hfs and decmpfs_payloads:
        _apply_hfsx_decmpfs_type4(work_dmg, decmpfs_payloads)

    os.makedirs(os.path.dirname(os.path.abspath(out_dmg)), exist_ok=True)
    shutil.move(work_dmg, out_dmg)
    print(f"OK built installer ramdisk: {out_dmg} ({os.path.getsize(out_dmg)/1048576:.1f} MB)")

def build_hfsx(stage_dir: str, out_dmg: str, size_mb: int) -> int:
    if os.path.exists(out_dmg):
        os.remove(out_dmg)
    subprocess.check_call(["dd", "if=/dev/zero", f"of={out_dmg}", "bs=1m", f"count={size_mb}"], stderr=subprocess.DEVNULL)
    dev = subprocess.check_output(
        ["hdiutil", "attach", "-nomount", "-imagekey", "diskimage-class=CRawDiskImage", out_dmg], text=True, stderr=subprocess.DEVNULL
    ).splitlines()[0].split()[0]
    try:
        rdev = dev.replace("/dev/disk", "/dev/rdisk", 1)
        subprocess.check_call(["newfs_hfs", "-s", "-v", "ygrinst18", rdev], stdout=subprocess.DEVNULL)
    finally:
        subprocess.check_call(["hdiutil", "detach", dev], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    mnt = out_dmg + ".mnt"
    os.makedirs(mnt, exist_ok=True)
    dev = subprocess.check_output(
        ["hdiutil", "attach", "-nobrowse", "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, out_dmg], text=True, stderr=subprocess.DEVNULL
    ).splitlines()[0].split()[0]
    try:
        subprocess.check_call(["ditto", "--hfsCompression", "--noextattr", "--noqtn", "--noacl", stage_dir, mnt])
        used_kb = int(subprocess.check_output(["df", "-k", mnt], text=True).splitlines()[1].split()[2])
        subprocess.check_call(["sync"])
    finally:
        subprocess.check_call(["hdiutil", "detach", dev], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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

        stamp_txt = current_ramdisk_stamp(include_split=include_split)
        if a10_host.IS_LINUX:
            _build_installer_ramdisk_linux(apple_dmg, hfsplus_bin, bins_to_stage, out_dmg, td, stamp_txt)
            return

        mnt = os.path.join(td, "mnt_src")
        stage = os.path.join(td, "stage")
        os.makedirs(mnt)
        os.makedirs(stage)

        dev = subprocess.check_output(
            ["hdiutil", "attach", "-readonly", "-nobrowse", "-owners", "on",
             "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, apple_dmg], text=True, stderr=subprocess.DEVNULL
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
            subprocess.check_call(["hdiutil", "detach", dev, "-force"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        dev2 = subprocess.check_output(
            ["hdiutil", "attach", "-readonly", "-nobrowse",
             "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, apple_dmg], text=True, stderr=subprocess.DEVNULL
        ).splitlines()[0].split()[0]
        master_passwd = os.path.join(td, "master.passwd")
        try:
            shutil.copyfile(os.path.join(mnt, "private", "etc", "master.passwd"), master_passwd)
        finally:
            subprocess.check_call(["hdiutil", "detach", dev2, "-force"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
        with open(os.path.join(stage, "usr", "local", "bin", ".ygr_rd_v7"), "w", encoding="utf-8") as mf:
            mf.write(stamp_txt)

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

        if include_split and os.path.getsize(tmp_dmg) > 126 * 1024 * 1024:
            raise RuntimeError(f"Stage 2 ramdisk exceeds 126 MiB upload budget ({os.path.getsize(tmp_dmg)} bytes)")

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
