#!/usr/bin/env python3
"""Patch iOS 16.7.16 (20H392) VirtualAudio.plugin so Siri & Dictation (vspd) enable codec mic power.

On iOS 16.7.16, DeviceFactory_Aspen skips attaching the Device_Codec_Aspen microphone-power
('iend', control ID 434) listener when port == 'pmbi' AND device_type == 'vspd':
    0x1c4ba4: cmp  w17, w13          ; port == 'pmbi'
    0x1c4ba8: ccmp w11, w15, #4, eq  ; skip when device_type == 'vspd' (0x7a4f0164)
    0x1c4bac: csel w0, w10, w0, ne

On iPhone 6s (N71) and 6s Plus (N66) with the CS42L71 codec, leaving 'iend' = 0 causes
AppleARMIISAudio input DMA to time out after 5 seconds (error 1852797029 / 'nope').
Changing 0x1c4ba8 to `ccmp w11, wzr, #4, eq` (0x7a5f0164) attaches the standard refcounted
WillStartIO/DidStopIO mic-power listener to vspd as well, so mic power turns on when Siri
or Dictation starts and turns right back off when it stops.
"""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

KNOWN_OFFSET = 0x1C4BA8
PREV_WORD = 0x6B0D023F   # cmp w17, w13 ('pmbi')
ORIG_WORD = 0x7A4F0164   # ccmp w11, w15, #0x4, eq ('vspd')
PATCH_WORD = 0x7A5F0164  # ccmp w11, wzr, #0x4, eq
NEXT_WORD = 0x1A801140   # csel w0, w10, w0, ne


def _find_site(data: bytes | bytearray) -> tuple[int, bool]:
    """Return (offset, already_patched) or raise RuntimeError."""
    if len(data) >= KNOWN_OFFSET + 8:
        prev_w, cur_w, next_w = struct.unpack_from("<III", data, KNOWN_OFFSET - 4)
        if prev_w == PREV_WORD and next_w == NEXT_WORD:
            if cur_w == ORIG_WORD:
                return KNOWN_OFFSET, False
            if cur_w == PATCH_WORD:
                return KNOWN_OFFSET, True

    orig_sig = struct.pack("<III", PREV_WORD, ORIG_WORD, NEXT_WORD)
    idx = data.find(orig_sig)
    if idx >= 0:
        return idx + 4, False

    patched_sig = struct.pack("<III", PREV_WORD, PATCH_WORD, NEXT_WORD)
    idx2 = data.find(patched_sig)
    if idx2 >= 0:
        return idx2 + 4, True

    raise RuntimeError("Could not locate VirtualAudio vspd mic-power check pattern")


def is_virtualaudio_vspd_patched(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        _, already = _find_site(path.read_bytes())
        return already
    except Exception:
        return False


def patch_virtualaudio_vspd(path: Path) -> bool:
    if not path.is_file():
        raise FileNotFoundError(f"VirtualAudio binary not found: {path}")
    data = bytearray(path.read_bytes())
    off, already = _find_site(data)
    if already:
        print(f"[+] VirtualAudio already patched for Siri/Dictation vspd mic power (0x{off:x}): {path}")
        return False
    struct.pack_into("<I", data, off, PATCH_WORD)
    path.write_bytes(data)
    print(f"[+] Patched VirtualAudio for Siri/Dictation vspd mic power (0x{off:x}: 0x{ORIG_WORD:08x} -> 0x{PATCH_WORD:08x}): {path}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("virtualaudio", type=Path, help="Path to VirtualAudio.plugin/VirtualAudio")
    args = ap.parse_args()
    patch_virtualaudio_vspd(args.virtualaudio)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
