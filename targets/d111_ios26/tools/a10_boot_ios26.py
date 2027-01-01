#!/usr/bin/env python3
"""yigitzra1n iOS 26.7.5 (23H250) A10 tethered boot bundle helper.

Uses the verified iOS 26.7.5 kernelcache, DeviceTree, tvOS 26.6.1 AVE26.im4p,
T8011->T8010 sepOS, and patched LLB from build/d111_ios26/deps/built/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
BUILD_DIR = REPO_ROOT / "build" / "d111_ios26"
BUILT_DIR = BUILD_DIR / "deps" / "built"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_boot_manifest(board: str, out_dir: Path) -> Path:
    board = board.lower()
    if board not in ("d111ap", "d101ap", "d11ap", "d10ap"):
        raise ValueError(f"Unsupported board: {board}")
    is_qc = board in ("d11ap", "d10ap")
    family = "d10" if board in ("d101ap", "d10ap") else "d11"
    kc_name = "kernelcache_d11_qc_26.7.5.im4p" if is_qc else "kernelcache_d111_26.7.5.im4p"
    items = {
        "kernelcache": BUILT_DIR / kc_name,
        "devicetree": BUILT_DIR / f"devicetree.{board}.im4p",
        "ave": BUILT_DIR / "AVE26.im4p",
        "sep": BUILT_DIR / "sep_d111_ios26.im4p",
        "llb": BUILT_DIR / f"llb_{family}.bin",
    }
    missing = [k for k, p in items.items() if not p.is_file() or p.stat().st_size == 0]
    if missing:
        raise FileNotFoundError(f"Missing built boot components for {board}: {missing}")

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"board": board, "ios_version": "26.7.5", "ios_build": "23H250", "components": {}}
    for key, path in items.items():
        manifest["components"][key] = {
            "path": str(path),
            "size": path.stat().st_size,
            "sha256": _sha256(path),
        }
    mpath = out_dir / f"boot_manifest_{board}.json"
    mpath.write_text(json.dumps(manifest, indent=2) + "\n")
    return mpath


def main() -> int:
    ap = argparse.ArgumentParser(description="Build/verify iOS 26.7.5 A10 boot manifest.")
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    ap.add_argument("--out-dir", default=str(BUILD_DIR / "boot_bundle"))
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args()
    mpath = build_boot_manifest(args.board, Path(args.out_dir))
    print(f"OK   boot manifest ready: {mpath}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
