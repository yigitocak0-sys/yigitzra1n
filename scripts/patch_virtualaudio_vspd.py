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


N66_HAPTICS_OFFSET = 0x4992BC
N66_HAPTICS_ORIG = 0x7F697F7F
N66_HAPTICS_PATCH = 0x7F697F69

# Complete iOS 16.7.16 (20H392) VirtualAudio.plugin N66 (enum 108 / 0x6c) -> N71 (enum 110 / 0x6e)
# audio routing, built-in mic, stream profile, device settings, haptics & EANC patches.
# Table SW4 (0x4990ea / 0x4991c0) is intentionally untouched so N66 keeps using /Library/Audio/Tunings/N66.
N66_AUDIO_PATCHES: tuple[tuple[str, int, str, int, int], ...] = (
    ("CreateRoutingHandlers (Call/Voice/Speaker)", 0x498CC4, "<H", 0x044E, 0x03F9),
    ("RunTimeDefaults BuiltInMicSelection",        0x498E22, "<H", 0x00D3, 0x003D),
    ("CreateRoutingSettings (RoutingSettings_N71)", 0x49902E, "<H", 0x0835, 0x05CE),
    ("HapticsActuator (Taptic Engine)",            0x4992BC, "<B", 0x7F,   0x69),
    ("StreamProfile (psV0/psI0 Voice/Input)",      0x4995BE, "<H", 0x0017, 0x01F7),
    ("DeviceSettings_Aspen (DeviceSettings_N71)",  0x4996C0, "<B", 0x6D,   0x65),
    ("SupportedAudioChannels (cmp w0, #0x6e->#0x6c)", 0x0F20CC, "<I", 0x7101B81F, 0x7101B01F),
    ("ProximityEANC (cmp w20, #0x6e->#0x6c)",      0x3D61AC, "<I", 0x7101BA9F, 0x7101B29F),
)


def is_virtualaudio_n66_audio_patched(path: Path) -> bool:
    if not path.is_file():
        return False
    data = path.read_bytes()
    for _label, off, fmt, _orig, patched in N66_AUDIO_PATCHES:
        sz = struct.calcsize(fmt)
        if len(data) < off + sz:
            return False
        if struct.unpack_from(fmt, data, off)[0] != patched:
            return False
    return True


def patch_virtualaudio_n66_audio(path: Path) -> bool:
    """Apply all 20H392 enum-108 (N66/N66m) call audio, mic, routing, EANC & haptics fixes."""
    if not path.is_file():
        raise FileNotFoundError(f"VirtualAudio binary not found: {path}")
    data = bytearray(path.read_bytes())
    applied = 0
    already = 0
    for label, off, fmt, orig, patched in N66_AUDIO_PATCHES:
        sz = struct.calcsize(fmt)
        if len(data) < off + sz:
            raise RuntimeError(f"VirtualAudio too small for N66 patch {label} at 0x{off:x}")
        cur = struct.unpack_from(fmt, data, off)[0]
        if cur == patched:
            already += 1
            continue
        if cur != orig:
            raise RuntimeError(
                f"VirtualAudio N66 patch mismatch at 0x{off:x} ({label}): got 0x{cur:x}, expected 0x{orig:x}"
            )
        struct.pack_into(fmt, data, off, patched)
        applied += 1
    if applied > 0:
        path.write_bytes(data)
        print(f"[+] Patched VirtualAudio for N66 call audio, mic, routing & haptics ({applied} applied, {already} already present): {path}")
        return True
    print(f"[+] VirtualAudio already patched for N66 call audio, mic, routing & haptics ({already}/{len(N66_AUDIO_PATCHES)}): {path}")
    return False


def patch_virtualaudio_n66_haptics(path: Path) -> bool:
    """Backward-compatible wrapper applying full N66 audio + haptics VirtualAudio patches."""
    return patch_virtualaudio_n66_audio(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("virtualaudio", type=Path, help="Path to VirtualAudio.plugin/VirtualAudio")
    ap.add_argument("--n66-haptics", "--n66-audio", dest="n66_audio", action="store_true", help="Also apply 20H392 N66 call audio, mic, routing, EANC & Taptic Engine patches (enum 108)")
    args = ap.parse_args()
    patch_virtualaudio_vspd(args.virtualaudio)
    if args.n66_audio:
        patch_virtualaudio_n66_audio(args.virtualaudio)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
