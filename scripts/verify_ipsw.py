#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import os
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
    if len(sys.argv) < 2:
        print("[ERROR] Missing IPSW path argument.", file=sys.stderr)
        return 2

    path = Path(sys.argv[1])
    label = sys.argv[2] if len(sys.argv) > 2 else "IPSW"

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
            if not zf.infolist():
                raise zipfile.BadZipFile("ZIP archive has 0 entries")
    except (zipfile.BadZipFile, OSError) as exc:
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
