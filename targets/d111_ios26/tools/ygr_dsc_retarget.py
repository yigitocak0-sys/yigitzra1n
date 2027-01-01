#!/usr/bin/env python3
"""Driver for dyld_shared_cache (arm64e -> arm64 / T8010) translation over mounted os.dmg.

Orchestrates the native C engine (ygr_dsc_retarget.c -> build/d111_ios26/host_tools/ygr_dsc_retarget)
across all dyld_shared_cache families in a mounted os.dmg (both System/Library/Caches/com.apple.dyld
and System/DriverKit/System/Library/dyld, covering main cache + .01..NN + .dylddata/.dyldreadonly/
.dyldlinkedit + .symbols), creates arm64 -> arm64e compatibility symlinks, and retargets standalone
non-DSC arm64e Mach-O dylibs/daemons present in os.dmg.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

TOOLS_26_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_26_DIR.parents[2]
C_SRC = TOOLS_26_DIR / "ygr_dsc_retarget.c"
H_SRC = TOOLS_26_DIR / "ygr_neon_fp16_lower.h"
QC_SRC = TOOLS_26_DIR / "ygr_quartzcore_a10.h"
MG_SRC = TOOLS_26_DIR / "ygr_mobilegestalt_arm64e.h"
HOST_TOOLS_DIR = REPO_ROOT / "build" / "d111_ios26" / "host_tools"
HOST_BIN = HOST_TOOLS_DIR / "ygr_dsc_retarget"

if str(TOOLS_26_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_26_DIR))

import ygr_arm64_retarget_26 as macho_rt26  # type: ignore


def ensure_host_binary() -> Path:
    """Compile ygr_dsc_retarget.c with clang/cc -O2 -Wall -Wextra if missing or stale."""
    HOST_TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    need_build = not HOST_BIN.is_file()
    if not need_build:
        bin_mt = HOST_BIN.stat().st_mtime
        if any(src.stat().st_mtime > bin_mt for src in (C_SRC, H_SRC, QC_SRC, MG_SRC)):
            need_build = True
    if need_build:
        import shutil as _sh
        cc = "/usr/bin/clang" if Path("/usr/bin/clang").is_file() else (_sh.which("clang") or _sh.which("cc") or _sh.which("gcc") or "cc")
        fd, tmp_out = tempfile.mkstemp(prefix=".ygr_dsc_bin_", dir=str(HOST_TOOLS_DIR))
        os.close(fd)
        try:
            subprocess.check_call([cc, "-O3", "-pthread", "-Wall", "-Wextra", str(C_SRC), "-o", tmp_out])
            os.chmod(tmp_out, 0o755)
            os.replace(tmp_out, str(HOST_BIN))
            tmp_out = ""
        finally:
            if tmp_out and os.path.exists(tmp_out):
                os.unlink(tmp_out)
    return HOST_BIN


def is_dsc_file(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with open(path, "rb") as fh:
            magic = fh.read(16)
        return len(magic) == 16 and magic[:7] == b"dyld_v1"
    except OSError:
        return False


def _dsc_family_key(path: Path) -> tuple[Path, str]:
    name = path.name
    dot = name.find(".")
    stem = name[:dot] if dot > 0 else name
    return (path.parent, stem)


def discover_dsc_families(target: Path) -> list[tuple[Path, str, list[Path]]]:
    """Group all dyld_v1 DSC files under target by (directory, base_name)."""
    groups: dict[tuple[Path, str], list[Path]] = {}
    if target.is_file():
        if not is_dsc_file(target):
            raise ValueError(f"Not a dyld_v1 shared cache file: {target}")
        key = _dsc_family_key(target)
        # If target is the main cache file (no suffix), include sibling subcaches if present
        if target.name == key[1]:
            for cand in sorted(target.parent.iterdir()):
                if cand.name == key[1] or cand.name.startswith(key[1] + "."):
                    if is_dsc_file(cand):
                        groups.setdefault(key, []).append(cand)
        else:
            groups[key] = [target]
    elif target.is_dir():
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames.sort()
            filenames.sort()
            for fn in filenames:
                fp = Path(dirpath) / fn
                if is_dsc_file(fp):
                    key = _dsc_family_key(fp)
                    groups.setdefault(key, []).append(fp)
    else:
        raise FileNotFoundError(f"Target path does not exist: {target}")

    out: list[tuple[Path, str, list[Path]]] = []
    for (parent, stem), members in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        members_sorted = sorted(members, key=lambda p: (0 if p.name == stem else 1, p.name))
        out.append((parent, stem, members_sorted))
    return out


def _ensure_arm64_symlinks(cache_dir: Path, stem: str) -> int:
    """Create relative dyld_shared_cache_arm64* -> dyld_shared_cache_arm64e* symlinks."""
    if not stem.endswith("arm64e"):
        return 0
    arm64_stem = stem[:-1]  # "dyld_shared_cache_arm64"
    created = 0
    for entry in sorted(cache_dir.iterdir()):
        if entry.is_symlink():
            continue
        if entry.name == stem or entry.name.startswith(stem + "."):
            suffix = entry.name[len(stem) :]
            alias = cache_dir / (arm64_stem + suffix)
            if not alias.exists() and not alias.is_symlink():
                os.symlink(entry.name, alias)
                created += 1
    return created


def run_dsc_retarget(
    target: Path,
    *,
    workers: int = 0,
    dry_run: bool = False,
    verify_only: bool = False,
    report_path: Optional[Path] = None,
) -> dict[str, Any]:
    t0 = time.time()
    host_bin = ensure_host_binary()
    families = discover_dsc_families(target)

    agg_opcodes = {"pac": 0, "lrcpc": 0, "lse": 0, "cas": 0, "casp": 0, "jscvt": 0, "fp16": 0}
    agg_viol = {"dsc_magic": 0, "cpusubtype_arm64e": 0, "slide_auth_pointers": 0, "unsupported_opcodes": 0}
    family_reports: list[dict[str, Any]] = []

    dsc_files_total = 0
    dsc_files_modified = 0
    headers_normalized = 0
    embedded_machos_normalized = 0
    slide_v3_auth = 0
    slide_v5_auth = 0
    slide_plain = 0
    cs_pages_rehashed = 0
    symlinks_created = 0
    all_clean = True

    for cache_dir, stem, members in families:
        fd, fam_json = tempfile.mkstemp(prefix=".ygr_dsc_rep_", suffix=".json")
        os.close(fd)
        try:
            cmd = [str(host_bin)]
            if dry_run:
                cmd.append("--dry-run")
            if verify_only:
                cmd.append("--verify-only")
            cmd.extend(["--report", fam_json])
            cmd.extend(str(m) for m in members)

            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.stdout.strip():
                print(proc.stdout.strip(), flush=True)
            if proc.stderr.strip():
                print(proc.stderr.strip(), file=sys.stderr, flush=True)

            if not os.path.isfile(fam_json) or os.path.getsize(fam_json) == 0:
                raise RuntimeError(f"ygr_dsc_retarget failed on {cache_dir}/{stem} (rc={proc.returncode})")

            frep = json.loads(Path(fam_json).read_text(encoding="utf-8"))
            if cache_dir.name == "com.apple.dyld" and any(m.name == stem for m in members):
                if frep.get("quartzcore_a10_profiles") != 1:
                    raise RuntimeError("Expected one A10 QuartzCore profile in the SystemOS cache")
                if frep.get("mobilegestalt_arm64e") != 1:
                    raise RuntimeError("Expected one A10 MobileGestalt arm64e patch in the SystemOS cache")
            frep["cache_dir"] = str(cache_dir)
            frep["stem"] = stem
            if proc.returncode != 0 or not frep.get("clean", False):
                all_clean = False
            family_reports.append(frep)

            dsc_files_total += int(frep.get("files_total", 0))
            dsc_files_modified += int(frep.get("files_modified", 0))
            headers_normalized += int(frep.get("headers_normalized", 0))
            embedded_machos_normalized += int(frep.get("embedded_machos_normalized", 0))
            slide_v3_auth += int(frep.get("slide_v3_auth_converted", 0))
            slide_v5_auth += int(frep.get("slide_v5_auth_converted", 0))
            slide_plain += int(frep.get("slide_plain_checked", 0))
            cs_pages_rehashed += int(frep.get("cs_pages_rehashed", 0))

            for k in agg_opcodes:
                agg_opcodes[k] += int(frep.get("opcode_counts", {}).get(k, 0))
            for k in agg_viol:
                agg_viol[k] += int(frep.get("violations", {}).get(k, 0))

            if not dry_run and not verify_only:
                symlinks_created += _ensure_arm64_symlinks(cache_dir, stem)
        finally:
            if os.path.exists(fam_json):
                os.unlink(fam_json)

    standalone_report: Optional[dict[str, Any]] = None
    if target.is_dir():
        if verify_only:
            import verify_arm64_clean as verifier  # type: ignore

            vrep = verifier.verify_targets([target], workers=workers, include_dsc=False)
            standalone_report = vrep
            if not vrep.get("clean", False):
                all_clean = False
        else:
            mrep = macho_rt26.retarget_tree(target, workers=workers, dry_run=dry_run)
            standalone_report = mrep
            if int(mrep.get("failed", 0)) > 0:
                all_clean = False

    report: dict[str, Any] = {
        "target": str(target),
        "mode": "verify_only" if verify_only else ("dry_run" if dry_run else "retarget"),
        "clean": all_clean,
        "dsc_families": len(families),
        "dsc_files_total": dsc_files_total,
        "dsc_files_modified": dsc_files_modified,
        "headers_normalized": headers_normalized,
        "embedded_machos_normalized": embedded_machos_normalized,
        "slide_v3_auth_converted": slide_v3_auth,
        "slide_v5_auth_converted": slide_v5_auth,
        "slide_plain_checked": slide_plain,
        "cs_pages_rehashed": cs_pages_rehashed,
        "arm64_symlinks_created": symlinks_created,
        "opcode_counts": agg_opcodes,
        "violations": agg_viol,
        "families": family_reports,
        "standalone_machos": standalone_report,
        "elapsed_sec": round(time.time() - t0, 2),
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    return report


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="High-speed dyld_shared_cache arm64e -> arm64 translator")
    ap.add_argument("target", help="Mounted os.dmg directory, cache directory, or main DSC file")
    ap.add_argument("--workers", type=int, default=0, help="Worker count for standalone Mach-Os")
    ap.add_argument("--dry-run", action="store_true", help="Translate in CoW memory without disk writes")
    ap.add_argument("--verify-only", action="store_true", help="Verify clean arm64 DSC/Mach-O state only")
    ap.add_argument("--report", default=None, help="Output JSON report path")
    args = ap.parse_args(argv)

    rep_p = Path(args.report) if args.report else None
    report = run_dsc_retarget(
        Path(args.target),
        workers=args.workers,
        dry_run=args.dry_run,
        verify_only=args.verify_only,
        report_path=rep_p,
    )
    return 0 if report["clean"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
