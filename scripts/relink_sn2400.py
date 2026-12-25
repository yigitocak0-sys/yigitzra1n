#!/usr/bin/env python3
"""Relink the 19H422 n71 Tigris driver into the 20H392 T7000 slot.

Profile addresses are unslid. Vtable addresses include the two header words.
Call records are text-relative LDR/BR pairs, grouped by byte offset from vptr.
"""
from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import relink_cs42l71 as rl
import relink_baseband_mav13 as bb
import relink_d2255 as d2255
from relink_d2255 import NAMES, signed, encode_adrp, adrp_page, encode_b

if not __debug__:
    raise RuntimeError("SN2400 verification requires assertions. Disable Python optimization.")

DONOR = "com.apple.driver.AppleSN2400Charger"
SLOT = "com.apple.driver.usb.AppleUSBHostT7000"
PUBLIC = {
    # name: (virtual entries excluding header, instance bytes)
    "OSMetaClassBase": (13, None), "OSMetaClass": (14, None),
    "OSObject": (15, 16), "OSCollection": (26, 24),
    "IORegistryEntry": (75, 40), "IOService": (168, 136), "IOPMPowerSource": (169, 312),
    "OSData": (34, 40), "OSSet": (38, 32), "OSDictionary": (42, 40),
    "OSBoolean": (19, 16), "OSNumber": (26, 24),
    "IOWorkLoop": (35, 72), "IOEventSource": (27, 72),
    "IOInterruptEventSource": (34, 104), "IOTimerEventSource": (43, 96),
}
HID = {"IOHIDEventService", "IOHIDDevice", "AppleARMPMUSensor", "AppleARMPMUTempSensor", "AppleARMPMUPowerSensor"}


class Image:
    def __init__(self, buf, macho, symbols):
        self.buf, self.segs, self.syms = buf, macho["segs"], symbols

    def read(self, addr, size):
        pos = rl.va_to_off(self.segs, addr)
        assert pos is not None and rl.va_to_off(self.segs, addr + size - 1) == pos + size - 1, hex(addr)
        return self.buf[pos:pos + size]

    def q(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def w(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def pair(self, pc, opcode=0x91000000):
        w, v = struct.unpack("<II", self.read(pc, 8))
        assert w & 0x9f000000 == 0x90000000 and v & 0xffc00000 == opcode, hex(pc)
        assert (v >> 5) & 31 == w & 31, hex(pc)
        return adrp_page(w, pc) + ((v >> 10) & 4095) * (1 if opcode == 0x91000000 else (1 << (opcode >> 30)))

    def table(self, addr, count):
        assert self.read(addr, 16) == bytes(16), f"Bad vtable header {addr:#x}"
        slots = struct.unpack(f"<{count}Q", self.read(addr + 16, count * 8))
        assert all(slots) and not self.q(addr + 16 + count * 8), f"Vtable length at {addr:#x}"
        return slots

    def layout(self, addr, name, size, signature):
        for offset, value in ((16, "site." + name), (32, signature)):
            assert self.read(self.q(addr + offset), len(value) + 1) == value.encode() + b"\0", name
        assert self.w(addr + 44) == size, f"{name} allocation size"

    def stub(self, pc):
        w = self.w(pc)
        assert w & 0x7c000000 == 0x14000000
        stub = pc + 4 * signed(w & 0x3ffffff, 26)
        assert self.w(stub + 8) == 0xd61f0200
        return self.q(self.pair(stub, 0xf9400000))


def verify_calls(img, text, profile, tables):
    branches, loads = set(), set()
    for receiver, offsets in profile["calls"].items():
        for key, sites in offsets.items():
            offset = int(key, 16)
            # Two explicit IOService calls use the ZTV symbol, before the header.
            slot = (offset - (16 if receiver.endswith("::super") else 0)) // 8
            name = receiver.split(":")[0]
            assert offset % 8 == 0 and 0 <= slot < len(tables[name][0]), (name, key)
            for site in sites:
                load, call = (int(p, 16) for p in site.split("/"))
                w, v = img.w(text + load), img.w(text + call)
                assert load not in loads and load < call and w & 0xffc003e0 == 0xf9400100, site
                assert ((w >> 10) & 4095) * 8 == offset and w & 31 == (v >> 5) & 31, site
                loads.add(load)
                branches.add(call)
    # Three HDQ paths converge at BR x7. The timer and debug property
    # handlers each have a shared BLR. Other indirect branches are a
    # switch jump and the kmod start/stop hooks. Import stubs follow __text.
    actual = {i for i in range(0, 0x35c8, 4)
              if img.w(text + i) & 0xfffffc1f in (0xd61f0000, 0xd63f0000)}
    assert len(loads) == 91 and len(branches) == 87
    assert actual == branches | {0xd6c, 0x3570, 0x35bc}, "Unexpected indirect control flow"


def verify_bindings(b15, m15, syms15, v2s15, b16, m16, syms16, prof, dk, pl16):
    a, b = Image(b15, m15, syms15), Image(b16, m16, syms16)
    assert hashlib.sha256(b15).hexdigest() == prof["donor_sha256"], "Expected 19H422 n71"
    priv = {int(k, 16): int(v, 16) for k, v in prof["bindings"].items()}
    virtual = {int(k, 16): int(v, 16) for k, v in prof["private_virtual_targets"].items()}
    got = {int(k, 16): int(v, 16) for k, v in prof["private_got"].items()}
    dc, te = (dk["segs"][s]["va"] for s in ("__DATA_CONST", "__TEXT_EXEC"))
    assert len(priv) == 20 and len(got) == 14
    assert all(a.q(dc + off) == target for off, target in got.items())
    assert len(prof["layouts"]) == 18 and len(prof["private_vtables"]) == 10
    # Pin code from the audited builds. Only the charger-function range
    # is pinned in AppleARMPMU so unrelated B1 power-source patches can vary.
    assert set(prof["code_sha256"]) == {k for k in dk["dict"]["OSBundleLibraries"]
                                       if not k.startswith("com.apple.kpi.")}
    for bid, ranges in prof["code_sha256"].items():
        dest = bb.get_kext_info(b16, m16, pl16, bid)["segs"]["__TEXT_EXEC"]
        assert len(ranges) == 2
        for img, (start, length, digest) in zip((a, b), ranges):
            addr = int(start, 16)
            if img is b:
                assert dest["va"] <= addr and addr + length <= dest["va"] + dest["filesize"], bid
            assert hashlib.sha256(img.read(addr, length)).hexdigest() == digest, f"{bid} code changed"

    for name, (u, v, size, signature) in prof["layouts"].items():
        a.layout(int(u, 16), name, size, signature)
        b.layout(int(v, 16), name, size, signature)
    for name, (u, p, q) in prof["globals"].items():
        for img, pc, target in ((a, int(p, 16), int(u, 16)), (b, int(q, 16), priv[int(u, 16)])):
            assert img.read(img.pair(pc), len(name) + 1) == name.encode() + b"\0", name
            assert img.pair(pc + 12, 0xf9000000) == target and img.q(target) == 0, name
            symbol = "11withCString" if name == "USB" else "17withCStringNoCopy"
            assert img.stub(pc + 8) == img.syms[f"__ZN8OSSymbol{symbol}EPKc"], name

    tables = {}
    for name, (count, size) in PUBLIC.items():
        label = f"{len(name)}{name}"
        if size:
            for img in (a, b):
                ctor = img.syms[f"__ZN{label}9MetaClassC2Ev"]
                pc = ctor + (0x14 if name == "OSObject" else 0x20 if name in
                             {"OSData", "OSSet", "OSDictionary", "OSNumber", "OSBoolean"} else 0x18)
                assert img.w(pc) == 0x52800003 | (size << 5), f"{name} sizeof"
                assert img.w(pc + 4) == encode_b(pc + 4, img.syms["__ZN11OSMetaClassC2EPKcPKS_j"]) | 0x80000000
        tables[name] = tuple(img.table(img.syms["__ZTV" + label], count) for img in (a, b))
    vt = {n: (int(x, 16), int(y, 16)) for n, (x, y, _) in prof["private_vtables"].items()}
    for name, (u, v) in vt.items():
        count = prof["private_vtables"][name][2]
        src = a.table(u, count)
        dst = b.table(v, count + int(name in HID))
        if name in HID:
            # IOHIDEventService appends slot 217. All derived tails move by eight bytes.
            assert dst[217] == 0xfffffff005afce50
            dst = dst[:217] + dst[218:]
        tables[name] = src, dst
    for name, (src, dst) in tables.items():
        assert len(src) == len(dst), f"{name} vtable length mismatch"
        for i, (x, y) in enumerate(zip(src, dst)):
            if y in {syms16.get(s) for s in v2s15.get(x, ())}:
                continue
            if name in PUBLIC and i < 2 and x not in v2s15:
                # Stripped destructors or pure-virtual traps.
                if name == "OSSet":
                    for img, p in ((a, x), (b, y)):
                        assert img.pair(p + 16) == img.syms["__ZTV5OSSet"] + 16
                    assert a.read(x, 16) == b.read(y, 16) and a.read(x+24, 52) == b.read(y+24, 52)
                elif name in {"OSMetaClassBase", "OSMetaClass", "OSCollection"}:
                    assert a.w(x) == b.w(y) == 0xd4200020
                else:
                    assert a.read(x, 12) == b.read(y, 12) == bytes.fromhex("08008092080000f9c0035fd6")
            else:
                assert virtual.get(x) == y, f"{name} slot {i} changed: {x:#x} -> {y:#x}"

    for idx, img in enumerate((a, b)):
        def bound(off):
            return got[off] if idx == 0 else priv[got[off]]

        # Adjacent static MetaClass objects and the constructor's last
        # field pair bound the storage required by the two donor classes.
        service = img.syms["__ZN9IOService10gMetaClassE"]
        assert service - img.syms["__ZN14IOPMrootDomain10gMetaClassE"] == 0x28
        assert img.w(img.syms["__ZN11OSMetaClassC2EPKcPKS_j"] + 0x2c) == 0x29047c03
        assert img.q(vt["IOHIDEventService"][idx] - 8) == service
        assert img.q(vt["IOHIDDevice"][idx] - 8) == img.q(vt["IOHIDEventService"][idx] - 16)
        power = vt["AppleARMPMUPowerSource"][idx]
        pmu = vt["AppleARMPMUCharger"][idx]
        assert img.q(power - 8) == img.syms["__ZN15IOPMPowerSource10gMetaClassE"]
        assert img.q(pmu - 8) == img.q(power - 16)
        assert tables["AppleARMPMUCharger"][idx][0x118 // 8] == tables["IOService"][idx][0x118 // 8]
        arm = vt["AppleARMFunction"][idx]
        charger = vt["AppleARMFunctionCharger"][idx]
        iic = vt["AppleARMIICDevice"][idx]
        assert bound(0x60) == iic - 16 and img.q(iic - 8) == img.syms["__ZN9IOService10gMetaClassE"]
        assert img.pair(tables["AppleARMIICDevice"][idx][7]) == img.q(iic - 16)
        assert img.q(charger - 16) == bound(0x80) == img.pair(tables["AppleARMFunctionCharger"][idx][7])
        assert img.q(charger - 8) == img.q(arm - 16)
        assert img.q(arm - 8) == img.syms["__ZN8OSObject10gMetaClassE"]
        assert img.pair(bound(0xa8) + 12) == charger + 16
        ctor, dtor = img.stub(bound(0xa8) + 8), img.stub(bound(0xb0))
        assert img.pair(ctor + 12) == arm + 16
        assert img.stub(ctor + 8) == img.syms["__ZN8OSObjectC2EPK11OSMetaClass"]
        assert img.stub(dtor) == img.syms["__ZN8OSObjectD2Ev"]
        # The native factory constructs the native HID subclasses. No HID
        # object is embedded in the donor and the factory owns this LDR.
        factory = bound(0x68)
        assert img.w(factory + 0xac) == 0xf9400108 | ((229 + idx) << 10)
        for offset, name in ((0x58, "AppleARMPMUTempSensor"), (0x80, "AppleARMPMUPowerSensor")):
            assert img.pair(factory + offset) == vt[name][idx] + 16
            assert img.q(vt[name][idx] - 8) == img.q(vt["AppleARMPMUSensor"][idx] - 16)
            assert img.q(vt[name][idx] + 16 + 0x728 + 8 * idx) == tables[name][idx][-1]
        assert img.q(vt["AppleARMPMUSensor"][idx] - 8) == img.q(vt["IOHIDDevice"][idx] - 16)

    # Compare complete imported bodies after masking only address operands.
    # The factory's single virtual displacement difference was checked above.
    for off, length in ((0x50, 0x54), (0x58, 0xb8), (0x68, 0x13c), (0xa8, 32), (0xb0, 4)):
        x, y = got[off], priv[got[off]]
        for j in range(0, length, 4):
            u, v = a.w(x + j), b.w(y + j)
            if u == v or (off, j) == (0x68, 0xac):
                continue
            if u & 0x9f000000 == 0x90000000:
                mask = 0x9f00001f
            elif u & 0x7c000000 == 0x14000000:
                mask = 0xfc000000
            else:
                assert a.w(x + j - 4) & 0x9f000000 == 0x90000000
                mask = ~(4095 << 10)
            assert u & mask == v & mask, f"GOT+{off:#x} instruction {j:#x}"
    # All four callback bodies, including the expansion field at +0x14,
    # and the inherited PMU implementations are identical.
    start = 0xfffffff005d62430
    assert a.read(start, 0x134) == b.read(priv[start], 0x134)
    for off in (0x88, 0x90, 0x98, 0xa0):
        assert priv[got[off]] - priv[start] == got[off] - start
    assert a.read(tables["AppleARMIICDevice"][0][172], 16) == b.read(tables["AppleARMIICDevice"][1][172], 16)

    for delta, name in ((0x190, "IOService"), (0x6e8, "OSMetaClass"),
                        (0x780, "AppleARMFunctionCharger"), (0x908, "OSMetaClass")):
        src, dst = tables[name]
        for i, target in enumerate(a.table(dc + delta, len(src))):
            if not te <= target < te + 0x35c8:
                assert target == src[i], (name, i)
                if target in priv:
                    assert priv[target] == dst[i], (name, i)
    verify_calls(a, te, prof, tables)
    return priv


def verify_output(buf, original, dk, sk, head, kmod, relocs, offsets, tail, profile):
    # The shared verifier walks every prelink header and every KASLR target.
    d2255.verify_output(buf, len(original), DONOR, SLOT, head)
    m = rl.parse_macho(buf)
    img = Image(buf, m, {})
    pl, _, _, sec = rl.load_prelink_info(buf, m["segs"])
    assert sum(e["CFBundleIdentifier"] == DONOR for e in pl["_PrelinkInfoDictionary"]) == 1
    ki = bb.get_kext_info(buf, m, pl, DONOR)
    expected = dict(dk["dict"], _PrelinkExecutableLoadAddr=head, _PrelinkExecutableSourceAddr=head,
                    _PrelinkKmodInfo=kmod, OSBundleRequired="Root")
    assert ki["dict"] == expected, "Modified donor plist or personality"
    assert img.q(kmod + 0x9c) == head and kmod + 0x9c not in relocs
    blob = base64.b64decode(pl["_PrelinkLinkKASLROffsets"])
    assert struct.unpack(f"<{1 + len(offsets)}I", blob) == (len(offsets), *offsets)
    for addr, value in relocs.items():
        assert img.q(addr) == value, f"Bad fixup at {addr:#x}"
    ranges = [(sec["offset"], sec["size"])]
    for name in NAMES:
        src, slot, dst = (k["segs"][name] for k in (dk, sk, ki))
        addr, size = slot["va"], slot["filesize"]
        assert dst["va"] == addr and dst["fileoff"] == addr - head
        assert dst["filesize"] == dst["vmsize"] == (size if name.startswith("__TEXT") else src["filesize"])
        assert len(src["sects"]) == len(dst["sects"]), f"{name} section count mismatch"
        for (sn, va, length, off), (dn, da, dl, do) in zip(src["sects"], dst["sects"]):
            assert (dn, da, dl, do) == (sn, addr + va - src["va"], length, da - head if off else 0)
            assert addr <= da <= da + dl <= addr + dst["filesize"]
        ranges.append((rl.va_to_off(m["segs"], addr), size))
        end = tail if name == "__TEXT_EXEC" else addr + src["filesize"]
        assert end <= addr + size
        if end < addr + size:
            assert not any(img.read(end, addr + size - end)), f"Nonzero {name} padding"
    pos = 0
    for start, length in sorted(ranges):
        assert pos <= start and original[pos:start] == buf[pos:start], "Change outside slot or prelink plist"
        pos = start + length
    assert original[pos:] == buf[pos:]
    dc, te = (ki["segs"][s]["va"] for s in ("__DATA_CONST", "__TEXT_EXEC"))
    assert hashlib.sha256(img.read(te, ki["segs"]["__TEXT_EXEC"]["filesize"])).hexdigest() == profile["output_exec_sha256"], "Unexpected relocated code"
    assert img.q(dc + 0x770) - img.q(dc + 0x180) == 0x28
    assert img.q(dc + 0x188) == relocs[dc + 0xd8] and img.q(dc + 0x778) == relocs[dc + 0x80]
    img.layout(dc + 0x990, "AppleSN2400Charger", 0xe8, "12111112122212121112111222222")
    img.layout(dc + 0x9d0, "AppleSN2400ChargerFunction", 0x90, "121111111121212222")
    for delta, count in ((0x190, 168), (0x6e8, 14), (0x780, 46), (0x908, 14)):
        img.table(dc + delta, count)
        assert all(dc + delta + 16 + 8*i in relocs for i in range(count))
    for off, key in profile["private_got"].items():
        assert relocs[dc + int(off, 16)] == int(profile["bindings"][key], 16)
    assert all(dc + i in relocs for i in range(0, 0x170, 8))
    for pc in range(te + 0x35c8, te + 0x3760, 12):
        assert img.w(pc + 8) == 0xd61f0200
        got = img.pair(pc, 0xf9400000)
        assert dc <= got < dc + 0x170 and got in relocs, hex(pc)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kc15", required=True, help="Decompressed iPhone 6s 15.8.8 kernelcache")
    ap.add_argument("--kc16", required=True, help="Input decompressed 20H392 B1 kernelcache")
    ap.add_argument("--out", required=True, help="Output Mach-O path")
    ap.add_argument("--bindings", default=str(SCRIPT_DIR / "sn2400_bindings_20h392.json"), help="Bindings JSON path")
    args = ap.parse_args()

    prof = json.loads(Path(args.bindings).read_text())
    donor_bid = prof["donor"]
    slot_bid = prof["slot"]

    assert donor_bid == DONOR and slot_bid == SLOT, "Only the T7000 slot is supported"
    output = Path(args.out)
    for path in (args.kc15, args.kc16, args.bindings):
        if output.resolve() == Path(path).resolve() or (output.exists() and output.samefile(path)):
            raise ValueError("Output must be distinct from input files")

    b15 = Path(args.kc15).read_bytes()
    b16 = Path(args.kc16).read_bytes()
    out = bytearray(b16)

    m15 = rl.parse_macho(b15)
    m16 = rl.parse_macho(b16)
    pl15, raw_pl15, _, _ = rl.load_prelink_info(b15, m15["segs"])
    pl16, raw_pl16, _, prelink_sec16 = rl.load_prelink_info(b16, m16["segs"])
    syms15, v2s15 = rl.load_symtab(b15, m15["symtab"])
    syms16, _ = rl.load_symtab(b16, m16["symtab"])

    assert not any(it.get("CFBundleIdentifier") == donor_bid for it in pl16["_PrelinkInfoDictionary"]), (
        f"Destination already contains {donor_bid}"
    )
    for it in pl16["_PrelinkInfoDictionary"]:
        assert slot_bid not in (it.get("OSBundleLibraries") or {}), f"Kext {it.get('CFBundleIdentifier')} depends on {slot_bid}"

    dk = bb.get_kext_info(b15, m15, pl15, donor_bid)
    sk = bb.get_kext_info(b16, m16, pl16, slot_bid)

    deps = dk["dict"]["OSBundleLibraries"]
    ids = [it["CFBundleIdentifier"] for it in pl16["_PrelinkInfoDictionary"]]
    assert ids.count(SLOT) == 1 and not set(deps).difference(ids), "Missing slot or dependency"
    assert len(deps) == 9 and dk["dict"]["IOKitPersonalities"]["Tigris"] == {
        "IOClass": "AppleSN2400Charger", "IONameMatch": "charger,sn2400", "IOProviderClass": "AppleARMIICDevice"}
    d_segs = dk["segs"]
    s_segs = sk["segs"]
    assert [s_segs[n]["filesize"] for n in NAMES] == [0x3573, 0xad10, 0x268, 0x5fe0]
    for n in NAMES:
        assert d_segs[n]["filesize"] == d_segs[n]["vmsize"]
        assert s_segs[n]["filesize"] == s_segs[n]["vmsize"]
        assert d_segs[n]["filesize"] <= s_segs[n]["filesize"] and d_segs[n]["vmsize"] <= s_segs[n]["vmsize"], (
            f"Donor {n} does not fit slot: {d_segs[n]['vmsize']} > {s_segs[n]['vmsize']}"
        )

    def inside_slot(va: int) -> bool:
        return any(s_segs[n]["va"] <= va < s_segs[n]["va"] + s_segs[n]["vmsize"] for n in NAMES)

    def local(va: int):
        for n in NAMES:
            seg = d_segs[n]
            if seg["va"] <= va < seg["va"] + seg["vmsize"]:
                return s_segs[n]["va"] + (va - seg["va"])
        return None

    def page_owner(page: int) -> str:
        hits = [
            n
            for n in NAMES
            if (d_segs[n]["va"] & ~0xFFF) <= page < ((d_segs[n]["va"] + d_segs[n]["vmsize"] + 0xFFF) & ~0xFFF)
        ]
        assert len(hits) == 1, f"Ambiguous donor ADRP page 0x{page:x}: {hits}"
        return hits[0]

    def write_va(va: int, data: bytes) -> None:
        assert any(
            s_segs[n]["va"] <= va and va + len(data) <= s_segs[n]["va"] + s_segs[n]["filesize"]
            for n in NAMES
        ), f"Write outside slot at 0x{va:x} (len={len(data)})"
        fo = rl.va_to_off(m16["segs"], va)
        out[fo : fo + len(data)] = data

    for n in NAMES:
        d_fo = rl.va_to_off(m15["segs"], d_segs[n]["va"])
        raw_seg = b15[d_fo : d_fo + d_segs[n]["filesize"]].ljust(s_segs[n]["filesize"], b"\x00")
        write_va(s_segs[n]["va"], raw_seg)

    priv = verify_bindings(b15, m15, syms15, v2s15, b16, m16, syms16, prof, dk, pl16)

    pt15 = [s["vmaddr"] for s in m15["segs"] if s["segname"] == "__PRELINK_TEXT"][0]
    pt16 = [s["vmaddr"] for s in m16["segs"] if s["segname"] == "__PRELINK_TEXT"][0]

    rk15 = base64.b64decode(pl15["_PrelinkLinkKASLROffsets"])
    koffs15 = struct.unpack_from(f"<{struct.unpack_from('<I', rk15, 0)[0]}I", rk15, 4)
    rk16 = base64.b64decode(pl16["_PrelinkLinkKASLROffsets"])
    koffs16 = struct.unpack_from(f"<{struct.unpack_from('<I', rk16, 0)[0]}I", rk16, 4)

    kept_offs = []
    removed_cnt = 0
    for o in koffs16:
        slot_va = pt16 + o
        if inside_slot(slot_va):
            removed_cnt += 1
            continue
        tgt = struct.unpack_from("<Q", b16, rl.va_to_off(m16["segs"], slot_va))[0]
        assert not inside_slot(tgt), f"External reference into replaced {slot_bid} at 0x{slot_va:x}"
        kept_offs.append(o)

    added_offs = []
    relocs = {}
    used_private = set()
    n_int = n_sym = n_priv = 0
    for o in koffs15:
        src_slot = pt15 + o
        dst_slot = local(src_slot)
        if dst_slot is None:
            continue
        tgt = struct.unpack_from("<Q", b15, rl.va_to_off(m15["segs"], src_slot))[0]
        new_val = local(tgt)
        if new_val is not None:
            n_int += 1
        else:
            vals = {syms16[n] for n in v2s15.get(tgt, []) if n in syms16}
            if vals:
                assert len(vals) == 1, f"Conflicting export alias for 0x{tgt:x}"
                new_val = next(iter(vals))
                n_sym += 1
            else:
                assert tgt in priv, f"Unresolved private import 0x{tgt:x}"
                new_val = priv[tgt]
                n_priv += 1
                used_private.add(tgt)
        assert dst_slot not in relocs
        relocs[dst_slot] = new_val
        write_va(dst_slot, struct.pack("<Q", new_val))
        added_offs.append(dst_slot - pt16)

    assert removed_cnt == 2950, f"Unexpected T7000 KASLR count: {removed_cnt}"
    assert used_private == set(priv) and (n_priv, len(relocs)) == (21, 300)
    dk_kmod = dk["kmod_addr"]
    assert (dk_kmod + 0x9C - pt15) not in set(koffs15), "kmod.address would slide twice"
    write_va(local(dk_kmod) + 0x9C, struct.pack("<Q", s_segs["__TEXT"]["va"]))

    d_te = d_segs["__TEXT_EXEC"]
    s_te = s_segs["__TEXT_EXEC"]
    raw_te_fo = rl.va_to_off(m15["segs"], d_te["va"])
    raw_te = b15[raw_te_fo : raw_te_fo + d_te["filesize"]]
    tail = s_te["va"] + ((d_te["filesize"] + 3) & ~3)
    stats = collections.Counter()

    relocated = Image(out, m16, {})
    for i in range(0, len(raw_te), 4):
        pc = d_te["va"] + i
        npc = local(pc)
        w = struct.unpack_from("<I", raw_te, i)[0]
        if (w & 0x9F000000) == 0x90000000:
            page = adrp_page(w, pc)
            owner = page_owner(page)
            reg = w & 31
            assert reg not in (30, 31), f"Unexpected ADRP LR/ZR at 0x{pc:x}"
            delta = s_segs[owner]["va"] - d_segs[owner]["va"]
            base = page + delta
            v = struct.unpack_from("<I", raw_te, i + 4)[0] if (i + 4) < len(raw_te) else 0
            if (base & 0xFFF) == 0:
                write_va(npc, struct.pack("<I", encode_adrp(npc, base, reg)))
                stats["aligned-page"] += 1
            elif (v & 0xFFC00000) == 0x91000000 and ((v >> 5) & 31) == reg and (v & 31) == reg:
                a = page + ((v >> 10) & 0xFFF)
                b = local(a)
                assert b is not None and b == a + delta, f"ADD target outside segment at 0x{pc:x}"
                nw = encode_adrp(npc, b & ~0xFFF, reg)
                nv = (v & ~(0xFFF << 10)) | ((b & 0xFFF) << 10)
                write_va(npc, struct.pack("<II", nw, nv))
                stats["destructive-ADD"] += 1
            elif (
                (v & 0x3B000000) == 0x39000000
                and not (v & (1 << 26))
                and (v & (1 << 22))
                and ((v >> 5) & 31) == reg
                and (v & 31) == reg
            ):
                scale = (v >> 30) & 3
                a = page + (((v >> 10) & 0xFFF) << scale)
                b = local(a)
                assert b is not None and b == a + delta and (b % (1 << scale)) == 0, f"LDR target mismatch at 0x{pc:x}"
                assert ((v >> 22) & 3) == 1, f"Unexpected signed LDR at 0x{pc:x}"
                nw = encode_adrp(npc, b & ~0xFFF, reg)
                nv = (v & ~(0xFFF << 10)) | (((b & 0xFFF) >> scale) << 10)
                write_va(npc, struct.pack("<II", nw, nv))
                stats["destructive-LDR"] += 1
            else:
                veneer = tail
                tail += 12
                nw = encode_adrp(veneer, base & ~0xFFF, reg)
                add_w = 0x91000000 | ((base & 0xFFF) << 10) | (reg << 5) | reg
                write_va(veneer, struct.pack("<III", nw, add_w, encode_b(veneer + 8, npc + 4)))
                write_va(npc, struct.pack("<I", encode_b(npc, veneer)))
                stats["page-value-veneer"] += 1
            # Decode what was emitted, including both legs of any veneer.
            if base & 0xfff == 0:
                assert adrp_page(relocated.w(npc), npc) == base
            elif relocated.w(npc) & 0xfc000000 == 0x14000000:
                assert relocated.w(npc) == encode_b(npc, veneer)
                assert relocated.pair(veneer) == base
                assert relocated.w(veneer + 8) == encode_b(veneer + 8, npc + 4)
            else:
                assert relocated.pair(npc, v & 0xffc00000) == b
        elif (w & 0x7C000000) == 0x14000000:
            target = pc + signed(w & 0x3FFFFFF, 26) * 4
            assert d_te["va"] <= target < d_te["va"] + d_te["filesize"], f"External branch at 0x{pc:x} -> 0x{target:x}"
        elif (w & 0xff000010) == 0x54000000 or (w & 0x7e000000) in (0x34000000, 0x36000000):
            bits = 14 if (w & 0x7e000000) == 0x36000000 else 19
            delta = signed((w >> 5) & ((1 << bits) - 1), bits) * 4
            assert local(pc + delta) == npc + delta, f"External conditional branch at {pc:#x}"
        elif (w & 0x9F000000) == 0x10000000:
            x = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
            off_s = signed(x, 21)
            assert local(pc + off_s) == npc + off_s, f"External ADR at 0x{pc:x}"
        elif (w & 0x3B000000) == 0x18000000:
            off_s = signed((w >> 5) & 0x7FFFF, 19) * 4
            assert local(pc + off_s) == npc + off_s, f"External literal load at 0x{pc:x}"

    assert tail <= s_te["va"] + s_te["filesize"], f"Veneers overflow __TEXT_EXEC slot: 0x{tail:x}"

    head = s_segs["__TEXT"]["va"]
    d_hdr_fo = rl.va_to_off(m15["segs"], d_segs["__TEXT"]["va"])
    d_ncmds, d_sizeofcmds = struct.unpack_from("<2I", b15, d_hdr_fo + 16)
    hdr_len = 32 + d_sizeofcmds
    head_fo = rl.va_to_off(m16["segs"], head)
    hdr = bytearray(out[head_fo : head_fo + hdr_len])
    co = 32
    for _ in range(d_ncmds):
        c, cs = struct.unpack_from("<2I", hdr, co)
        if c == 0x19:
            sn = hdr[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
            if sn == "__LINKEDIT":
                assert d_segs[sn]["vmsize"] == 0, "Nonempty donor __LINKEDIT"
                struct.pack_into("<4Q", hdr, co + 24, s_segs[sn]["va"], 0, s_segs[sn]["va"] - head, 0)
            else:
                va = s_segs[sn]["va"]
                if sn == "__TEXT":
                    sz = s_segs[sn]["filesize"]
                    struct.pack_into("<4Q", hdr, co + 24, va, sz, 0, sz)
                elif sn == "__TEXT_EXEC":
                    sz = s_segs[sn]["filesize"]
                    struct.pack_into("<4Q", hdr, co + 24, va, sz, va - head, sz)
                else:
                    struct.pack_into("<Q", hdr, co + 24, va)
                    struct.pack_into("<Q", hdr, co + 40, va - head)
                nsects = struct.unpack_from("<I", hdr, co + 64)[0]
                for j in range(nsects):
                    so = co + 72 + j * 80
                    sa = struct.unpack_from("<Q", hdr, so + 32)[0]
                    nsa = local(sa)
                    assert nsa is not None, f"Unmapped donor section 0x{sa:x}"
                    struct.pack_into("<Q", hdr, so + 32, nsa)
                    if struct.unpack_from("<I", hdr, so + 48)[0]:
                        struct.pack_into("<I", hdr, so + 48, nsa - head)
        co += cs
    write_va(head, bytes(hdr))

    old_s, old_e = bb.extract_kext_xml_dict(raw_pl16, slot_bid)
    old_frag = raw_pl16[old_s:old_e]
    outside_xml = raw_pl16[:old_s] + raw_pl16[old_e:]
    old_ids = set(re.findall(rb'\bID="([^"]+)"', old_frag))
    ext_refs = {i for i in old_ids if (b'IDREF="' + i + b'"') in outside_xml}
    assert not ext_refs, f"Removed {slot_bid} XML defines externally referenced IDs: {ext_refs}"

    ds, de = bb.extract_kext_xml_dict(raw_pl15, donor_bid)
    expanded = bb.expand_xml_ids(raw_pl15[ds:de], raw_pl15)
    expanded = bb.set_xml_int_key(expanded, "_PrelinkExecutableLoadAddr", head)
    expanded = bb.set_xml_int_key(expanded, "_PrelinkExecutableSourceAddr", head)
    expanded = bb.set_xml_int_key(expanded, "_PrelinkKmodInfo", local(dk_kmod))
    expanded = d2255.ensure_osbundle_required_root(expanded)

    upd_xml = raw_pl16[:old_s] + expanded + raw_pl16[old_e:]

    kaslr_k = upd_xml.find(b"<key>_PrelinkLinkKASLROffsets</key>")
    d_tag = upd_xml.find(b"<data", kaslr_k)
    d_gt = upd_xml.find(b">", d_tag) + 1
    d_close = upd_xml.find(b"</data>", d_gt)

    assert 0 <= kaslr_k < d_tag < d_gt < d_close
    merged_offs = sorted(set(kept_offs) | set(added_offs))
    assert len(merged_offs) == len(kept_offs) + len(added_offs), "Duplicate KASLR offsets after SN2400 relink"
    new_kblob = struct.pack("<I", len(merged_offs)) + struct.pack(f"<{len(merged_offs)}I", *merged_offs)
    upd_xml = upd_xml[:d_gt] + base64.b64encode(new_kblob) + upd_xml[d_close:]

    sec_off = prelink_sec16["offset"]
    sec_sz = prelink_sec16["size"]
    if len(upd_xml) + 1 > sec_sz:
        parsed_before = rl.parse_iocf_xml(upd_xml)
        upd_xml = re.sub(
            rb"(</(?:key|string|integer|data|dict|array|real)>|/>|<dict[^>]*>|<array[^>]*>)\s+(?=<)",
            rb"\1",
            upd_xml,
        )
        assert rl.parse_iocf_xml(upd_xml) == parsed_before, "XML compaction altered plist semantics"
    assert len(upd_xml) + 1 <= sec_sz, f"__PRELINK_INFO overflow: {len(upd_xml) + 1} > {sec_sz}"
    out[sec_off : sec_off + sec_sz] = upd_xml + b"\x00" * (sec_sz - len(upd_xml))

    verify_output(bytes(out), b16, dk, sk, head, local(dk_kmod), relocs, merged_offs, tail, prof)
    tmp = tempfile.NamedTemporaryFile(dir=output.parent, prefix=output.name + ".", delete=False)
    try:
        with tmp:
            tmp.write(out)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, output)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    print("  [+] ABI verified: 14 private GOT, 6 inherited methods, 87 virtual branches, HID factory +8")
    print(f"  [+] Verified OSBundleRequired=Root, output SHA256={hashlib.sha256(out).hexdigest()}")
    veneer_b = tail - (s_te["va"] + ((d_te["filesize"] + 3) & ~3))
    print(
        f"  [+] Relinked {donor_bid} -> {slot_bid}: TEXT=0x{head:x} EXEC=0x{s_te['va']:x} "
        f"(relocs -{removed_cnt}/+{len(added_offs)} [int={n_int},sym={n_sym},priv={n_priv}], "
        f"adrp={dict(stats)}, veneers={veneer_b} B, KASLR={len(koffs16)}->{len(merged_offs)})"
    )

if __name__ == "__main__":
    main()
