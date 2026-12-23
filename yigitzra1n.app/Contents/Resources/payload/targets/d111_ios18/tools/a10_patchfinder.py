#!/usr/bin/env python3
from __future__ import annotations
import struct


def find_unique_bytes(buf: bytes | bytearray, needle: bytes, label: str, start: int = 0, end: int | None = None) -> int:
    region = bytes(buf[start:end])
    first = region.find(needle)
    if first < 0:
        raise RuntimeError(f"Pattern not found for {label}")
    second = region.find(needle, first + 1)
    if second >= 0:
        raise RuntimeError(f"Pattern ambiguous for {label} ({hex(start + first)} and {hex(start + second)})")
    return start + first


def find_unique_u32_seq(buf: bytes | bytearray, words: tuple[int, ...], target_idx: int, label: str, start: int = 0, end: int | None = None) -> int:
    needle = struct.pack(f"<{len(words)}I", *words)
    base = find_unique_bytes(buf, needle, label, start=start, end=end)
    return base + target_idx * 4


def patch_u32_by_seq(
    buf: bytearray,
    words: tuple[int, ...],
    target_idx: int,
    replacement: int,
    label: str,
    start: int = 0,
    end: int | None = None,
) -> int:
    patched_words = list(words)
    patched_words[target_idx] = replacement
    already = bytes(buf[start:end]).find(struct.pack(f"<{len(words)}I", *patched_words))
    if already >= 0:
        return start + already + target_idx * 4
    off = find_unique_u32_seq(buf, words, target_idx, label, start=start, end=end)
    struct.pack_into("<I", buf, off, replacement)
    return off


def patch_bytes_by_window(
    buf: bytearray,
    window: bytes,
    target_rel: int,
    replacement: bytes,
    label: str,
    start: int = 0,
    end: int | None = None,
) -> int:
    done_win = window[:target_rel] + replacement + window[target_rel + len(replacement) :]
    already = bytes(buf[start:end]).find(done_win)
    if already >= 0:
        return start + already + target_rel
    base = find_unique_bytes(buf, window, label, start=start, end=end)
    off = base + target_rel
    buf[off : off + len(replacement)] = replacement
    return off
