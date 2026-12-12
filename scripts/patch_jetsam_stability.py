#!/usr/bin/env python3
"""Apply 2 GB RAM Jetsam stability overrides to com.apple.jetsamproperties.*.plist.

Fixes repeated per-process-limit Jetsam kills observed on iPhone 6s / 6s Plus (2 GB RAM)
running iOS 16.7.16 while preserving stock system-wide budgets:
  - TrustedPeersHelper (default 6 MB -> 32/24 MB)
  - accessoryupdaterd (15 MB -> 48/32 MB)
  - CommCenter (36/20 MB -> 56/36 MB for v4.0 baseband + LTE + Hotspot)
  - mediaserverd (inactive 75 MB -> 96 MB for VPV4 + Siri vspd)
  - corespeechd (45/13 MB -> 64/24 MB for Siri & Dictation)
  - Lock screen poster extensions (PridePosterExtension, ExtragalacticPoster,
    AegirPoster, PhotosPosterProvider: explicit 80/48 MB limits)
"""
from __future__ import annotations

import argparse
import os
import plistlib
from pathlib import Path

JETSAM_UPGRADES: dict[str, dict[str, dict[str, int]]] = {
    "Daemon": {
        "com.apple.security.TrustedPeersHelper": {
            "ActiveSoftMemoryLimit": 32,
            "InactiveHardMemoryLimit": 24,
        },
        "com.apple.accessoryupdaterd": {
            "ActiveSoftMemoryLimit": 48,
            "InactiveHardMemoryLimit": 32,
        },
        "com.apple.CommCenter": {
            "ActiveSoftMemoryLimit": 56,
            "InactiveHardMemoryLimit": 36,
        },
        "com.apple.mediaserverd": {
            "InactiveHardMemoryLimit": 96,
        },
        "com.apple.corespeechd": {
            "ActiveSoftMemoryLimit": 64,
            "InactiveHardMemoryLimit": 24,
        },
    },
    "Extension": {
        "com.apple.PridePoster.PridePosterExtension": {
            "ActiveHardMemoryLimit": 80,
            "InactiveHardMemoryLimit": 48,
        },
        "com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster": {
            "ActiveHardMemoryLimit": 80,
            "InactiveHardMemoryLimit": 48,
        },
        "com.apple.NanoUniverse.AegirProxyApp.AegirPoster": {
            "ActiveHardMemoryLimit": 80,
            "InactiveHardMemoryLimit": 48,
        },
        "com.apple.PhotosUIPrivate.PhotosPosterProvider": {
            "ActiveHardMemoryLimit": 80,
            "InactiveHardMemoryLimit": 48,
        },
    },
}


def patch_jetsam_dict(data: dict) -> int:
    """Mutate parsed jetsam plist dict in place; return number of updated fields."""
    v4 = data.setdefault("Version4", {})
    if not isinstance(v4, dict):
        return 0
    changes = 0
    for sec, entries in JETSAM_UPGRADES.items():
        sec_dict = v4.setdefault(sec, {})
        if not isinstance(sec_dict, dict):
            continue
        ovr = sec_dict.setdefault("Override", {})
        if not isinstance(ovr, dict):
            continue
        for proc_id, limits in entries.items():
            cur = ovr.get(proc_id)
            if not isinstance(cur, dict):
                cur = {}
                ovr[proc_id] = cur
            for k, target in limits.items():
                old = cur.get(k)
                # Respect unlimited (-1) or already higher values
                if isinstance(old, int) and (old < 0 or old >= target):
                    continue
                cur[k] = target
                changes += 1
    return changes


def patch_jetsam_file(path: Path) -> int:
    if not path.is_file():
        return 0
    obj = plistlib.loads(path.read_bytes())
    if not isinstance(obj, dict):
        return 0
    changes = patch_jetsam_dict(obj)
    if changes > 0:
        path.write_bytes(plistlib.dumps(obj, fmt=plistlib.FMT_BINARY))
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
    return changes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("plists", nargs="+", type=Path, help="Jetsam plist files to patch")
    args = ap.parse_args()
    total = 0
    for p in args.plists:
        c = patch_jetsam_file(p)
        print(f"[+] Jetsam stability: {p.name} ({c} field(s) updated)")
        total += c
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
