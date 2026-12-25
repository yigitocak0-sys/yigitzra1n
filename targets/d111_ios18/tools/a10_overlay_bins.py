from __future__ import annotations
import hashlib
import os
import plistlib
import struct
from typing import Callable

import a10_patchfinder as pf
import macho_lc


def _mutate_macho(path: str, ident: str, td: str, tag: str, mutate_fn: Callable[[bytearray], None],
                  keep_ent: bool = True, set_exec: bool = False) -> bytearray:
    ent = os.path.join(td, f"{tag}.ent")
    has_ent = macho_lc.dump_entitlements(path, ent) if keep_ent else False
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    mutate_fn(buf)
    open(path, "wb").write(buf)
    if set_exec:
        os.chmod(path, 0o755)
    macho_lc.resign(path, ident, ent if has_ent else None)
    return buf


def patch_moduleacm(path: str, td: str) -> None:
    def _apply(buf: bytearray) -> None:
        pf.patch_u32_by_seq(buf, (0xAA1303E4, 0x940076B7, 0xAA0003FB), 1, 0x52800020, "ModuleACM DTO")
    _mutate_macho(path, "com.apple.LocalAuthentication.ModuleACM", td, "moduleacm", _apply)
    print("  [+] Patched ModuleACM")


def patch_lockdownd(path: str, td: str) -> None:
    def _apply(buf: bytearray) -> None:
        pf.patch_u32_by_seq(buf, (0xF94047E8, 0x52808089, 0xF9000D09), 1, 0x52800049, "lockdownd Trust")
    _mutate_macho(path, "com.apple.lockdownd", td, "lockdownd", _apply)
    print("  [+] Patched lockdownd")


def patch_powerd(path: str, td: str) -> None:
    def _apply(buf: bytearray) -> None:
        needle = b"\x00AppleSmartBattery\x00"
        if buf.count(needle) != 1:
            raise RuntimeError("powerd AppleSmartBattery string count != 1")
        pos = buf.find(needle) + 1
        buf[pos : pos + 18] = b"IOPMPowerSource".ljust(18, b"\x00")
        off = pf.find_unique_u32_seq(buf, (0x940159F1, 0xD101C3FF, 0xA9054FF4), 1, "powerd battery auth")
        struct.pack_into("<II", buf, off, 0x52800020, 0xD65F03C0)
    _mutate_macho(path, "com.apple.powerd", td, "powerd", _apply, set_exec=True)
    print("  [+] Patched powerd")


def patch_batteryusageui(path: str) -> None:
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    pf.patch_u32_by_seq(buf, (0x14000003, 0x12800014, 0x94010CEF), 1, 0x52800014, "BatteryUsageUI status")
    open(path, "wb").write(buf)
    os.chmod(path, 0o755)
    macho_lc.resign(path, "com.apple.settings.BatteryUsageUI", None)
    print("  [+] Patched BatteryUsageUI")


def patch_thermalmonitord(path: str, td: str) -> None:
    def _apply(buf: bytearray) -> None:
        if b"tm1999e121298b648399d013196e64b976" not in buf:
            raise RuntimeError("thermalmonitord J171 guard mismatch")
        adrp_off = pf.patch_u32_by_seq(buf, (0x14000006, 0xD0000368, 0x91024108), 1, 0xF0000448, "thermal case adrp")
        struct.pack_into("<I", buf, adrp_off + 4, 0x91032108)
        pf.patch_u32_by_seq(buf, (0x6B09011F, 0x54003821, 0xD0000368), 1, 0x540036E1, "thermal D101/D111 leaf")
    _mutate_macho(path, "com.apple.thermalmonitord", td, "thermal", _apply, set_exec=True)
    print("  [+] Patched thermalmonitord")


def patch_corespeechd(path: str, td: str) -> None:
    ent = os.path.join(td, "corespeechd.ent")
    if not macho_lc.dump_entitlements(path, ent):
        raise RuntimeError("corespeechd missing entitlements")
    pl = plistlib.load(open(ent, "rb"))
    pl.pop("com.apple.sensorkit.writer.allow", None)
    plistlib.dump(pl, open(ent, "wb"))
    macho_lc.resign(path, "com.apple.corespeechd", ent)
    print("  [+] Re-signed corespeechd")


def patch_mobilephone_binary(path: str) -> None:
    buf = bytearray(open(path, "rb").read())
    stub_off = pf.find_unique_u32_seq(buf, (0xD4200020, 0xF0000681, 0xF9463C21), 1, "MobilePhone setHidden stub")
    pill_off = pf.patch_u32_by_seq(buf, (0x1E204100, 0xD2800002, 0x9405CFDF), 1, 0xD2800022, "MobilePhone pillView hidden=1")
    bl_ins = 0x94000000 | (((stub_off - (pill_off + 4)) >> 2) & 0x03FFFFFF)
    struct.pack_into("<I", buf, pill_off + 4, bl_ins)
    pf.patch_u32_by_seq(buf, (0xAA0003F4, 0xB4000215, 0x52800002), 1, 0x14000010, "MobilePhone senderIdentity hide")
    open(path, "wb").write(buf)
    print("  [+] Patched MobilePhone")


def patch_virtualaudio_avap(path: str, td: str) -> None:
    skip_avap = os.environ.get("YGR_SKIP_VIRTUALAUDIO_AVAP_PATCH", "") == "1"
    if skip_avap:
        buf = open(path, "rb").read()
        print(f"  [*] Skipped VirtualAudio avap patch via YGR_SKIP_VIRTUALAUDIO_AVAP_PATCH=1 (sha256={hashlib.sha256(buf).hexdigest()[:12]})")
        return
    offs = [0, 0]
    def _apply(buf: bytearray) -> None:
        uaf_off = pf.patch_u32_by_seq(buf, (0xA90557E9, 0x910143E0, 0x97F50E41), 2, 0xD503201F, "VirtualAudio avap CFArray early-release")
        unk_off = pf.patch_u32_by_seq(buf, (0x910443FF, 0xD65F03C0, 0xB00014A8, 0x9115A108, 0x08DFFD08, 0x36000DE8), 2, 0xAA1503E0, "VirtualAudio avap unknown-profile unlock", start=uaf_off, end=uaf_off + 0x1000)
        struct.pack_into("<II", buf, unk_off + 4, 0x9403F57D, 0x17FFFE54)
        offs[0] = uaf_off
        offs[1] = unk_off
    buf = _mutate_macho(path, "com.apple.audio.VirtualAudio", td, "virtualaudio", _apply, set_exec=True)
    print(f"  [+] Patched VirtualAudio BT avap (uaf_nop={hex(offs[0])}, unk_skip={hex(offs[1])}, sha256={hashlib.sha256(buf).hexdigest()[:12]})")
