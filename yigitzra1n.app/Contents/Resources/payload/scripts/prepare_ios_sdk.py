#!/usr/bin/env python3
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

STUB_REV = "v3"


def _patch_nsbundle_header_text(txt: str) -> str:
    """Strip NS_FORMAT_ARGUMENT(...) from localizedAttributedStringForKey: declarations.

    Older macOS 11 CLT clang rejects format_arg on NSAttributedString * return types with:
      NSBundle.h:91:143: error: function does not return NSString
    Removing the annotation inline preserves line numbers and all other declarations.
    """
    return re.sub(
        r"(-\s*\(\s*NSAttributedString\s*\*\s*\)\s*localizedAttributedStringForKey\s*:[^;]*?)\s*\bNS_FORMAT_ARGUMENT\s*\(\s*\d+\s*\)",
        r"\1",
        txt,
        flags=re.DOTALL,
    )


def _link_foundation_headers_patched(src_headers: Path, dst_headers: Path) -> None:
    ns_bundle = src_headers / "NSBundle.h"
    if not ns_bundle.is_file():
        os.symlink(src_headers, dst_headers)
        return
    orig_txt = ns_bundle.read_text(encoding="utf-8", errors="ignore")
    patched_txt = _patch_nsbundle_header_text(orig_txt)
    if patched_txt == orig_txt:
        os.symlink(src_headers, dst_headers)
        return
    dst_headers.mkdir(parents=True, exist_ok=True)
    for entry in src_headers.iterdir():
        if entry.name == "NSBundle.h":
            (dst_headers / "NSBundle.h").write_text(patched_txt, encoding="utf-8")
        else:
            os.symlink(entry, dst_headers / entry.name)

def find_real_iphoneos_sdk(root_dir: Path | None = None) -> str:
    if os.uname().sysname == "Darwin":
        candidates = [[]]
        for app in sorted(Path("/Applications").glob("Xcode*.app")):
            dev = app / "Contents/Developer"
            if dev.is_dir():
                candidates.append([f"DEVELOPER_DIR={dev}"])
        for env_prefix in candidates:
            cmd = (["env", *env_prefix] if env_prefix else []) + ["xcrun", "--sdk", "iphoneos", "--show-sdk-path"]
            r = subprocess.run(cmd, capture_output=True, text=True)
            p = r.stdout.strip()
            if r.returncode == 0 and p and Path(p).is_dir():
                return p
        return ""

    search_roots = []
    if root_dir is not None:
        search_roots.extend([root_dir / ".cache/sdks", root_dir / "tools/sdks"])
    search_roots.extend([
        Path("/opt/theos/sdks"),
        Path.home() / "theos/sdks",
        Path.home() / ".cache/yigitzra1n_port_src/sdks/sdks-master",
    ])
    for sr in search_roots:
        if not sr.is_dir():
            continue
        for cand in sorted(sr.glob("iPhoneOS15*.sdk"), reverse=True) + sorted(sr.glob("iPhoneOS*.sdk"), reverse=True):
            if (cand / "usr/include").is_dir() and (cand / "System/Library/Frameworks").is_dir():
                return str(cand.resolve())
    return ""


def download_theos_iphoneos_sdk(cache_dir: Path) -> str:
    sdk_root = cache_dir / "sdks"
    sdk_root.mkdir(parents=True, exist_ok=True)
    target = sdk_root / "iPhoneOS15.6.sdk"
    if target.is_dir() and (target / "usr/include").is_dir():
        return str(target.resolve())

    tar_url = os.environ.get(
        "THEOS_SDKS_TAR_URL",
        "https://github.com/theos/sdks/archive/refs/heads/master.tar.gz",
    )
    tmp_tar = cache_dir / "theos_sdks_master.tar.gz.part"
    try:
        subprocess.run(
            [
                "curl",
                "-fL",
                "-sS",
                "--connect-timeout",
                "25",
                "--max-time",
                "300",
                "--retry",
                "2",
                "--retry-delay",
                "2",
                "-o",
                str(tmp_tar),
                tar_url,
            ],
            check=True,
            timeout=960,
        )
    except subprocess.TimeoutExpired as exc:
        tmp_tar.unlink(missing_ok=True)
        raise RuntimeError(f"Timed out downloading Theos iPhoneOS15.6.sdk after {exc.timeout}s: {tar_url}") from exc
    except subprocess.CalledProcessError as exc:
        tmp_tar.unlink(missing_ok=True)
        raise RuntimeError(f"curl failed downloading Theos iPhoneOS15.6.sdk (exit {exc.returncode}): {tar_url}") from exc

    try:
        subprocess.run(
            [
                "tar", "-xzf", str(tmp_tar), "-C", str(sdk_root),
                "--strip-components=1", "--wildcards", "*/iPhoneOS15.6.sdk*",
            ],
            check=True,
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        tmp_tar.unlink(missing_ok=True)
        raise RuntimeError(f"Timed out extracting Theos iPhoneOS15.6.sdk after {exc.timeout}s") from exc
    except subprocess.CalledProcessError as exc:
        tmp_tar.unlink(missing_ok=True)
        raise RuntimeError(f"tar failed extracting Theos iPhoneOS15.6.sdk (exit {exc.returncode})") from exc
    tmp_tar.unlink(missing_ok=True)
    if target.is_dir() and (target / "usr/include").is_dir():
        return str(target.resolve())
    raise RuntimeError("Failed to download Theos iPhoneOS15.6.sdk")

def _add_ios_targets(match: re.Match) -> str:
    inner = match.group(1)
    if re.search(r"\barm64e?-macos\b", inner):
        add = []
        if not re.search(r"\barm64-ios\b", inner):
            add.append("arm64-ios")
        if not re.search(r"\barm64e-ios\b", inner):
            add.append("arm64e-ios")
        if add:
            inner = inner.rstrip()
            if inner and not inner.endswith(","):
                inner += ", "
            elif inner.endswith(","):
                inner += " "
            inner += ", ".join(add)
    return f"[{inner}]"

def patch_tbd(src: Path, dst: Path) -> None:
    txt = src.read_text(encoding="utf-8", errors="ignore")
    txt = re.sub(r"\[([^\]]*)\]", _add_ios_targets, txt, flags=re.DOTALL)
    txt = re.sub(r"(/System/Library/Frameworks/[^/]+\.framework)/Versions/[A-Za-z0-9_]+/", r"\1/", txt)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(txt, encoding="utf-8")

def write_ios_sdk_settings(out_sdk: Path) -> None:
    settings = {
        "CanonicalName": "iphoneos15.0",
        "DisplayName": "iOS 15.0",
        "MinimalDisplayName": "15.0",
        "Version": "15.0",
        "IsBaseSDK": "YES",
        "DefaultDeploymentTarget": "15.0",
        "MaximumDeploymentTarget": "15.0.99",
        "PropertyConditionFallbackNames": ["embedded"],
        "DefaultProperties": {
            "PLATFORM_NAME": "iphoneos",
            "IPHONEOS_DEPLOYMENT_TARGET": "15.0",
            "SUPPORTED_DEVICE_FAMILIES": "1,2",
        },
        "SupportedTargets": {
            "iphoneos": {
                "Archs": ["arm64e", "arm64"],
                "BuildVersionPlatformID": "2",
                "ClangRuntimeLibraryPlatformName": "ios",
                "DefaultDeploymentTarget": "15.0",
                "DeploymentTargetSettingName": "IPHONEOS_DEPLOYMENT_TARGET",
                "LLVMTargetTripleEnvironment": "",
                "LLVMTargetTripleSys": "ios",
                "LLVMTargetTripleVendor": "apple",
                "MaximumDeploymentTarget": "15.0.99",
                "MinimumDeploymentTarget": "15.0",
                "PlatformFamilyDisplayName": "iOS",
                "PlatformFamilyName": "iOS",
                "RecommendedDeploymentTarget": "15.0",
                "SystemPrefix": "",
                "ValidDeploymentTargets": ["15.0", "16.0", "17.0"],
            }
        },
    }
    (out_sdk / "SDKSettings.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

def build_clt_ios_stub_sdk(cache_dir: Path) -> str:
    clt_sdk_str = ""
    r = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip() and Path(r.stdout.strip()).is_dir():
        clt_sdk_str = r.stdout.strip()
    elif Path("/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk").is_dir():
        clt_sdk_str = "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk"
    if not clt_sdk_str:
        raise RuntimeError("Neither Xcode iPhoneOS SDK nor macOS CommandLineTools SDK was found. Run: xcode-select --install")

    clt_sdk = Path(clt_sdk_str).resolve()
    stamp_val = f"{clt_sdk}|{STUB_REV}"
    stamp_file = cache_dir / ".clt_src"
    out_sdk = cache_dir / "ios_stub_sdk"
    if (
        out_sdk.is_dir()
        and (out_sdk / "SDKSettings.json").is_file()
        and (out_sdk / "usr/lib/libSystem.B.tbd").is_file()
        and (out_sdk / "System/Library/Frameworks/Foundation.framework/Foundation.tbd").is_file()
        and stamp_file.is_file()
        and stamp_file.read_text(encoding="utf-8").strip() == stamp_val
    ):
        return str(out_sdk)

    if out_sdk.exists():
        shutil.rmtree(out_sdk)
    (out_sdk / "usr").mkdir(parents=True, exist_ok=True)
    os.symlink(clt_sdk / "usr/include", out_sdk / "usr/include")

    for sub in (Path("usr/lib"), Path("usr/lib/system")):
        sdir = clt_sdk / sub
        ddir = out_sdk / sub
        ddir.mkdir(parents=True, exist_ok=True)
        for item in sdir.iterdir():
            if item.name.endswith(".tbd") and item.is_file() and not item.is_symlink():
                patch_tbd(item, ddir / item.name)
        for item in sdir.iterdir():
            if item.is_symlink():
                tgt = os.readlink(item)
                if not (ddir / item.name).exists():
                    os.symlink(tgt, ddir / item.name)

    fw_src = clt_sdk / "System/Library/Frameworks"
    fw_dst = out_sdk / "System/Library/Frameworks"
    fw_dst.mkdir(parents=True, exist_ok=True)
    patch_fws = {
        "CFNetwork.framework",
        "CoreData.framework",
        "CoreFoundation.framework",
        "CoreGraphics.framework",
        "CoreServices.framework",
        "Foundation.framework",
        "IOKit.framework",
        "Security.framework",
        "SystemConfiguration.framework",
    }
    for item in fw_src.iterdir():
        if item.name in patch_fws:
            dfw = fw_dst / item.name
            dfw.mkdir(parents=True, exist_ok=True)
            for sub_name in ("Headers", "Frameworks"):
                sub_p = (item / sub_name).resolve()
                if sub_p.exists():
                    if item.name == "Foundation.framework" and sub_name == "Headers":
                        _link_foundation_headers_patched(sub_p, dfw / sub_name)
                    else:
                        os.symlink(sub_p, dfw / sub_name)
            fw_base = item.name.replace(".framework", "")
            tbd = (item / f"{fw_base}.tbd").resolve()
            if tbd.exists():
                patch_tbd(tbd, dfw / f"{fw_base}.tbd")
        else:
            os.symlink(item, fw_dst / item.name)

    write_ios_sdk_settings(out_sdk)
    cache_dir.mkdir(parents=True, exist_ok=True)
    stamp_file.write_text(stamp_val, encoding="utf-8")
    return str(out_sdk)

def _ensure_linux_iokit_headers(sdk_path: str) -> None:
    if os.uname().sysname == "Darwin" or not sdk_path:
        return
    sdk = Path(sdk_path)
    target = sdk / "usr/include/IOKit/IOReturn.h"
    if target.is_file():
        return
    if (sdk / "System/Library/Frameworks/IOKit.framework/Headers/IOReturn.h").is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "#ifndef _IOKIT_IORETURN_H\n"
        "#define _IOKIT_IORETURN_H\n"
        "#include <mach/error.h>\n"
        "typedef kern_return_t IOReturn;\n"
        "#ifndef sys_iokit\n"
        "#define sys_iokit err_system(0x38)\n"
        "#endif\n"
        "#define sub_iokit_common err_sub(0)\n"
        "#define iokit_common_err(ret) (sys_iokit|sub_iokit_common|(ret))\n"
        "#define kIOReturnSuccess KERN_SUCCESS\n"
        "#define kIOReturnError iokit_common_err(0x2bc)\n"
        "#define kIOReturnNoMemory iokit_common_err(0x2bd)\n"
        "#define kIOReturnBadArgument iokit_common_err(0x2c2)\n"
        "#define kIOReturnNotFound iokit_common_err(0x2f0)\n"
        "#endif\n",
        encoding="utf-8",
    )

def resolve_ios_sdk(root_dir: Path) -> str:
    if os.environ.get("YIGITZRA1N_FORCE_CLT_SDK") != "1":
        real = find_real_iphoneos_sdk(root_dir)
        if real:
            _ensure_linux_iokit_headers(real)
            return real
    if os.uname().sysname != "Darwin":
        sdk = download_theos_iphoneos_sdk(root_dir / ".cache")
        _ensure_linux_iokit_headers(sdk)
        return sdk
    return build_clt_ios_stub_sdk(root_dir / ".cache")

def main() -> None:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    print(resolve_ios_sdk(root))

if __name__ == "__main__":
    main()
