#!/usr/bin/env python3
"""Unified fast resumable downloader with live CLI + GUI progress reporting.

Emits machine- and human-readable lines of the form:
  [DL] <label> | 42.5% | 128.4 / 302.1 MB | 18.2 MB/s
  [DL] <label> | 100.0% | 302.1 / 302.1 MB | done
which gui_bridge.py parses to drive the top download progress bar while remaining
clean in plain terminals and logs.
"""
from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from pathlib import Path
from typing import Optional

_EMIT_LOCK = threading.Lock()
_LAST_EMIT: dict[str, tuple[float, int]] = {}


def emit_dl_progress(
    label: str,
    done_bytes: int,
    total_bytes: int,
    start_t: float,
    *,
    done: bool = False,
    unit_label: str = "MB",
    force: bool = False,
) -> None:
    now = time.monotonic()
    clean_label = str(label).replace("|", "/").strip() or "download"
    pct = 100.0 if done else (min(99.9, (done_bytes * 100.0 / total_bytes)) if total_bytes > 0 else 0.0)
    bucket = int(pct * 2.0)  # 0.5% granularity

    with _EMIT_LOCK:
        prev = _LAST_EMIT.get(clean_label)
        if not done and not force and prev is not None:
            prev_t, prev_b = prev
            if (now - prev_t) < 0.45 and bucket == prev_b:
                return
            if not sys.stdout.isatty() and (now - prev_t) < 1.5 and abs(pct - (prev_b / 2.0)) < 5.0:
                return
        _LAST_EMIT[clean_label] = (now, bucket)
        if done:
            _LAST_EMIT.pop(clean_label, None)

        if unit_label == "MB":
            done_v = done_bytes / 1048576.0
            tot_v = total_bytes / 1048576.0
            detail = f"{done_v:.1f} / {tot_v:.1f} MB" if total_bytes > 0 else f"{done_v:.1f} MB"
            elapsed = max(0.05, now - start_t)
            speed = "done" if done else f"{(done_bytes / 1048576.0) / elapsed:.1f} MB/s"
        else:
            detail = f"{done_bytes} / {total_bytes} {unit_label}"
            speed = "done" if done else "active"

        line = f"[DL] {clean_label} | {pct:5.1f}% | {detail} | {speed}"
        if sys.stdout.isatty():
            end = "\n" if done else ""
            sys.stdout.write(f"\r{line}   {end}")
            sys.stdout.flush()
        else:
            print(line, flush=True)


def _probe_http_meta(url: str) -> tuple[int, bool]:
    """Return (content_length, accept_ranges)."""
    try:
        out = subprocess.check_output(
            ["curl", "-fsSLI", "--connect-timeout", "15", "--max-time", "25", url],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        clen = 0
        ranges = False
        for ln in out.splitlines():
            low = ln.lower()
            if low.startswith("content-length:"):
                try:
                    clen = int(ln.split(":", 1)[1].strip())
                except ValueError:
                    pass
            elif low.startswith("accept-ranges:") and "bytes" in low:
                ranges = True
        if clen > 0:
            return clen, ranges
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "curl/8.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            clen = int(resp.headers.get("Content-Length") or 0)
            ranges = "bytes" in (resp.headers.get("Accept-Ranges") or "").lower()
            return clen, ranges
    except Exception:
        return 0, False


def _crc32_file(path: Path) -> tuple[int, int]:
    crc = 0
    total = 0
    with path.open("rb") as fh:
        while True:
            buf = fh.read(4 * 1024 * 1024)
            if not buf:
                break
            crc = zlib.crc32(buf, crc)
            total += len(buf)
    return crc & 0xFFFFFFFF, total


def download_file_fast(
    url: str,
    dst: str | Path,
    *,
    label: str = "",
    parallel_threshold_mb: int = 32,
    workers: int = 6,
    executable: bool = False,
    expected_crc32: Optional[int] = None,
) -> Path:
    """Download a full URL with parallel range chunks for large files + live [DL] progress."""
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    show = label or dst_p.name
    tmp = dst_p.with_name(f".{dst_p.name}.part")
    total, supports_ranges = _probe_http_meta(url)
    t0 = time.monotonic()

    for dl_try in range(2):
        if total > parallel_threshold_mb * 1024 * 1024 and supports_ranges:
            chunk_sz = 32 * 1024 * 1024
            n_chunks = (total + chunk_sz - 1) // chunk_sz
            done_log = tmp.with_name(tmp.name + ".done")
            meta_hdr = f"#meta|{url}|{total}|{chunk_sz}|{expected_crc32 or 0}"
            completed: set[int] = set()
            if tmp.is_file() and tmp.stat().st_size == total and done_log.is_file():
                try:
                    lines = [ln.strip() for ln in done_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
                    if lines and lines[0] == meta_hdr:
                        completed = {int(x) for x in lines[1:] if x.isdigit()}
                    else:
                        completed = set()
                except Exception:
                    completed = set()
            if not completed:
                with open(tmp, "wb") as fh:
                    fh.truncate(total)
                    fh.flush()
                    os.fsync(fh.fileno())
                with open(done_log, "w", encoding="utf-8") as df:
                    df.write(meta_hdr + "\n")
                    df.flush()
                    os.fsync(df.fileno())

            done_bytes_fixed = sum(
                min(chunk_sz, total - idx * chunk_sz) for idx in completed if 0 <= idx < n_chunks
            )
            lock = threading.Lock()
            active_parts: dict[int, str] = {}
            stop_evt = threading.Event()
            base_bytes = done_bytes_fixed

            emit_dl_progress(show, done_bytes_fixed, total, t0, force=True)

            def _monitor() -> None:
                while not stop_evt.wait(0.6):
                    with lock:
                        in_flight = 0
                        for pp in active_parts.values():
                            try:
                                in_flight += os.path.getsize(pp)
                            except OSError:
                                pass
                        cur = min(total, done_bytes_fixed + in_flight)
                    emit_dl_progress(show, cur, total, t0)

            mon = threading.Thread(target=_monitor, daemon=True)
            mon.start()

            def _dl_chunk(idx: int) -> None:
                nonlocal done_bytes_fixed
                if idx in completed:
                    return
                s0 = idx * chunk_sz
                s1 = min(s0 + chunk_sz - 1, total - 1)
                expected = s1 - s0 + 1
                part_file = f"{tmp}.c{idx:04d}"
                with lock:
                    active_parts[idx] = part_file
                try:
                    if not (os.path.exists(part_file) and os.path.getsize(part_file) == expected):
                        for attempt in range(10):
                            cmd = [
                                "curl", "-fsSL", "--speed-limit", "4096", "--speed-time", "45",
                                "--connect-timeout", "25", "--retry", "2", "--retry-delay", "2",
                                "--retry-connrefused",
                                "-r", f"{s0}-{s1}",
                                "-w", "%{http_code}",
                                "-o", part_file, url,
                            ]
                            if attempt % 2 == 1:
                                cmd.insert(1, "--http1.1")
                            if attempt >= 2:
                                cmd.insert(1, "-4")
                            r_c = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                            http_code = (r_c.stdout or "").strip()
                            if (
                                r_c.returncode == 0
                                and http_code == "206"
                                and os.path.exists(part_file)
                                and os.path.getsize(part_file) == expected
                            ):
                                break
                            if os.path.exists(part_file):
                                try:
                                    os.remove(part_file)
                                except OSError:
                                    pass
                            time.sleep(min(10, 2 + attempt))
                        else:
                            raise RuntimeError(f"Chunk {idx} failed for {show}")
                    with lock:
                        with open(part_file, "rb") as pf, open(tmp, "r+b") as out:
                            out.seek(s0)
                            while True:
                                buf = pf.read(4 * 1024 * 1024)
                                if not buf:
                                    break
                                out.write(buf)
                            out.flush()
                            os.fsync(out.fileno())
                        os.remove(part_file)
                        active_parts.pop(idx, None)
                        with open(done_log, "a", encoding="utf-8") as df:
                            df.write(f"{idx}\n")
                            df.flush()
                            os.fsync(df.fileno())
                        done_bytes_fixed += expected
                        emit_dl_progress(show, min(total, done_bytes_fixed), total, t0)
                finally:
                    with lock:
                        active_parts.pop(idx, None)

            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                    for fut in [ex.submit(_dl_chunk, i) for i in range(n_chunks)]:
                        fut.result()
            finally:
                stop_evt.set()
                mon.join(timeout=1.5)

            if done_log.exists():
                done_log.unlink()
            if expected_crc32 is not None:
                got_crc, got_sz = _crc32_file(tmp)
                if got_sz != total or got_crc != (expected_crc32 & 0xFFFFFFFF):
                    if tmp.exists():
                        tmp.unlink()
                    if dl_try == 0:
                        print(f"  [!] CRC mismatch for {show} ({got_crc:#x} != {expected_crc32:#x}) — retrying once...", flush=True)
                        continue
                    raise RuntimeError(f"Integrity check failed for {show} (size {got_sz}/{total}, crc {got_crc:#x}/{expected_crc32:#x})")
            os.replace(tmp, dst_p)
            if executable:
                os.chmod(dst_p, 0o755)
            emit_dl_progress(show, total, total, t0, done=True, force=True)
            _ = base_bytes
            return dst_p

        # Single-stream resumable curl with background size watcher emitting live [DL] progress.
        stop_evt = threading.Event()
        emit_dl_progress(show, tmp.stat().st_size if tmp.is_file() else 0, total, t0, force=True)

        def _watch_single() -> None:
            while not stop_evt.wait(0.5):
                try:
                    cur = tmp.stat().st_size if tmp.is_file() else 0
                except OSError:
                    cur = 0
                emit_dl_progress(show, cur, total, t0)

        watcher = threading.Thread(target=_watch_single, daemon=True)
        watcher.start()
        last_exc: Optional[Exception] = None
        try:
            for attempt in range(3):
                cmd = [
                    "curl", "-fsSL", "-C", "-",
                    "--connect-timeout", "25",
                    "--speed-limit", "4096",
                    "--speed-time", "45",
                    "--retry", "3",
                    "--retry-delay", "2",
                    "--retry-connrefused",
                    "-o", str(tmp), url,
                ]
                if attempt >= 1:
                    cmd.insert(1, "-4")
                if attempt >= 2:
                    cmd.insert(1, "--http1.1")
                try:
                    subprocess.check_call(cmd, stderr=subprocess.DEVNULL)
                    last_exc = None
                    break
                except subprocess.CalledProcessError as exc:
                    last_exc = exc
                    if exc.returncode == 33 and tmp.exists():
                        tmp.unlink()
                    time.sleep(2)
            if last_exc is not None:
                raise RuntimeError(f"Download failed for {show}: {last_exc}") from last_exc
            if not tmp.is_file() or tmp.stat().st_size <= 0:
                raise RuntimeError(f"Downloaded empty file for {show}")
            final_sz = tmp.stat().st_size
            if expected_crc32 is not None:
                got_crc, _ = _crc32_file(tmp)
                if got_crc != (expected_crc32 & 0xFFFFFFFF):
                    tmp.unlink()
                    if dl_try == 0:
                        print(f"  [!] CRC mismatch for {show} ({got_crc:#x} != {expected_crc32:#x}) — retrying once...", flush=True)
                        continue
                    raise RuntimeError(f"Integrity check failed for {show} (crc {got_crc:#x}/{expected_crc32:#x})")
            os.replace(tmp, dst_p)
            if executable:
                os.chmod(dst_p, 0o755)
            emit_dl_progress(show, final_sz, max(total, final_sz), t0, done=True, force=True)
            return dst_p
        finally:
            stop_evt.set()
            watcher.join(timeout=1.5)
    raise RuntimeError(f"Download failed for {show}")


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print("Usage: ygr_dl.py <url> <dst> [label]", file=sys.stderr)
        return 2
    download_file_fast(args[0], args[1], label=args[2] if len(args) > 2 else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
