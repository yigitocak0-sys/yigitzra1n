#!/usr/bin/env python3
from __future__ import annotations
import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE_DIR))

IMG4_BIN = a10_host.find_host_bin("img4") or "img4"

def decompress_im4p(im4p_path: str, out_path: str) -> bytes:
    if not os.path.exists(out_path) or os.path.getsize(out_path) < 1024 * 1024:
        d = os.path.dirname(out_path)
        os.makedirs(d, exist_ok=True)
        ipsw_bin = a10_host.find_host_bin("ipsw") or "ipsw"
        abs_im4p = os.path.abspath(im4p_path)
        td = tempfile.mkdtemp(prefix=".dec_", dir=d)
        try:
            try:
                rc = subprocess.call(
                    [ipsw_bin, "kernel", "dec", "-o", td, abs_im4p],
                    env=a10_host.tool_env(),
                    stdout=subprocess.DEVNULL,
                )
            except OSError:
                rc = 127
            found = []
            for root_d, _, fnames in os.walk(td):
                for fn in fnames:
                    if fn.startswith("."):
                        continue
                    fp = os.path.join(root_d, fn)
                    try:
                        sz = os.path.getsize(fp)
                    except OSError:
                        continue
                    if sz > 0:
                        found.append((fn.endswith(".decompressed"), sz, fp))
            if rc == 0 and found:
                found.sort(key=lambda x: (x[0], x[1]), reverse=True)
                os.replace(found[0][2], out_path)
            else:
                expected = os.path.join(d, os.path.basename(im4p_path) + ".decompressed")
                if expected != out_path and os.path.exists(expected) and os.path.getsize(expected) > 0:
                    os.replace(expected, out_path)
                else:
                    subprocess.check_call(
                        [IMG4_BIN, "-i", abs_im4p, "-o", out_path],
                        env=a10_host.tool_env(),
                        stdout=subprocess.DEVNULL,
                    )
        finally:
            shutil.rmtree(td, ignore_errors=True)
    if not os.path.exists(out_path) or os.path.getsize(out_path) < 1024 * 1024:
        raise FileNotFoundError(f"Failed to decompress kernelcache {im4p_path} -> {out_path}")
    with open(out_path, "rb") as f:
        return f.read()

def parse_kc(buf: bytes):
    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    off = 32
    segs = []
    symtab = None
    pi_off = pi_sz = 0
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<2I", buf, off)
        if cmd == 0x19:
            name = buf[off+8:off+24].split(b"\x00", 1)[0].decode("latin1")
            vm, vmsz, foff, fsz = struct.unpack_from("<4Q", buf, off+24)
            segs.append((name, vm, vmsz, foff, fsz, off, sz))
            if name == "__PRELINK_INFO":
                pi_off, pi_sz = foff, fsz
        elif cmd == 2:
            symtab = struct.unpack_from("<4I", buf, off+8)
        off += sz
    v2s, s2v = {}, {}
    symoff, nsyms, stroff, _ = symtab
    for i in range(nsyms):
        n_strx, n_type, _, _, n_value = struct.unpack_from("<IBBHQ", buf, symoff + i * 16)
        if n_value == 0 or (n_type & 0xE0):
            continue
        end = buf.find(b"\x00", stroff + n_strx)
        name = buf[stroff + n_strx : end].decode("latin1", "replace")
        if name:
            v2s[n_value] = name
            s2v[name] = n_value
    xml_raw = buf[pi_off : pi_off + pi_sz].split(b"\x00", 1)[0].decode("utf-8", "replace")
    root = ET.fromstring(xml_raw)
    arr = [list(root)[i+1] for i in range(0, len(list(root)), 2) if list(root)[i].text == "_PrelinkInfoDictionary"][0]
    id_map = {}
    def resolve(el):
        if "IDREF" in el.attrib:
            return id_map.get(el.attrib["IDREF"])
        v = int(el.text, 0) if (el.tag == "integer" and el.text) else (el.text or "")
        if "ID" in el.attrib:
            id_map[el.attrib["ID"]] = v
        return v
    by_id = {}
    by_id_el = {}
    for d in arr:
        dk = list(d)
        info = {}
        for i in range(0, len(dk), 2):
            k = dk[i].text
            if k in ("CFBundleIdentifier", "CFBundleVersion", "_PrelinkExecutableLoadAddr", "_PrelinkExecutableSize", "_PrelinkKmodInfo"):
                info[k] = resolve(dk[i+1])
            else:
                for sub in dk[i+1].iter():
                    if "ID" in sub.attrib and sub.text is not None:
                        id_map[sub.attrib["ID"]] = int(sub.text, 0) if sub.tag == "integer" and sub.text else sub.text
        if "CFBundleIdentifier" in info:
            by_id[info["CFBundleIdentifier"]] = info
            by_id_el[info["CFBundleIdentifier"]] = d
    return segs, v2s, s2v, by_id, by_id_el, xml_raw

def va2f(segs, va: int):
    for _, vm, vmsz, foff, fsz, _, _ in segs:
        if vm <= va < vm + fsz:
            return foff + (va - vm)
    return None

def get_kext_segs(buf: bytes, segs, hdr_va: int):
    foff = va2f(segs, hdr_va)
    _, _, _, _, ncmds, _, _, _ = struct.unpack_from("<8I", buf, foff)
    p = foff + 32
    ksegs = {}
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<2I", buf, p)
        if cmd == 0x19:
            name = buf[p+8:p+24].split(b"\x00", 1)[0].decode("latin1")
            vm, vmsz, foff_hdr, fsz, _, _, nsects, _ = struct.unpack_from("<4Q4I", buf, p+24)
            ksegs[name] = (vm, vmsz, foff_hdr, fsz, p, nsects)
        p += sz
    return ksegs

def encode_adrp(pc: int, target_page: int, rd: int) -> int:
    delta = (target_page - (pc & ~0xFFF)) >> 12
    assert -(1 << 20) <= delta < (1 << 20), f"ADRP out of range: pc={hex(pc)} target={hex(target_page)}"
    imm = delta & 0x1FFFFF
    immlo = imm & 3
    immhi = (imm >> 2) & 0x7FFFF
    return 0x90000000 | (immlo << 29) | (immhi << 5) | (rd & 0x1F)

def decode_adrp(pc: int, insn: int):
    immlo = (insn >> 29) & 3
    immhi = (insn >> 5) & 0x7FFFF
    imm = (immhi << 2) | immlo
    if imm & (1 << 20):
        imm -= (1 << 21)
    return (pc & ~0xFFF) + (imm << 12), (insn & 0x1F)

def expand_idrefs(el: ET.Element, id_map: dict):
    if "IDREF" in el.attrib and el.attrib["IDREF"] in id_map:
        return expand_idrefs(id_map[el.attrib["IDREF"]], id_map)
    new_el = ET.Element(el.tag)
    for k, v in el.attrib.items():
        if k not in ("ID", "IDREF"):
            new_el.attrib[k] = v
    new_el.text = el.text
    for child in el:
        new_el.append(expand_idrefs(child, id_map))
    return new_el

def collect_id_elements(xml_raw: str) -> dict:
    root = ET.fromstring(xml_raw)
    m = {}
    for el in root.iter():
        if "ID" in el.attrib:
            m[el.attrib["ID"]] = el
    return m

def set_plist_dict_int(d: ET.Element, key: str, value: int):
    kids = list(d)
    for i in range(0, len(kids), 2):
        if kids[i].text == key:
            kids[i+1].tag = "integer"
            kids[i+1].attrib = {"size": "64"}
            kids[i+1].text = hex(value)
            return
    k = ET.SubElement(d, "key")
    k.text = key
    v = ET.SubElement(d, "integer", {"size": "64"})
    v.text = hex(value)

def set_plist_dict_bool(d: ET.Element, key: str, value: bool):
    tag = "true" if value else "false"
    kids = list(d)
    for i in range(0, len(kids), 2):
        if kids[i].text == key:
            kids[i+1].tag = tag
            kids[i+1].attrib = {}
            kids[i+1].text = None
            return
    k = ET.SubElement(d, "key")
    k.text = key
    ET.SubElement(d, tag)

def parse_kaslr_offsets(xml_raw: str) -> list[int]:
    m = re.search(r"<key>_PrelinkLinkKASLROffsets</key>\s*<data>(.*?)</data>", xml_raw, re.S)
    assert m, "Missing _PrelinkLinkKASLROffsets in __PRELINK_INFO"
    raw = base64.b64decode(m.group(1))
    cnt = struct.unpack_from("<I", raw, 0)[0]
    assert len(raw) == 4 + cnt * 4, f"KASLR table size mismatch: {len(raw)} != {4 + cnt * 4}"
    return list(struct.unpack_from(f"<{cnt}I", raw, 4))

def del_plist_dict_key(d: ET.Element, key: str):
    kids = list(d)
    for i in range(0, len(kids), 2):
        if kids[i].text == key:
            d.remove(kids[i])
            d.remove(kids[i+1])
            return

def build_kernel(raw_dir: str, bindings_path: str, out_raw: str, out_im4p: str | None = None, verify_ref: str | None = None):
    cfg = json.load(open(bindings_path))
    dec_cache = os.path.join(os.path.dirname(os.path.abspath(raw_dir)), "kc_cache")

    donor_files = {
        "18":      os.path.join(raw_dir, "kernelcache_ipad7_18.7.12.im4p"),
        "15.8.8":  os.path.join(raw_dir, "kernelcache_iphone7p_15.8.8.im4p"),
        "16.6":    os.path.join(raw_dir, "kernelcache_iphone8_16.6.im4p"),
        "17.7":    os.path.join(raw_dir, "kernelcache_ipad7_17.7.im4p"),
        "17.7.11": os.path.join(raw_dir, "kernelcache_ipadpro2_17.7.11.im4p"),
    }
    kcs = {}
    for tag, p in donor_files.items():
        buf = decompress_im4p(p, os.path.join(dec_cache, f"{tag}.bin"))
        kcs[tag] = (buf, *parse_kc(buf))

    b18, s18, _, s2v18, pi18, pi18_el, xml18 = kcs["18"]
    extra_vm = int(cfg["extra_vm"], 0)
    extra_sz = int(cfg["extra_size"], 0)
    scratch_vm = int(cfg["scratch_vm"], 0)
    scratch_sz = int(cfg["scratch_size"], 0)

    pi18_seg = [x for x in s18 if x[0] == "__PRELINK_INFO"][0]
    pi18_foff = pi18_seg[3]
    assert pi18_seg[1] == extra_vm, f"Base __PRELINK_INFO VA mismatch: {hex(pi18_seg[1])} != {hex(extra_vm)}"

    out = bytearray(b18[:pi18_foff])

    for p in cfg["stock_patches"]:
        foff = int(p["foff"], 0)
        orig = bytes.fromhex(p["orig"])
        patch = bytes.fromhex(p["patch"])
        assert bytes(out[foff : foff + len(orig)]) == orig, f"Stock patch orig mismatch @ {hex(foff)}"
        out[foff : foff + len(patch)] = patch
    print(f"Applied {len(cfg['stock_patches'])} stock kernel patches (verified)")

    seg_maps = {}
    for entry in cfg["kexts"]:
        bid, tag = entry["bundle_id"], entry["donor"]
        db, ds, _, _, dpi, _, _ = kcs[tag]
        dsegs = get_kext_segs(db, ds, dpi[bid]["_PrelinkExecutableLoadAddr"])
        for sn, rel_hex in entry["segments"].items():
            dvm, dvmsz, _, _dfsz, _, _ = dsegs[sn]
            rvm = extra_vm + int(rel_hex, 0)
            seg_maps.setdefault(tag, []).append((dvm, dvm + dvmsz, rvm))

    def map_graft(tag: str, va: int):
        for lo, hi, rlo in seg_maps.get(tag, []):
            if lo <= va < hi:
                return rlo + (va - lo)
        return None

    extra = bytearray(extra_sz)
    ptr_bindings = cfg["kext_symbol_bindings"]
    data_overrides = cfg["data_overrides"]
    adrp_overrides = cfg["adrp_overrides"]
    abi_insns = cfg["abi_insn_patches"]
    kext_scratches = cfg.get("kext_scratches", {})
    kext_linkedit_vms = cfg.get("kext_linkedit_vms", {})

    new_kext_info = {}
    for entry in cfg["kexts"]:
        bid, tag = entry["bundle_id"], entry["donor"]
        db, ds, dv2s, _, dpi, _, _ = kcs[tag]
        dsegs = get_kext_segs(db, ds, dpi[bid]["_PrelinkExecutableLoadAddr"])
        tag_bind = ptr_bindings.get(tag, {})

        new_vas = {sn: extra_vm + int(rel_hex, 0) for sn, rel_hex in entry["segments"].items()}

        for sn, new_va in new_vas.items():
            dvm, dvmsz, _, dfsz, _, _ = dsegs[sn]
            df = va2f(ds, dvm)
            rel = new_va - extra_vm
            extra[rel : rel + dfsz] = db[df : df + dfsz]

        if bid == "com.apple.driver.AppleCS42L71Audio":
            t_rel = new_vas["__TEXT"] - extra_vm
            t_fsz = dsegs["__TEXT"][3]
            chunk = bytes(extra[t_rel : t_rel + t_fsz])
            for old_s, new_s in [
                (b"\x00AppleCSCodecMikeyBus\x00", b"\x00Apple71CodecMikeyBus\x00"),
                (b"\x00AppleCSCodecMikeyBusV11\x00", b"\x00Apple71CodecMikeyBusV11\x00"),
                (b"\x00AppleCSCodecLineOutMikeyBus\x00", b"\x00Apple71CodecLineOutMikeyBus\x00"),
                (b"\x00AppleCSCodecMikeyBusAudio\x00", b"\x00Apple71CodecMikeyBusAudio\x00"),
            ]:
                assert old_s in chunk, f"Missing expected class string {old_s!r} in AppleCS42L71Audio"
                chunk = chunk.replace(old_s, new_s)
            extra[t_rel : t_rel + t_fsz] = chunk

        sc_info = kext_scratches.get(bid)
        if sc_info:
            sc_rel = int(sc_info["rel"], 0)
            sc_fsz = int(sc_info["fsz"], 0)
            fill_b = int(sc_info.get("fill", "0xee"), 0)
            extra[sc_rel : sc_rel + sc_fsz] = bytes([fill_b]) * sc_fsz
            for off, val_hex in sc_info["ptrs"]:
                struct.pack_into("<Q", extra, sc_rel + off, int(val_hex, 0))

        t_rel = new_vas["__TEXT"] - extra_vm
        _, _, _, _, kncmds, _, _, _ = struct.unpack_from("<8I", extra, t_rel)
        kp = t_rel + 32
        for _ in range(kncmds):
            kcmd, ksz = struct.unpack_from("<2I", extra, kp)
            if kcmd == 0x19:
                sname = extra[kp+8:kp+24].split(b"\x00", 1)[0].decode("latin1")
                if sname in new_vas:
                    old_vm = struct.unpack_from("<Q", extra, kp+24)[0]
                    new_vm = new_vas[sname]
                    delta = new_vm - old_vm
                    struct.pack_into("<Q", extra, kp+24, new_vm)
                    nsects = struct.unpack_from("<I", extra, kp+64)[0]
                    sp = kp + 72
                    for _ in range(nsects):
                        saddr = struct.unpack_from("<Q", extra, sp+32)[0]
                        struct.pack_into("<Q", extra, sp+32, saddr + delta)
                        sp += 80
                elif sname == "__LINKEDIT":
                    if sc_info:
                        sc_vm = extra_vm + int(sc_info["rel"], 0)
                        extra[kp+8:kp+24] = b"scratch".ljust(16, b"\x00")
                        struct.pack_into(
                            "<4Q2I", extra, kp+24,
                            sc_vm, int(sc_info["vmsz"], 0), int(sc_info["foff"], 0), int(sc_info["fsz"], 0),
                            sc_info["maxp"], sc_info["initp"],
                        )
                    elif bid in kext_linkedit_vms:
                        struct.pack_into("<Q", extra, kp+24, int(kext_linkedit_vms[bid], 0))
            kp += ksz

        for sn in ("__DATA_CONST", "__DATA"):
            if sn not in new_vas:
                continue
            dvm, _, _, dfsz, _, _ = dsegs[sn]
            rel_base = new_vas[sn] - extra_vm
            for off in range(0, dfsz - 7, 8):
                dv = struct.unpack_from("<Q", extra, rel_base + off)[0]
                if dv < 0xFFFFFFF000000000:
                    continue
                nv = None
                sym = dv2s.get(dv)
                if sym and sym in s2v18:
                    nv = s2v18[sym]
                else:
                    mg = map_graft(tag, dv)
                    if mg is not None:
                        nv = mg
                    elif hex(dv) in tag_bind:
                        nv = int(tag_bind[hex(dv)], 0)
                if nv is not None:
                    struct.pack_into("<Q", extra, rel_base + off, nv)

        for sn, off, val_hex in data_overrides.get(bid, []):
            rel_base = new_vas[sn] - extra_vm
            struct.pack_into("<Q", extra, rel_base + off, int(val_hex, 0))

        dvm, _, _, dfsz, _, _ = dsegs["__TEXT_EXEC"]
        rvm = new_vas["__TEXT_EXEC"]
        rel_base = rvm - extra_vm
        adrp_ov = {off: int(val_hex, 0) for off, val_hex in adrp_overrides.get(bid, [])}
        abi_ov = {off: (int(o_hex, 0), int(n_hex, 0)) for off, o_hex, n_hex in abi_insns.get(bid, [])}
        for off in range(0, dfsz - 3, 4):
            insn = struct.unpack_from("<I", extra, rel_base + off)[0]
            if off in abi_ov:
                exp_orig, new_i = abi_ov[off]
                assert insn == exp_orig, f"ABI insn mismatch {bid}+{hex(off)}: {hex(insn)} != {hex(exp_orig)}"
                struct.pack_into("<I", extra, rel_base + off, new_i)
            elif off in adrp_ov:
                struct.pack_into("<I", extra, rel_base + off, adrp_ov[off])
            elif (insn & 0x9F000000) == 0x90000000:
                d_page, rd = decode_adrp(dvm + off, insn)
                r_page = None
                for lo, hi, rlo in seg_maps.get(tag, []):
                    lo_p = lo & ~0xFFF
                    hi_p = ((hi - 1) & ~0xFFF) + 0x1000
                    if lo_p <= d_page < hi_p:
                        r_page = (rlo & ~0xFFF) + (d_page - lo_p)
                        break
                if r_page is not None:
                    struct.pack_into("<I", extra, rel_base + off, encode_adrp(rvm + off, r_page, rd))

        old_kmod = dpi[bid].get("_PrelinkKmodInfo", 0)
        new_kmod = map_graft(tag, old_kmod) if old_kmod else 0
        new_kext_info[bid] = (tag, new_vas["__TEXT"], new_kmod, dpi[bid].get("_PrelinkExecutableSize", 0))

    print(f"Grafted & relocated {len(cfg['kexts'])} kexts into extra 0 ({hex(extra_sz)} bytes)")

    base18 = [x[1] for x in s18 if x[0] == "__PRELINK_TEXT"][0]
    offs18 = parse_kaslr_offsets(xml18)
    donor_kaslr = {}
    for dtag in ("15.8.8", "16.6", "17.7", "17.7.11"):
        _, ds_d, _, _, _, _, dxml = kcs[dtag]
        base_d = [x[1] for x in ds_d if x[0] == "__PRELINK_TEXT"][0]
        donor_kaslr[dtag] = (base_d, parse_kaslr_offsets(dxml))

    extra_kaslr_offs = set()
    for entry in cfg["kexts"]:
        bid, tag = entry["bundle_id"], entry["donor"]
        db, ds, _, _, dpi, _, _ = kcs[tag]
        dsegs = get_kext_segs(db, ds, dpi[bid]["_PrelinkExecutableLoadAddr"])
        base_d, offs_d = donor_kaslr[tag]
        for sn in ("__DATA_CONST", "__DATA"):
            if sn not in dsegs or sn not in entry["segments"]:
                continue
            dvm, dvmsz = dsegs[sn][0], dsegs[sn][1]
            new_svm = extra_vm + int(entry["segments"][sn], 0)
            for o in offs_d:
                dva = base_d + o
                if dvm <= dva < dvm + dvmsz:
                    new_va = new_svm + (dva - dvm)
                    val = struct.unpack_from("<Q", extra, new_va - extra_vm)[0]
                    if 0xFFFFFFF000000000 <= val < 0xFFFFFFF010000000:
                        extra_kaslr_offs.add(new_va - base18)

    for bid, sc_info in kext_scratches.items():
        sc_vm = extra_vm + int(sc_info["rel"], 0)
        for off_in, val_hex in sc_info["ptrs"]:
            val = int(val_hex, 0)
            if 0xFFFFFFF000000000 <= val < 0xFFFFFFF010000000:
                extra_kaslr_offs.add((sc_vm + off_in) - base18)
    print(f"Collected {len(extra_kaslr_offs)} KASLR slide offsets for extra 0 + kext_scratches")

    scratch = bytearray(scratch_sz)
    scratch_code = bytes.fromhex(
        "e0edff90"
        "814880d2"
        "21cc74d3"
        "020080d2"
        "030080d2"
        "040080d2"
        "050080d2"
        "060080d2"
        "cadcd097"
        "7fdcd017"
    )
    scratch[: len(scratch_code)] = scratch_code

    root18 = ET.fromstring(xml18)
    arr18 = [list(root18)[i+1] for i in range(0, len(list(root18)), 2) if list(root18)[i].text == "_PrelinkInfoDictionary"][0]
    id_map_18 = collect_id_elements(xml18)
    donor_id_maps = {tag: collect_id_elements(kcs[tag][6]) for tag in ("15.8.8", "16.6", "17.7", "17.7.11")}

    idx18 = {}
    for pos, d in enumerate(list(arr18)):
        dk = list(d)
        for i in range(0, len(dk), 2):
            if dk[i].text == "CFBundleIdentifier" and dk[i+1].text:
                idx18[dk[i+1].text] = pos
                break

    removed_ids = set()
    replaced_kaslr_ranges = []
    for bid, (tag, text_va, kmod_va, exec_sz) in new_kext_info.items():
        donor_el = kcs[tag][5][bid]
        cloned = expand_idrefs(donor_el, donor_id_maps[tag])
        set_plist_dict_int(cloned, "_PrelinkExecutableLoadAddr", text_va)
        if kmod_va:
            set_plist_dict_int(cloned, "_PrelinkKmodInfo", kmod_va)
        if exec_sz:
            set_plist_dict_int(cloned, "_PrelinkExecutableSize", exec_sz)
        del_plist_dict_key(cloned, "_PrelinkExecutableSourceAddr")
        set_plist_dict_bool(cloned, "OSBundleEnableKextLogging", True)
        if bid in idx18:
            pos = idx18[bid]
            old_el = arr18[pos]
            for sub in old_el.iter():
                if "ID" in sub.attrib:
                    removed_ids.add(sub.attrib["ID"])
            if bid in pi18 and "_PrelinkExecutableLoadAddr" in pi18[bid]:
                old_ksegs = get_kext_segs(b18, s18, pi18[bid]["_PrelinkExecutableLoadAddr"])
                for sn in ("__DATA_CONST", "__DATA"):
                    if sn in old_ksegs:
                        ovm, ovmsz = old_ksegs[sn][0], old_ksegs[sn][1]
                        replaced_kaslr_ranges.append((ovm, ovm + ovmsz))
            arr18.remove(old_el)
            arr18.insert(pos, cloned)
        else:
            arr18.append(cloned)

    kept_offs = [o for o in offs18 if not any(lo <= base18 + o < hi for lo, hi in replaced_kaslr_ranges)]
    final_kaslr_offs = kept_offs + sorted(extra_kaslr_offs)
    assert len(final_kaslr_offs) == len(set(final_kaslr_offs)), "Duplicate offsets in _PrelinkLinkKASLROffsets!"
    packed_kaslr = struct.pack("<I", len(final_kaslr_offs)) + struct.pack(f"<{len(final_kaslr_offs)}I", *final_kaslr_offs)
    b64_kaslr = base64.b64encode(packed_kaslr).decode("ascii")
    r_kids = list(root18)
    for i in range(0, len(r_kids), 2):
        if r_kids[i].text == "_PrelinkLinkKASLROffsets":
            r_kids[i+1].text = b64_kaslr
            break
    del_plist_dict_key(root18, "_PrelinkKCID")
    print(f"Updated _PrelinkLinkKASLROffsets: {len(offs18)} - {len(offs18)-len(kept_offs)} + {len(extra_kaslr_offs)} = {len(final_kaslr_offs)} (b64={len(b64_kaslr)} B)")

    if removed_ids:
        def fix_dangling(parent: ET.Element):
            for idx_c, ch in enumerate(list(parent)):
                ref = ch.attrib.get("IDREF")
                if ref in removed_ids and ref in id_map_18:
                    parent.remove(ch)
                    parent.insert(idx_c, expand_idrefs(id_map_18[ref], id_map_18))
                else:
                    fix_dangling(ch)
        fix_dangling(root18)

    new_xml = (
        ET.tostring(root18, encoding="utf-8", short_empty_elements=True)
        .replace(b" />", b"/>")
        .replace(b"<dict/>", b"<dict></dict>")
        .replace(b"<array/>", b"<array></array>")
        .replace(b"<string/>", b"<string></string>")
        + b"\x00"
    )
    _seen_ids = set()
    for _m in re.finditer(rb'(ID|IDREF)="(\d+)"', new_xml):
        _k, _v = _m.group(1), _m.group(2)
        if _k == b"ID":
            assert _v not in _seen_ids, f"Duplicate XML ID {_v!r} in __PRELINK_INFO!"
            _seen_ids.add(_v)
        else:
            assert _v in _seen_ids, f"Dangling XML IDREF {_v!r} in __PRELINK_INFO!"
    new_pi_sz = (len(new_xml) + 0x3FFF) & ~0x3FFF
    pi_buf = bytearray(new_pi_sz)
    pi_buf[: len(new_xml)] = new_xml

    extra_foff = len(out)
    out.extend(extra)
    scratch_foff = len(out)
    out.extend(scratch)
    new_pi_foff = len(out)
    new_pi_vm = scratch_vm + scratch_sz
    out.extend(pi_buf)

    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", out, 0)
    off = 32
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<2I", out, off)
        if cmd == 0x19:
            name = out[off+8:off+24].split(b"\x00", 1)[0].decode("latin1")
            if name == "__PRELINK_INFO":
                struct.pack_into("<4Q", out, off+24, new_pi_vm, new_pi_sz, new_pi_foff, new_pi_sz)
                nsects = struct.unpack_from("<I", out, off+64)[0]
                if nsects >= 1:
                    sp = off + 72
                    struct.pack_into("<2QI", out, sp+32, new_pi_vm, new_pi_sz, new_pi_foff)
        off += sz

    def pack_seg64(name: str, vm: int, vmsz: int, foff: int, fsz: int, maxp: int, initp: int) -> bytes:
        nb = name.encode("latin1")[:16].ljust(16, b"\x00")
        return struct.pack("<II16sQQQQIIII", 0x19, 72, nb, vm, vmsz, foff, fsz, maxp, initp, 0, 0)

    lc_extra = pack_seg64("extra 0", extra_vm, extra_sz, extra_foff, extra_sz, 7, 7)
    lc_scratch = pack_seg64("scratch", scratch_vm, scratch_sz, scratch_foff, scratch_sz, 5, 5)
    lc_end = 32 + sizeofcmds
    assert all(b == 0 for b in out[lc_end : lc_end + 144]), "No header padding space for 2 new LC_SEGMENT_64!"
    out[lc_end : lc_end + 72] = lc_extra
    out[lc_end + 72 : lc_end + 144] = lc_scratch
    struct.pack_into("<2I", out, 16, ncmds + 2, sizeofcmds + 144)

    os.makedirs(os.path.dirname(os.path.abspath(out_raw)), exist_ok=True)
    with open(out_raw, "wb") as f:
        f.write(out)
    print(f"OK wrote raw kernelcache: {out_raw} ({len(out)} bytes)")

    if verify_ref:
        ref = open(verify_ref, "rb").read()
        code_end = new_pi_foff
        diffs = sum(1 for a, b in zip(out[:code_end], ref[:code_end]) if a != b)
        print(f"VERIFY vs ref (entire kernel + extra 0 + scratch = {code_end} bytes): {diffs} differing bytes")
        if diffs > 0:
            shown = 0
            i = 0
            while i < code_end and shown < 10:
                if out[i] != ref[i]:
                    st = i
                    while i < code_end and out[i] != ref[i]:
                        i += 1
                    print(f"  diff @ {hex(st)}..{hex(i)} ({i-st}B): out={out[st:st+8].hex()} ref={ref[st:st+8].hex()}")
                    shown += 1
                else:
                    i += 1

    if out_im4p:
        os.makedirs(os.path.dirname(os.path.abspath(out_im4p)), exist_ok=True)
        import pyimg4
        im4p = pyimg4.IM4P(fourcc="krnl", description="yigitzra1n-a10-18.7.12", payload=bytes(out))
        im4p.payload.compress(pyimg4.Compression.LZSS)
        with open(out_im4p, "wb") as f:
            f.write(im4p.output())
        print(f"OK wrote LZSS IM4P: {out_im4p} ({os.path.getsize(out_im4p)/1048576:.2f} MB)")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=os.path.join(BASE_DIR, "deps", "raw"))
    ap.add_argument("--bindings", default=os.path.join(BASE_DIR, "tools", "a10_22h390_bindings.json"))
    ap.add_argument("--out-raw", default=os.path.join(BASE_DIR, "deps", "built", "kernelcache_d111_18.7.12.bin"))
    ap.add_argument("--out-im4p", default=os.path.join(BASE_DIR, "deps", "built", "kernelcache_d111_18.7.12.im4p"))
    ap.add_argument("--verify-ref", default=None)
    args = ap.parse_args()
    build_kernel(args.raw_dir, args.bindings, args.out_raw, args.out_im4p, args.verify_ref)
