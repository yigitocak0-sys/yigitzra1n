#!/usr/bin/env python3
from __future__ import annotations
import argparse
import base64
from collections import deque
import re
import shutil
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib
from pathlib import Path
import pyimg4

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import relink_cs42l71 as rl
from pyimg4_compat import decompress_im4p_payload

J128_IPSW_URL = (
    "https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-76793/"
    "64DF3BE2-15B0-4C3D-9E4F-9E901916C71D/iPadPro_9.7_16.7.16_20H392_Restore.ipsw"
)

DONOR_KEXTS = [
    "com.apple.driver.AppleBasebandN71",
    "com.apple.driver.AppleBasebandPCI",
    "com.apple.driver.AppleBasebandPCIMAVControl",
    "com.apple.driver.AppleBasebandPCIMAVPDP",
]

EVICT_KEXTS = [
    "com.apple.plugin.IOgPTPPlugin",
    "com.apple.iokit.IODisplayPortFamily",
    "com.apple.driver.AppleDPDisplay",
    "com.apple.driver.AppleEmbeddedMikeyBus",
    "com.apple.driver.AppleMikeyBusAudio",
    "com.apple.driver.AppleTopCaseHIDEventDriver",
    "com.apple.driver.usb.hsic.cellular",
]

DEP_KEXTS = [
    "com.apple.driver.AppleARMPlatform",
    "com.apple.iokit.CoreAnalyticsFamily",
    "com.apple.driver.AppleEmbeddedPCIE",
    "com.apple.iokit.IOPCIFamily",
    "com.apple.iokit.IOSkywalkFamily",
    "com.apple.iokit.IONetworkingFamily",
    "com.apple.driver.AppleIPAppender",
    "com.apple.driver.AppleOnboardSerial",
]

D2255_BRIDGE_C = r"""
#include <stdint.h>

struct d2255_shared {
    void *cached_pmu_iic;
    void *(*fn_nameMatching)(const char *name, void *table);
    void *(*fn_waitForService)(void *matching, uint64_t timeout_ns);
    char match_str[16];
};

struct fake_arm_fn {
    const void *vtable;
    struct d2255_shared *shared;
    uint32_t pin;
    uint32_t pad;
};

typedef int (*iic_transfer_fn)(
    void *dev,
    uint32_t mode,
    uint64_t sub_len,
    uint8_t *sub_buf,
    uint32_t data_len,
    uint8_t *data_buf
);

__attribute__((used, section("__TEXT,__text")))
void d2255_noop(void *self) {
    (void)self;
}

__attribute__((used, section("__TEXT,__text")))
int d2255_gpio_call(struct fake_arm_fn *self, uint32_t *in_lvl, uint32_t *out_lvl, void *arg3) {
    (void)arg3;
    struct d2255_shared *sh = self->shared;
    void *iic = sh->cached_pmu_iic;
    if (!iic) {
        void *dict = sh->fn_nameMatching(sh->match_str, (void *)0);
        if (!dict) {
            return (int)0xe00002d8u;
        }
        iic = sh->fn_waitForService(dict, 2000000000ULL);
        if (!iic) {
            return (int)0xe00002d8u;
        }
        sh->cached_pmu_iic = iic;
    }

    uintptr_t vptr = *(const uintptr_t *)iic;
    iic_transfer_fn xfer = *(const iic_transfer_fn *)(vptr + 0x560u);

    if (in_lvl) {
        uint16_t reg = (uint16_t)(0x0900u + (self->pin << 1));
        uint8_t sub[2];
        sub[0] = (uint8_t)(reg >> 8);
        sub[1] = (uint8_t)(reg & 0xffu);
        uint8_t cur = 0;
        int rc = xfer(iic, 1u, 2ULL, sub, 1u, &cur);
        if (rc != 0) {
            return rc;
        }
        uint8_t base = (cur >= 0x40u) ? cur : 0x80u;
        uint8_t nw = (uint8_t)((base & (uint8_t)~0x19u) | ((*in_lvl != 0u) ? 1u : 0u));
        return xfer(iic, 2u, 2ULL, sub, 1u, &nw);
    }

    if (out_lvl) {
        uint16_t reg = (uint16_t)(0x0186u + (self->pin >> 3));
        uint8_t sub[2];
        sub[0] = (uint8_t)(reg >> 8);
        sub[1] = (uint8_t)(reg & 0xffu);
        uint8_t cur = 0;
        int rc = xfer(iic, 1u, 2ULL, sub, 1u, &cur);
        if (rc != 0) {
            return rc;
        }
        *out_lvl = (uint32_t)((cur >> (self->pin & 7u)) & 1u);
        return 0;
    }

    return 0;
}
"""

def _ssl_ctx() -> ssl.SSLContext:
    try:
        import certifi
        ca = certifi.where()
        if ca and Path(ca).is_file():
            return ssl.create_default_context(cafile=ca)
    except Exception:
        pass
    if Path("/etc/ssl/cert.pem").is_file():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()

def fetch_head_size(url: str) -> int:
    last_exc = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=30, context=_ssl_ctx()) as resp:
                return int(resp.headers["Content-Length"])
        except Exception as exc:
            last_exc = exc
            if shutil.which("curl"):
                try:
                    cmd = ["curl", "-fsSLI", "--connect-timeout", "25", "--max-time", "45", "--retry", "2", "--retry-delay", "2"]
                    if attempt >= 1:
                        cmd += ["-4", "--http1.1"]
                    cmd.append(url)
                    out = subprocess.check_output(cmd, text=True)
                    m = None
                    for hit in re.finditer(r"(?im)^content-length:\s*(\d+)\s*$", out):
                        m = hit
                    if m:
                        return int(m.group(1))
                    last_exc = RuntimeError("Content-Length header missing from curl HEAD response")
                except Exception as cexc:
                    last_exc = cexc
            time.sleep(1 + attempt * 2)
    raise last_exc if last_exc else RuntimeError("HEAD request failed")

def fetch_range(url: str, start: int, length: int) -> bytes:
    end = start + length - 1
    last_exc = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()) as resp:
                return resp.read()
        except Exception as exc:
            last_exc = exc
            if shutil.which("curl"):
                try:
                    cmd = ["curl", "-fsSL", "--connect-timeout", "25", "--max-time", "120", "--retry", "2", "--retry-delay", "2"]
                    if attempt >= 1:
                        cmd += ["-4", "--http1.1"]
                    cmd += ["-r", f"{start}-{end}", url]
                    return subprocess.check_output(cmd)
                except Exception as cexc:
                    last_exc = cexc
            time.sleep(1 + attempt * 2)
    raise last_exc if last_exc else RuntimeError("Range request failed")

def ensure_donor_macho(cache_dir: Path) -> bytes:
    cache_dir.mkdir(parents=True, exist_ok=True)
    macho_p = cache_dir / "ipad6b.macho"
    if macho_p.exists() and macho_p.stat().st_size > 40_000_000:
        return macho_p.read_bytes()

    im4p_p = cache_dir / "kernelcache.release.ipad6b"
    if not im4p_p.exists():
        print("[*] Fetching kernelcache.release.ipad6b via HTTP Range from Apple CDN...")
        total_sz = fetch_head_size(J128_IPSW_URL)
        tail_len = min(262144, total_sz)
        tail = fetch_range(J128_IPSW_URL, total_sz - tail_len, tail_len)
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0:
            raise RuntimeError("ZIP EOCD not found in iPad6,4 IPSW")
        cd_size, cd_off = struct.unpack_from("<II", tail, eocd + 12)
        if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
            z64 = tail.rfind(b"PK\x06\x06", 0, eocd)
            if z64 < 0:
                raise RuntimeError("ZIP64 EOCD not found in iPad6,4 IPSW")
            cd_size64, cd_off64 = struct.unpack_from("<QQ", tail, z64 + 40)
            if cd_size == 0xFFFFFFFF:
                cd_size = cd_size64
            if cd_off == 0xFFFFFFFF:
                cd_off = cd_off64
        cd = fetch_range(J128_IPSW_URL, cd_off, cd_size)
        pos = 0
        found = None
        while pos + 46 <= len(cd):
            if cd[pos : pos + 4] != b"PK\x01\x02":
                break
            comp_method, _, _, _, comp_sz, uncomp_sz, fn_len, ex_len, cm_len = struct.unpack_from(
                "<HHHIIIHHH", cd, pos + 10
            )
            lh_off = struct.unpack_from("<I", cd, pos + 42)[0]
            name = cd[pos + 46 : pos + 46 + fn_len]
            ex = cd[pos + 46 + fn_len : pos + 46 + fn_len + ex_len]
            if lh_off == 0xFFFFFFFF or comp_sz == 0xFFFFFFFF or uncomp_sz == 0xFFFFFFFF:
                ep = 0
                while ep + 4 <= len(ex):
                    eid, elen = struct.unpack_from("<HH", ex, ep)
                    if eid == 1:
                        vals = list(struct.unpack_from(f"<{elen//8}Q", ex, ep + 4))
                        if uncomp_sz == 0xFFFFFFFF and vals:
                            uncomp_sz = vals.pop(0)
                        if comp_sz == 0xFFFFFFFF and vals:
                            comp_sz = vals.pop(0)
                        if lh_off == 0xFFFFFFFF and vals:
                            lh_off = vals.pop(0)
                        break
                    ep += 4 + elen
            if name == b"kernelcache.release.ipad6b":
                found = (comp_method, comp_sz, lh_off)
                break
            pos += 46 + fn_len + ex_len + cm_len
        if not found:
            raise RuntimeError("kernelcache.release.ipad6b not found in iPad6,4 IPSW CD")
        comp_method, comp_sz, lh_off = found
        lhdr = fetch_range(J128_IPSW_URL, lh_off, 64)
        l_fn, l_ex = struct.unpack_from("<HH", lhdr, 26)
        raw_comp = fetch_range(J128_IPSW_URL, lh_off + 30 + l_fn + l_ex, comp_sz)
        raw_im4p = zlib.decompress(raw_comp, -15) if comp_method == 8 else raw_comp
        im4p_p.write_bytes(raw_im4p)

    im = pyimg4.IM4P(im4p_p.read_bytes())
    data = decompress_im4p_payload(im.payload)
    macho_p.write_bytes(data)
    return data

def compile_d2255_bridge():
    with tempfile.TemporaryDirectory(prefix="d2255_bridge_") as td:
        td_p = Path(td)
        src_p = td_p / "bridge.c"
        obj_p = td_p / "bridge.o"
        src_p.write_text(D2255_BRIDGE_C)
        import platform
        is_darwin = platform.system() == "Darwin"
        clang_bin = "/usr/bin/clang" if is_darwin else (shutil.which("clang") or "/usr/bin/clang")
        cc_cmd = [
            clang_bin,
            "-target",
            "arm64-apple-ios16.0",
        ]
        if not is_darwin:
            cc_cmd.append("-ffreestanding")
        cc_cmd.extend(
            [
                "-Wno-incompatible-sysroot",
                "-O2",
                "-fno-builtin",
                "-fno-stack-protector",
                "-fno-exceptions",
                "-fomit-frame-pointer",
                "-nostdlib",
                "-c",
                str(src_p),
                "-o",
                str(obj_p),
            ]
        )
        subprocess.run(cc_cmd, check=True)
        obj = obj_p.read_bytes()
        m = rl.parse_macho(obj)
        text_sec = m["segs"][0]["sects"][0]
        assert text_sec["nreloc"] == 0, f"Expected 0 relocs in D2255 bridge, got {text_sec['nreloc']}"
        code = obj[text_sec["offset"] : text_sec["offset"] + text_sec["size"]]
        syms, _ = rl.load_symtab(obj, m["symtab"])
        off_noop = syms["_d2255_noop"] - text_sec["addr"]
        off_call = syms["_d2255_gpio_call"] - text_sec["addr"]
        return code, off_noop, off_call

def get_kext_info(buf: bytes, m: dict, pl: dict, bid: str):
    for it in pl["_PrelinkInfoDictionary"]:
        if it.get("CFBundleIdentifier") == bid:
            la = it["_PrelinkExecutableLoadAddr"]
            fo = rl.va_to_off(m["segs"], la)
            nc = struct.unpack_from("<I", buf, fo + 16)[0]
            sizeofcmds = struct.unpack_from("<I", buf, fo + 20)[0]
            co = fo + 32
            segs = {}
            seg_order = []
            for _ in range(nc):
                c, cs = struct.unpack_from("<2I", buf, co)
                if c == 0x19:
                    sn = buf[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
                    va, vms, sfo, fsz, mp, ip, nsects, sfl = struct.unpack_from("<4Q4I", buf, co + 24)
                    sects = []
                    so = co + 72
                    for _s in range(nsects):
                        secn = buf[so : so + 16].split(b"\x00", 1)[0].decode("latin1")
                        sa, ssz, soff = struct.unpack_from("<2QI", buf, so + 32)
                        sects.append((secn, sa, ssz, soff))
                        so += 80
                    segs[sn] = {
                        "cmd_off_rel": co - fo,
                        "va": va,
                        "vmsize": vms,
                        "fileoff": sfo,
                        "filesize": fsz,
                        "nsects": nsects,
                        "sects": sects,
                    }
                    seg_order.append(sn)
                co += cs
            return {
                "dict": it,
                "load_addr": la,
                "exec_size": it.get("_PrelinkExecutableSize", 0),
                "kmod_addr": it.get("_PrelinkKmodInfo", 0),
                "sizeofcmds": sizeofcmds,
                "segs": segs,
                "seg_order": seg_order,
            }
    raise KeyError(f"Kext {bid} not found")

def make_pad_kext_header(pad_va: int, step_bytes: int) -> bytes:
    assert step_bytes >= 0x80 and step_bytes % 64 == 0
    buf = bytearray(step_bytes)
    struct.pack_into("<8I", buf, 0, 0xFEEDFACF, 0x0100000C, 0, 11, 2, 88, 0, 0)
    segname = b"__TEXT" + b"\x00" * 10
    struct.pack_into("<2I16s4Q4I", buf, 32, 0x19, 72, segname, pad_va, step_bytes, 0, step_bytes, 1, 1, 0, 0)
    struct.pack_into("<4I", buf, 104, 0x1E, 16, 0, 0)
    return bytes(buf)

def strip_evicted_kext_header_inplace(buf: bytearray, hdr_fo: int) -> None:
    ncmds = struct.unpack_from("<I", buf, hdr_fo + 16)[0]
    co = hdr_fo + 32
    for _ in range(ncmds):
        c, cs = struct.unpack_from("<2I", buf, co)
        if c == 0x19:
            sn = buf[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
            if sn != "__TEXT":
                struct.pack_into("<4Q", buf, co + 24, 0, 0, 0, 0)
                nsects = struct.unpack_from("<I", buf, co + 64)[0]
                struct.pack_into("<I", buf, co + 64, 0)
                for s_i in range(nsects):
                    so = co + 72 + s_i * 80
                    buf[so : so + 80] = b"\x00" * 80
        co += cs

def xml_elem_end(s: bytes, start: int) -> int:
    gt = s.find(b">", start)
    assert gt > start
    hdr = s[start + 1 : gt]
    tag = hdr.split()[0]
    if hdr.endswith(b"/"):
        return gt + 1
    depth = 1
    pos = gt + 1
    open_pat = b"<" + tag
    close_pat = b"</" + tag + b">"
    while depth > 0:
        nxt = s.find(b"<", pos)
        assert nxt >= 0
        if s.startswith(close_pat, nxt):
            depth -= 1
            pos = nxt + len(close_pat)
        elif s.startswith(open_pat, nxt) and s[nxt + len(open_pat) : nxt + len(open_pat) + 1] in (b">", b" ", b"/"):
            end_gt = s.find(b">", nxt)
            if s[end_gt - 1 : end_gt] != b"/":
                depth += 1
            pos = end_gt + 1
        else:
            pos = nxt + 1
    return pos

def extract_kext_xml_dict(plist_bytes: bytes, bid: str):
    needle = f"<key>CFBundleIdentifier</key><string>{bid}</string>".encode("utf-8")
    m = plist_bytes.find(needle)
    if m < 0:
        raise KeyError(f"{bid} not in plist XML")
    arr_k = plist_bytes.find(b"<key>_PrelinkInfoDictionary</key>")
    arr_s = plist_bytes.find(b"<array", arr_k)
    arr_gt = plist_bytes.find(b">", arr_s) + 1
    pos = arr_gt
    while pos < len(plist_bytes):
        while pos < len(plist_bytes) and plist_bytes[pos : pos + 1] in (b" ", b"\t", b"\n", b"\r"):
            pos += 1
        if plist_bytes.startswith(b"</array>", pos):
            break
        end = xml_elem_end(plist_bytes, pos)
        if pos <= m < end:
            return pos, end
        pos = end
    raise RuntimeError(f"Could not find top-level dict for {bid}")

def expand_xml_ids(frag: bytes, full_plist: bytes, depth: int = 0) -> bytes:
    assert depth < 32
    out = bytearray()
    pos = 0
    while pos < len(frag):
        lt = frag.find(b"<", pos)
        if lt < 0:
            out.extend(frag[pos:])
            break
        out.extend(frag[pos:lt])
        gt = frag.find(b">", lt)
        assert gt > lt
        tag_hdr = frag[lt : gt + 1]
        m_ref = re.search(rb'\sIDREF="([^"]+)"', tag_hdr)
        if m_ref:
            ref_id = m_ref.group(1)
            def_needle = b' ID="' + ref_id + b'"'
            dpos = full_plist.find(def_needle)
            assert dpos >= 0, f"Missing ID={ref_id}"
            d_lt = full_plist.rfind(b"<", 0, dpos)
            d_end = xml_elem_end(full_plist, d_lt)
            expanded = expand_xml_ids(full_plist[d_lt:d_end], full_plist, depth + 1)
            out.extend(expanded)
            pos = xml_elem_end(frag, lt)
        else:
            cleaned = re.sub(rb'\sID="[^"]+"', b"", tag_hdr)
            out.extend(cleaned)
            pos = gt + 1
    return bytes(out)

def set_xml_int_key(entry: bytes, key: str, val: int) -> bytes:
    k_bytes = f"<key>{key}</key>".encode("utf-8")
    p = entry.find(k_bytes)
    assert p >= 0, f"Missing key {key}"
    v_start = p + len(k_bytes)
    while entry[v_start : v_start + 1] in (b" ", b"\t", b"\n", b"\r"):
        v_start += 1
    v_end = xml_elem_end(entry, v_start)
    repl = f'<integer size="64">0x{val:x}</integer>'.encode("utf-8")
    return entry[:v_start] + repl + entry[v_end:]

def remove_kext_xml_preserving_ids(plist_bytes: bytes, bid: str) -> bytes:
    s, e = extract_kext_xml_dict(plist_bytes, bid)
    removed = plist_bytes[s:e]
    before = plist_bytes[:s]
    after = plist_bytes[e:]
    for m in re.finditer(rb'\sID="([^"]+)"', removed):
        id_val = m.group(1)
        ref_pat = b'IDREF="' + id_val + b'"'
        if ref_pat not in before and ref_pat not in after:
            continue
        d_lt = removed.rfind(b"<", 0, m.start())
        d_end = xml_elem_end(removed, d_lt)
        def_elem = removed[d_lt:d_end]
        combined = before + after
        r_idx = combined.find(ref_pat)
        r_lt = combined.rfind(b"<", 0, r_idx)
        r_end = xml_elem_end(combined, r_lt)
        if r_lt < len(before):
            before = before[:r_lt] + def_elem + before[r_end:]
        else:
            off_a = r_lt - len(before)
            end_a = r_end - len(before)
            after = after[:off_a] + def_elem + after[end_a:]
    return before + after

def decode_ls_add(w: int):
    if (w & 0xFFC00000) == 0x91000000:
        return ("ADD", (w >> 5) & 31, w & 31, (w >> 10) & 0xFFF, 0)
    if (w & 0x3B000000) == 0x39000000:
        sz = (w >> 30) & 3
        is_v = (w >> 26) & 1
        opc = (w >> 22) & 3
        scale = 4 if (is_v and sz == 0 and (opc & 2)) else sz
        return ("LS", (w >> 5) & 31, w & 31, ((w >> 10) & 0xFFF) << scale, scale)
    return None

def cfg_succs_and_clobber(off: int, w: int, reg: int, code_len: int):
    if w in (0xD65F03C0, 0xD65F0BFF, 0xD65F0FFF) or (w & 0xFFFFFC1F) in (0xD61F0000, 0xD61F081F):
        return [], True
    if (w & 0xFC000000) == 0x14000000:
        imm = w & 0x3FFFFFF
        if imm & (1 << 25):
            imm -= 1 << 26
        tgt = off + (imm << 2)
        return ([tgt] if 0 <= tgt < code_len else []), False
    if (w & 0xFC000000) == 0x94000000 or (w & 0xFFFFFC1F) in (0xD63F0000, 0xD63F081F, 0xD73F0800):
        return ([off + 4] if off + 4 < code_len else []), (reg < 19)
    if (w & 0xFF000010) == 0x54000000 or (w & 0x7E000000) == 0x34000000:
        imm = (w >> 5) & 0x7FFFF
        if imm & (1 << 18):
            imm -= 1 << 19
        t1 = off + (imm << 2)
        return [x for x in (off + 4, t1) if 0 <= x < code_len], False
    if (w & 0x7E000000) == 0x36000000:
        imm = (w >> 5) & 0x3FFF
        if imm & (1 << 13):
            imm -= 1 << 14
        t1 = off + (imm << 2)
        return [x for x in (off + 4, t1) if 0 <= x < code_len], False
    return ([off + 4] if off + 4 < code_len else []), False

def insn_writes_reg(w: int, reg: int) -> bool:
    if reg == 31:
        return False
    if (w & 0x1F000000) == 0x10000000:
        return (w & 31) == reg
    if (w & 0x1F000000) in (0x11000000, 0x12000000, 0x13000000):
        return (w & 31) == reg
    if (w & 0x0E000000) == 0x0A000000 or (w & 0x1F000000) in (0x1A000000, 0x1B000000):
        return (w & 31) == reg
    if (w & 0x3B000000) == 0x39000000:
        is_v = (w >> 26) & 1
        opc = (w >> 22) & 3
        return (not is_v) and (opc != 0) and ((w & 31) == reg)
    if (w & 0x3A000000) == 0x28000000:
        is_v = (w >> 26) & 1
        is_load = (w >> 22) & 1
        wback = (w >> 23) & 3
        if wback in (1, 3) and ((w >> 5) & 31) == reg:
            return True
        if not is_v and is_load and ((w & 31) == reg or ((w >> 10) & 31) == reg):
            return True
        return False
    if (w & 0x3B200000) == 0x38000000:
        is_v = (w >> 26) & 1
        opc = (w >> 22) & 3
        mode = (w >> 10) & 3
        if mode in (1, 3) and ((w >> 5) & 31) == reg:
            return True
        if not is_v and opc != 0 and (w & 31) == reg:
            return True
    return False

def patch_consumer_imm(w: int, new_page_off: int) -> int:
    dec = decode_ls_add(w)
    assert dec is not None
    kind, _, _, _, scale = dec
    assert new_page_off % (1 << scale) == 0, f"Unaligned page_off 0x{new_page_off:x} for scale {scale}"
    imm12 = new_page_off >> scale
    assert 0 <= imm12 <= 0xFFF
    return (w & ~(0xFFF << 10)) | (imm12 << 10)

def encode_adrp(pc: int, target_page: int, rd: int) -> int:
    diff_pages = ((target_page & ~0xFFF) - (pc & ~0xFFF)) >> 12
    assert -(1 << 20) <= diff_pages < (1 << 20)
    imm21 = diff_pages & 0x1FFFFF
    return 0x90000000 | ((imm21 & 3) << 29) | ((imm21 >> 2) << 5) | (rd & 31)

def encode_bl(pc: int, target: int) -> int:
    delta = (target - pc) >> 2
    assert -(1 << 25) <= delta < (1 << 25)
    return 0x94000000 | (delta & 0x3FFFFFF)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kc-dst", required=True, help="Input 16.7.16 ipad6f Mach-O (after CS35/CS42 relink)")
    ap.add_argument("--kc-donor", default="", help="Optional path to ipad6b.macho (auto-fetched if omitted)")
    ap.add_argument("--out", required=True, help="Output Mach-O path")
    args = ap.parse_args()

    dst_raw = Path(args.kc_dst).read_bytes()
    out = bytearray(dst_raw)
    src = Path(args.kc_donor).read_bytes() if args.kc_donor else ensure_donor_macho(ROOT_DIR / ".cache/j128_donor")

    m_dst = rl.parse_macho(dst_raw)
    m_src = rl.parse_macho(src)
    pl_dst, raw_pl_dst, _, prelink_sec_dst = rl.load_prelink_info(dst_raw, m_dst["segs"])
    pl_src, raw_pl_src, _, _ = rl.load_prelink_info(src, m_src["segs"])
    syms_dst, _ = rl.load_symtab(dst_raw, m_dst["symtab"])
    syms_src, v2s_src = rl.load_symtab(src, m_src["symtab"])

    for bid in DONOR_KEXTS:
        if any(it.get("CFBundleIdentifier") == bid for it in pl_dst["_PrelinkInfoDictionary"]):
            raise RuntimeError(f"Destination already contains {bid}")

    evict_set = set(EVICT_KEXTS)
    for it in pl_dst["_PrelinkInfoDictionary"]:
        bid = it.get("CFBundleIdentifier", "")
        if bid in evict_set:
            continue
        for dep in (it.get("OSBundleLibraries") or {}).keys():
            if dep in evict_set:
                raise RuntimeError(f"Cannot evict {dep}: still referenced by {bid}")

    dep_seg_ranges = []
    for dep_bid in DEP_KEXTS:
        ks_s = get_kext_info(src, m_src, pl_src, dep_bid)
        ks_d = get_kext_info(dst_raw, m_dst, pl_dst, dep_bid)
        for sn in ("__TEXT", "__TEXT_EXEC", "__DATA", "__DATA_CONST"):
            if sn in ks_s["segs"] and ks_s["segs"][sn]["vmsize"] > 0:
                s_seg = ks_s["segs"][sn]
                d_seg = ks_d["segs"][sn]
                assert s_seg["vmsize"] == d_seg["vmsize"] and s_seg["filesize"] == d_seg["filesize"], (
                    f"Size mismatch in {dep_bid}:{sn}"
                )
                dep_seg_ranges.append((s_seg["va"], s_seg["vmsize"], d_seg["va"], dep_bid, sn))

    donor = {bid: get_kext_info(src, m_src, pl_src, bid) for bid in DONOR_KEXTS}
    evict = {bid: get_kext_info(dst_raw, m_dst, pl_dst, bid) for bid in EVICT_KEXTS}

    evict_kaslr_ranges = []
    pt_base_dst = [s["vmaddr"] for s in m_dst["segs"] if s["segname"] == "__PRELINK_TEXT"][0]
    pt_base_src = [s["vmaddr"] for s in m_src["segs"] if s["segname"] == "__PRELINK_TEXT"][0]

    for bid, ek in evict.items():
        for sn in ("__TEXT_EXEC", "__DATA", "__DATA_CONST"):
            seg = ek["segs"].get(sn)
            if seg and seg["filesize"] > 0:
                fo = rl.va_to_off(m_dst["segs"], seg["va"])
                out[fo : fo + seg["filesize"]] = b"\x00" * seg["filesize"]
                if sn in ("__DATA", "__DATA_CONST"):
                    evict_kaslr_ranges.append((seg["va"] - pt_base_dst, (seg["va"] + seg["vmsize"]) - pt_base_dst))
        if bid != "com.apple.plugin.IOgPTPPlugin":
            hdr_fo = rl.va_to_off(m_dst["segs"], ek["load_addr"])
            strip_evicted_kext_header_inplace(out, hdr_fo)

    bridge_code, off_noop, off_call = compile_d2255_bridge()
    print(f"  [+] Compiled D2255 I2C GPIO bridge: {len(bridge_code)} B (noop=+0x{off_noop:x}, call=+0x{off_call:x})")

    gptp_t = evict["com.apple.plugin.IOgPTPPlugin"]["segs"]["__TEXT"]
    assert gptp_t["va"] == 0xFFFFFFF005509500 and ((gptp_t["filesize"] + 63) & ~63) == 0x1B580
    gptp_fo = rl.va_to_off(m_dst["segs"], gptp_t["va"])
    out[gptp_fo : gptp_fo + 0x1B580] = b"\x00" * 0x1B580

    n71_orig_te = donor["com.apple.driver.AppleBasebandN71"]["segs"]["__TEXT_EXEC"]["filesize"]
    n71_bridge_off = (n71_orig_te + 15) & ~15
    n71_hook_off = (n71_bridge_off + len(bridge_code) + 3) & ~3
    n71_hook_insns_len = 19 * 4
    n71_new_te_sz = n71_hook_off + n71_hook_insns_len

    n71_orig_dc = donor["com.apple.driver.AppleBasebandN71"]["segs"]["__DATA_CONST"]["filesize"]
    n71_vtable_off = (n71_orig_dc + 7) & ~7
    n71_new_dc_sz = n71_vtable_off + 0x88

    n71_orig_d_vms = donor["com.apple.driver.AppleBasebandN71"]["segs"]["__DATA"]["vmsize"]
    n71_shared_off = (n71_orig_d_vms + 7) & ~7
    n71_fn_bbon_off = n71_shared_off + 0x28
    n71_fn_bbldo_off = n71_fn_bbon_off + 0x18
    n71_fn_exton_off = n71_fn_bbldo_off + 0x18
    n71_new_d_sz = n71_fn_exton_off + 0x18

    placements = {
        "com.apple.driver.AppleBasebandN71": {
            "__TEXT": 0xFFFFFFF005509580,
            "__TEXT_EXEC": 0xFFFFFFF006127000,
            "__DATA_CONST": 0xFFFFFFF006E68F80,
            "__DATA": 0xFFFFFFF00785BB00,
        },
        "com.apple.driver.AppleBasebandPCI": {
            "__TEXT": 0xFFFFFFF00550D100,
            "__TEXT_EXEC": 0xFFFFFFF0060F0000,
            "__DATA_CONST": 0xFFFFFFF006E56740,
            "__DATA": 0xFFFFFFF007B40240,
        },
        "com.apple.driver.AppleBasebandPCIMAVControl": {
            "__TEXT": 0xFFFFFFF005516300,
            "__TEXT_EXEC": 0xFFFFFFF006020000,
            "__DATA_CONST": 0xFFFFFFF006E8D700,
            "__DATA": 0xFFFFFFF007859C40,
        },
        "com.apple.driver.AppleBasebandPCIMAVPDP": {
            "__TEXT": 0xFFFFFFF00551A3C0,
            "__TEXT_EXEC": 0xFFFFFFF00603D000,
            "__DATA_CONST": 0xFFFFFFF006E6D440,
            "__DATA": 0xFFFFFFF007859200,
        },
    }

    dp_exec = evict["com.apple.iokit.IODisplayPortFamily"]["segs"]["__TEXT_EXEC"]
    dp_exec_aligned = (dp_exec["va"] + 0xFFF) & ~0xFFF
    placements["com.apple.driver.AppleBasebandPCIMAVControl"]["__TEXT_EXEC"] = dp_exec_aligned
    mavc_end = dp_exec_aligned + ((donor["com.apple.driver.AppleBasebandPCIMAVControl"]["segs"]["__TEXT_EXEC"]["vmsize"] + 0xFFF) & ~0xFFF)
    placements["com.apple.driver.AppleBasebandPCIMAVPDP"]["__TEXT_EXEC"] = mavc_end
    assert mavc_end + donor["com.apple.driver.AppleBasebandPCIMAVPDP"]["segs"]["__TEXT_EXEC"]["vmsize"] <= dp_exec["va"] + dp_exec["vmsize"]

    cur_hdr_va = gptp_t["va"]
    end_hdr_va = gptp_t["va"] + 0x1B580
    for bid in DONOR_KEXTS:
        tgt_va = placements[bid]["__TEXT"]
        if tgt_va > cur_hdr_va:
            pad_sz = tgt_va - cur_hdr_va
            p_fo = rl.va_to_off(m_dst["segs"], cur_hdr_va)
            out[p_fo : p_fo + pad_sz] = make_pad_kext_header(cur_hdr_va, pad_sz)
        t_fsz = donor[bid]["segs"]["__TEXT"]["filesize"]
        cur_hdr_va = tgt_va + ((t_fsz + 63) & ~63)
    if cur_hdr_va < end_hdr_va:
        pad_sz = end_hdr_va - cur_hdr_va
        p_fo = rl.va_to_off(m_dst["segs"], cur_hdr_va)
        out[p_fo : p_fo + pad_sz] = make_pad_kext_header(cur_hdr_va, pad_sz)

    def translate_va(val: int) -> int:
        for b2 in DONOR_KEXTS:
            for sn in ("__TEXT", "__TEXT_EXEC", "__DATA", "__DATA_CONST"):
                s = donor[b2]["segs"][sn]
                if s["va"] <= val < s["va"] + s["vmsize"]:
                    return placements[b2][sn] + (val - s["va"])
        if val in v2s_src:
            for sym_name in v2s_src[val]:
                if sym_name in syms_dst and syms_dst[sym_name] != 0:
                    return syms_dst[sym_name]
        for s_va, s_vms, d_va, dep_bid, dep_sn in dep_seg_ranges:
            if s_va <= val < s_va + s_vms:
                mapped = d_va + (val - s_va)
                if dep_sn == "__TEXT_EXEC":
                    s_fo = rl.va_to_off(m_src["segs"], val)
                    d_fo = rl.va_to_off(m_dst["segs"], mapped)
                    w_s = struct.unpack_from("<I", src, s_fo)[0]
                    w_d = struct.unpack_from("<I", dst_raw, d_fo)[0]
                    if (w_s & 0x9F000000) != 0x90000000 and (w_s & 0x7C000000) != 0x14000000:
                        assert w_s == w_d, f"Code mismatch in {dep_bid} at 0x{val:x}: 0x{w_s:08x} vs 0x{w_d:08x}"
                return mapped
        raise RuntimeError(f"Unresolved donor VA 0x{val:016x}")

    raw_ks = base64.b64decode(pl_src["_PrelinkLinkKASLROffsets"])
    cnt_ks = struct.unpack_from("<I", raw_ks, 0)[0]
    src_kaslr_vas = sorted(pt_base_src + o for o in struct.unpack_from(f"<{cnt_ks}I", raw_ks, 4))

    new_kaslr_offs = []

    for bid in DONOR_KEXTS:
        dk = donor[bid]
        pl_map = placements[bid]
        is_n71 = bid == "com.apple.driver.AppleBasebandN71"

        t_va = pl_map["__TEXT"]
        te_va = pl_map["__TEXT_EXEC"]
        dc_va = pl_map["__DATA_CONST"]
        d_va = pl_map["__DATA"]

        t_fo = rl.va_to_off(m_dst["segs"], t_va)
        te_fo = rl.va_to_off(m_dst["segs"], te_va)
        dc_fo = rl.va_to_off(m_dst["segs"], dc_va)
        d_fo = rl.va_to_off(m_dst["segs"], d_va)
        assert all(x is not None for x in (t_fo, te_fo, dc_fo, d_fo)), f"Unmapped placement for {bid}"

        s_t = dk["segs"]["__TEXT"]
        s_te = dk["segs"]["__TEXT_EXEC"]
        s_dc = dk["segs"]["__DATA_CONST"]
        s_d = dk["segs"]["__DATA"]

        buf_t = bytearray(src[rl.va_to_off(m_src["segs"], s_t["va"]) : rl.va_to_off(m_src["segs"], s_t["va"]) + s_t["filesize"]])
        buf_te = bytearray(src[rl.va_to_off(m_src["segs"], s_te["va"]) : rl.va_to_off(m_src["segs"], s_te["va"]) + s_te["filesize"]])
        buf_dc = bytearray(src[rl.va_to_off(m_src["segs"], s_dc["va"]) : rl.va_to_off(m_src["segs"], s_dc["va"]) + s_dc["filesize"]])
        buf_d = bytearray(s_d["vmsize"])
        src_d_fo = rl.va_to_off(m_src["segs"], s_d["va"])
        buf_d[: s_d["filesize"]] = src[src_d_fo : src_d_fo + s_d["filesize"]]

        orig_te_raw = bytes(buf_te)
        orig_te_len = len(orig_te_raw)
        patched_consumers = {}
        adrp_fixed = 0
        for off in range(0, orig_te_len, 4):
            w = struct.unpack_from("<I", orig_te_raw, off)[0]
            if (w & 0x9F000000) == 0x90000000:
                old_pc = s_te["va"] + off
                new_pc = te_va + off
                rd = w & 31
                imm = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
                if imm & (1 << 20):
                    imm -= 1 << 21
                old_tpage = (old_pc & ~0xFFF) + (imm << 12)

                hit_sn = None
                for sn in ("__TEXT", "__TEXT_EXEC", "__DATA", "__DATA_CONST"):
                    seg = dk["segs"][sn]
                    if seg["va"] < old_tpage + 0x1000 and (seg["va"] + seg["vmsize"]) > old_tpage:
                        hit_sn = sn
                        break
                assert hit_sn is not None, f"External ADRP at 0x{old_pc:x}"

                old_seg_va = dk["segs"][hit_sn]["va"]
                new_seg_va = pl_map[hit_sn]
                if (old_seg_va & 0xFFF) == (new_seg_va & 0xFFF):
                    new_tpage = old_tpage + (new_seg_va - old_seg_va)
                    struct.pack_into("<I", buf_te, off, encode_adrp(new_pc, new_tpage, rd))
                    adrp_fixed += 1
                else:
                    q = deque([off + 4])
                    seen = {off + 4}
                    found_cons = []
                    while q:
                        cur = q.popleft()
                        cw = struct.unpack_from("<I", orig_te_raw, cur)[0]
                        assert not ((cw & 0x3A000000) == 0x28000000 and ((cw >> 5) & 31) == rd), (
                            f"Unsupported LDP/STP consumer at 0x{s_te['va']+cur:x} for ADRP 0x{old_pc:x}"
                        )
                        dec = decode_ls_add(cw)
                        if dec and dec[1] == rd:
                            found_cons.append((cur, cw, dec))
                        if insn_writes_reg(cw, rd):
                            continue
                        succs, clob = cfg_succs_and_clobber(cur, cw, rd, orig_te_len)
                        if clob:
                            continue
                        for s_off in succs:
                            if s_off not in seen:
                                seen.add(s_off)
                                q.append(s_off)
                    assert found_cons, f"Zero consumers found for non-4K ADRP at 0x{old_pc:x}"
                    target_new_pages = set()
                    for c_off, c_w, dec in found_cons:
                        exact_old_va = old_tpage + dec[3]
                        exact_new_va = new_seg_va + (exact_old_va - old_seg_va)
                        target_new_pages.add(exact_new_va & ~0xFFF)
                        patched_w = patch_consumer_imm(c_w, exact_new_va & 0xFFF)
                        if c_off in patched_consumers:
                            assert patched_consumers[c_off] == patched_w, (
                                f"Conflicting shared consumer at 0x{s_te['va']+c_off:x}"
                            )
                        else:
                            patched_consumers[c_off] = patched_w
                            struct.pack_into("<I", buf_te, c_off, patched_w)
                    assert len(target_new_pages) == 1, (
                        f"Cross-page multi-consumer ADRP at 0x{old_pc:x}: {[hex(p) for p in target_new_pages]}"
                    )
                    new_page_va = next(iter(target_new_pages))
                    struct.pack_into("<I", buf_te, off, encode_adrp(new_pc, new_page_va, rd))
                    adrp_fixed += 1

        ptr_fixed = 0
        for sn, s_buf in (("__DATA_CONST", buf_dc), ("__DATA", buf_d)):
            seg = dk["segs"][sn]
            lo, hi = seg["va"], seg["va"] + seg["filesize"]
            new_base = pl_map[sn]
            for loc in src_kaslr_vas:
                if lo <= loc <= hi - 8:
                    inner = loc - lo
                    old_ptr = struct.unpack_from("<Q", s_buf, inner)[0]
                    new_ptr = translate_va(old_ptr)
                    struct.pack_into("<Q", s_buf, inner, new_ptr)
                    new_kaslr_offs.append((new_base + inner) - pt_base_dst)
                    ptr_fixed += 1

        kmod_inner = dk["kmod_addr"] - s_d["va"]
        struct.pack_into("<Q", buf_d, kmod_inner + 0x9C, t_va)

        if is_n71:
            buf_te.extend(b"\x00" * (n71_new_te_sz - len(buf_te)))
            buf_te[n71_bridge_off : n71_bridge_off + len(bridge_code)] = bridge_code

            fn_bbon_va = d_va + n71_fn_bbon_off
            fn_bbldo_va = d_va + n71_fn_bbldo_off
            fn_exton_va = d_va + n71_fn_exton_off
            hook_va = te_va + n71_hook_off

            hook_words = [
                0xF9408268,
                0xB5000088,
                encode_adrp(hook_va + 2 * 4, fn_bbon_va, 8),
                0x91000108 | ((fn_bbon_va & 0xFFF) << 10),
                0xF9008268,
                0xF9408E68,
                0xB5000088,
                encode_adrp(hook_va + 7 * 4, fn_bbldo_va, 8),
                0x91000108 | ((fn_bbldo_va & 0xFFF) << 10),
                0xF9008E68,
                0xF9409268,
                0xB5000088,
                encode_adrp(hook_va + 12 * 4, fn_exton_va, 8),
                0x91000108 | ((fn_exton_va & 0xFFF) << 10),
                0xF9009268,
                0x52800020,
                0xD65F03C0,
                0xD503201F,
                0xD503201F,
            ]
            struct.pack_into(f"<{len(hook_words)}I", buf_te, n71_hook_off, *hook_words)

            init_ret_off = 0x63AB8D0 - 0x63A7000
            orig_w = struct.unpack_from("<I", buf_te, init_ret_off)[0]
            assert orig_w == 0x52800020, f"Unexpected insn at N71+0x48d0: 0x{orig_w:08x}"
            struct.pack_into("<I", buf_te, init_ret_off, encode_bl(te_va + init_ret_off, hook_va))

            buf_dc.extend(b"\x00" * (n71_new_dc_sz - len(buf_dc)))
            noop_va = te_va + n71_bridge_off + off_noop
            call_va = te_va + n71_bridge_off + off_call
            struct.pack_into("<Q", buf_dc, n71_vtable_off + 0x20, noop_va)
            struct.pack_into("<Q", buf_dc, n71_vtable_off + 0x28, noop_va)
            struct.pack_into("<Q", buf_dc, n71_vtable_off + 0x80, call_va)
            new_kaslr_offs.extend([
                (dc_va + n71_vtable_off + 0x20) - pt_base_dst,
                (dc_va + n71_vtable_off + 0x28) - pt_base_dst,
                (dc_va + n71_vtable_off + 0x80) - pt_base_dst,
            ])

            buf_d.extend(b"\x00" * (n71_new_d_sz - len(buf_d)))
            sym_nm = syms_dst["__ZN9IOService12nameMatchingEPKcP12OSDictionary"]
            sym_wf = syms_dst["__ZN9IOService22waitForMatchingServiceEP12OSDictionaryy"]
            struct.pack_into("<QQQ16s", buf_d, n71_shared_off, 0, sym_nm, sym_wf, b"pmu\x00" + b"\x00" * 12)
            new_kaslr_offs.extend([
                (d_va + n71_shared_off + 0x08) - pt_base_dst,
                (d_va + n71_shared_off + 0x10) - pt_base_dst,
            ])

            vtable_va = dc_va + n71_vtable_off
            shared_va = d_va + n71_shared_off
            for fn_off, pin_num in ((n71_fn_bbon_off, 0x2), (n71_fn_bbldo_off, 0xE), (n71_fn_exton_off, 0x1)):
                struct.pack_into("<QQII", buf_d, fn_off, vtable_va, shared_va, pin_num, 0)
                new_kaslr_offs.extend([
                    (d_va + fn_off + 0x00) - pt_base_dst,
                    (d_va + fn_off + 0x08) - pt_base_dst,
                ])

        nc = struct.unpack_from("<I", buf_t, 16)[0]
        co = 32
        seg_new_info = {
            "__TEXT": (t_va, len(buf_t), 0, len(buf_t)),
            "__TEXT_EXEC": (te_va, len(buf_te), te_va - t_va, len(buf_te)),
            "__DATA_CONST": (dc_va, len(buf_dc), dc_va - t_va, len(buf_dc)),
            "__DATA": (d_va, len(buf_d), d_va - t_va, len(buf_d) if is_n71 else s_d["filesize"]),
        }
        for _ in range(nc):
            c, cs = struct.unpack_from("<2I", buf_t, co)
            if c == 0x19:
                sn = buf_t[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
                if sn == "__LINKEDIT":
                    struct.pack_into("<4Q", buf_t, co + 24, 0, 0, 0, 0)
                elif sn in seg_new_info:
                    n_vm, n_vms, n_rel, n_fsz = seg_new_info[sn]
                    old_vm, _, old_fo, _ = struct.unpack_from("<4Q", buf_t, co + 24)
                    nsects = struct.unpack_from("<I", buf_t, co + 64)[0]
                    struct.pack_into("<4Q", buf_t, co + 24, n_vm, n_vms, n_rel, n_fsz)
                    so = co + 72
                    for _s in range(nsects):
                        sa, ssz, soff = struct.unpack_from("<2QI", buf_t, so + 32)
                        nsa = n_vm + (sa - old_vm)
                        nsoff = 0 if soff == 0 else (n_rel + (sa - old_vm))
                        struct.pack_into("<2QI", buf_t, so + 32, nsa, ssz, nsoff)
                        so += 80
            co += cs

        out[t_fo : t_fo + len(buf_t)] = buf_t
        out[te_fo : te_fo + len(buf_te)] = buf_te
        out[dc_fo : dc_fo + len(buf_dc)] = buf_dc
        d_write_len = len(buf_d) if is_n71 else s_d["filesize"]
        out[d_fo : d_fo + len(buf_d)] = b"\x00" * len(buf_d)
        out[d_fo : d_fo + d_write_len] = buf_d[:d_write_len]

        print(
            f"  [+] Grafted {bid}: TEXT=0x{t_va:x} EXEC=0x{te_va:x} DC=0x{dc_va:x} DATA=0x{d_va:x} "
            f"(adrp={adrp_fixed}, consumers={len(patched_consumers)}, ptrs={ptr_fixed})"
        )

    upd_xml = raw_pl_dst
    for bid in EVICT_KEXTS:
        upd_xml = remove_kext_xml_preserving_ids(upd_xml, bid)

    if b"com.apple.driver.AppleBasebandN61" in upd_xml:
        n61_s, n61_e = extract_kext_xml_dict(upd_xml, "com.apple.driver.AppleBasebandN61")
        n61_chunk = upd_xml[n61_s:n61_e]
        assert b"<string>baseband</string>" in n61_chunk or b"IDREF=" in n61_chunk
        m_ion = re.search(rb"(<key>IONameMatch</key>\s*)(<string[^>]*>[^<]*</string>|<string[^>]*/>)", n61_chunk)
        assert m_ion, "Could not locate IONameMatch in AppleBasebandN61"
        ion_val_elem = m_ion.group(2)
        if b'ID="' in ion_val_elem:
            replacement = (
                b"<key>_OrigMatch</key>" + ion_val_elem + m_ion.group(1) + b"<string>baseband_disabled</string>"
            )
        else:
            replacement = m_ion.group(1) + b"<string>baseband_disabled</string>"
        n61_chunk_new = n61_chunk[: m_ion.start()] + replacement + n61_chunk[m_ion.end() :]
        upd_xml = upd_xml[:n61_s] + n61_chunk_new + upd_xml[n61_e:]

    arr_k = upd_xml.find(b"<key>_PrelinkInfoDictionary</key>")
    arr_s = upd_xml.find(b"<array", arr_k)
    arr_end = xml_elem_end(upd_xml, arr_s) - len(b"</array>")

    add_xml = bytearray()
    for bid in DONOR_KEXTS:
        dk = donor[bid]
        pl_map = placements[bid]
        ds, de = extract_kext_xml_dict(raw_pl_src, bid)
        expanded = expand_xml_ids(raw_pl_src[ds:de], raw_pl_src)
        expanded = set_xml_int_key(expanded, "_PrelinkExecutableLoadAddr", pl_map["__TEXT"])
        expanded = set_xml_int_key(expanded, "_PrelinkExecutableSourceAddr", pl_map["__TEXT"])
        kmod_new = pl_map["__DATA"] + (dk["kmod_addr"] - dk["segs"]["__DATA"]["va"])
        expanded = set_xml_int_key(expanded, "_PrelinkKmodInfo", kmod_new)
        add_xml.extend(expanded)

    upd_xml = upd_xml[:arr_end] + bytes(add_xml) + upd_xml[arr_end:]

    kaslr_k = upd_xml.find(b"<key>_PrelinkLinkKASLROffsets</key>")
    d_tag = upd_xml.find(b"<data", kaslr_k)
    d_gt = upd_xml.find(b">", d_tag) + 1
    d_close = upd_xml.find(b"</data>", d_gt)

    old_kblob = base64.b64decode(upd_xml[d_gt:d_close])
    old_kcnt = struct.unpack_from("<I", old_kblob, 0)[0]
    old_koffs = struct.unpack_from(f"<{old_kcnt}I", old_kblob, 4)
    kept_koffs = [
        o for o in old_koffs if not any(lo <= o < hi for lo, hi in evict_kaslr_ranges)
    ]
    merged_koffs = sorted(set(kept_koffs) | set(new_kaslr_offs))
    new_kblob = struct.pack("<I", len(merged_koffs)) + struct.pack(f"<{len(merged_koffs)}I", *merged_koffs)
    new_kb64 = base64.b64encode(new_kblob)
    upd_xml = upd_xml[:d_gt] + new_kb64 + upd_xml[d_close:]

    sec_off = prelink_sec_dst["offset"]
    sec_sz = prelink_sec_dst["size"]
    if len(upd_xml) + 1 > sec_sz:
        parsed_before = rl.parse_iocf_xml(upd_xml)
        upd_xml = re.sub(
            rb"(</(?:key|string|integer|data|dict|array|real)>|/>|<dict[^>]*>|<array[^>]*>)\s+(?=<)",
            rb"\1",
            upd_xml,
        )
        assert rl.parse_iocf_xml(upd_xml) == parsed_before, "XML compaction altered parsed plist semantics!"
    assert len(upd_xml) + 1 <= sec_sz, f"__PRELINK_INFO overflow: {len(upd_xml)+1} > {sec_sz}"
    out[sec_off : sec_off + sec_sz] = upd_xml + b"\x00" * (sec_sz - len(upd_xml))

    verify_grafted_kernel(bytes(out), len(dst_raw))
    Path(args.out).write_bytes(out)
    print(
        f"  [+] Mav13 kernel graft verified & written: {args.out} ({len(out)} B, "
        f"KASLR {old_kcnt} -> {len(merged_koffs)})"
    )

def verify_grafted_kernel(buf: bytes, expected_len: int) -> None:
    assert len(buf) == expected_len, f"File size changed: {len(buf)} != {expected_len}"
    m = rl.parse_macho(buf)
    pl, raw_pl, _, _ = rl.load_prelink_info(buf, m["segs"])

    defined_ids = set(re.findall(rb'\bID="([^"]+)"', raw_pl))
    used_idrefs = set(re.findall(rb'\bIDREF="([^"]+)"', raw_pl))
    dangling = used_idrefs - defined_ids
    assert not dangling, f"Dangling XML IDREFs: {dangling}"

    by_bid = {it.get("CFBundleIdentifier"): it for it in pl["_PrelinkInfoDictionary"]}
    for bid in DONOR_KEXTS:
        assert bid in by_bid, f"Missing {bid} in output __PRELINK_INFO"
    for bid in EVICT_KEXTS:
        assert bid not in by_bid, f"Evicted {bid} still in __PRELINK_INFO"
    n61_pers = by_bid["com.apple.driver.AppleBasebandN61"]["IOKitPersonalities"]["AppleBasebandN61"]
    assert n61_pers["IONameMatch"] == "baseband_disabled"

    s_pt = [s for s in m["segs"] if s["segname"] == "__PRELINK_TEXT"][0]
    sec_pt = s_pt["sects"][0]
    cur = sec_pt["addr"]
    end = cur + sec_pt["size"]
    landed = set()
    target_loads = {by_bid[b]["_PrelinkExecutableLoadAddr"]: b for b in DONOR_KEXTS}
    while cur < end:
        fo = rl.va_to_off(m["segs"], cur)
        magic, _, _, ftype, ncmds, sizeofcmds = struct.unpack_from("<6I", buf, fo)
        if magic == 0:
            assert all(b == 0 for b in buf[fo : fo + (end - cur)]), "Nonzero tail after header chain"
            break
        assert magic == 0xFEEDFACF and ftype == 11, f"Bad header in walk at 0x{cur:x}"
        if cur in target_loads:
            landed.add(target_loads[cur])
        co = fo + 32
        t_sz = 0
        split = False
        for cmd_idx in range(ncmds):
            c, cs = struct.unpack_from("<2I", buf, co)
            if c == 0x1E:
                split = True
            elif c == 0x19:
                sn = buf[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
                va, _, _, fsz = struct.unpack_from("<4Q", buf, co + 24)
                if cmd_idx == 0 and sn == "__LINKEDIT" and va == 0 and fsz == 0:
                    break
                if sn == "__TEXT":
                    t_sz = fsz
            co += cs
        assert not t_sz or split, f"Missing split info at 0x{cur:x}"
        step = ((t_sz if t_sz else sizeofcmds) + 63) & ~63
        cur += step
    assert landed == set(DONOR_KEXTS), f"walk_headers missed kexts: {set(DONOR_KEXTS) - landed}"

    raw_k = base64.b64decode(pl["_PrelinkLinkKASLROffsets"])
    kcnt = struct.unpack_from("<I", raw_k, 0)[0]
    koffs = struct.unpack_from(f"<{kcnt}I", raw_k, 4)
    for o in koffs:
        va = s_pt["vmaddr"] + o
        fo = rl.va_to_off(m["segs"], va)
        assert fo is not None, f"Unmapped KASLR slot 0x{va:x}"
        ptr = struct.unpack_from("<Q", buf, fo)[0]
        assert any(s["vmaddr"] <= ptr < s["vmaddr"] + s["vmsize"] for s in m["segs"]) or ptr == 0, (
            f"Invalid target 0x{ptr:x} at KASLR slot 0x{va:x}"
        )

if __name__ == "__main__":
    main()
