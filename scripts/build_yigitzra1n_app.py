#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    c = chunk_type + data
    return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

def write_rgba_png(path: Path, width: int, height: int, rgba: bytes) -> None:
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride : (y + 1) * stride])
    png = b"\x89PNG\r\n\x1a\n"
    png += png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += png_chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)

def decode_bootlogo(header_path: Path) -> tuple[int, int, bytes]:
    txt = header_path.read_text(encoding="utf-8")
    w = int(re.search(r"#define BOOTLOGO_W\s+(\d+)", txt).group(1))
    h = int(re.search(r"#define BOOTLOGO_H\s+(\d+)", txt).group(1))
    vals = [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]{2}", txt.split("g_bootlogo_rle")[1])]
    pix = bytearray()
    i = 0
    while i + 1 < len(vals):
        pix.extend([vals[i + 1]] * vals[i])
        i += 2
    if len(pix) != w * h:
        raise RuntimeError(f"Decoded bootlogo size mismatch: {len(pix)} != {w * h}")
    return w, h, bytes(pix)

def generate_logo_and_icons(header_path: Path, app_dir: Path) -> None:
    w, h, gray = decode_bootlogo(header_path)

    logo_rgba = bytearray(w * h * 4)
    for idx, a in enumerate(gray):
        o = idx * 4
        logo_rgba[o] = 255
        logo_rgba[o + 1] = 255
        logo_rgba[o + 2] = 255
        logo_rgba[o + 3] = a
    write_rgba_png(app_dir / "yigitzra1n_logo.png", w, h, bytes(logo_rgba))

    col_has = [any(gray[y * w + x] > 40 for y in range(h)) for x in range(w)]
    x0 = next(x for x in range(w) if col_has[x])
    x1 = x0
    while x1 < w and col_has[x1]:
        x1 += 1
    gw = max(1, x1 - x0)
    y_has = [any(gray[y * w + x] > 40 for x in range(x0, x1)) for y in range(h)]
    y0 = next(y for y in range(h) if y_has[y])
    y1 = h - 1
    while y1 > y0 and not y_has[y1]:
        y1 -= 1
    gh = max(1, y1 - y0 + 1)

    for fname, sz in (
        ("AppIcon60x60@2x.png", 120),
        ("AppIcon60x60@3x.png", 180),
        ("AppIcon76x76@2x.png", 152),
        ("AppIcon1024x1024.png", 1024),
    ):
        pad = int(sz * 0.20)
        avail = sz - 2 * pad
        scale = min(avail / gw, avail / gh)
        dw = max(1, int(round(gw * scale)))
        dh = max(1, int(round(gh * scale)))
        ox = (sz - dw) // 2
        oy = (sz - dh) // 2

        canvas = bytearray(sz * sz * 4)
        for p in range(0, sz * sz * 4, 4):
            canvas[p] = 10
            canvas[p + 1] = 10
            canvas[p + 2] = 12
            canvas[p + 3] = 255

        for dy in range(dh):
            sy_f = y0 + (dy + 0.5) / scale - 0.5
            sy0 = max(y0, min(y1, int(sy_f)))
            sy1 = max(y0, min(y1, sy0 + 1))
            fy = max(0.0, min(1.0, sy_f - sy0))
            for dx in range(dw):
                sx_f = x0 + (dx + 0.5) / scale - 0.5
                sx0 = max(x0, min(x1 - 1, int(sx_f)))
                sx1 = max(x0, min(x1 - 1, sx0 + 1))
                fx = max(0.0, min(1.0, sx_f - sx0))
                v00 = gray[sy0 * w + sx0]
                v10 = gray[sy0 * w + sx1]
                v01 = gray[sy1 * w + sx0]
                v11 = gray[sy1 * w + sx1]
                a = ((v00 * (1 - fx) + v10 * fx) * (1 - fy) + (v01 * (1 - fx) + v11 * fx) * fy) / 255.0
                o = ((oy + dy) * sz + (ox + dx)) * 4
                canvas[o] = int(round(10 * (1 - a) + 255 * a))
                canvas[o + 1] = int(round(10 * (1 - a) + 255 * a))
                canvas[o + 2] = int(round(12 * (1 - a) + 255 * a))
                canvas[o + 3] = 255

        write_rgba_png(app_dir / fname, sz, sz, bytes(canvas))

def find_xcode_toolchain() -> tuple[Path, Path, Path]:
    candidates = []
    for app in sorted(Path("/Applications").glob("Xcode*.app")):
        dev = app / "Contents/Developer"
        sdk = dev / "Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk"
        swiftc = dev / "Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc"
        clang = dev / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
        if sdk.is_dir() and swiftc.is_file() and clang.is_file():
            candidates.append((sdk, swiftc, clang))
    if not candidates:
        raise RuntimeError("Full Xcode iPhoneOS SDK is required to compile yigitzra1n.app")
    return candidates[0]

def write_info_plist(app_dir: Path, version: str) -> None:
    info = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "yigitzra1n",
        "CFBundleExecutable": "yigitzra1n",
        "CFBundleIdentifier": "com.yigitzra1n.app",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "yigitzra1n",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": "1",
        "Yigitzra1nBuildEpoch": int(time.time()),
        "LSRequiresIPhoneOS": True,
        "MinimumOSVersion": "16.0",
        "DTPlatformName": "iphoneos",
        "DTPlatformVersion": "26.0",
        "DTSDKName": "iphoneos26.0",
        "DTSDKBuild": "23H250",
        "UIDeviceFamily": [1, 2],
        "UIRequiredDeviceCapabilities": ["arm64"],
        "UIUserInterfaceStyle": "Dark",
        "UIStatusBarStyle": "UIStatusBarStyleLightContent",
        "UILaunchScreen": {
            "UIColorName": "",
            "UIImageName": "",
        },
        "UISupportedInterfaceOrientations": [
            "UIInterfaceOrientationPortrait",
        ],
        "CFBundleIcons": {
            "CFBundlePrimaryIcon": {
                "CFBundleIconFiles": [
                    "AppIcon60x60",
                    "AppIcon76x76",
                ],
                "UIPrerenderedIcon": True,
            }
        },
        "UIFileSharingEnabled": True,
        "LSSupportsOpeningDocumentsInPlace": True,
        "LSApplicationQueriesSchemes": ["sileo"],
        "NSAppTransportSecurity": {
            "NSAllowsArbitraryLoads": False,
        },
    }
    with (app_dir / "Info.plist").open("wb") as f:
        plistlib.dump(info, f, fmt=plistlib.FMT_XML)
    (app_dir / "PkgInfo").write_bytes(b"APPL????")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--out-app", default="")
    ap.add_argument("--zip-out", default="")
    ap.add_argument("--version", default="")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    version = args.version.strip()
    if not version:
        vf = root / "VERSION"
        version = vf.read_text(encoding="utf-8").strip() if vf.is_file() else "5.4.6"
    src_dir = root / "src/yigitzra1n_app"
    ent_path = root / "entitlements/yigitzra1n_app.entitlements.plist"
    app_dir = Path(args.out_app) if args.out_app else (root / "build/yigitzra1n.app")

    sdk, swiftc, clang = find_xcode_toolchain()
    print(f"[*] Using iPhoneOS SDK: {sdk}")
    build_env = os.environ.copy()
    build_env.pop("SDKROOT", None)

    with tempfile.TemporaryDirectory(prefix="yigitzra1n_app_build_") as td:
        stage_app = Path(td) / "yigitzra1n.app"
        stage_app.mkdir(parents=True, exist_ok=True)

        print("[1/5] Generating logo and AppIcon assets from src/bootlogo_data.h...")
        generate_logo_and_icons(root / "src/bootlogo_data.h", stage_app)
        write_info_plist(stage_app, version)

        print("[2/5] Compiling yigitzra1n-helper (Objective-C + zlib)...")
        helper_bin = stage_app / "yigitzra1n-helper"
        subprocess.run(
            [
                str(clang),
                "-isysroot", str(sdk),
                "-target", "arm64-apple-ios16.0",
                "-std=gnu23",
                "-fobjc-arc",
                "-O2",
                "-Wall",
                "-Wextra",
                "-framework", "Foundation",
                "-lz",
                str(src_dir / "yigitzra1n_helper.m"),
                "-o", str(helper_bin),
            ],
            check=True,
            env=build_env,
        )
        os.chmod(helper_bin, 0o755)

        print("[3/5] Compiling yigitzra1n SwiftUI app (arm64-apple-ios16.0)...")
        swift_files = sorted(str(p) for p in src_dir.glob("*.swift"))
        app_bin = stage_app / "yigitzra1n"
        subprocess.run(
            [
                str(swiftc),
                "-sdk", str(sdk),
                "-target", "arm64-apple-ios16.0",
                "-swift-version", "5",
                "-O",
                "-parse-as-library",
                "-framework", "SwiftUI",
                "-framework", "UIKit",
                "-framework", "Foundation",
                "-framework", "UniformTypeIdentifiers",
                "-framework", "UserNotifications",
                "-framework", "PhotosUI",
                "-framework", "Security",
                *swift_files,
                "-o", str(app_bin),
            ],
            check=True,
            env=build_env,
        )
        # Stamp LC_BUILD_VERSION sdk=26.0 so iOS 26 UIKit enables native Liquid Glass TabView/UINavigationBar.
        vtool = Path(clang).parent / "vtool"
        if not vtool.is_file():
            vtool = Path("/usr/bin/vtool")
        if vtool.is_file():
            subprocess.run(
                [str(vtool), "-set-build-version", "ios", "16.0", "26.0", "-replace", "-output", str(app_bin), str(app_bin)],
                check=True,
                env=build_env,
            )
        os.chmod(app_bin, 0o755)

        print("[4/5] Building libyigitzra1n_sb.dylib (/usr/lib/libyigitzra1n_sb.dylib)...")
        sb_stage = Path(td) / "libyigitzra1n_sb.dylib"
        subprocess.run(
            [
                str(clang),
                "-isysroot", str(sdk),
                "-target", "arm64-apple-ios16.0",
                "-dynamiclib",
                "-fobjc-arc",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Wl,-no_warn_inits",
                "-install_name", "/usr/lib/libyigitzra1n_sb.dylib",
                "-framework", "Foundation",
                str(root / "src/libyigitzra1n_sb.m"),
                "-o", str(sb_stage),
            ],
            check=True,
            env=build_env,
        )
        subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(sb_stage)], check=True)
        sb_dst = root / "build/bin/libyigitzra1n_sb.dylib"
        sb_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sb_stage, sb_dst)

        embedded_sb = stage_app / "libyigitzra1n_sb.dylib"
        shutil.copy2(sb_stage, embedded_sb)
        os.chmod(embedded_sb, 0o755)

        cc_stage = stage_app / "libygr_ccfix.dylib"
        subprocess.run([
            str(clang), "-isysroot", str(sdk), "-target", "arm64-apple-ios16.0",
            "-dynamiclib", "-O2", "-Wall", "-Wextra", "-Werror",
            "-install_name", "/usr/lib/libygr_ccfix.dylib", "-framework", "CoreGraphics", "-lobjc",
            str(root / "targets/d111_ios26/src/dylibs/libygr_ccfix_26.c"), "-o", str(cc_stage),
        ], check=True, env=build_env)
        subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(cc_stage)], check=True)
        for compiled in (root / "build/d111_ios26/compiled", root / "targets/d111_ios26/compiled"):
            compiled.mkdir(parents=True, exist_ok=True)
            for dylib in (cc_stage, embedded_sb):
                shutil.copy2(dylib, compiled / dylib.name)

        subprocess.run(["xattr", "-cr", str(stage_app)], check=False)
        subprocess.run(
            ["codesign", "-f", "-s", "-", "--pagesize", "4096", "--generate-entitlement-der", "--entitlements", str(ent_path), str(helper_bin)],
            check=True,
        )
        subprocess.run(
            ["codesign", "-f", "-s", "-", "--pagesize", "4096", "--generate-entitlement-der", "--entitlements", str(ent_path), str(stage_app)],
            check=True,
        )

        if args.zip_out:
            zp = Path(args.zip_out)
            zp.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for item in sorted(stage_app.rglob("*")):
                    if item.is_file():
                        rel = Path("yigitzra1n.app") / item.relative_to(stage_app)
                        zf.write(item, str(rel))
            print(f"[+] Packaged self-update archive: {zp} ({zp.stat().st_size} B)")

        if app_dir.exists():
            shutil.rmtree(app_dir)
        shutil.copytree(stage_app, app_dir)

        print("[5/5] Rebuilding ios16_sshd_launcher (gmr daemon v7 with yigitzra1n-helper trust & boot-reapply)...")
        launcher_stage = Path(td) / "ios16_sshd_launcher"
        subprocess.run(
            [
                str(clang),
                "-isysroot", str(sdk),
                "-target", "arm64-apple-ios15.0",
                "-O2",
                "-Wall",
                "-Wextra",
                str(root / "src/ios16_sshd_launcher.c"),
                "-o", str(launcher_stage),
            ],
            check=True,
            env=build_env,
        )
        subprocess.run(
            ["codesign", "-f", "-s", "-", "--pagesize", "4096", "--generate-entitlement-der", "--entitlements", str(root / "entitlements/sshd_launcher.entitlements.plist"), str(launcher_stage)],
            check=True,
        )
        launcher_bin = root / "build/bin/ios16_sshd_launcher"
        shutil.copy2(launcher_stage, launcher_bin)

    print(f"[+] Built yigitzra1n.app -> {app_dir}")

if __name__ == "__main__":
    main()
