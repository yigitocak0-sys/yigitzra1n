#!/usr/bin/env python3
"""Stage reversible 23H250 performance profiles. Ultra also pauses background analysis."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import plistlib
import tempfile
from typing import Optional

POLICY = json.loads((Path(__file__).resolve().parents[3] /
                     "src/yigitzra1n_app/a10_perf_policy.json").read_text())
PROFILES = ("stock", "balanced", "ultra")
BOARD_TO_MODEL = {"d111ap": "D111", "d11ap": "D11", "d101ap": "D101", "d10ap": "D10"}
BOARD_RAM_GB = {b: 3 if b.startswith("d11") else 2 for b in BOARD_TO_MODEL}
DAEMONS = Path("System/Library/LaunchDaemons")
MANIFEST = Path("usr/local/share/yigitzra1n/perf_profile.json")
PROTECTED = set("""commcenter biometrickitd identityservicesd apsd cloudd bird appstored
itunesstored springboard backboardd audiomxd cameracaptured locationd wifid bluetoothd
lockdownd mobileactivationd installd fairplayd chronod sileo gmr mediaserverd""".split())


def validate_policy() -> None:
    for group in (POLICY["balanced"], POLICY["ultra"], *POLICY["limits_mb"].values()):
        for label in group:
            if (not label.startswith("com.apple.") or "/" in label or
                    any(part.startswith(prefix) for part in label.lower().split(".")
                        for prefix in PROTECTED)):
                raise ValueError(f"Forbidden performance target {label}")
    if POLICY["balanced"].keys() & POLICY["ultra"].keys():
        raise ValueError("Duplicate performance target")


validate_policy()


def tune_jetsam_plist(pl: dict, ram_gb: int) -> tuple[dict, dict]:
    """Limit only existing positive values. Preserve priorities, sentinels and global defaults."""
    if ram_gb not in (2, 3) or not isinstance(pl.get("Version4"), dict):
        raise ValueError("Expected an A10 Version4 jetsam profile")
    out = deepcopy(pl)
    stats = {"ram_gb": ram_gb}
    for section, caps in POLICY["limits_mb"].items():
        overrides = out["Version4"].get(section, {}).get("Override", {})
        count = 0
        for label, limits in caps.items():
            entry = overrides.get(label)
            if not isinstance(entry, dict):
                continue
            active, inactive = limits[:2] if ram_gb == 2 else limits[2:]
            changed = False
            for key, value in entry.items():
                if key in ("ActiveHardMemoryLimit", "ActiveSoftMemoryLimit",
                           "WidgetRenderer_PrioritizedRenderingSoftMemoryLimit",
                           "WidgetRenderer_HighMemorySoftMemoryLimit"):
                    limit = active
                elif key in ("InactiveHardMemoryLimit", "InactiveSoftMemoryLimit"):
                    limit = inactive
                else:
                    continue
                if type(value) is int and value > limit:
                    entry[key] = limit
                    changed = True
            count += changed
        stats[f"tuned_{section.lower()}s"] = count
    return out, stats


def _load(data: bytes, path: Path) -> dict:
    value = plistlib.loads(data)
    if not isinstance(value, dict):
        raise ValueError(f"Invalid plist {path}")
    return value


def _check_job(pl: dict, label: str, executable: str) -> None:
    args = pl.get("ProgramArguments")
    program = pl.get("Program") or (args[0] if isinstance(args, list) and args else None)
    if pl.get("Label") != label or program != executable:
        raise ValueError(f"LaunchDaemon identity mismatch for {label}")


def _publish(path: Path, data: bytes, *, backup: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fchmod(temp.fileno(), 0o644)
            if os.geteuid() == 0:
                os.fchown(temp.fileno(), 0, 0)
            os.fsync(temp.fileno())
            if backup:
                os.link(tmp, path)
            else:
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def apply_a10_perf_profile(board: str, root26_mount: Optional[Path], stage_dir: Path,
                           profile: str = "balanced") -> dict:
    if board not in BOARD_TO_MODEL or profile not in PROFILES:
        raise ValueError(f"Unsupported board or profile {board}/{profile}")
    if root26_mount and root26_mount.resolve() == stage_dir.resolve():
        raise ValueError("A separate staging directory is required")
    summary = dict(schema=2, profile=profile, board=board, model=BOARD_TO_MODEL[board],
                   ram_gb=BOARD_RAM_GB[board], reduced_blur=(profile != "stock"),
                   jetsam={}, disabled_daemons=[], missing_daemons=[], restored=[])
    manifest = stage_dir / MANIFEST
    previous = json.loads(manifest.read_bytes()) if manifest.is_file() else {}
    plan = {}
    backups = {}
    for tier in ("balanced", "ultra", "jetsam"):
        jobs = POLICY[tier] if tier != "jetsam" else {
            f"com.apple.jetsamproperties.{tag}": tag for tag in BOARD_TO_MODEL.values()
        }
        enable = profile != "stock" and (tier != "ultra" or profile == "ultra")
        for label, target in jobs.items():
            relative = DAEMONS / f"{label}.plist"
            dst = stage_dir / relative
            bak = dst.with_name(dst.name + ".ygr.orig")
            if dst.is_symlink() or bak.is_symlink():
                raise ValueError(f"Unexpected symlink for {label}")
            managed = (label in previous.get("disabled_daemons", []) or
                       (tier == "jetsam" and target in previous.get("jetsam", {})))
            if managed and not bak.exists():
                raise ValueError(f"Missing original for {label}. Restage from a clean donor.")
            if not enable and not bak.exists():
                continue
            source = bak if bak.exists() else dst
            if not source.is_file() and root26_mount:
                source = root26_mount / relative
                if tier == "jetsam" and target == BOARD_TO_MODEL[board] and not source.is_file():
                    source = root26_mount / DAEMONS / "com.apple.jetsamproperties.J317.plist"
            if not source.is_file():
                if tier != "jetsam":
                    summary["missing_daemons"].append(label)
                continue
            original = source.read_bytes()
            pl = _load(original, source)
            if tier == "jetsam":
                tuned, stats = tune_jetsam_plist(pl, 3 if target.startswith("D11") else 2)
                if enable:
                    summary["jetsam"][target] = stats
            else:
                _check_job(pl, label, target)
                tuned = dict(pl, Disabled=True, RunAtLoad=False)
                if enable:
                    summary["disabled_daemons"].append(label)
            if bak.exists() and dst.exists():
                current = dst.read_bytes()
                if current != original and _load(current, dst) != tuned:
                    raise ValueError(f"External change to {label}. Refusing to overwrite it.")
            if not bak.exists():
                backups[bak] = original
            if not enable:
                summary["restored"].append(label)
            plan[dst] = plistlib.dumps(tuned, fmt=plistlib.FMT_BINARY) if enable else original

    # Publish immutable originals first and the manifest last.
    for path, data in backups.items():
        _publish(path, data, backup=True)
    plan[manifest] = (json.dumps(summary, indent=2, sort_keys=True) + "\n").encode()
    undo = {}
    try:
        for path, data in plan.items():
            old = path.read_bytes() if path.is_file() else None
            if old != data:
                _publish(path, data)
                undo[path] = old
    except OSError:
        for path, old in reversed(undo.items()):
            if old is None:
                path.unlink(missing_ok=True)
            else:
                _publish(path, old)
        raise
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--board", default="d111ap", choices=sorted(BOARD_TO_MODEL))
    ap.add_argument("--root26-mount", type=Path)
    ap.add_argument("--stage-dir", required=True, type=Path)
    ap.add_argument("--profile", default="balanced", choices=PROFILES)
    args = ap.parse_args()
    print(json.dumps(apply_a10_perf_profile(args.board, args.root26_mount, args.stage_dir,
                                           args.profile), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
