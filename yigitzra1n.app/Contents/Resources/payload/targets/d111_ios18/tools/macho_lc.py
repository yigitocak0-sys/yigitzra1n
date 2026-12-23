#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import struct
import subprocess

import a10_host

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_LOAD_DYLIB = 0x0C
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_CODE_SIGNATURE = 0x1D

def strip_sig(path: str) -> None:
    os.chmod(path, os.stat(path).st_mode | 0o200)
    if a10_host.IS_MACOS:
        subprocess.run(["codesign", "--remove-signature", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    buf = bytearray(open(path, "rb").read())
    if len(buf) < 32:
        return
    magic, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    if magic != MH_MAGIC_64:
        return
    off = 32
    kept = []
    removed = False
    sig_off = sig_sz = 0
    linkedit_off = -1
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, off)
        if cmd == LC_CODE_SIGNATURE:
            sig_off, sig_sz = struct.unpack_from("<2I", buf, off + 8)
            removed = True
        else:
            if cmd == LC_SEGMENT_64 and buf[off + 8 : off + 18] == b"__LINKEDIT":
                linkedit_off = len(kept)
            kept.append(bytes(buf[off : off + cmdsize]))
        off += cmdsize
    if not removed:
        return
    packed = b"".join(kept)
    buf[32 : 32 + sizeofcmds] = b"\x00" * sizeofcmds
    buf[32 : 32 + len(packed)] = packed
    struct.pack_into("<2I", buf, 16, len(kept), len(packed))
    if sig_off > 0 and sig_off + sig_sz >= len(buf) - 16:
        new_len = sig_off
        if linkedit_off >= 0:
            lo = 32 + sum(len(x) for x in kept[:linkedit_off])
            foff, fsz = struct.unpack_from("<QQ", buf, lo + 40)
            if foff < new_len < foff + fsz:
                new_fsz = new_len - foff
                struct.pack_into("<Q", buf, lo + 48, new_fsz)
                vmsz = (new_fsz + 0x3FFF) & ~0x3FFF
                struct.pack_into("<Q", buf, lo + 32, max(vmsz, 0x4000))
        del buf[new_len:]
    open(path, "wb").write(buf)

def resign(path: str, ident: str, ent_plist: str | None = None) -> None:
    a10_host.sign_macho(path, ident, ent_plist=ent_plist, der=True)

def dump_entitlements(bin_path: str, out_plist: str) -> bool:
    return a10_host.dump_entitlements_macho(bin_path, out_plist)

def swap_dylib_path(bin_path: str, old_path: str, new_path: str) -> None:
    strip_sig(bin_path)
    buf = bytearray(open(bin_path, "rb").read())
    magic, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    assert magic == MH_MAGIC_64, f"Not 64-bit Mach-O: {bin_path}"
    off = 32
    found = False
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, off)
        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB):
            name_off = struct.unpack_from("<I", buf, off + 8)[0]
            cur = buf[off + name_off : off + cmdsize].split(b"\x00", 1)[0].decode("latin1")
            if cur == old_path:
                avail = cmdsize - name_off
                nb = new_path.encode("latin1") + b"\x00"
                assert len(nb) <= avail, f"New path '{new_path}' too long for slot ({len(nb)} > {avail})"
                buf[off + name_off : off + cmdsize] = nb + b"\x00" * (avail - len(nb))
                found = True
                break
        off += cmdsize
    assert found, f"Dylib '{old_path}' not found in {bin_path}"
    open(bin_path, "wb").write(buf)

def add_weak_dylib(bin_path: str, dylib_path: str) -> None:
    strip_sig(bin_path)
    buf = bytearray(open(bin_path, "rb").read())
    magic, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    assert magic == MH_MAGIC_64, f"Not 64-bit Mach-O: {bin_path}"

    off = 32
    min_sect_off = len(buf)
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, off)
        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB):
            name_off = struct.unpack_from("<I", buf, off + 8)[0]
            cur = buf[off + name_off : off + cmdsize].split(b"\x00", 1)[0].decode("latin1")
            if cur == dylib_path:
                return
        elif cmd == LC_SEGMENT_64:
            nsects = struct.unpack_from("<I", buf, off + 64)[0]
            sp = off + 72
            for _ in range(nsects):
                soff = struct.unpack_from("<I", buf, sp + 48)[0]
                ssz = struct.unpack_from("<Q", buf, sp + 40)[0]
                if soff > 0 and ssz > 0 and soff < min_sect_off:
                    min_sect_off = soff
                sp += 80
        off += cmdsize

    nb = dylib_path.encode("latin1") + b"\x00"
    lc_sz = (24 + len(nb) + 7) & ~7
    need_sz = lc_sz + 16
    lc_end = 32 + sizeofcmds
    pad_room = min_sect_off - lc_end
    if pad_room < need_sz:
        for allow_nonempty_fstarts in (False, True):
            kept = []
            off = 32
            for _ in range(ncmds):
                cmd, cmdsize = struct.unpack_from("<2I", buf, off)
                drop = cmd in (0x2A, 0x29)
                if cmd == 0x26:
                    doff, dsz = struct.unpack_from("<2I", buf, off + 8)
                    if allow_nonempty_fstarts or (doff == 0 and dsz == 0):
                        drop = True
                if not drop:
                    kept.append(bytes(buf[off : off + cmdsize]))
                off += cmdsize
            packed = b"".join(kept)
            new_end = 32 + len(packed)
            if min_sect_off - new_end >= need_sz:
                buf[32 : lc_end] = b"\x00" * (lc_end - 32)
                buf[32 : new_end] = packed
                ncmds = len(kept)
                sizeofcmds = len(packed)
                lc_end = new_end
                break
        assert min_sect_off - lc_end >= need_sz, (
            f"Insufficient header padding in {bin_path} (including +16B LC_CODE_SIGNATURE reserve): need {need_sz}, have {min_sect_off - lc_end}"
        )

    lc = struct.pack("<IIIIII", LC_LOAD_WEAK_DYLIB, lc_sz, 24, 2, 0x00010000, 0x00010000)
    lc += nb + b"\x00" * (lc_sz - 24 - len(nb))
    buf[lc_end : lc_end + lc_sz] = lc
    struct.pack_into("<2I", buf, 16, ncmds + 1, sizeofcmds + lc_sz)
    open(bin_path, "wb").write(buf)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("swap")
    p1.add_argument("binary")
    p1.add_argument("old_path")
    p1.add_argument("new_path")
    p2 = sub.add_parser("add-weak")
    p2.add_argument("binary")
    p2.add_argument("dylib_path")
    a = ap.parse_args()
    if a.cmd == "swap":
        swap_dylib_path(a.binary, a.old_path, a.new_path)
    else:
        add_weak_dylib(a.binary, a.dylib_path)
