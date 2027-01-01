#!/usr/bin/env python3
from __future__ import annotations
import argparse
import hashlib
import lzma
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("YIGITZRA1N_PROCURSUS_URL", "https://apt.procurs.us/").rstrip("/") + "/"
PACKAGES_XZ_URL = BASE_URL + "dists/1900/main/binary-iphoneos-arm64/Packages.xz"
BOOTSTRAP_URL = BASE_URL + "bootstraps/1900/bootstrap-iphoneos-arm64.tar.zst"
BOOTSTRAP_SHA256 = "8354c3aa1ecdad8ebc47d9a76dfca6f830a2b757278068bd33b98bf1d638a9cb"
ELLEKIT_BASE_URL = os.environ.get("YIGITZRA1N_ELLEKIT_URL", "https://ellekit.space/").rstrip("/") + "/"
ELLEKIT_PACKAGES_URL = ELLEKIT_BASE_URL + "Packages"

DEFAULT_PACKAGES = [
    "gawk",
    "gzip",
    "zstd",
    "curl",
    "less",
    "file",
    "nano",
    "openssh-client",
    "openssh-sftp-server",
    "top",
    "lsof",
    "htop",
    "rsync",
    "libkrw0-tfp0",
    "uikittools",
    "org.coolstar.sileo",
]

VIRTUAL_PACKAGES = {"firmware"}

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

def _ssl_ctx() -> ssl.SSLContext:
    try:
        import certifi
        ca = certifi.where()
        if ca and Path(ca).is_file():
            return ssl.create_default_context(cafile=ca)
    except Exception:
        pass
    if Path("/etc/ssl/cert.pem").is_file():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()

def _download_with_curl(url: str, part: Path, extra_flags=None) -> None:
    curl_bin = shutil.which("curl")
    if not curl_bin:
        raise FileNotFoundError("curl not found")
    cmd = [
        curl_bin,
        "-fsSL",
        "--connect-timeout",
        "25",
        "--max-time",
        "600",
        "--speed-limit",
        "1024",
        "--speed-time",
        "60",
        "--retry",
        "3",
        "--retry-delay",
        "2",
        "--retry-connrefused",
        "-A",
        "procursus-bootstrap-helper/1.0",
    ]
    if extra_flags:
        cmd.extend(extra_flags)
    if part.exists() and part.stat().st_size > 0:
        cmd.extend(["-C", "-"])
    cmd.extend(["-o", str(part), url])
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 33 and part.exists():
        part.unlink(missing_ok=True)
        cmd_no_resume = [x for i, x in enumerate(cmd) if not (x == "-C" or (i > 0 and cmd[i - 1] == "-C"))]
        res = subprocess.run(cmd_no_resume, capture_output=True, text=True)
    if res.returncode != 0 or not part.is_file() or part.stat().st_size == 0:
        err = (res.stderr or res.stdout or "").strip().splitlines()
        detail = err[-1] if err else f"curl exit {res.returncode} (empty/missing file)"
        raise RuntimeError(f"curl failed ({res.returncode}) for {os.path.basename(url)}: {detail}")

def _download_with_urllib(url: str, part: Path) -> None:
    existing = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "procursus-bootstrap-helper/1.0"}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        resp_cm = urllib.request.urlopen(req, timeout=60, context=_ssl_ctx())
    except urllib.error.HTTPError as e:
        if e.code == 416 and existing > 0:
            part.unlink(missing_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": "procursus-bootstrap-helper/1.0"})
            resp_cm = urllib.request.urlopen(req, timeout=60, context=_ssl_ctx())
            existing = 0
        else:
            raise
    with resp_cm as resp:
        mode = "ab" if (existing > 0 and getattr(resp, "status", 200) == 206) else "wb"
        with part.open(mode) as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)

def download_if_needed(url: str, dest: Path, expected_sha256: str = "", max_attempts: int = 6) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and expected_sha256:
        if sha256_file(dest) == expected_sha256:
            return dest
        dest.unlink()
    elif dest.exists() and not expected_sha256:
        return dest

    tmp = dest.with_suffix(dest.suffix + ".part")
    has_curl = shutil.which("curl") is not None
    strategies = [
        ("curl", []),
        ("curl --http1.1", ["--http1.1"]),
        ("curl -4 --http1.1", ["-4", "--http1.1"]),
        ("curl -4 --http1.1 --tlsv1.2", ["-4", "--http1.1", "--tlsv1.2"]),
        ("curl -4 --http1.1 (retry)", ["-4", "--http1.1"]),
        ("urllib", None),
    ]
    if not has_curl:
        strategies = [("urllib", None)] * max_attempts
    total_attempts = min(max_attempts, len(strategies))
    last_err = None
    for attempt in range(1, total_attempts + 1):
        label, flags = strategies[attempt - 1]
        try:
            if flags is None:
                _download_with_urllib(url, tmp)
            else:
                _download_with_curl(url, tmp, extra_flags=flags)

            if expected_sha256:
                got = sha256_file(tmp)
                if got != expected_sha256:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError(f"SHA256 mismatch ({dest.name}): expected={expected_sha256}, got={got}")
            tmp.replace(dest)
            return dest
        except Exception as exc:
            last_err = exc
            if "SHA256 mismatch" in str(exc):
                tmp.unlink(missing_ok=True)
            if attempt < total_attempts:
                next_label = strategies[attempt][0]
                print(
                    f"[!] {dest.name} download failed via {label} (attempt {attempt}/{total_attempts}): {exc}",
                    file=sys.stderr,
                )
                print(f"[*] Retrying with {next_label} (resuming partial download if available)...", file=sys.stderr)
                time.sleep(2 * attempt)

    raise RuntimeError(
        f"Failed to download {dest.name} after {total_attempts} attempts: {last_err}\n"
        f"    Manual workaround: download {url} in your browser and place it at:\n"
        f"      {dest}"
    )

def _ver_key(ver: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"([0-9]+)", ver)]

def parse_packages(raw_text: str):
    db = {}
    provides_map = {}
    cur = {}

    def commit(entry):
        p = entry.get("Package")
        if not p:
            return
        if p not in db or _ver_key(entry.get("Version", "")) > _ver_key(db[p].get("Version", "")):
            db[p] = dict(entry)
        for prov in entry.get("Provides", "").split(","):
            prov = prov.strip()
            if prov:
                provides_map.setdefault(prov.split()[0], []).append(p)

    for line in raw_text.splitlines():
        if not line.strip():
            commit(cur)
            cur = {}
        elif ":" in line and not line.startswith((" ", "\t")):
            k, v = line.split(":", 1)
            cur[k.strip()] = v.strip()
    commit(cur)
    return db, provides_map

def _extract_dpkg_status_text(bootstrap_tar_zst: Path) -> str:
    bundled = Path(__file__).resolve().parent.parent / "tools/host_bin/macos-universal/zstd"
    zstd_bin = str(bundled) if (os.uname().sysname == "Darwin" and bundled.is_file() and os.access(bundled, os.X_OK)) else shutil.which("zstd")
    if not zstd_bin:
        for cand in ("/opt/homebrew/bin/zstd", "/usr/local/bin/zstd", "/opt/local/bin/zstd"):
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                zstd_bin = cand
                break
    cli_err = ""
    if zstd_bin and shutil.which("tar"):
        zstd_proc = subprocess.Popen(
            [zstd_bin, "-dc", str(bootstrap_tar_zst)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert zstd_proc.stdout is not None
        tar_proc = subprocess.run(
            ["tar", "-xOf", "-", "./var/jb/Library/dpkg/status"],
            stdin=zstd_proc.stdout,
            capture_output=True,
            text=True,
            errors="replace",
        )
        zstd_proc.stdout.close()
        zstd_err = zstd_proc.stderr.read().decode("utf-8", errors="replace").strip() if zstd_proc.stderr else ""
        zstd_rc = zstd_proc.wait()
        if zstd_rc == 0 and tar_proc.returncode == 0:
            return tar_proc.stdout
        cli_err = (tar_proc.stderr or "").strip() or zstd_err or f"zstd rc={zstd_rc}, tar rc={tar_proc.returncode}"
    else:
        cli_err = "zstd binary not found in PATH"

    import io
    import tarfile

    tar_bytes = None
    try:
        from compression import zstd as py_zstd

        tar_bytes = py_zstd.decompress(bootstrap_tar_zst.read_bytes())
    except Exception:
        try:
            import zstandard

            with bootstrap_tar_zst.open("rb") as fh:
                dctx = zstandard.ZstdDecompressor()
                with dctx.stream_reader(fh) as reader:
                    tar_bytes = reader.read()
        except Exception:
            pass
    if tar_bytes is not None:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
            for member in tf.getmembers():
                norm = member.name.lstrip("./")
                if norm == "var/jb/Library/dpkg/status":
                    fobj = tf.extractfile(member)
                    if fobj is not None:
                        return fobj.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Failed to locate var/jb/Library/dpkg/status in {bootstrap_tar_zst.name}")

    raise RuntimeError(f"Failed to read dpkg status from {bootstrap_tar_zst.name}: {cli_err}")


def parse_installed_from_bootstrap(bootstrap_tar_zst: Path) -> set:
    status_text = _extract_dpkg_status_text(bootstrap_tar_zst)
    installed = {}
    cur_pkg = ""
    for line in status_text.splitlines():
        if line.startswith("Package:"):
            cur_pkg = line.split(":", 1)[1].strip()
            installed.setdefault(cur_pkg, "")
        elif line.startswith("Version:") and cur_pkg:
            installed[cur_pkg] = line.split(":", 1)[1].strip()
        elif not line.strip():
            cur_pkg = ""
    return installed

def resolve_tree(wanted, db, provides_map, installed_versions):
    order = []
    wanted_set = set(wanted)
    seen = set(VIRTUAL_PACKAGES)
    for pkg, ver in installed_versions.items():
        if pkg in wanted_set and pkg in db:
            if _ver_key(db[pkg].get("Version", "")) > _ver_key(ver):
                continue
        seen.add(pkg)

    def walk(pkg):
        if pkg in seen or pkg.startswith(("gsc.", "cy+")):
            return
        if pkg not in db:
            if pkg in provides_map:
                pkg = provides_map[pkg][0]
                if pkg in seen:
                    return
            else:
                raise KeyError(f"Package not found in repository: {pkg}")
        seen.add(pkg)
        deps_raw = db[pkg].get("Pre-Depends", "") + "," + db[pkg].get("Depends", "")
        for group in deps_raw.split(","):
            group = group.strip()
            if not group:
                continue
            alts = [re.split(r"[\s(:]", a.strip())[0] for a in group.split("|")]
            if any(a in seen or a.startswith(("gsc.", "cy+")) for a in alts):
                continue
            walk(alts[0])
        order.append(pkg)

    for w in wanted:
        walk(w)
    return order

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", default="/tmp/procursus_cli_cache")
    ap.add_argument("--packages", nargs="*", default=DEFAULT_PACKAGES)
    ap.add_argument("--list-only", action="store_true", help="Print package resolution plan without downloading .deb files")
    args = ap.parse_args()

    cache = Path(args.cache_dir)
    bs_path = cache / "bootstrap-iphoneos-arm64.tar.zst"
    print(f"[*] Checking bootstrap archive: {bs_path}")
    download_if_needed(BOOTSTRAP_URL, bs_path, BOOTSTRAP_SHA256)

    pkg_xz = cache / "Packages.xz"
    raw_packages = ""
    for pkg_attempt in range(1, 3):
        print(f"[*] Fetching package index: {PACKAGES_XZ_URL}")
        download_if_needed(PACKAGES_XZ_URL, pkg_xz)
        try:
            raw_packages = lzma.decompress(pkg_xz.read_bytes()).decode("utf-8", errors="replace")
            break
        except (lzma.LZMAError, EOFError, OSError) as exc:
            pkg_xz.unlink(missing_ok=True)
            if pkg_attempt == 2:
                raise RuntimeError(f"Packages.xz decompression failed: {exc}") from exc
            print(f"[!] Cached Packages.xz corrupt ({exc}); re-downloading...", file=sys.stderr)

    db, provides_map = parse_packages(raw_packages)
    installed = parse_installed_from_bootstrap(bs_path)
    order = resolve_tree(args.packages, db, provides_map, installed)

    deb_dir = cache / "debs"
    total = 0
    dl_jobs = []
    for p in order:
        d = db[p]
        sz = int(d.get("Size", 0))
        total += sz
        fn = d["Filename"]
        sha = d.get("SHA256", "")
        print(f"  + {p:22s} {d.get('Version', '?'):16s} ({sz} B)")
        if not args.list_only:
            out_deb = deb_dir / os.path.basename(fn)
            dl_jobs.append((BASE_URL + fn, out_deb, sha))

    if dl_jobs:
        import concurrent.futures as _cf
        import threading as _th
        try:
            import ygr_dl as _ygr_dl  # type: ignore
        except Exception:
            _ygr_dl = None
        _dl_t0 = time.monotonic()
        _dl_lock = _th.Lock()
        _dl_done = [0]
        if _ygr_dl is not None:
            _ygr_dl.emit_dl_progress("Procursus packages", 0, len(dl_jobs), _dl_t0, unit_label="pkgs", force=True)

        def _fetch_deb(job):
            url_j, out_j, sha_j = job
            download_if_needed(url_j, out_j, sha_j)
            with _dl_lock:
                _dl_done[0] += 1
                if _ygr_dl is not None:
                    _ygr_dl.emit_dl_progress("Procursus packages", _dl_done[0], len(dl_jobs), _dl_t0, unit_label="pkgs")

        with _cf.ThreadPoolExecutor(max_workers=6) as _ex:
            for _fut in [_ex.submit(_fetch_deb, j) for j in dl_jobs]:
                _fut.result()
        if _ygr_dl is not None:
            _ygr_dl.emit_dl_progress("Procursus packages", len(dl_jobs), len(dl_jobs), _dl_t0, unit_label="pkgs", done=True, force=True)

    print(f"[+] Resolved {len(order)} extra packages ({total / 1024 / 1024:.2f} MB) in {deb_dir}")

    ek_pkg_file = cache / "ElleKit_Packages"
    download_if_needed(ELLEKIT_PACKAGES_URL, ek_pkg_file, max_attempts=4)
    ek_raw = ek_pkg_file.read_text(encoding="utf-8", errors="replace")
    best_ek = None
    for blk in ek_raw.strip().split("\n\n"):
        entry = {}
        for ln in blk.splitlines():
            if ":" in ln and not ln.startswith((" ", "\t")):
                k, v = ln.split(":", 1)
                entry[k.strip()] = v.strip()
        if entry.get("Package") == "ellekit" and entry.get("Architecture") == "iphoneos-arm64" and entry.get("Filename"):
            if best_ek is None or _ver_key(entry.get("Version", "")) > _ver_key(best_ek.get("Version", "")):
                best_ek = entry
    if best_ek is not None:
        ek_fn = best_ek["Filename"]
        ek_sha = best_ek.get("SHA256", "")
        ek_sz = int(best_ek.get("Size", 0))
        print(f"  + {'ellekit':22s} {best_ek.get('Version', '?'):16s} ({ek_sz} B) [ellekit.space]")
        if not args.list_only:
            out_ek = deb_dir / os.path.basename(ek_fn)
            download_if_needed(ELLEKIT_BASE_URL + ek_fn.lstrip("/"), out_ek, ek_sha, max_attempts=4)

if __name__ == "__main__":
    main()
