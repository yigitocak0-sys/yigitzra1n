#!/usr/bin/env python3

from __future__ import annotations

import plistlib
import sys
from pathlib import Path

def patch_avcapture_plist(path: Path) -> bool:
    if not path.is_file():
        return False

    data = plistlib.loads(path.read_bytes())
    changed = False
    for dev in data.get("AVCaptureDevices", []):
        if not isinstance(dev, dict):
            continue
        is_rear = (
            dev.get("uniqueID") == "com.apple.avfoundation.avcapturedevice.built-in_video:0"
            or (dev.get("mediaType") == "vide" and dev.get("position") == 1)
        )
        if not is_rear:
            continue
        scheme = dev.get("stillImageNoiseReductionAndFusionScheme")
        if not isinstance(scheme, int) or scheme < 1:
            dev["stillImageNoiseReductionAndFusionScheme"] = 1
            changed = True
        if "needsPhotoTNR" not in dev:
            dev["needsPhotoTNR"] = False
            changed = True

    if changed:
        path.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
    return changed

def patch_camera_setup_plist(path: Path) -> bool:
    if not path.is_file():
        return False

    data = plistlib.loads(path.read_bytes())
    tp = data.get("TuningParameters")
    if not isinstance(tp, dict):
        tp = {}
        data["TuningParameters"] = tp
    common = tp.get("Common")
    if not isinstance(common, dict):
        common = {}
        tp["Common"] = common
    vis = common.get("VideoStabilization")
    if not isinstance(vis, dict):
        vis = {}
        common["VideoStabilization"] = vis
    if vis.get("Version") == 2:
        return False
    vis["Version"] = 2
    path.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
    return True

def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: patch_cmcapture_plist.py <AVCaptureSession.plist|CameraSetup.plist> [...]", file=sys.stderr)
        return 2

    seen: set[Path] = set()
    for raw in sys.argv[1:]:
        p = Path(raw)
        if not p.is_file() or p in seen:
            continue
        seen.add(p)
        data = plistlib.loads(p.read_bytes())
        if isinstance(data, dict) and "TuningParameters" in data:
            if patch_camera_setup_plist(p):
                print(f"[+] Patched CMCapture CameraSetup for iOS 16 VIS v2: {p}")
        else:
            if patch_avcapture_plist(p):
                print(f"[+] Patched CMCapture plist for iOS 16 TMBNR: {p}")
            cs = p.parent / "CameraSetup.plist"
            if cs.is_file() and cs not in seen:
                seen.add(cs)
                if patch_camera_setup_plist(cs):
                    print(f"[+] Patched CMCapture CameraSetup for iOS 16 VIS v2: {cs}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
