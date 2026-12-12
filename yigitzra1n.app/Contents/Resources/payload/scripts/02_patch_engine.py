#!/usr/bin/env python3
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ARM64_RESTORE_PATCHES = [
    (0x044904, bytes.fromhex("08030035"), bytes.fromhex("1f2003d5"), "Always run SET_XARGS in PongoOS restore"),
    (0x044944, bytes.fromhex("c6028052"), bytes.fromhex("06028052"), "Pass 16-byte sep xargsadd -v in PongoOS path"),
    (0x04557C, bytes.fromhex("e9038052"), bytes.fromhex("c9038052"), "Enable xfb framebuffer handoff before bootux"),
    (0x0D1D5E, b"cpf", b"xfb", "PongoOS module name cpf -> xfb"),
    (0x0D843C, b"s://api.ipsw.me/v4/device/%s", b"://127.0.0.1:8765/device/%s\x00", "Local API endpoint redirect"),
    (0x0D96ED, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#1)"),
    (0x0D9BA3, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#2)"),
    (0x0D9BD4, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#3)"),
    (0x0E0598, b"serial=3\n", b"-v\n\x00\x00\x00\x00\x00\x00", "Verbose boot-args via sep xargsadd -v"),
    (0x0E07CC, b"cpf", b"xfb", "PongoOS /xfb command"),
]

ARM64_PATCHES = [
    (0x0031F4, bytes.fromhex("09b78152"), bytes.fromhex("09008052"), "Allow -z with -o and --allow-unsupport"),
    (0x044944, bytes.fromhex("c6028052"), bytes.fromhex("06028052"), "Always pass boot-args in PongoOS path"),
    (0x044974, bytes.fromhex("2801881a"), bytes.fromhex("a8028052"), "Skip sep_racer/pte in restore chain -> kpf"),
    (0x04557C, bytes.fromhex("e9038052"), bytes.fromhex("c9038052"), "Enable xfb module path"),
    (0x0D1D5E, b"cpf", b"xfb", "PongoOS module name cpf -> xfb"),
    (0x0D843C, b"s://api.ipsw.me/v4/device/%s", b"://127.0.0.1:8765/device/%s\x00", "Local API endpoint redirect"),
    (0x0E0598, b"serial=3\n", b"-v\n\x00\x00\x00\x00\x00\x00", "Verbose boot-args"),
    (0x0E07CC, b"cpf", b"xfb", "PongoOS /xfb command"),
]

ARM64_NANDBOOT_PATCHES = [
    (0x0192F4, bytes.fromhex("ff0301d1f65701a9"), bytes.fromhex("00008052c0035fd6"), "Skip RestoreRamDisk upload (MOV W0,#0; RET)"),
    (0x044904, bytes.fromhex("08030035"),         bytes.fromhex("1f2003d5"),         "Skip RamDisk branch check (NOP)"),
    (0x044944, bytes.fromhex("06028052"),         bytes.fromhex("a6038052"),         "Update boot-args length for rd=disk0s1s1 -v"),
    (0x0452CC, bytes.fromhex("08"),               bytes.fromhex("48"),               "NAND boot flag"),
    (0x0D96ED, b"-progress",                      b"wdt=-1 -v",                      "Disable watchdog + verbose (restore boot-arg #1)"),
    (0x0D9BA3, b"-progress",                      b"wdt=-1 -v",                      "Disable watchdog + verbose (restore boot-arg #2)"),
    (0x0D9BD4, b"-progress",                      b"wdt=-1 -v",                      "Disable watchdog + verbose (boot-arg #3)"),
    (0x0E0598, b"-v\n\x00\x00\x00\x00\x00\x00\x00Loaded ", b"rd=disk0s1s1 -v\n\x00", "Default NAND root boot-args"),
]

ARM64_RAMDISK_PATCHES = [
    (0x044904, bytes.fromhex("08030035"), bytes.fromhex("1f2003d5"), "Skip RamDisk branch check (NOP)"),
    (0x044944, bytes.fromhex("06028052"), bytes.fromhex("e6028052"), "Update boot-args length for xargs rd=md0 -v"),
    (0x0D96D6, b"nand-enable-reformat=1 -progress -restore", b"wdt=-1 -v" + b"\x00" * 32, "RamDisk boot-args #1 (disable reformat)"),
    (0x0D9B8C, b"nand-enable-reformat=1 -progress -restore", b"wdt=-1 -v" + b"\x00" * 32, "RamDisk boot-args #2 (disable reformat)"),
    (0x0D9BBD, b"nand-enable-reformat=1 -progress",          b"wdt=-1 -v" + b"\x00" * 23, "RamDisk boot-args #3 (disable reformat)"),
    (0x0E058B, b"sep xargsadd -v\n\x00\x00\x00\x00\x00\x00\x00Loaded ", b"xargs rd=md0 -v\n" + b"\x00" * 14, "Default RamDisk xargs rd=md0 -v"),
]

PONGO_ZSTD_SLICE_OFF = 0x101194
PONGO_ZSTD_SIZE_OFF = 0x11950C
X86_64_PONGO_ZSTD_SLICE_OFF = 0x112E40
X86_64_PONGO_ZSTD_SIZE_OFF = 0x12B1B8
LINUX_PONGO_ZSTD_SLICE_OFF = 0x690440
LINUX_PONGO_ZSTD_SIZE_OFF = 0x690420
# 0x6A87C0 holds the next embedded module's (sep_racer) uint32 compressed size (0x45858);
# Pongo's zstd payload ends before 0x6A87C0, NOT 0x6A87E0.
LINUX_PONGO_ZSTD_SLOT_CAP = 0x6A87C0 - 0x690440
PONGO_LOGO_LOOP_OFF = 0x03F84
PONGO_LOGO_BITMAP_OFF = 0x2DEA4
PONGO_LOGO_BITMAP_LEN = 128

LINUX_X86_64_RESTORE_PATCHES = [
    (0x04AC96, bytes.fromhex("7562"), bytes.fromhex("9090"), "Always run SET_XARGS in PongoOS restore (linux-x86_64)"),
    (0x04ACC0, bytes.fromhex("6a16"), bytes.fromhex("6a10"), "Pass 16-byte sep xargsadd -v in PongoOS path (linux-x86_64)"),
    (0x04AFA4, bytes.fromhex("b81f000000"), bytes.fromhex("b81d000000"), "Enable xfb framebuffer handoff before bootux (linux-x86_64)"),
    (0x48B5EA, b"cpf", b"xfb", "PongoOS module name cpf -> xfb (linux-x86_64)"),
    (0x4C4D1C, b"s://api.ipsw.me/v4/device/%s", b"://127.0.0.1:8765/device/%s\x00", "Local API endpoint redirect (linux-x86_64)"),
    (0x4DE830, b"https://gs.apple.com/TSS/controller?action=2\x00\x00", b"http://127.0.0.1:8765/TSS/controller?action=2\x00", "Local TSS proxy HTTPS->HTTP (linux-x86_64)"),
    (0x4DE8D8, b"http://gs.apple.com/TSS/controller?action=2\x00\x00\x00", b"http://127.0.0.1:8765/TSS/controller?action=2\x00", "Local TSS proxy HTTP (linux-x86_64)"),
    (0x4C5BA1, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#1) (linux-x86_64)"),
    (0x4C6036, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#2) (linux-x86_64)"),
    (0x4C606E, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#3) (linux-x86_64)"),
    (0x48F23C, b"serial=3\n", b"-v\n\x00\x00\x00\x00\x00\x00", "Verbose boot-args via sep xargsadd -v (linux-x86_64)"),
    (0x48F437, b"cpf", b"xfb", "PongoOS /xfb command (linux-x86_64)"),
]

LINUX_X86_64_PATCHES = [
    (0x006A55, bytes.fromhex("66f700b80d"), bytes.fromhex("66f7000000"), "Allow -z with -o and --allow-unsupport (linux-x86_64)"),
    (0x04ACC0, bytes.fromhex("6a16"), bytes.fromhex("6a10"), "Always pass boot-args in PongoOS path (linux-x86_64)"),
    (0x04AD12, bytes.fromhex("83e00383c006"), bytes.fromhex("b81500000090"), "Skip sep_racer/pte in restore chain -> kpf (linux-x86_64)"),
    (0x04AFA4, bytes.fromhex("b81f000000"), bytes.fromhex("b81d000000"), "Enable xfb module path (linux-x86_64)"),
    (0x48B5EA, b"cpf", b"xfb", "PongoOS module name cpf -> xfb (linux-x86_64)"),
    (0x4C4D1C, b"s://api.ipsw.me/v4/device/%s", b"://127.0.0.1:8765/device/%s\x00", "Local API endpoint redirect (linux-x86_64)"),
    (0x4DE830, b"https://gs.apple.com/TSS/controller?action=2\x00\x00", b"http://127.0.0.1:8765/TSS/controller?action=2\x00", "Local TSS proxy HTTPS->HTTP (linux-x86_64)"),
    (0x4DE8D8, b"http://gs.apple.com/TSS/controller?action=2\x00\x00\x00", b"http://127.0.0.1:8765/TSS/controller?action=2\x00", "Local TSS proxy HTTP (linux-x86_64)"),
    (0x48F23C, b"serial=3\n", b"-v\n\x00\x00\x00\x00\x00\x00", "Verbose boot-args (linux-x86_64)"),
    (0x48F437, b"cpf", b"xfb", "PongoOS /xfb command (linux-x86_64)"),
]

LINUX_X86_64_NANDBOOT_PATCHES = [
    (0x01C6C0, bytes.fromhex("41545553"), bytes.fromhex("31c0c390"), "Skip RestoreRamDisk upload (xor eax,eax; ret) (linux-x86_64)"),
    (0x04AC96, bytes.fromhex("7562"), bytes.fromhex("9090"), "Skip RamDisk branch check (NOP) (linux-x86_64)"),
    (0x04ACC0, bytes.fromhex("6a10"), bytes.fromhex("6a1d"), "Update boot-args length for rd=disk0s1s1 -v (linux-x86_64)"),
    (0x04A913, bytes.fromhex("18"), bytes.fromhex("1a"), "NAND boot flag (linux-x86_64)"),
    (0x4C5BA1, b"-progress", b"wdt=-1 -v", "Disable watchdog + verbose (restore boot-arg #1) (linux-x86_64)"),
    (0x4C6036, b"-progress", b"wdt=-1 -v", "Disable watchdog + verbose (restore boot-arg #2) (linux-x86_64)"),
    (0x4C606E, b"-progress", b"wdt=-1 -v", "Disable watchdog + verbose (boot-arg #3) (linux-x86_64)"),
    (0x48F23C, b"-v\n\x00\x00\x00\x00\x00\x00\x00Loaded ", b"rd=disk0s1s1 -v\n\x00", "Default NAND root boot-args (linux-x86_64)"),
]

LINUX_X86_64_RAMDISK_PATCHES = [
    (0x04AC96, bytes.fromhex("7562"), bytes.fromhex("9090"), "Skip RamDisk branch check (NOP) (linux-x86_64)"),
    (0x04ACC0, bytes.fromhex("6a10"), bytes.fromhex("6a17"), "Update boot-args length for xargs rd=md0 -v (linux-x86_64)"),
    (0x4C5B8A, b"nand-enable-reformat=1 -progress -restore", b"wdt=-1 -v" + b"\x00" * 32, "RamDisk boot-args #1 (disable reformat) (linux-x86_64)"),
    (0x4C601F, b"nand-enable-reformat=1 -progress -restore", b"wdt=-1 -v" + b"\x00" * 32, "RamDisk boot-args #2 (disable reformat) (linux-x86_64)"),
    (0x4C6057, b"nand-enable-reformat=1 -progress", b"wdt=-1 -v" + b"\x00" * 23, "RamDisk boot-args #3 (disable reformat) (linux-x86_64)"),
    (0x48F22F, b"sep xargsadd -v\n\x00\x00\x00\x00\x00\x00\x00Loaded ", b"xargs rd=md0 -v\n" + b"\x00" * 14, "Default RamDisk xargs rd=md0 -v (linux-x86_64)"),
]
PONGO_LOGO_BITMAP_OFF = 0x2DEA4
PONGO_LOGO_BITMAP_LEN = 128

X86_64_RESTORE_PATCHES = [
    (0x04A906, bytes.fromhex("7569"), bytes.fromhex("9090"), "Always run SET_XARGS in PongoOS restore (x86_64)"),
    (0x04A93D, bytes.fromhex("6a16"), bytes.fromhex("6a10"), "Pass 16-byte sep xargsadd -v in PongoOS path (x86_64)"),
    (0x04B8A0, bytes.fromhex("8d04851b000000"), bytes.fromhex("8d04451b000000"), "Enable xfb framebuffer handoff before bootux (x86_64)"),
    (0x0E6366, b"cpf", b"xfb", "PongoOS module name cpf -> xfb (x86_64)"),
    (0x0ECA3A, b"s://api.ipsw.me/v4/device/%s", b"://127.0.0.1:8765/device/%s\x00", "Local API endpoint redirect (x86_64)"),
    (0x0EDCEB, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#1) (x86_64)"),
    (0x0EE1A1, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#2) (x86_64)"),
    (0x0EE1D2, b"-progress", b"wdt=-1 -v", "Verbose restore boot-args + wdt=-1 (#3) (x86_64)"),
    (0x0F4B96, b"serial=3\n", b"-v\n\x00\x00\x00\x00\x00\x00", "Verbose boot-args via sep xargsadd -v (x86_64)"),
    (0x0F4DCA, b"cpf", b"xfb", "PongoOS /xfb command (x86_64)"),
]

X86_64_PATCHES = [
    (0x0014EA, bytes.fromhex("a9b80d0000"), bytes.fromhex("a900000000"), "Allow -z with -o and --allow-unsupport (x86_64)"),
    (0x04A93D, bytes.fromhex("6a16"), bytes.fromhex("6a10"), "Always pass boot-args in PongoOS path (x86_64)"),
    (0x04A97C, bytes.fromhex("8d044083c006"), bytes.fromhex("b81500000090"), "Skip sep_racer/pte in restore chain -> kpf (x86_64)"),
    (0x04B8A0, bytes.fromhex("8d04851b000000"), bytes.fromhex("8d04451b000000"), "Enable xfb module path (x86_64)"),
    (0x0E6366, b"cpf", b"xfb", "PongoOS module name cpf -> xfb (x86_64)"),
    (0x0ECA3A, b"s://api.ipsw.me/v4/device/%s", b"://127.0.0.1:8765/device/%s\x00", "Local API endpoint redirect (x86_64)"),
    (0x0F4B96, b"serial=3\n", b"-v\n\x00\x00\x00\x00\x00\x00", "Verbose boot-args (x86_64)"),
    (0x0F4DCA, b"cpf", b"xfb", "PongoOS /xfb command (x86_64)"),
]

X86_64_NANDBOOT_PATCHES = [
    (0x019A30, bytes.fromhex("554889e54156"), bytes.fromhex("31c0c3909090"), "Skip RestoreRamDisk upload (xor eax,eax; ret) (x86_64)"),
    (0x04A906, bytes.fromhex("7569"), bytes.fromhex("9090"), "Skip RamDisk branch check (NOP) (x86_64)"),
    (0x04A93D, bytes.fromhex("6a10"), bytes.fromhex("6a1d"), "Update boot-args length for rd=disk0s1s1 -v (x86_64)"),
    (0x04B55D, bytes.fromhex("18"), bytes.fromhex("1a"), "NAND boot flag (x86_64)"),
    (0x0EDCEB, b"-progress", b"wdt=-1 -v", "Disable watchdog + verbose (restore boot-arg #1) (x86_64)"),
    (0x0EE1A1, b"-progress", b"wdt=-1 -v", "Disable watchdog + verbose (restore boot-arg #2) (x86_64)"),
    (0x0EE1D2, b"-progress", b"wdt=-1 -v", "Disable watchdog + verbose (boot-arg #3) (x86_64)"),
    (0x0F4B96, b"-v\n\x00\x00\x00\x00\x00\x00\x00Loaded ", b"rd=disk0s1s1 -v\n\x00", "Default NAND root boot-args (x86_64)"),
]

X86_64_RAMDISK_PATCHES = [
    (0x04A906, bytes.fromhex("7569"), bytes.fromhex("9090"), "Skip RamDisk branch check (NOP) (x86_64)"),
    (0x04A93D, bytes.fromhex("6a10"), bytes.fromhex("6a17"), "Update boot-args length for xargs rd=md0 -v (x86_64)"),
    (0x0EDCD4, b"nand-enable-reformat=1 -progress -restore", b"wdt=-1 -v" + b"\x00" * 32, "RamDisk boot-args #1 (disable reformat) (x86_64)"),
    (0x0EE18A, b"nand-enable-reformat=1 -progress -restore", b"wdt=-1 -v" + b"\x00" * 32, "RamDisk boot-args #2 (disable reformat) (x86_64)"),
    (0x0EE1BB, b"nand-enable-reformat=1 -progress", b"wdt=-1 -v" + b"\x00" * 23, "RamDisk boot-args #3 (disable reformat) (x86_64)"),
    (0x0F4B89, b"sep xargsadd -v\n\x00\x00\x00\x00\x00\x00\x00Loaded ", b"xargs rd=md0 -v\n" + b"\x00" * 14, "Default RamDisk xargs rd=md0 -v (x86_64)"),
]

ZSTD_MODULE_MAP = {
    0: "mod_4.bin",
    1: "mod_5.bin",
    4: "mod_8.bin",
    5: "mod_9.bin",
}

def sign_binary_if_macos(path: Path) -> None:
    if platform.system() == "Darwin":
        subprocess.run(["codesign", "-f", "-s", "-", str(path)], check=True, capture_output=True)


def find_zstd() -> str:
    root_dir = Path(__file__).resolve().parent.parent
    cands = (
        str(root_dir / "tools/host_bin/macos-universal/zstd") if platform.system() == "Darwin" else "",
        shutil.which("zstd") or "",
        "/opt/homebrew/bin/zstd",
        "/usr/local/bin/zstd",
        "/opt/local/bin/zstd",
        "/usr/bin/zstd",
    )
    for cand in cands:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise RuntimeError("zstd binary not found")

def parse_fat_slices(data: bytes) -> dict:
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic != 0xCAFEBABE:
        raise ValueError(f"Expected Universal Mach-O (0xCAFEBABE), got 0x{magic:08x}")
    nfat = struct.unpack_from(">I", data, 4)[0]
    slices = {}
    for i in range(nfat):
        cputype, _cpusub, off, sz, _align = struct.unpack_from(">5I", data, 8 + i * 20)
        if cputype == 0x0100000C:
            slices["arm64"] = (off, sz)
        elif cputype == 0x01000007:
            slices["x86_64"] = (off, sz)
    if "arm64" not in slices:
        raise RuntimeError("ARM64 slice missing from upstream binary")
    return slices

LINUX_X86_64_IRECV_STUB_OFF = 0x4898E0
LINUX_X86_64_IRECV_PATCHES = [
    (
        0x0529E3,
        bytes.fromhex("488b55f864482b142528000000"),
        bytes.fromhex("e9f86e43009090909090909090"),
        "Trampoline irecv_open_with_ecid epilogue to clear *pclient on error (linux-x86_64)",
    ),
    (
        LINUX_X86_64_IRECV_STUB_OFF,
        bytes(38),
        bytes.fromhex(
            "85c0"                      # test eax, eax
            "7410"                      # je +16 -> 0x8898f4
            "488b4db8"                  # mov rcx, [rbp-0x48] (pclient)
            "4885c9"                    # test rcx, rcx
            "7407"                      # je +7 -> 0x8898f4
            "48c70100000000"            # mov qword ptr [rcx], 0
            "488b55f8"                  # mov rdx, [rbp-0x8]
            "64482b142528000000"        # sub rdx, fs:0x28
            "e9ea90bcff"                # jmp 0x4529f0
        ),
        "irecv_open_with_ecid error null-out stub (linux-x86_64)",
    ),
]


def extend_linux_rx_segment(buf: bytearray, min_end_file_off: int) -> None:
    phoff = struct.unpack_from("<Q", buf, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", buf, 54)
    for i in range(phnum):
        ent = phoff + i * phentsize
        p_type, p_flags = struct.unpack_from("<II", buf, ent)
        if p_type == 1 and (p_flags & 1):  # PT_LOAD with PF_X
            p_offset = struct.unpack_from("<Q", buf, ent + 8)[0]
            p_filesz, p_memsz = struct.unpack_from("<QQ", buf, ent + 32)
            needed = min_end_file_off - p_offset
            if needed > p_filesz:
                struct.pack_into("<Q", buf, ent + 32, needed)
            if needed > p_memsz:
                struct.pack_into("<Q", buf, ent + 40, needed)
            return


def apply_slice_patches(buf: bytearray, slice_off: int, patches: list, label: str) -> None:
    for rel_off, orig, repl, desc in patches:
        assert len(orig) == len(repl), f"Length mismatch in {desc}"
        abs_off = slice_off + rel_off
        cur = bytes(buf[abs_off : abs_off + len(orig)])
        if cur == repl:
            continue
        if cur != orig:
            raise RuntimeError(
                f"[{label}] Unexpected bytes at +0x{rel_off:x} ({desc}): "
                f"got={cur.hex()} expected={orig.hex()}"
            )
        buf[abs_off : abs_off + len(repl)] = repl

def patch_embedded_pongo_logo(
    buf: bytearray,
    slice_off: int,
    zstd_slice_off: int = PONGO_ZSTD_SLICE_OFF,
    zstd_size_off: int = PONGO_ZSTD_SIZE_OFF,
    label: str = "arm64",
    slot_cap_override: int | None = None,
) -> None:
    zstd_bin = find_zstd()
    slot_abs = slice_off + zstd_slice_off
    size_abs = slice_off + zstd_size_off
    orig_comp_len = struct.unpack_from("<I", buf, size_abs)[0]
    slot_cap = slot_cap_override if slot_cap_override is not None else (zstd_size_off - zstd_slice_off)
    if orig_comp_len == 0 or orig_comp_len > slot_cap:
        raise RuntimeError(f"[{label}] Unexpected embedded PongoOS zstd length: {orig_comp_len} (cap={slot_cap})")

    proc = subprocess.run(
        [zstd_bin, "-dc", "--no-check"],
        input=bytes(buf[slot_abs : slot_abs + orig_comp_len]),
        capture_output=True,
        check=True,
    )
    pongo = bytearray(proc.stdout)
    if len(pongo) < PONGO_LOGO_BITMAP_OFF + PONGO_LOGO_BITMAP_LEN:
        raise RuntimeError(f"[{label}] Unexpected PongoOS decompressed size: {len(pongo)}")

    orig_insn = bytes(pongo[PONGO_LOGO_LOOP_OFF : PONGO_LOGO_LOOP_OFF + 4])
    branch_insn = struct.pack("<I", 0x14000015)
    if orig_insn not in (bytes.fromhex("0e008052"), branch_insn):
        raise RuntimeError(f"[{label}] Unexpected PongoOS screen_init insn @ 0x{PONGO_LOGO_LOOP_OFF:x}: {orig_insn.hex()}")
    pongo[PONGO_LOGO_LOOP_OFF : PONGO_LOGO_LOOP_OFF + 4] = branch_insn

    pongo[PONGO_LOGO_BITMAP_OFF : PONGO_LOGO_BITMAP_OFF + PONGO_LOGO_BITMAP_LEN] = b"\x00" * PONGO_LOGO_BITMAP_LEN

    comp = None
    best_len = None
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tmp_in = Path(td) / "pongo.bin"
        tmp_in.write_bytes(bytes(pongo))
        for flags in (
            ["-19", "--no-check", "-c"],
            ["--ultra", "-22", "--no-check", "-c"],
            ["--ultra", "-22", "--single-thread", "--no-check", "-c"],
            ["-19", "-c"],
            ["--ultra", "-22", "-c"],
        ):
            cproc = subprocess.run([zstd_bin, *flags, str(tmp_in)], capture_output=True)
            if cproc.returncode != 0 or not cproc.stdout:
                continue
            cand_len = len(cproc.stdout)
            if best_len is None or cand_len < best_len:
                best_len = cand_len
            if cand_len <= slot_cap:
                comp = cproc.stdout
                break
    if comp is None:
        print(
            f"  [WARN] [{label}] Recompressed PongoOS ({best_len or '?'} B) exceeds embedded slot ({slot_cap} B); "
            "keeping stock embedded PongoOS (hw_init_probe bootlogo still renders)."
        )
        return

    buf[slot_abs : slot_abs + len(comp)] = comp
    if len(comp) < slot_cap:
        buf[slot_abs + len(comp) : slot_abs + slot_cap] = b"\x00" * (slot_cap - len(comp))
    struct.pack_into("<I", buf, size_abs, len(comp))
    print(f"  [+] Patched embedded PongoOS logo ({label}: {orig_comp_len} B -> {len(comp)} B zstd)")

def extract_pongo_modules(raw_slice: bytes, out_dir: Path, min_off: int = 0) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    zstd_bin = find_zstd()
    magic = b"\x28\xb5\x2f\xfd"
    offsets = []
    pos = min_off
    while True:
        idx = raw_slice.find(magic, pos)
        if idx < 0:
            break
        offsets.append(idx)
        pos = idx + 4

    if len(offsets) < 6:
        raise RuntimeError(f"Expected >= 6 zstd frames, found {len(offsets)}")

    for frame_idx, filename in ZSTD_MODULE_MAP.items():
        start = offsets[frame_idx]
        end = offsets[frame_idx + 1] if frame_idx + 1 < len(offsets) else len(raw_slice)
        proc = subprocess.run(
            [zstd_bin, "-dc", "--no-check"],
            input=raw_slice[start:end],
            capture_output=True,
        )
        if not proc.stdout:
            raise RuntimeError(f"Failed to decompress zstd frame #{frame_idx} ({filename}): {proc.stderr.decode('utf-8', 'replace')}")
        out_path = out_dir / filename
        out_path.write_bytes(proc.stdout)
        print(f"  [+] Extracted {filename:10s} ({len(proc.stdout):7d} B, sha256={hashlib.sha256(proc.stdout).hexdigest()[:12]})")

def build_local_api(ipsw_1588: Path, api_dir: Path) -> None:
    dev_dir = api_dir / "device"
    dev_dir.mkdir(parents=True, exist_ok=True)

    link_path = api_dir / "local_1588.ipsw"
    if link_path.exists() or link_path.is_symlink():
        link_path.unlink()
    link_path.symlink_to(ipsw_1588.resolve())

    fsize = ipsw_1588.stat().st_size
    payload = {
        "name": "iPhone 6s",
        "identifier": "iPhone8,1",
        "boards": [
            {"boardconfig": "N71AP", "platform": "s8000", "cpid": 32768, "bdid": 4},
            {"boardconfig": "N71mAP", "platform": "s8003", "cpid": 32771, "bdid": 4},
        ],
        "boardconfig": "N71mAP",
        "platform": "s8003",
        "cpid": 32771,
        "bdid": 4,
        "firmwares": [
            {
                "identifier": "iPhone8,1",
                "version": "15.8.8",
                "buildid": "19H422",
                "sha1sum": "b8d93af9335b4182cf4ed5160000000000000000",
                "md5sum": "00000000000000000000000000000000",
                "filesize": fsize,
                "url": "http://127.0.0.1:8765/local_1588.ipsw",
                "releasedate": "2025-10-01T00:00:00Z",
                "uploaddate": "2025-10-01T00:00:00Z",
                "signed": True,
            }
        ],
    }
    (dev_dir / "iPhone8,1").write_text(json.dumps(payload), encoding="utf-8")
    print(f"  [+] Local API ready: {dev_dir / 'iPhone8,1'} -> local_1588.ipsw ({fsize} B)")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", required=True, help="Extracted upstream runtime directory (.cache/engine/raw)")
    ap.add_argument("--out-dir", required=True, help="Output directory (build/engine)")
    ap.add_argument("--api-dir", required=True, help="Output local_api directory (build/local_api)")
    ap.add_argument("--ipsw-1588", required=True, help="Path to stock iPhone 6s 15.8.8 IPSW")
    args = ap.parse_args()

    raw_dir = Path(args.raw_dir)
    out_dir = Path(args.out_dir)
    bin_dir = out_dir / "bin"
    mod_dir = out_dir / "modules"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "block").mkdir(parents=True, exist_ok=True)
    (out_dir / "image4").mkdir(parents=True, exist_ok=True)

    raw_main = next((p for p in raw_dir.rglob("turdus_merula") if p.is_file()), None)
    raw_helper = next((p for p in raw_dir.rglob("turdusra1n") if p.is_file()), None)
    if not raw_main or not raw_helper:
        raise FileNotFoundError(f"Expected upstream binaries inside {raw_dir}")

    dst_helper = bin_dir / "engine_helper"
    shutil.copy2(raw_helper, dst_helper)
    os.chmod(dst_helper, 0o755)
    sign_binary_if_macos(dst_helper)

    orig_bytes = raw_main.read_bytes()
    is_linux_elf = orig_bytes[:4] == b"\x7fELF"

    if is_linux_elf:
        buf_restore = bytearray(orig_bytes)
        apply_slice_patches(buf_restore, 0, LINUX_X86_64_RESTORE_PATCHES, "linux-x86_64-restore")
        apply_slice_patches(buf_restore, 0, LINUX_X86_64_IRECV_PATCHES, "linux-x86_64-irecv-fix")
        extend_linux_rx_segment(buf_restore, LINUX_X86_64_IRECV_STUB_OFF + 38)

        dst_restore = bin_dir / "engine_restore"
        dst_restore.write_bytes(buf_restore)
        os.chmod(dst_restore, 0o755)
        print(f"[+] Patched restore engine ready (SEP-racer enabled): {dst_restore}")

        buf_pongo = bytearray(orig_bytes)
        apply_slice_patches(buf_pongo, 0, LINUX_X86_64_PATCHES, "linux-x86_64")
        apply_slice_patches(buf_pongo, 0, LINUX_X86_64_IRECV_PATCHES, "linux-x86_64-irecv-fix")
        extend_linux_rx_segment(buf_pongo, LINUX_X86_64_IRECV_STUB_OFF + 38)
        patch_embedded_pongo_logo(
            buf_pongo,
            0,
            LINUX_PONGO_ZSTD_SLICE_OFF,
            LINUX_PONGO_ZSTD_SIZE_OFF,
            "linux-x86_64",
            slot_cap_override=LINUX_PONGO_ZSTD_SLOT_CAP,
        )
        orig_sepracer_sz = struct.unpack_from("<I", orig_bytes, 0x6A87C0)[0]
        cur_sepracer_sz = struct.unpack_from("<I", buf_pongo, 0x6A87C0)[0]
        if cur_sepracer_sz != orig_sepracer_sz:
            raise RuntimeError(
                f"[linux-x86_64] sep_racer size header @ 0x6a87c0 corrupted "
                f"(got=0x{cur_sepracer_sz:x} expected=0x{orig_sepracer_sz:x})"
            )

        buf_boot = bytearray(buf_pongo)
        apply_slice_patches(buf_boot, 0, LINUX_X86_64_NANDBOOT_PATCHES, "linux-x86_64-nandboot")
        dst_boot = bin_dir / "engine_boot"
        dst_boot.write_bytes(buf_boot)
        os.chmod(dst_boot, 0o755)
        print(f"[+] Patched boot engine ready: {dst_boot} ({len(LINUX_X86_64_NANDBOOT_PATCHES)} nandboot patches)")

        buf_ramdisk = bytearray(buf_pongo)
        apply_slice_patches(buf_ramdisk, 0, LINUX_X86_64_RAMDISK_PATCHES, "linux-x86_64-ramdisk")
        dst_ramdisk = bin_dir / "engine_ramdisk"
        dst_ramdisk.write_bytes(buf_ramdisk)
        os.chmod(dst_ramdisk, 0o755)
        print(f"[+] Patched ramdisk engine ready: {dst_ramdisk} ({len(LINUX_X86_64_RAMDISK_PATCHES)} ramdisk patches)")

        print("[*] Extracting embedded PongoOS modules...")
        extract_pongo_modules(bytes(buf_pongo), mod_dir, min_off=0x670000)
    else:
        slices = parse_fat_slices(orig_bytes)
        arm_off, arm_sz = slices["arm64"]

        x86_off = slices["x86_64"][0] if "x86_64" in slices else None

        buf_restore = bytearray(orig_bytes)
        apply_slice_patches(buf_restore, arm_off, ARM64_RESTORE_PATCHES, "arm64-restore")
        if x86_off is not None:
            apply_slice_patches(buf_restore, x86_off, X86_64_RESTORE_PATCHES, "x86_64-restore")

        dst_restore = bin_dir / "engine_restore"
        dst_restore.write_bytes(buf_restore)
        os.chmod(dst_restore, 0o755)
        sign_binary_if_macos(dst_restore)
        print(f"[+] Patched restore engine ready (SEP-racer enabled): {dst_restore}")

        buf_pongo = bytearray(orig_bytes)
        apply_slice_patches(buf_pongo, arm_off, ARM64_PATCHES, "arm64")
        patch_embedded_pongo_logo(buf_pongo, arm_off, PONGO_ZSTD_SLICE_OFF, PONGO_ZSTD_SIZE_OFF, "arm64")
        if x86_off is not None:
            apply_slice_patches(buf_pongo, x86_off, X86_64_PATCHES, "x86_64")
            patch_embedded_pongo_logo(buf_pongo, x86_off, X86_64_PONGO_ZSTD_SLICE_OFF, X86_64_PONGO_ZSTD_SIZE_OFF, "x86_64")

        buf_boot = bytearray(buf_pongo)
        apply_slice_patches(buf_boot, arm_off, ARM64_NANDBOOT_PATCHES, "arm64-nandboot")
        if x86_off is not None:
            apply_slice_patches(buf_boot, x86_off, X86_64_NANDBOOT_PATCHES, "x86_64-nandboot")

        dst_boot = bin_dir / "engine_boot"
        dst_boot.write_bytes(buf_boot)
        os.chmod(dst_boot, 0o755)
        sign_binary_if_macos(dst_boot)
        print(f"[+] Patched boot engine ready: {dst_boot} ({len(ARM64_NANDBOOT_PATCHES)} nandboot patches)")

        buf_ramdisk = bytearray(buf_pongo)
        apply_slice_patches(buf_ramdisk, arm_off, ARM64_RAMDISK_PATCHES, "arm64-ramdisk")
        if x86_off is not None:
            apply_slice_patches(buf_ramdisk, x86_off, X86_64_RAMDISK_PATCHES, "x86_64-ramdisk")

        dst_ramdisk = bin_dir / "engine_ramdisk"
        dst_ramdisk.write_bytes(buf_ramdisk)
        os.chmod(dst_ramdisk, 0o755)
        sign_binary_if_macos(dst_ramdisk)
        print(f"[+] Patched ramdisk engine ready: {dst_ramdisk} ({len(ARM64_RAMDISK_PATCHES)} ramdisk patches)")

        print("[*] Extracting embedded PongoOS modules...")
        extract_pongo_modules(bytes(buf_pongo[arm_off : arm_off + arm_sz]), mod_dir)

    build_local_api(Path(args.ipsw_1588), Path(args.api_dir))
    (out_dir / ".patch_rev").write_text("v6_sep_xfb\n", encoding="utf-8")
    print("[+] Engine & local API setup complete.")

if __name__ == "__main__":
    main()
