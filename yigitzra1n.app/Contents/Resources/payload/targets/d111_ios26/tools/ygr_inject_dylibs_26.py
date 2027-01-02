#!/usr/bin/env python3
"""Build and wire A10 iOS 26.7.5 (23H250) audio/haptics, sensors, compass, camera & tips dylibs.

Compiles the five dylibs from targets/d111_ios26/src/dylibs/ into
targets/d111_ios26/compiled/ without -undefined dynamic_lookup (linking
directly against IOKit and libMobileGestalt from the iPhoneOS SDK), signs them
adhoc, and can inject them as weak LC_LOAD_DYLIB entries into target Mach-O
binaries while preserving exact entitlements and verifying arm64 cleanliness.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
TARGET_DIR = TOOLS_DIR.parent
REPO_ROOT = TARGET_DIR.parents[1]
SRC_DYLIBS = TARGET_DIR / "src" / "dylibs"
COMPILED_DIR = TARGET_DIR / "compiled"
IOS18_TOOLS = REPO_ROOT / "targets" / "d111_ios18" / "tools"

if str(IOS18_TOOLS) not in sys.path:
    sys.path.insert(0, str(IOS18_TOOLS))

import macho_lc  # type: ignore


DYLIB_SPECS: Tuple[Dict[str, object], ...] = (
    {
        "name": "libygr_audiofix.dylib",
        "src": "libygr_audiofix_26.c",
        "ident": "com.yigitzra1n.libygr_audiofix",
        "flags": ["-Wl,-not_for_dyld_shared_cache,-no_warn_inits"],
        "target_rel": "usr/libexec/audiomxd",
        "target_ident": "com.apple.audiomxd",
    },
    {
        "name": "libygr_sensors.dylib",
        "src": "libygr_sensors_26.c",
        "ident": "com.yigitzra1n.libygr_sensors",
        "flags": [
            "-framework", "CoreFoundation",
            "-framework", "IOKit",
            "-lMobileGestalt",
            "-Wl,-not_for_dyld_shared_cache,-no_warn_inits",
        ],
        "target_rel": "usr/libexec/locationd",
        "target_ident": "com.apple.locationd",
    },
    {
        "name": "libygr_motion_ar.dylib",
        "src": "libygr_motion_ar_26.c",
        "ident": "com.yigitzra1n.libygr_motion_ar",
        "flags": [
            "-framework", "IOKit",
            "-lobjc",
            "-Wl,-not_for_dyld_shared_cache,-no_warn_inits",
        ],
        "target_rel": "Applications/Compass.app/Compass",
        "target_ident": "com.apple.compass",
        "extra_targets": (
            ("Applications/Measure.app/Measure", "com.apple.measure"),
        ),
    },
    {
        "name": "libygr_camera.dylib",
        "src": "libygr_camera_26.c",
        "ident": "com.yigitzra1n.libygr_camera",
        "flags": ["-Wl,-no_warn_inits"],
        "target_rel": "Applications/Camera.app/Camera",
        "target_ident": "com.apple.camera",
    },
    {
        "name": "libygr_tipsmodel.dylib",
        "src": "libygr_tipsmodel_26.m",
        "ident": "com.yigitzra1n.libygr_tipsmodel",
        "flags": ["-fobjc-arc", "-framework", "Foundation", "-Wl,-no_warn_inits"],
        "target_rel": "usr/libexec/tipsd",
        "target_ident": "com.apple.tipsd",
    },
    {
        "name": "libygr_cellular.dylib",
        "src": "libygr_cellular_26.c",
        "ident": "com.yigitzra1n.libygr_cellular",
        "flags": ["-Wl,-not_for_dyld_shared_cache,-no_warn_inits"],
        "target_rel": "System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter",
        "target_ident": "com.apple.coretelephony",
    },
)


def _find_ios_sdk_and_clang() -> Tuple[Path, Path]:
    dev_dir = Path("/Applications/Xcode.app/Contents/Developer")
    clang = dev_dir / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
    sdk_root = dev_dir / "Platforms/iPhoneOS.platform/Developer/SDKs"
    sdks = sorted(sdk_root.glob("iPhoneOS*.sdk"))
    if not clang.is_file() or not sdks:
        raise RuntimeError(f"iPhoneOS SDK or clang not found under {dev_dir}")
    return sdks[-1], clang


def compile_all(out_dir: Path = COMPILED_DIR, min_ios: str = "15.0") -> List[Path]:
    sdk, clang = _find_ios_sdk_and_clang()
    out_dir.mkdir(parents=True, exist_ok=True)
    built: List[Path] = []
    for spec in DYLIB_SPECS:
        name = str(spec["name"])
        src = SRC_DYLIBS / str(spec["src"])
        ident = str(spec["ident"])
        flags = list(spec["flags"])  # type: ignore[arg-type]
        dst = out_dir / name
        cmd = [
            str(clang),
            "-isysroot", str(sdk),
            "-target", f"arm64-apple-ios{min_ios}",
            "-O2", "-Wall", "-Wextra", "-dynamiclib",
            *flags,
            "-install_name", f"/usr/lib/{name}",
            str(src),
            "-o", str(dst),
        ]
        subprocess.run(cmd, check=True)
        subprocess.run(
            ["codesign", "-f", "-s", "-", "-i", ident, "--pagesize", "4096", str(dst)],
            check=True,
            capture_output=True,
        )
        os.chmod(dst, 0o755)
        nm_out = subprocess.check_output(["nm", "-m", str(dst)], text=True)
        if "dynamically looked up" in nm_out:
            raise RuntimeError(f"{name} still has dynamic_lookup undefined symbols")
        subprocess.run(["codesign", "--verify", "--strict", str(dst)], check=True)
        built.append(dst)
    verify_script = TOOLS_DIR / "verify_arm64_clean.py"
    subprocess.run([sys.executable, str(verify_script), *[str(p) for p in built]], check=True)
    return built


def _ent_keys(path: Path) -> List[str]:
    if not path.is_file() or path.stat().st_size == 0:
        return []
    with open(path, "rb") as fh:
        data = plistlib.load(fh)
    return sorted(data.keys()) if isinstance(data, dict) else []


def _has_weak_dylib(bin_path: Path, dylib_install_path: str) -> bool:
    """Return True iff bin_path carries LC_LOAD_WEAK_DYLIB for dylib_install_path."""
    import struct

    buf = bin_path.read_bytes()
    if len(buf) < 32:
        return False
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<8I", buf, 0)
    if magic != 0xFEEDFACF:
        return False
    off = 32
    for _ in range(ncmds):
        if off + 8 > len(buf):
            break
        cmd, cmdsize = struct.unpack_from("<2I", buf, off)
        if cmd == 0x80000018 and off + 12 <= len(buf) and off + cmdsize <= len(buf):
            name_off = struct.unpack_from("<I", buf, off + 8)[0]
            cur = buf[off + name_off : off + cmdsize].split(b"\x00", 1)[0].decode("latin1")
            if cur == dylib_install_path:
                return True
        off += cmdsize
    return False


def inject_target(src_bin: Path, dst_bin: Path, dylib_install_path: str, ident: str) -> Dict[str, object]:
    with tempfile.TemporaryDirectory() as td:
        ent_before = Path(td) / "before.ent.plist"
        ent_after = Path(td) / "after.ent.plist"
        has_ent = macho_lc.dump_entitlements(str(src_bin), str(ent_before))
        keys_before = _ent_keys(ent_before) if has_ent else []
        dst_bin.parent.mkdir(parents=True, exist_ok=True)
        if src_bin.resolve() != dst_bin.resolve():
            shutil.copy2(src_bin, dst_bin)
        macho_lc.add_weak_dylib(str(dst_bin), dylib_install_path)
        macho_lc.resign(str(dst_bin), ident, str(ent_before) if has_ent else None)
        has_after = macho_lc.dump_entitlements(str(dst_bin), str(ent_after))
        keys_after = _ent_keys(ent_after) if has_after else []
        if keys_before != keys_after:
            raise RuntimeError(
                f"Entitlement mismatch for {dst_bin}: {len(keys_before)} -> {len(keys_after)}"
            )
        if shutil.which("otool"):
            otool_out = subprocess.check_output(["otool", "-L", str(dst_bin)], text=True)
            hits = [ln for ln in otool_out.splitlines() if dylib_install_path in ln]
            if not hits or "weak" not in hits[0]:
                raise RuntimeError(f"Weak LC_LOAD_DYLIB missing for {dylib_install_path} in {dst_bin}")
        elif not _has_weak_dylib(dst_bin, dylib_install_path):
            raise RuntimeError(f"Weak LC_LOAD_DYLIB missing for {dylib_install_path} in {dst_bin}")
        if shutil.which("codesign"):
            subprocess.run(["codesign", "--verify", "--strict", str(dst_bin)], check=True)
        os.chmod(dst_bin, 0o755)
        return {
            "binary": str(dst_bin),
            "dylib": dylib_install_path,
            "ident": ident,
            "entitlement_count": len(keys_after),
        }


def inject_overlay_targets(
    stage_dir: Path,
    compiled_dir: Optional[Path] = None,
    root26_mount: Optional[Path] = None,
) -> List[Dict[str, object]]:
    """Inject available compiled weak dylibs into overlay apps and daemons.

    - Always targets direct `Applications/Camera.app/Camera` and
      `Applications/Compass.app/Compass` when staged.
    - For daemons (`audiomxd`, `locationd`, `tipsd`), stages them from
      `root26_mount` if absent in `stage_dir` and retargets arm64e -> arm64
      before injecting and verifying cleanliness.
    """
    dylib_root = compiled_dir if compiled_dir is not None else COMPILED_DIR
    results: List[Dict[str, object]] = []
    retarget_mod = None
    for spec in DYLIB_SPECS:
        name = str(spec["name"])
        if not (dylib_root / name).is_file():
            continue
        target_pairs: List[Tuple[str, str]] = [
            (str(spec["target_rel"]), str(spec["target_ident"])),
        ]
        for extra_rel, extra_ident in spec.get("extra_targets", ()):  # type: ignore[union-attr]
            target_pairs.append((str(extra_rel), str(extra_ident)))
        for target_rel, target_ident in target_pairs:
            target = stage_dir / target_rel
            copied_from_root = False
            if not target.is_file():
                if (
                    not target_rel.startswith("Applications/")
                    and root26_mount is not None
                    and (root26_mount / target_rel).is_file()
                ):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(root26_mount / target_rel, target)
                    os.chmod(target, 0o755)
                    copied_from_root = True
                else:
                    continue
            if copied_from_root:
                if retarget_mod is None:
                    if str(TOOLS_DIR) not in sys.path:
                        sys.path.insert(0, str(TOOLS_DIR))
                    import ygr_arm64_retarget_26 as _ret26  # type: ignore

                    retarget_mod = _ret26
                retarget_mod.retarget_binary(str(target), target_ident, None)
            results.append(inject_target(target, target, f"/usr/lib/{name}", target_ident))
    if results:
        verify_script = TOOLS_DIR / "verify_arm64_clean.py"
        if verify_script.is_file():
            subprocess.run(
                [sys.executable, str(verify_script), *[str(r["binary"]) for r in results]],
                check=True,
            )
    return results


def inject_into_root(root_dir: Path) -> List[Dict[str, object]]:
    return inject_overlay_targets(stage_dir=root_dir, compiled_dir=COMPILED_DIR, root26_mount=None)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=COMPILED_DIR)
    ap.add_argument("--min-ios", default="15.0")
    ap.add_argument("--inject-root", type=Path, default=None, help="Inject into target binaries under this root")
    ap.add_argument("--skip-compile", action="store_true")
    args = ap.parse_args(argv)

    if not args.skip_compile:
        built = compile_all(out_dir=args.out_dir, min_ios=args.min_ios)
        print(f"[+] Built & verified {len(built)} dylibs -> {args.out_dir}")
    if args.inject_root is not None:
        res = inject_into_root(args.inject_root)
        for item in res:
            print(f"[+] Injected {item['dylib']} -> {item['binary']} (ents={item['entitlement_count']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
