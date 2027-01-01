#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import os
import plistlib
import sys
import zipfile


def _describe_path(path: Path) -> str:
    parts = [str(path)]
    if path.is_symlink():
        try:
            parts.append(f"symlink -> {os.readlink(path)}")
        except OSError:
            parts.append("symlink -> <unreadable>")
    try:
        st = path.stat()
        sz = st.st_size
        if sz >= 1024 * 1024:
            parts.append(f"size={sz} B ({sz / (1024 * 1024):.1f} MiB)")
        else:
            parts.append(f"size={sz} B")
    except OSError as exc:
        parts.append(f"stat_err={exc}")
    return " | ".join(parts)


def main() -> int:
    args = sys.argv[1:]
    expect_ver = None
    expect_build = None
    expect_prod = None
    pos = []
    i = 0
    while i < len(args):
        if args[i] == "--expect-version" and i + 1 < len(args):
            expect_ver = args[i + 1]
            i += 2
        elif args[i] == "--expect-build" and i + 1 < len(args):
            expect_build = args[i + 1]
            i += 2
        elif args[i] == "--expect-product" and i + 1 < len(args):
            expect_prod = args[i + 1]
            i += 2
        else:
            pos.append(args[i])
            i += 1

    if not pos:
        print("[ERROR] Missing IPSW path argument.", file=sys.stderr)
        return 2

    path = Path(pos[0])
    label = pos[1] if len(pos) > 1 else "IPSW"

    if not path.is_file():
        if path.is_symlink():
            print(
                f"[ERROR] {label} is a broken symlink (target missing): {_describe_path(path)}",
                file=sys.stderr,
            )
        else:
            print(f"[ERROR] {label} not found: {path}", file=sys.stderr)
        return 20

    try:
        with path.open("rb") as f:
            magic = f.read(8)
    except OSError as exc:
        print(f"[ERROR] Cannot read {label} ({_describe_path(path)}): {exc}", file=sys.stderr)
        return 20

    if magic.startswith(b"book\x00\x00\x00\x00"):
        print(
            f"[ERROR] {label} is a macOS Finder Alias, not the actual .ipsw file: {_describe_path(path)}",
            file=sys.stderr,
        )
        print(
            "        Copy or move the real .ipsw file into ipsw/ (or pass --ipsw-dir).",
            file=sys.stderr,
        )
        return 21

    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            if not names:
                raise zipfile.BadZipFile("ZIP archive has 0 entries")
            if expect_ver or expect_build or expect_prod:
                bm_name = "BuildManifest.plist" if "BuildManifest.plist" in names else next(
                    (n for n in names if n.endswith("/BuildManifest.plist") or n.endswith("AssetData/boot/BuildManifest.plist")),
                    None,
                )
                if not bm_name:
                    print(
                        f"[ERROR] {label} is missing BuildManifest.plist: {_describe_path(path)}",
                        file=sys.stderr,
                    )
                    return 23
                bm = plistlib.loads(zf.read(bm_name))
                got_ver = str(bm.get("ProductVersion", ""))
                got_build = str(bm.get("ProductBuildVersion", ""))
                got_prods = [str(p) for p in (bm.get("SupportedProductTypes") or [])]
                if expect_ver and got_ver != expect_ver:
                    print(
                        f"[ERROR] {label} version mismatch: expected {expect_ver}, got {got_ver or '<missing>'} ({_describe_path(path)})",
                        file=sys.stderr,
                    )
                    return 24
                if expect_build and got_build != expect_build:
                    print(
                        f"[ERROR] {label} build mismatch: expected {expect_build}, got {got_build or '<missing>'} ({_describe_path(path)})",
                        file=sys.stderr,
                    )
                    return 24
                if expect_prod and expect_prod not in got_prods:
                    print(
                        f"[ERROR] {label} product mismatch: expected {expect_prod}, got {got_prods} ({_describe_path(path)})",
                        file=sys.stderr,
                    )
                    return 24
    except (zipfile.BadZipFile, OSError, plistlib.InvalidFileException) as exc:
        magic_hex = magic.hex() if magic else "<empty>"
        print(
            f"[ERROR] {label} is corrupted or not a valid ZIP archive: {_describe_path(path)}",
            file=sys.stderr,
        )
        print(
            f"        Detail: {exc} (magic={magic_hex})",
            file=sys.stderr,
        )
        return 22

    return 0

if __name__ == "__main__":
    raise SystemExit(main())
