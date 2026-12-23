#!/usr/bin/env python3
from __future__ import annotations
import argparse
import ctypes
import os
import shutil
import struct
import subprocess
import tempfile

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host
import a10_patchfinder as pf

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE_DIR))

def _find_img4() -> str:
    return a10_host.find_host_bin("img4") or "img4"

IMG4_BIN = _find_img4()

SRC_IVKEY = "c792fd7b31e778485c0c1f3018e1858c72dec944f478740c6fbb96b292e344b2d391a28d49e42d0d1782858f5daa679b"
DST_IV  = "18270b0179e61e4925531cb0c7ca6b1b"
DST_KEY = "072f0aee07c03a5d6f91221895be4050ec584c7d7dc593af90f16d4cfa2d5b32"

BOOT_STUB_SIZE = 65536
SEP_CHIPID_WIN = bytes.fromhex("9a8148f21100c5f8")
SEP_CRC_WIN = bytes.fromhex("159d884240f0e581")
SEP_STUB_SEQ = (0xE1500001, 0x1A00001E, 0xEE1D0F90)

COMPRESSION_LZVN = 0x900

def _libcomp():
    lib = ctypes.CDLL("/usr/lib/libcompression.dylib")
    lib.compression_encode_buffer.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_int,
    ]
    lib.compression_encode_buffer.restype = ctypes.c_size_t
    lib.compression_decode_buffer.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_int,
    ]
    lib.compression_decode_buffer.restype = ctypes.c_size_t
    return lib

def _liblzvn_linux():
    for cand in (
        os.path.join(V5_ROOT, "tools", "host_bin", f"linux-{os.uname().machine}", "liblzvn.so"),
        os.path.join(V5_ROOT, "tools", "host_bin", "linux-x86_64", "liblzvn.so"),
    ):
        if os.path.isfile(cand):
            lib = ctypes.CDLL(cand)
            lib.ygr_lzvn_encode.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
            lib.ygr_lzvn_encode.restype = ctypes.c_size_t
            lib.ygr_lzvn_decode.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
            lib.ygr_lzvn_decode.restype = ctypes.c_size_t
            return lib
    raise RuntimeError("Missing liblzvn.so in tools/host_bin/linux-x86_64")

def lzvn_decode(src: bytes, cap: int = 8 * 1024 * 1024) -> bytes:
    dst = ctypes.create_string_buffer(cap)
    if a10_host.IS_MACOS:
        lib = _libcomp()
        n = lib.compression_decode_buffer(dst, cap, src, len(src), None, COMPRESSION_LZVN)
    else:
        lib = _liblzvn_linux()
        n = lib.ygr_lzvn_decode(dst, cap, src, len(src))
    if n == 0:
        raise RuntimeError("LZVN decode failed")
    return dst.raw[:n]

def lzvn_encode(src: bytes) -> bytes:
    cap = len(src) + 65536
    dst = ctypes.create_string_buffer(cap)
    if a10_host.IS_MACOS:
        lib = _libcomp()
        n = lib.compression_encode_buffer(dst, cap, src, len(src), None, COMPRESSION_LZVN)
    else:
        lib = _liblzvn_linux()
        n = lib.ygr_lzvn_encode(dst, cap, src, len(src))
    if n == 0:
        raise RuntimeError("LZVN encode failed")
    return dst.raw[:n]

def build_custom_sep(src_im4p: str, dst_im4p: str, out_im4p: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        dec_path = os.path.join(td, "dec.bin")
        env = a10_host.tool_env()
        subprocess.check_call([IMG4_BIN, "-i", src_im4p, "-o", dec_path, "-k", SRC_IVKEY], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dec = bytearray(open(dec_path, "rb").read())
        assert len(dec) > BOOT_STUB_SIZE, f"Unexpected dec.bin size: {len(dec)}"

        orig_comp_sz = struct.unpack_from("<I", dec, 16)[0]
        lzvn_in = bytes(dec[BOOT_STUB_SIZE:])
        print(f"Boot stub comp_sz={orig_comp_sz}, actual tail={len(lzvn_in)}")

        sep = bytearray(lzvn_decode(lzvn_in))
        print(f"Decompressed sepOS: {len(sep)} bytes")
        assert b"Built by" in dec[:BOOT_STUB_SIZE] or b"Built by" in sep, "Missing 'Built by' marker"

        chip_off = pf.patch_bytes_by_window(sep, SEP_CHIPID_WIN, 4, b"\x10", "sepOS chipid T8011->T8010")
        crc_off = pf.patch_bytes_by_window(sep, SEP_CRC_WIN, 4, bytes.fromhex("00bf00bf"), "sepOS crc32 check")
        print(f"Patched sepOS dynamically: chipid@{chip_off} crc32@{crc_off}")

        lzvn_out = lzvn_encode(bytes(sep))
        assert lzvn_decode(lzvn_out) == bytes(sep), "LZVN roundtrip verification failed"
        print(f"Re-compressed LZVN: {len(lzvn_out)} bytes (roundtrip OK)")

        if len(lzvn_out) <= len(dec) - BOOT_STUB_SIZE:
            dec[BOOT_STUB_SIZE : BOOT_STUB_SIZE + len(lzvn_out)] = lzvn_out
        else:
            dec = bytearray(dec[:BOOT_STUB_SIZE]) + bytearray(lzvn_out)
        if len(dec) % 16 != 0:
            dec.extend(b"\x00" * (16 - (len(dec) % 16)))
        stub_off = pf.patch_u32_by_seq(dec, SEP_STUB_SEQ, 1, 0xE320F000, "sepOS boot stub check", start=0, end=BOOT_STUB_SIZE)
        print(f"Patched boot stub dynamically@{stub_off}")
        struct.pack_into("<I", dec, 16, len(lzvn_out))

        chk_dst = os.path.join(td, "chk_dst.bin")
        subprocess.check_call([IMG4_BIN, "-i", dst_im4p, "-o", chk_dst, "-k", DST_IV + DST_KEY], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert b"Built by" in open(chk_dst, "rb").read(), "DST_IV/DST_KEY did not cleanly decrypt j171ap template"

        dec2_path = os.path.join(td, "dec2.bin")
        enc_path = os.path.join(td, "enc.bin")
        open(dec2_path, "wb").write(dec)
        enc_cmd = [
            "openssl", "enc", "-aes-256-cbc", "-iv", DST_IV, "-K", DST_KEY,
            "-in", dec2_path, "-out", enc_path,
        ]
        if len(dec) % 16 == 0:
            enc_cmd.insert(3, "-nopad")
        subprocess.check_call(enc_cmd)
        os.makedirs(os.path.dirname(os.path.abspath(out_im4p)), exist_ok=True)
        subprocess.check_call([IMG4_BIN, "-i", dst_im4p, "-R", enc_path, "-o", out_im4p], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        ver_path = os.path.join(td, "ver.bin")
        subprocess.check_call([IMG4_BIN, "-i", out_im4p, "-o", ver_path, "-k", DST_IV + DST_KEY], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ver = open(ver_path, "rb").read()
        assert ver == bytes(dec), f"Self-verify dec mismatch ({len(ver)} vs {len(dec)})"
        ver_sep = lzvn_decode(ver[BOOT_STUB_SIZE:])
        assert ver_sep == bytes(sep) and ver_sep[chip_off] == 0x10
        print(f"OK built & verified {out_im4p} ({os.path.getsize(out_im4p)} bytes)")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst-template", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    build_custom_sep(args.src, args.dst_template, args.out)
