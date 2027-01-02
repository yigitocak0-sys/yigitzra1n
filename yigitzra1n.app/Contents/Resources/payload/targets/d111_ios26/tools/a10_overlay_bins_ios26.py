#!/usr/bin/env python3
"""Pattern-based arm64 patchfinder skeleton for iOS 26.7.5 (23H250) A10 overlay binaries.

Follows the architecture of targets/d111_ios18/tools/a10_overlay_bins.py with strict
instruction-sequence verification:
- Logs exact matched offsets per rule.
- Never blind-patches if a binary or arm64 pattern differs from the verified spec.
- Marks unmatched rules cleanly (or fails loudly under --strict).
- Reads target binaries from a mounted iPadOS 26.7.5 root.dmg when available.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
from typing import Callable, Dict, List, Optional, Sequence, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
IOS18_TOOLS = TOOLS_DIR.parents[1] / "d111_ios18" / "tools"
if IOS18_TOOLS.is_dir() and str(IOS18_TOOLS) not in sys.path:
    sys.path.insert(0, str(IOS18_TOOLS))

try:
    import macho_lc  # type: ignore
except ImportError:
    macho_lc = None


@dataclass(frozen=True)
class Arm64PatternRule:
    name: str
    words: Tuple[int, ...]
    target_idx: int
    replacement: int
    required_bytes: Optional[bytes] = None
    extra_words: Tuple[Tuple[int, int], ...] = ()
    masks: Tuple[int, ...] = ()
    dynamic_cbz_to_b: bool = False
    description: str = ""
    source_baseline: str = "ios26_23h250"


@dataclass
class RuleResult:
    rule: str
    status: str  # matched | already_patched | unmatched | ambiguous | guard_mismatch
    offset: Optional[int] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "rule": self.rule,
            "status": self.status,
            "offset": hex(self.offset) if self.offset is not None else None,
            "detail": self.detail,
        }


@dataclass
class BinaryTarget:
    key: str
    rel_path: str
    bundle_id: str
    rules: Tuple[Arm64PatternRule, ...]
    source_kind: str = "root26"  # root26 | se2 | ios15
    out_rel_path: Optional[str] = None
    keep_ent: bool = True
    set_exec: bool = False
    remove_entitlements: Tuple[str, ...] = ()
    string_replacements: Tuple[Tuple[bytes, bytes, str], ...] = ()
    optional: bool = False
    notes: str = ""


TARGETS: Dict[str, BinaryTarget] = {
    "ModuleACM": BinaryTarget(
        key="ModuleACM",
        rel_path="System/Library/Frameworks/LocalAuthentication.framework/Support/ModulePlugins/ModuleACM.bundle/ModuleACM",
        bundle_id="com.apple.LocalAuthentication.ModuleACM",
        rules=(
            Arm64PatternRule(
                name="moduleacm_dto",
                words=(0x52800123, 0xAA1403E4, 0x940089B7, 0xAA0003FB, 0x94007FDE),
                target_idx=2,
                replacement=0x52800020,
                description="ModuleACM 23H250 DTO check -> mov w0, #1 (0x2e44)",
            ),
            Arm64PatternRule(
                name="moduleacm_bounds_clamp",
                words=(0xB9400C08, 0x6B19011F, 0x54000C68, 0x91004102, 0xAA1503E1),
                target_idx=2,
                replacement=0x1A999108,
                description="ModuleACM 23H250 ACM bounds clamp b.hi -> csel w8, w8, w25, ls",
            ),
        ),
    ),
    "MechPasscode": BinaryTarget(
        key="MechPasscode",
        rel_path="System/Library/Frameworks/LocalAuthentication.framework/Support/MechanismPlugins/MechPasscode.bundle/MechPasscode",
        bundle_id="com.apple.LocalAuthentication.MechPasscode",
        rules=(
            Arm64PatternRule(
                name="mechpasscode_acm_clamp",
                words=(0xB9400C08, 0x6B19011F, 0x54000C68, 0x91004102, 0xAA1503E1),
                target_idx=2,
                replacement=0x1A999108,
                description="MechPasscode 23H250 ACM bounds clamp b.hi -> csel w8, w8, w25, ls",
            ),
        ),
    ),
    "coreauthd": BinaryTarget(
        key="coreauthd",
        rel_path="System/Library/Frameworks/LocalAuthentication.framework/Support/coreauthd",
        bundle_id="com.apple.CoreAuthentication.daemon",
        set_exec=True,
        rules=(
            Arm64PatternRule(
                name="coreauthd_acm_clamp",
                words=(0xB9400C08, 0x6B19011F, 0x54000C68, 0x91004102, 0xAA1503E1),
                target_idx=2,
                replacement=0x1A999108,
                description="coreauthd 23H250 ACM bounds clamp b.hi -> csel w8, w8, w25, ls",
            ),
        ),
    ),
    "AppleCredentialManagerDaemon": BinaryTarget(
        key="AppleCredentialManagerDaemon",
        rel_path="System/Library/PrivateFrameworks/AppleCredentialManager.framework/AppleCredentialManagerDaemon",
        bundle_id="com.apple.AppleCredentialManagerDaemon",
        set_exec=True,
        rules=(
            Arm64PatternRule(
                name="acmd_bounds_clamp",
                words=(0xB9400C08, 0x6B19011F, 0x54000C68, 0x91004102, 0xAA1503E1),
                target_idx=2,
                replacement=0x1A999108,
                description="AppleCredentialManagerDaemon 23H250 ACM bounds clamp b.hi -> csel w8, w8, w25, ls",
            ),
        ),
    ),
    "accessoryd_matching": BinaryTarget(
        key="accessoryd_matching",
        rel_path="System/Library/UserEventPlugins/com.apple.accessoryd.matching.plugin/com.apple.accessoryd.matching",
        bundle_id="com.apple.accessoryd.matching",
        rules=(
            Arm64PatternRule(
                name="accessoryd_acm_clamp",
                words=(0xB9400C08, 0x6B19011F, 0x54000C68, 0x91004102, 0xAA1503E1),
                target_idx=2,
                replacement=0x1A999108,
                description="accessoryd.matching 23H250 ACM bounds clamp b.hi -> csel w8, w8, w25, ls",
            ),
        ),
    ),
    "usermanagerd": BinaryTarget(
        key="usermanagerd",
        rel_path="usr/libexec/usermanagerd",
        bundle_id="com.apple.usermanagerd",
        set_exec=True,
        rules=(
            Arm64PatternRule(
                name="usermanagerd_acm_clamp",
                words=(0xB9400C08, 0x6B19011F, 0x54000C68, 0x91004102, 0xAA1503E1),
                target_idx=2,
                replacement=0x1A999108,
                description="usermanagerd 23H250 ACM bounds clamp b.hi -> csel w8, w8, w25, ls",
            ),
        ),
    ),
    "lockdownd": BinaryTarget(
        key="lockdownd",
        rel_path="usr/libexec/lockdownd",
        bundle_id="com.apple.lockdownd",
        rules=(
            Arm64PatternRule(
                name="lockdownd_trust",
                words=(0xF94003E8, 0x52808089, 0xF9000D09),
                masks=(0xFFC003FF, 0xFFFFFFFF, 0xFFFFFFFF),
                target_idx=1,
                replacement=0x52800049,
                description="lockdownd trust evaluation mov w9, #0x404 -> mov w9, #2 (stack-offset resilient)",
            ),
        ),
    ),
    "powerd": BinaryTarget(
        key="powerd",
        rel_path="System/Library/CoreServices/powerd.bundle/powerd",
        bundle_id="com.apple.powerd",
        set_exec=True,
        string_replacements=(
            (b"\x00AppleSmartBattery\x00", b"\x00IOPMPowerSource\x00\x00\x00", "powerd AppleSmartBattery->IOPMPowerSource"),
        ),
        rules=(
            Arm64PatternRule(
                name="powerd_battery_auth_ret",
                words=(0x94018604, 0xD503237F, 0xD101C3FF, 0xA9054FF4, 0xA9067BFD),
                target_idx=2,
                replacement=0xD65F03C0,
                description="powerd 23H250 battery auth state reader early ret (0x10000f3a4)",
            ),
        ),
        notes="A10 23H250 uses IOPMPowerSource + early ret on battery auth reader.",
    ),
    "watchdogd": BinaryTarget(
        key="watchdogd",
        rel_path="usr/libexec/watchdogd",
        bundle_id="com.apple.watchdogd",
        set_exec=True,
        rules=(
            Arm64PatternRule(
                name="watchdogd_sleep_forever",
                words=(0x94000E99, 0x97FFE343, 0x52800040, 0x94001563, 0x52800000),
                target_idx=2,
                replacement=0x12B00000,
                description="watchdogd 23H250 sleep(2) -> sleep(0x80000000) after userspace monitoring disabled",
            ),
        ),
        notes="Prevents watchdogd 2s respawn loop when userspace monitoring is disabled.",
    ),
    "BatteryUsageUI": BinaryTarget(
        key="BatteryUsageUI",
        rel_path="System/Library/PreferenceBundles/BatteryUsageUI.bundle/BatteryUsageUI",
        bundle_id="com.apple.settings.BatteryUsageUI",
        keep_ent=False,
        set_exec=True,
        rules=(
            Arm64PatternRule(
                name="batteryusageui_status",
                words=(0x14000003, 0x12800014, 0x94000000),
                masks=(0xFFFFFFFF, 0xFFFFFFFF, 0xFC000000),
                target_idx=1,
                replacement=0x52800014,
                description="BatteryUsageUI status mov w20, #-1 -> mov w20, #0 (BL-offset resilient)",
            ),
        ),
    ),
    "thermalmonitord": BinaryTarget(
        key="thermalmonitord",
        rel_path="usr/libexec/thermalmonitord",
        bundle_id="com.apple.thermalmonitord",
        set_exec=True,
        optional=True,
        rules=(
            Arm64PatternRule(
                name="thermal_case_adrp",
                words=(0x14000006, 0xD0000368, 0x91024108),
                target_idx=1,
                replacement=0xD0000368,
                required_bytes=b"tm1999e121298b648399d013196e64b976",
                extra_words=((1, 0x9101A108),),
                description="thermalmonitord J171 case table adrp (optional on J317 23H250 where board plist is staged)",
            ),
            Arm64PatternRule(
                name="thermal_d101_d111_leaf",
                words=(0x6B09011F, 0x54003821, 0xD0000368),
                target_idx=1,
                replacement=0x540036E1,
                required_bytes=b"tm1999e121298b648399d013196e64b976",
                description="thermalmonitord J171 D101/D111 leaf (optional on J317 23H250)",
            ),
        ),
        notes="Stock thermal throttling stays ENABLED; J317 23H250 uses staged D10/D101/D11/D111AP-Info.plist.",
    ),
    "corespeechd": BinaryTarget(
        key="corespeechd",
        rel_path="System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd",
        bundle_id="com.apple.corespeechd",
        rules=(),
        remove_entitlements=("com.apple.sensorkit.writer.allow",),
        notes="Entitlement-only strip (com.apple.sensorkit.writer.allow).",
    ),
    "MobilePhone": BinaryTarget(
        key="MobilePhone",
        rel_path="Applications/MobilePhone.app/MobilePhone",
        out_rel_path="Applications/MobilePhone.app/MobilePhone",
        bundle_id="com.apple.mobilephone",
        source_kind="se2",
        rules=(
            Arm64PatternRule(
                name="mobilephone_pill_hidden",
                words=(0x1E204100, 0xD2800002, 0x94000000),
                masks=(0xFFFFFFFF, 0xFFFFFFFF, 0xFC000000),
                target_idx=1,
                replacement=0xD2800022,
                description="MobilePhone pillView hidden=1 (SE 2 23G90, BL-offset resilient)",
            ),
            Arm64PatternRule(
                name="mobilephone_sender_identity_hide",
                words=(0xAA0003F4, 0xB4000015, 0x52800002),
                masks=(0xFFFFFFFF, 0xFF00001F, 0xFFFFFFFF),
                target_idx=1,
                replacement=0x14000010,
                dynamic_cbz_to_b=True,
                description="MobilePhone senderIdentity cbz x21 -> b target (SE 2 23G90, branch-offset resilient)",
            ),
        ),
        notes="SE 2 iOS 26.6.2 (23G90) donor binary; staged directly into Applications/MobilePhone.app.",
    ),
    "VirtualAudio": BinaryTarget(
        key="VirtualAudio",
        rel_path="Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio",
        bundle_id="com.apple.audio.VirtualAudio",
        source_kind="ios15",
        set_exec=True,
        rules=(
            Arm64PatternRule(
                name="virtualaudio_avap_cfarray_nop",
                words=(0xA90557E9, 0x910143E0, 0x97F50E41),
                target_idx=2,
                replacement=0xD503201F,
                description="VirtualAudio avap CFArray early-release NOP (iOS 15.8.8 donor)",
            ),
            Arm64PatternRule(
                name="virtualaudio_avap_unk_unlock",
                words=(0x910443FF, 0xD65F03C0, 0xB00014A8, 0x9115A108, 0x08DFFD08, 0x36000DE8),
                target_idx=2,
                replacement=0xAA1503E0,
                extra_words=((1, 0x9403F57D), (2, 0x17FFFE54)),
                description="VirtualAudio avap unknown-profile unlock (iOS 15.8.8 donor)",
            ),
        ),
        notes="iOS 15.8.8 VirtualAudio.plugin donor binary; optional skip via YGR_SKIP_VIRTUALAUDIO_AVAP_PATCH=1.",
    ),
}


def _find_all_offsets(buf: bytes, needle: bytes) -> List[int]:
    offs: List[int] = []
    pos = 0
    while True:
        idx = buf.find(needle, pos)
        if idx < 0:
            break
        offs.append(idx)
        pos = idx + 1
    return offs


def _find_all_masked_offsets(buf: bytes, words: Sequence[int], masks: Sequence[int]) -> List[int]:
    n = len(words)
    if n == 0 or len(buf) < n * 4:
        return []
    # Anchor search on the first fully-exact word for fast scanning.
    anchor_idx = -1
    for i, m in enumerate(masks):
        if m == 0xFFFFFFFF:
            anchor_idx = i
            break
    if anchor_idx < 0:
        anchor_idx = 0
    offs: List[int] = []
    if masks[anchor_idx] == 0xFFFFFFFF:
        anchor_bytes = struct.pack("<I", words[anchor_idx])
        pos = 0
        while True:
            idx = buf.find(anchor_bytes, pos)
            if idx < 0:
                break
            base = idx - anchor_idx * 4
            if base >= 0 and (base & 3) == 0 and base + n * 4 <= len(buf):
                ok = True
                for k in range(n):
                    w = struct.unpack_from("<I", buf, base + k * 4)[0]
                    if (w & masks[k]) != (words[k] & masks[k]):
                        ok = False
                        break
                if ok:
                    offs.append(base)
            pos = idx + 1
        return offs
    for base in range(0, len(buf) - n * 4 + 1, 4):
        ok = True
        for k in range(n):
            w = struct.unpack_from("<I", buf, base + k * 4)[0]
            if (w & masks[k]) != (words[k] & masks[k]):
                ok = False
                break
        if ok:
            offs.append(base)
    return offs


def _cbz_to_uncond_b(cbz_word: int) -> int:
    imm19 = (cbz_word >> 5) & 0x7FFFF
    if imm19 & (1 << 18):
        imm19 -= 1 << 19
    return 0x14000000 | (imm19 & 0x03FFFFFF)


def verify_rule(buf: bytes, rule: Arm64PatternRule) -> RuleResult:
    if rule.required_bytes is not None and rule.required_bytes not in buf:
        return RuleResult(rule.name, "guard_mismatch", None, "required guard bytes missing")

    if rule.masks and len(rule.masks) == len(rule.words):
        hits = _find_all_masked_offsets(buf, rule.words, rule.masks)
    else:
        needle = struct.pack(f"<{len(rule.words)}I", *rule.words)
        hits = _find_all_offsets(buf, needle)
    if len(hits) == 1:
        off = hits[0] + rule.target_idx * 4
        return RuleResult(rule.name, "matched", off, rule.source_baseline)
    if len(hits) > 1:
        sample = ", ".join(hex(h + rule.target_idx * 4) for h in hits[:4])
        return RuleResult(rule.name, "ambiguous", hits[0] + rule.target_idx * 4, f"{len(hits)} hits: {sample}")

    patched = list(rule.words)
    patched_masks = list(rule.masks) if (rule.masks and len(rule.masks) == len(rule.words)) else [0xFFFFFFFF] * len(rule.words)
    if rule.dynamic_cbz_to_b:
        patched[rule.target_idx] = 0x14000000
        patched_masks[rule.target_idx] = 0xFC000000
    else:
        patched[rule.target_idx] = rule.replacement
        patched_masks[rule.target_idx] = 0xFFFFFFFF
    for rel_word, val in rule.extra_words:
        idx = rule.target_idx + rel_word
        if 0 <= idx < len(patched):
            patched[idx] = val
            patched_masks[idx] = 0xFFFFFFFF
    if any(m != 0xFFFFFFFF for m in patched_masks):
        done_hits = _find_all_masked_offsets(buf, patched, patched_masks)
    else:
        done_needle = struct.pack(f"<{len(patched)}I", *patched)
        done_hits = _find_all_offsets(buf, done_needle)
    if len(done_hits) == 1:
        return RuleResult(rule.name, "already_patched", done_hits[0] + rule.target_idx * 4, "already patched")

    return RuleResult(rule.name, "unmatched", None, f"no match for {rule.source_baseline}")


def apply_rule(buf: bytearray, rule: Arm64PatternRule) -> RuleResult:
    res = verify_rule(bytes(buf), rule)
    if res.status == "already_patched":
        return res
    if res.status != "matched" or res.offset is None:
        return res
    repl = rule.replacement
    if rule.dynamic_cbz_to_b:
        orig_w = struct.unpack_from("<I", buf, res.offset)[0]
        repl = _cbz_to_uncond_b(orig_w)
    struct.pack_into("<I", buf, res.offset, repl)
    for rel_word, val in rule.extra_words:
        struct.pack_into("<I", buf, res.offset + rel_word * 4, val)
    return RuleResult(rule.name, "matched", res.offset, "patched")


def _resolve_binary_path(
    target: BinaryTarget,
    root26_mount: Optional[Path],
    se2_dir: Optional[Path],
    ios15_dir: Optional[Path],
) -> Optional[Path]:
    base_map = {
        "root26": root26_mount,
        "se2": se2_dir,
        "ios15": ios15_dir,
    }
    base = base_map.get(target.source_kind)
    if base is None:
        return None
    p = base / target.rel_path
    return p if p.is_file() else None


def inspect_or_patch_target(
    target: BinaryTarget,
    path: Path,
    apply_changes: bool = False,
    out_path: Optional[Path] = None,
) -> Dict[str, object]:
    raw = path.read_bytes()
    sha_before = hashlib.sha256(raw).hexdigest()[:12]
    entry: Dict[str, object] = {
        "key": target.key,
        "path": str(path),
        "rel_path": target.rel_path,
        "bundle_id": target.bundle_id,
        "size": len(raw),
        "sha256_prefix": sha_before,
        "status": "ok",
        "rules": [],
        "strings": [],
        "notes": target.notes,
    }

    if target.key == "VirtualAudio" and os.environ.get("YGR_SKIP_VIRTUALAUDIO_AVAP_PATCH", "") == "1":
        entry["status"] = "skipped"
        entry["notes"] = "Skipped via YGR_SKIP_VIRTUALAUDIO_AVAP_PATCH=1"
        return entry

    buf = bytearray(raw)
    rule_results: List[RuleResult] = []
    any_unmatched = False
    for rule in target.rules:
        res = apply_rule(buf, rule) if apply_changes else verify_rule(bytes(buf), rule)
        rule_results.append(res)
        if res.status not in ("matched", "already_patched"):
            any_unmatched = True
        print(f"  [{res.status}] {target.key}:{rule.name} offset={hex(res.offset) if res.offset is not None else 'none'} ({res.detail})")

    string_results: List[Dict[str, object]] = []
    for old_b, new_b, label in target.string_replacements:
        cnt = bytes(buf).count(old_b)
        if cnt == 1:
            pos = bytes(buf).find(old_b)
            if apply_changes:
                if len(new_b) != len(old_b):
                    raise RuntimeError(f"String replacement length mismatch for {label}")
                buf[pos : pos + len(old_b)] = new_b
            string_results.append({"label": label, "status": "matched", "offset": hex(pos)})
            print(f"  [matched] {target.key}:{label} offset={hex(pos)}")
        elif bytes(buf).count(new_b) == 1:
            pos = bytes(buf).find(new_b)
            string_results.append({"label": label, "status": "already_patched", "offset": hex(pos)})
        else:
            any_unmatched = True
            string_results.append({"label": label, "status": "unmatched", "count": cnt})
            print(f"  [unmatched] {target.key}:{label} count={cnt}")

    if target.remove_entitlements:
        entry["entitlement_strip"] = list(target.remove_entitlements)

    entry["rules"] = [r.to_dict() for r in rule_results]
    entry["strings"] = string_results
    if any_unmatched:
        entry["status"] = "needs_reverification"

    if apply_changes and not any_unmatched:
        dest = out_path or path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if macho_lc is None:
            raise RuntimeError("macho_lc unavailable for resigning patched binary")
        with tempfile.TemporaryDirectory() as td:
            ent_file = os.path.join(td, f"{target.key}.ent")
            has_ent = False
            if target.keep_ent or target.remove_entitlements:
                has_ent = macho_lc.dump_entitlements(str(path), ent_file)
            if target.remove_entitlements and has_ent:
                import plistlib
                with open(ent_file, "rb") as ef:
                    pl = plistlib.load(ef)
                for key in target.remove_entitlements:
                    pl.pop(key, None)
                with open(ent_file, "wb") as ef:
                    plistlib.dump(pl, ef)
            src_mode = path.stat().st_mode & 0o7777
            dest.write_bytes(bytes(buf))
            macho_lc.strip_sig(str(dest))
            macho_lc.resign(str(dest), target.bundle_id, ent_file if has_ent else None)
            os.chmod(dest, 0o755 if (target.set_exec or (src_mode & 0o111) or not str(dest).endswith(".plist")) else (src_mode or 0o644))
        entry["status"] = "patched"
        entry["sha256_after"] = hashlib.sha256(dest.read_bytes()).hexdigest()[:12]
    elif apply_changes and any_unmatched:
        print(f"  [!] Refusing blind patch on {target.key}; unmatched patterns detected.")
    return entry


def run_audit(
    root26_mount: Optional[Path],
    se2_dir: Optional[Path],
    ios15_dir: Optional[Path],
    selected: Sequence[str],
    apply_changes: bool = False,
    out_dir: Optional[Path] = None,
) -> Dict[str, object]:
    report: Dict[str, object] = {
        "schema": 1,
        "build": "23H250",
        "mode": "apply" if apply_changes else "verify",
        "targets": {},
        "unmatched_targets": [],
        "optional_unmatched_targets": [],
        "missing_targets": [],
    }
    for key in selected:
        target = TARGETS[key]
        src = _resolve_binary_path(target, root26_mount, se2_dir, ios15_dir)
        if src is None:
            if not target.optional:
                report["missing_targets"].append(key)  # type: ignore[union-attr]
            report["targets"][key] = {  # type: ignore[index]
                "key": key,
                "rel_path": target.rel_path,
                "source_kind": target.source_kind,
                "optional": target.optional,
                "status": "missing",
            }
            print(f"  [missing] {key} ({target.rel_path})")
            continue
        dst_rel = target.out_rel_path or target.rel_path
        dst = (out_dir / dst_rel) if (apply_changes and out_dir is not None) else None
        res = inspect_or_patch_target(target, src, apply_changes=apply_changes, out_path=dst)
        res["optional"] = target.optional
        report["targets"][key] = res  # type: ignore[index]
        if res["status"] == "needs_reverification":
            if target.optional:
                report["optional_unmatched_targets"].append(key)  # type: ignore[union-attr]
            else:
                report["unmatched_targets"].append(key)  # type: ignore[union-attr]
    return report


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Pattern-based arm64 patchfinder verifier/applier for iOS 26.7.5 (23H250) A10 binaries."
    )
    ap.add_argument("--root26-mount", type=Path, default=None, help="Mounted iPadOS 26.7.5 root.dmg")
    ap.add_argument("--se2-dir", type=Path, default=None, help="Extracted SE 2 iOS 26.6.2 files directory")
    ap.add_argument("--ios15-dir", type=Path, default=None, help="Extracted iOS 15.8.8 files directory")
    ap.add_argument("--targets", nargs="*", default=list(TARGETS.keys()), choices=list(TARGETS.keys()))
    ap.add_argument("--apply", action="store_true", help="Apply verified patches (never blind-patches unmatched rules)")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output root directory when --apply is set")
    ap.add_argument("--strict", action="store_true", help="Exit non-zero if any target is unmatched or missing")
    ap.add_argument("--report", type=Path, default=None, help="Write JSON verification report to path")
    ap.add_argument("--list", action="store_true", help="List registered targets and exit")
    args = ap.parse_args(argv)

    if args.list:
        for key, tgt in TARGETS.items():
            print(f"{key}\t{tgt.source_kind}\t{tgt.rel_path}\t({len(tgt.rules)} rule(s))")
        return 0

    report = run_audit(
        root26_mount=args.root26_mount,
        se2_dir=args.se2_dir,
        ios15_dir=args.ios15_dir,
        selected=args.targets,
        apply_changes=args.apply,
        out_dir=args.out_dir,
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    missing = report["missing_targets"]
    unmatched = report["unmatched_targets"]
    if args.strict and (missing or unmatched):
        print(f"STRICT FAIL: missing={missing}, unmatched={unmatched}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
