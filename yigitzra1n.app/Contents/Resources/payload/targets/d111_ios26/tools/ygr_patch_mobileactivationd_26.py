#!/usr/bin/env python3
"""Dynamic arm64 Mach-O patcher for iOS 26 mobileactivationd on hybrid A10 boots.

Prevents iOS 26's post-upgrade UCRT-vs-SEP-UIK enforcement check from wiping
an existing, legitimately Apple-signed iOS 15.8.8 activation record carried
over during hybrid OS boot:
  1. _handle_deactivate -> ret (do not delete valid activation records or bump UIK)
  2. ___dealwith_activation_block_invoke -> after `bl _shouldEnforceValidUCRT`,
     bypass the UCRT-enforcement and deactivation branches dynamically.

Zero hardcoded addresses or prebuilt binaries: resolves all targets from
LC_SYMTAB and decodes ARM64 BL/CBZ immediates directly from __TEXT,__text.
Supports both macOS (codesign) and Linux (ldid via a10_host) signing parity.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

TOOLS_DIR = Path(__file__).resolve().parent
IOS18_TOOLS = TOOLS_DIR.parents[1] / "d111_ios18" / "tools"
if IOS18_TOOLS.is_dir() and str(IOS18_TOOLS) not in sys.path:
    sys.path.insert(0, str(IOS18_TOOLS))

try:
    import a10_host  # type: ignore
except ImportError:
    a10_host = None

INSN_RET = 0xD65F03C0


def _parse_macho_64(buf: bytes):
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, _ = struct.unpack_from("<IIIIIIII", buf, 0)
    if magic != 0xFEEDFACF:
        raise ValueError(f"Expected 64-bit Mach-O (0xFEEDFACF), got 0x{magic:08x}")
    text_sect = None
    symtab = None
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", buf, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = buf[off + 8 : off + 24].split(b"\x00", 1)[0].decode("ascii", "ignore")
            vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, sflags = struct.unpack_from(
                "<QQQQIIII", buf, off + 24
            )
            if segname == "__TEXT":
                soff = off + 72
                for _ in range(nsects):
                    sectname = buf[soff : soff + 16].split(b"\x00", 1)[0].decode("ascii", "ignore")
                    s_addr, s_size, s_off = struct.unpack_from("<QQI", buf, soff + 32)
                    if sectname == "__text":
                        text_sect = (s_addr, s_off, s_size)
                    soff += 80
        elif cmd == 0x2:  # LC_SYMTAB
            symoff, nsyms, stroff, strsize = struct.unpack_from("<IIII", buf, off + 8)
            symtab = (symoff, nsyms, stroff, strsize)
        off += cmdsize
    if text_sect is None or symtab is None:
        raise ValueError("Missing __TEXT,__text or LC_SYMTAB in mobileactivationd")
    return text_sect, symtab


def _find_symbols(buf: bytes, symtab, names):
    symoff, nsyms, stroff, strsize = symtab
    strtab = buf[stroff : stroff + strsize]
    wanted = set(names)
    found = {}
    for i in range(nsyms):
        n_strx, n_type, n_sect, n_desc, n_value = struct.unpack_from("<IBBHQ", buf, symoff + i * 16)
        if n_strx == 0 or n_strx >= strsize:
            continue
        end = strtab.find(b"\x00", n_strx)
        if end < 0:
            continue
        name = strtab[n_strx:end].decode("ascii", "ignore")
        if name in wanted and n_value != 0:
            found[name] = n_value
            if len(found) == len(wanted):
                break
    return found


def _decode_bl_target(pc: int, insn: int):
    if (insn & 0xFC000000) != 0x94000000:
        return None
    imm26 = insn & 0x03FFFFFF
    if imm26 & (1 << 25):
        imm26 -= 1 << 26
    return pc + imm26 * 4


def _decode_b_target(pc: int, insn: int):
    if (insn & 0xFC000000) != 0x14000000:
        return None
    imm26 = insn & 0x03FFFFFF
    if imm26 & (1 << 25):
        imm26 -= 1 << 26
    return pc + imm26 * 4


def _decode_cbz_target(pc: int, insn: int):
    # 32-bit CBZ (0x34xxxxxx) or 64-bit CBZ (0xB4xxxxxx)
    if (insn & 0x7F000000) != 0x34000000:
        return None
    imm19 = (insn >> 5) & 0x7FFFF
    if imm19 & (1 << 18):
        imm19 -= 1 << 19
    return pc + imm19 * 4


def _encode_b(pc: int, target: int) -> int:
    delta = target - pc
    if delta % 4 != 0:
        raise ValueError(f"Unaligned branch delta {delta}")
    imm26 = delta // 4
    if not (-(1 << 25) <= imm26 < (1 << 25)):
        raise ValueError(f"Branch target out of range: {delta}")
    return 0x14000000 | (imm26 & 0x03FFFFFF)


def verify_mobileactivationd_patched(data: bytes) -> bool:
    """Return True iff all 3 dynamic mobileactivationd preservation patches are present."""
    (text_addr, text_off, text_size), symtab = _parse_macho_64(data)

    def va_to_foff(va: int) -> int:
        if not (text_addr <= va < text_addr + text_size):
            raise ValueError(f"VA 0x{va:x} outside __TEXT,__text")
        return text_off + (va - text_addr)

    syms = _find_symbols(
        data,
        symtab,
        ("_handle_deactivate", "_shouldEnforceValidUCRT", "___dealwith_activation_block_invoke"),
    )
    if len(syms) != 3:
        return False
    if struct.unpack_from("<I", data, va_to_foff(syms["_handle_deactivate"]))[0] != INSN_RET:
        return False

    blk_va = syms["___dealwith_activation_block_invoke"]
    ucrt_va = syms["_shouldEnforceValidUCRT"]
    bl_va = None
    for off_rel in range(0, 0x600, 4):
        pc = blk_va + off_rel
        insn = struct.unpack_from("<I", data, va_to_foff(pc))[0]
        if _decode_bl_target(pc, insn) == ucrt_va:
            bl_va = pc
            break
    if bl_va is None:
        return False

    b1_va = bl_va + 4
    b1_insn = struct.unpack_from("<I", data, va_to_foff(b1_va))[0]
    t1 = _decode_b_target(b1_va, b1_insn)
    if t1 is None:
        return False

    b2_insn = struct.unpack_from("<I", data, va_to_foff(t1))[0]
    return _decode_b_target(t1, b2_insn) is not None


def patch_mobileactivationd_bytes(data: bytes) -> tuple:
    buf = bytearray(data)
    (text_addr, text_off, text_size), symtab = _parse_macho_64(data)

    def va_to_foff(va: int) -> int:
        if not (text_addr <= va < text_addr + text_size):
            raise ValueError(f"VA 0x{va:x} outside __TEXT,__text")
        return text_off + (va - text_addr)

    syms = _find_symbols(
        data,
        symtab,
        [
            "_handle_deactivate",
            "_shouldEnforceValidUCRT",
            "___dealwith_activation_block_invoke",
        ],
    )
    missing = [
        s
        for s in ("_handle_deactivate", "_shouldEnforceValidUCRT", "___dealwith_activation_block_invoke")
        if s not in syms
    ]
    if missing:
        raise RuntimeError(f"Required symbols not found in mobileactivationd: {missing}")

    deact_va = syms["_handle_deactivate"]
    ucrt_va = syms["_shouldEnforceValidUCRT"]
    blk_va = syms["___dealwith_activation_block_invoke"]

    patches = []

    # Patch 1: _handle_deactivate -> ret (0xD65F03C0)
    deact_off = va_to_foff(deact_va)
    orig1 = struct.unpack_from("<I", buf, deact_off)[0]
    struct.pack_into("<I", buf, deact_off, INSN_RET)
    patches.append(("_handle_deactivate", deact_va, orig1, INSN_RET))

    # Patch 2 & 3: inside ___dealwith_activation_block_invoke, locate `bl _shouldEnforceValidUCRT`
    bl_va = None
    for off_rel in range(0, 0x600, 4):
        pc = blk_va + off_rel
        foff = va_to_foff(pc)
        insn = struct.unpack_from("<I", buf, foff)[0]
        if _decode_bl_target(pc, insn) == ucrt_va:
            bl_va = pc
            break
    if bl_va is None:
        raise RuntimeError("Could not find `bl _shouldEnforceValidUCRT` inside ___dealwith_activation_block_invoke")

    cbz1_va = bl_va + 4
    cbz1_off = va_to_foff(cbz1_va)
    cbz1_insn = struct.unpack_from("<I", buf, cbz1_off)[0]
    target1 = _decode_cbz_target(cbz1_va, cbz1_insn) or _decode_b_target(cbz1_va, cbz1_insn)
    if target1 is None:
        raise RuntimeError(f"Expected CBZ/B right after bl _shouldEnforceValidUCRT at 0x{cbz1_va:x}, got 0x{cbz1_insn:08x}")
    b1 = _encode_b(cbz1_va, target1)
    struct.pack_into("<I", buf, cbz1_off, b1)
    patches.append(("skip_ucrt_enforce", cbz1_va, cbz1_insn, b1))

    cbz2_va = target1
    cbz2_off = va_to_foff(cbz2_va)
    cbz2_insn = struct.unpack_from("<I", buf, cbz2_off)[0]
    target2 = _decode_cbz_target(cbz2_va, cbz2_insn) or _decode_b_target(cbz2_va, cbz2_insn)
    if target2 is None:
        raise RuntimeError(f"Expected deactivation-guard CBZ/B at 0x{cbz2_va:x}, got 0x{cbz2_insn:08x}")
    b2 = _encode_b(cbz2_va, target2)
    struct.pack_into("<I", buf, cbz2_off, b2)
    patches.append(("skip_deactivation_block", cbz2_va, cbz2_insn, b2))

    return bytes(buf), patches


def _resign_preserve_entitlements(src_path: str, dst_path: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        ent_path = os.path.join(td, "ent.plist")
        if a10_host is not None:
            has_ent = a10_host.dump_entitlements_macho(src_path, ent_path)
            a10_host.sign_macho(dst_path, "com.apple.mobileactivationd", ent_plist=ent_path if has_ent else None, der=True)
            return

        if sys.platform == "darwin" and shutil.which("codesign"):
            ent_out = subprocess.run(
                ["codesign", "-d", "--entitlements", ":-", src_path],
                capture_output=True,
                check=False,
            )
            has_ent = ent_out.returncode == 0 and b"<plist" in ent_out.stdout
            if has_ent:
                with open(ent_path, "wb") as f:
                    f.write(ent_out.stdout)

            cmd = ["codesign", "-f", "-s", "-", "--identifier", "com.apple.mobileactivationd"]
            if has_ent:
                cmd += ["--entitlements", ent_path]
            cmd.append(dst_path)
            subprocess.run(cmd, check=True, capture_output=True)
            return

        ldid_bin = shutil.which("ldid")
        if not ldid_bin:
            raise RuntimeError("Neither codesign nor ldid available to sign mobileactivationd")
        ent_out = subprocess.run([ldid_bin, "-e", src_path], capture_output=True, check=False)
        has_ent = ent_out.returncode == 0 and b"<plist" in ent_out.stdout
        if has_ent:
            with open(ent_path, "wb") as f:
                f.write(ent_out.stdout)
            subprocess.run([ldid_bin, "-Icom.apple.mobileactivationd", f"-S{ent_path}", dst_path], check=True)
        else:
            subprocess.run([ldid_bin, "-Icom.apple.mobileactivationd", "-S", dst_path], check=True)


def patch_mobileactivationd_file(src_path: str, dst_path: str = None) -> list:
    if dst_path is None:
        dst_path = src_path
    with open(src_path, "rb") as f:
        orig = f.read()
    patched, patches = patch_mobileactivationd_bytes(orig)
    if dst_path == src_path:
        tmp_orig = src_path + ".ygr_ent_ref"
        shutil.copy2(src_path, tmp_orig)
        try:
            with open(dst_path, "wb") as f:
                f.write(patched)
            os.chmod(dst_path, 0o755)
            _resign_preserve_entitlements(tmp_orig, dst_path)
        finally:
            if os.path.exists(tmp_orig):
                os.unlink(tmp_orig)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
        with open(dst_path, "wb") as f:
            f.write(patched)
        os.chmod(dst_path, 0o755)
        _resign_preserve_entitlements(src_path, dst_path)
    return patches


def main():
    if len(sys.argv) < 2:
        print("Usage: ygr_patch_mobileactivationd_26.py <in_mobileactivationd> [out_mobileactivationd]")
        sys.exit(2)
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) >= 3 else src
    patches = patch_mobileactivationd_file(src, dst)
    for label, va, old, new in patches:
        print(f"  [+] {label}: 0x{va:x} 0x{old:08x} -> 0x{new:08x}")
    print(f"[+] Patched & signed: {dst}")


if __name__ == "__main__":
    main()
