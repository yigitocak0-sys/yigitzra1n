#!/usr/bin/env python3
"""Verify 64-bit Mach-O ad-hoc code-signature metadata and entitlements preservation.

NOTE: This validates embedded Mach-O signature structure, CodeDirectory flags/identifier,
and XML/DER entitlement preservation. It does NOT perform Apple cryptographic chain or
per-page CDHash verification.
"""
from __future__ import annotations

import argparse
import datetime
import plistlib
import struct
import sys
from pathlib import Path
from typing import Any

MH_MAGIC_64 = 0xFEEDFACF
LC_CODE_SIGNATURE = 0x1D
CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CSMAGIC_EMBEDDED_ENTITLEMENTS = 0xFADE7171
CSMAGIC_EMBEDDED_DER_ENTITLEMENTS = 0xFADE7172
CS_ADHOC = 0x2
CRITICAL_SLOTS = (0, 5, 7)


def _plist_typed_equal(a: Any, b: Any) -> bool:
    """Strict type-sensitive plist equality (treats bool != int, int != float)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_plist_typed_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_plist_typed_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, (bytes, bytearray, str, bool, int, float, datetime.datetime)):
        return a == b
    return a == b


def _read_der_tlv(data: bytes, offset: int, end: int) -> tuple[int, int, int] | None:
    """Parse one DER TLV at data[offset:end]. Returns (tag, content_start, next_offset)."""
    if offset + 2 > end:
        return None
    tag = data[offset]
    if (tag & 0x1F) == 0x1F:
        return None  # High-tag-number form not expected in entitlement DER.
    first_len = data[offset + 1]
    if first_len < 0x80:
        header_len = 2
        content_len = first_len
    elif first_len == 0x80:
        return None  # Indefinite length is invalid in DER.
    else:
        num_len_bytes = first_len & 0x7F
        if num_len_bytes == 0 or num_len_bytes > 4 or offset + 2 + num_len_bytes > end:
            return None
        len_bytes = data[offset + 2 : offset + 2 + num_len_bytes]
        if len_bytes[0] == 0:
            return None  # Non-minimal length encoding.
        content_len = int.from_bytes(len_bytes, "big")
        if content_len < 0x80:
            return None  # Long form used for short length.
        header_len = 2 + num_len_bytes
    c_start = offset + header_len
    c_end = c_start + content_len
    if c_end > end:
        return None
    return tag, c_start, c_end


def _validate_der_node(data: bytes, offset: int, end: int, depth: int = 0) -> int | None:
    if depth > 32:
        return None
    tlv = _read_der_tlv(data, offset, end)
    if tlv is None:
        return None
    tag, c_start, c_end = tlv
    constructed = (tag & 0x20) != 0
    if constructed:
        pos = c_start
        while pos < c_end:
            nxt = _validate_der_node(data, pos, c_end, depth + 1)
            if nxt is None or nxt <= pos:
                return None
            pos = nxt
        if pos != c_end:
            return None
    return c_end


def _validate_der_tlv_full(payload: bytes) -> bool:
    """Verify payload is a single well-formed recursive ASN.1 DER entitlement structure."""
    if len(payload) < 2 or payload[0] not in (0x30, 0x31, 0x70):
        return False
    end = _validate_der_node(payload, 0, len(payload), 0)
    return end == len(payload) and len(payload) > 2


def _min_cd_header_len(version: int) -> int:
    if version >= 0x20500:
        return 96
    if version >= 0x20400:
        return 88
    if version >= 0x20300:
        return 64
    if version >= 0x20200:
        return 52
    if version >= 0x20100:
        return 48
    return 44


def parse_macho_cs_info_ex(data: bytes) -> tuple[dict[str, Any] | None, str]:
    """Strictly parse thin 64-bit Mach-O embedded signature metadata with failure reason."""
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] != MH_MAGIC_64:
        return None, "not a thin 64-bit Mach-O"
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    cmds_end = 32 + sizeofcmds
    if sizeofcmds < 8 or cmds_end > len(data):
        return None, "invalid load commands size"

    off = 32
    cs_off = cs_sz = 0
    seen_cs = 0
    for _ in range(ncmds):
        if off + 8 > cmds_end:
            return None, "truncated load command header"
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmdsize < 8 or off + cmdsize > cmds_end:
            return None, "invalid load command size"
        if cmd == LC_CODE_SIGNATURE:
            if cmdsize != 16:
                return None, "malformed LC_CODE_SIGNATURE command"
            seen_cs += 1
            if seen_cs > 1:
                return None, "duplicate LC_CODE_SIGNATURE"
            cs_off, cs_sz = struct.unpack_from("<II", data, off + 8)
        off += cmdsize

    if off != cmds_end:
        return None, "load commands length mismatch"
    if seen_cs != 1:
        return None, "missing LC_CODE_SIGNATURE"
    if cs_off < cmds_end or cs_sz < 12 or cs_off + cs_sz > len(data):
        return None, f"invalid LC_CODE_SIGNATURE range ({cs_off:#x}+{cs_sz:#x})"

    sb_magic, sb_len, count = struct.unpack_from(">III", data, cs_off)
    if sb_magic != CSMAGIC_EMBEDDED_SIGNATURE or sb_len < 12 or sb_len > cs_sz:
        return None, f"invalid SuperBlob header (magic={sb_magic:#x} len={sb_len})"
    index_end = 12 + count * 8
    if index_end > sb_len:
        return None, "SuperBlob index exceeds length"

    sb_end = cs_off + sb_len
    seen_slots: set[int] = set()
    blob_ranges: list[tuple[int, int]] = []
    flags: int | None = None
    ident = ""
    ent_xml = b""
    ent_der = b""
    has_cd = False
    has_xml_slot = False
    has_der_slot = False

    for i in range(count):
        ioff = cs_off + 12 + i * 8
        stype, soff = struct.unpack_from(">II", data, ioff)
        if stype in CRITICAL_SLOTS:
            if stype in seen_slots:
                return None, f"duplicate critical slot {stype}"
            seen_slots.add(stype)
        if soff < index_end or soff + 8 > sb_len:
            return None, f"slot {stype} offset out of range"
        boff = cs_off + soff
        bmagic, blen = struct.unpack_from(">II", data, boff)
        if blen < 8 or soff + blen > sb_len or boff + blen > sb_end:
            return None, f"slot {stype} length out of range"
        blob_ranges.append((soff, soff + blen))

        if stype == 0:
            if bmagic != CSMAGIC_CODEDIRECTORY or blen < 44:
                return None, "malformed CodeDirectory magic/len"
            version, cd_flags, hash_off, ident_off = struct.unpack_from(">IIII", data, boff + 8)
            if version < 0x20000:
                return None, f"unsupported CodeDirectory version {version:#x}"
            min_hdr = _min_cd_header_len(version)
            if blen < min_hdr:
                return None, f"CodeDirectory truncated ({blen} < {min_hdr})"
            if hash_off < min_hdr or hash_off > blen:
                return None, f"CodeDirectory hash_off invalid ({hash_off})"
            if ident_off < min_hdr or ident_off >= blen or ident_off >= hash_off:
                return None, f"CodeDirectory ident_off invalid ({ident_off})"
            z = data.find(b"\x00", boff + ident_off, boff + hash_off)
            if z <= boff + ident_off:
                return None, "unterminated CodeDirectory identifier"
            try:
                ident = data[boff + ident_off : z].decode("utf-8")
            except UnicodeDecodeError:
                return None, "non-UTF8 CodeDirectory identifier"
            if not ident:
                return None, "empty CodeDirectory identifier"
            flags = cd_flags
            has_cd = True
        elif stype == 5:
            if bmagic != CSMAGIC_EMBEDDED_ENTITLEMENTS or blen <= 8:
                return None, "malformed XML entitlements slot"
            ent_xml = data[boff + 8 : boff + blen].rstrip(b"\x00")
            has_xml_slot = True
        elif stype == 7:
            if bmagic != CSMAGIC_EMBEDDED_DER_ENTITLEMENTS or blen <= 8:
                return None, "malformed DER entitlements slot"
            ent_der = data[boff + 8 : boff + blen]
            if not _validate_der_tlv_full(ent_der):
                head = ent_der[:8].hex()
                return None, f"malformed DER TLV (len={len(ent_der)} head={head})"
            has_der_slot = True

    if not has_cd:
        return None, "missing CodeDirectory slot 0"

    # Reject overlapping blobs inside the SuperBlob.
    blob_ranges.sort()
    prev_end = index_end
    for start, end in blob_ranges:
        if start < prev_end:
            return None, "overlapping SuperBlob entries"
        prev_end = end

    ent_plist: Any = None
    if has_xml_slot:
        try:
            ent_plist = plistlib.loads(ent_xml)
        except Exception as exc:
            head = ent_xml[:16].hex()
            return None, f"invalid XML entitlements plist ({type(exc).__name__}, head={head})"
        if not isinstance(ent_plist, dict):
            return None, "XML entitlements root is not dict"

    return {
        "flags": flags,
        "adhoc": bool(flags is not None and (flags & CS_ADHOC) != 0),
        "identifier": ident,
        "ent_xml_raw": ent_xml,
        "ent_plist": ent_plist,
        "has_der_ent": has_der_slot,
        "ent_der_raw": ent_der,
    }, ""


def parse_macho_cs_info(data: bytes) -> dict[str, Any] | None:
    """Strictly parse thin 64-bit Mach-O embedded signature metadata."""
    info, _ = parse_macho_cs_info_ex(data)
    return info


def _describe_plist_diff(orig: dict[str, Any], signed: dict[str, Any]) -> str:
    o_keys = set(orig.keys())
    s_keys = set(signed.keys())
    missing = sorted(o_keys - s_keys)
    added = sorted(s_keys - o_keys)
    changed = sorted(k for k in (o_keys & s_keys) if not _plist_typed_equal(orig[k], signed[k]))
    return f"missing={missing[:5]} added={added[:5]} changed={changed[:5]}"


def verify_signed_macho(
    signed_path: Path,
    expected_id: str,
    orig_path: Path | None = None,
    *,
    require_entitlements: bool = False,
    require_der: bool | None = None,
    compare_der_bytes: bool = False,
    require_adhoc: bool = True,
) -> dict[str, Any]:
    s_info, s_reason = parse_macho_cs_info_ex(signed_path.read_bytes())
    if s_info is None:
        raise ValueError(f"Missing or malformed 64-bit Mach-O code signature in {signed_path} ({s_reason})")

    if s_info["identifier"] != expected_id:
        raise ValueError(
            f"Signing identifier mismatch in {signed_path}: "
            f"got {s_info['identifier']!r}, expected {expected_id!r}"
        )

    if require_adhoc and not s_info["adhoc"]:
        raise ValueError(f"Expected CS_ADHOC signature in {signed_path} (flags={s_info['flags']!r})")

    s_ent_plist = s_info["ent_plist"]
    s_has_xml = bool(s_info["ent_xml_raw"])
    s_has_der = bool(s_info["has_der_ent"])

    if require_entitlements:
        if not (s_has_xml and isinstance(s_ent_plist, dict)):
            raise ValueError(f"Required XML entitlements missing from {signed_path}")
        if require_der is not False and not s_has_der:
            raise ValueError(f"Required DER entitlements missing from {signed_path}")
    elif require_der is True and not s_has_der:
        raise ValueError(f"Required DER entitlements missing from {signed_path}")

    if orig_path is not None:
        o_info, o_reason = parse_macho_cs_info_ex(orig_path.read_bytes())
        if o_info is None:
            raise ValueError(f"Missing or malformed 64-bit Mach-O code signature in original {orig_path} ({o_reason})")
        o_ent_plist = o_info["ent_plist"]
        o_has_xml = bool(o_info["ent_xml_raw"])
        o_has_der = bool(o_info["has_der_ent"])

        if require_entitlements and not (o_has_xml and isinstance(o_ent_plist, dict)):
            raise ValueError(f"Required XML entitlements missing from original {orig_path}")
        if o_has_der and not s_has_der and require_der is not False:
            raise ValueError(f"DER entitlements dropped after signing {signed_path}")
        if compare_der_bytes and o_has_der and s_has_der and o_info["ent_der_raw"] != s_info["ent_der_raw"]:
            raise ValueError(f"DER entitlement bytes changed in {signed_path}")
        if not o_has_der and s_has_der and o_has_xml and not require_entitlements:
            # Informational only: codesign/ldid may add DER alongside preserved XML.
            pass
        if o_has_xml:
            if not s_has_xml:
                raise ValueError(
                    f"XML entitlements dropped after signing {signed_path} "
                    f"(original had {len(o_ent_plist)} keys)"
                )
            if not _plist_typed_equal(o_ent_plist, s_ent_plist):
                raise ValueError(
                    f"Entitlements mismatch after signing {signed_path}: "
                    f"{_describe_plist_diff(o_ent_plist, s_ent_plist)}"
                )
        elif s_has_xml:
            raise ValueError(
                f"Unexpected XML entitlements added after signing {signed_path} "
                f"(original had none)"
            )

    return s_info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify Mach-O signing identifier and entitlements")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--signed", help="Signed Mach-O binary to verify")
    group.add_argument("--check", help="Alias for --signed")
    group.add_argument("--dump-xml-ent", help="Extract raw XML entitlements plist from a thin 64-bit Mach-O")
    ap.add_argument("--orig", help="Original Mach-O binary to compare entitlements against")
    ap.add_argument("--expect-id", help="Expected CodeDirectory identifier")
    ap.add_argument("--require-ent", action="store_true", help="Fail if XML/DER entitlements are missing")
    ap.add_argument("--no-require-der", action="store_true", help="Allow XML-only entitlements when explicitly requested")
    ap.add_argument("--require-adhoc", action="store_true", help="Fail if CS_ADHOC flag is not set")
    args = ap.parse_args(argv)

    if args.dump_xml_ent:
        info = parse_macho_cs_info(Path(args.dump_xml_ent).read_bytes())
        if info and info.get("ent_xml_raw"):
            sys.stdout.buffer.write(info["ent_xml_raw"])
            if not info["ent_xml_raw"].endswith(b"\n"):
                sys.stdout.buffer.write(b"\n")
            return 0
        return 1

    if not args.expect_id:
        ap.error("--expect-id is required when verifying a binary")

    signed_p = Path(args.signed or args.check)
    orig_p = Path(args.orig) if args.orig else None
    try:
        info = verify_signed_macho(
            signed_p,
            args.expect_id,
            orig_path=orig_p,
            require_entitlements=args.require_ent,
            require_der=False if args.no_require_der else None,
            require_adhoc=args.require_adhoc,
        )
    except ValueError as exc:
        print(f"[!] Signature verification failed: {exc}", file=sys.stderr)
        return 1

    ent_count = len(info["ent_plist"]) if isinstance(info["ent_plist"], dict) else 0
    print(
        f"[+] Signature OK: {signed_p.name} id={info['identifier']} "
        f"adhoc={info['adhoc']} xml_ent_keys={ent_count} der={info['has_der_ent']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
