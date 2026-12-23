#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host
import a10_patchfinder as pf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE))
DEPS_DIR = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(V5_ROOT, "build", "d111_ios18", "deps")

IMG4 = a10_host.find_host_bin("img4") or "img4"
IBOOTPATCH2 = a10_host.find_host_bin("iBootpatch2") or "iBootpatch2"

LLB_KEYS_19H422 = {
    "d10": "3a8d41070ef7f96788d1d3efa1057ff359bb663cc265853ea5c72dac0f06dc6686640ae93db6d3fc8c48edd42a606ad2",
    "d11": "184847ebde1fe89dc475c4db2e519e929e2e6101a21f275956881df6d056b6b761670b9afb0e4d9c84bf6bcba14d832e",
}

A10_RSA_PATTERNS = (
    ((0x54000141, 0xAA1403E0, 0xA9497BFD), 1, 0xD2800000, "LLB RSA check 1"),
    ((0x7100013F, 0x9A8803E0, 0xD65F03C0), 1, 0xD2800000, "LLB RSA check 2"),
    ((0x52800400, 0x94004E9A, 0x34000040), 1, 0xD2800020, "LLB RSA check 3"),
)

def apply_rsa_sigcheck_bypass(buf: bytearray, family: str) -> None:
    if family.lower() not in ("d10", "d11"):
        raise RuntimeError(f"Built-in LLB RSA patch table only supports d10/d11 (got {family})")
    for seq, idx, repl, label in A10_RSA_PATTERNS:
        pf.patch_u32_by_seq(buf, seq, idx, repl, label)

def build_llb(im4p_in: str, family: str, out_bin: str) -> None:
    key = LLB_KEYS_19H422[family.lower()]
    with tempfile.TemporaryDirectory() as td:
        p0 = os.path.join(td, "llb_dec.bin")
        p1 = os.path.join(td, "llb_p1.bin")
        p2 = os.path.join(td, "llb_p2.bin")
        env = a10_host.tool_env()
        subprocess.check_call([IMG4, "-i", im4p_in, "-o", p0, "-k", key], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raw = bytearray(open(p0, "rb").read())
        assert b"iBoot" in raw, "LLB decrypt failed"
        apply_rsa_sigcheck_bypass(raw, family)
        open(p1, "wb").write(raw)
        subprocess.check_call([IBOOTPATCH2, "-RF", "-i", p1, "-o", p2], env=env)
        patched = open(p2, "rb").read()
        assert b"kernelcachd" in patched and b"devicetred.img4" in patched, "iBootpatch2 -RF strings not found!"
        os.makedirs(os.path.dirname(os.path.abspath(out_bin)), exist_ok=True)
        open(out_bin, "wb").write(patched)
        print(f"OK built patched LLB ({family}): {out_bin} ({len(patched)} bytes, RSA + kernelcachd + devicetred.img4 verified)")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="im4p_in", default=os.path.join(DEPS_DIR, "raw", "LLB.d11.im4p"))
    ap.add_argument("--family", default="d11", choices=["d10", "d11"])
    ap.add_argument("--out", default=os.path.join(DEPS_DIR, "built", "llb_d11.bin"))
    args = ap.parse_args()
    build_llb(args.im4p_in, args.family, args.out)
