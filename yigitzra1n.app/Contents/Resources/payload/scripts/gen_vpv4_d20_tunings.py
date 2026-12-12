#!/usr/bin/env python3
"""Generate d20-* binary plist copies from n71-*/n66-* Audio Tuning strips (VPV4 & AU).

libAudioDSP validates that each .austrip plist's top-level `name` / `displayname`
matches the filename stem, so symlinks fail with "Did not match strip name field
to file name!". This script writes real binary plist copies with the prefix
rewritten to `d20-`.
"""
from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path


def generate_d20_tunings(tunings_dir: Path, dev_low: str = "") -> int:
    if not tunings_dir.is_dir():
        return 0
    prefix = f"{dev_low.lower()}-" if dev_low else f"{tunings_dir.name.lower()}-"
    written = 0
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0

    for sub in ("VPV4", "AU"):
        sub_dir = tunings_dir / sub
        if not sub_dir.is_dir():
            continue
        for src in sorted(sub_dir.iterdir()):
            name = src.name
            if not name.startswith(prefix) or not src.is_file():
                continue
            dst = sub_dir / ("d20-" + name[len(prefix):])
            raw = src.read_bytes()
            out_bytes = raw
            try:
                obj = plistlib.loads(raw)
                if isinstance(obj, dict):
                    for key in ("name", "displayname"):
                        val = obj.get(key)
                        if isinstance(val, str) and val.startswith(prefix):
                            obj[key] = "d20-" + val[len(prefix):]
                    out_bytes = plistlib.dumps(obj, fmt=plistlib.FMT_BINARY)
            except Exception:
                out_bytes = raw

            if dst.is_symlink() or dst.exists():
                dst.unlink()
            dst.write_bytes(out_bytes)
            if is_root:
                try:
                    os.chown(dst, 0, 0)
                except OSError:
                    pass
            os.chmod(dst, 0o644)
            written += 1

    return written


def main() -> None:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <tunings_model_dir> [dev_low]", file=sys.stderr)
        sys.exit(2)
    tunings_dir = Path(sys.argv[1])
    dev_low = sys.argv[2] if len(sys.argv) >= 3 else ""
    cnt = generate_d20_tunings(tunings_dir, dev_low)
    print(f"[+] Generated {cnt} d20-* VPV4/AU tuning binary plists in {tunings_dir}")


if __name__ == "__main__":
    main()
