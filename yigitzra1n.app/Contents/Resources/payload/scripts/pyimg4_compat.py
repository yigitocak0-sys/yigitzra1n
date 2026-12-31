from __future__ import annotations


def decompress_im4p_payload(payload) -> bytes:
    """Safely decompress a pyimg4 IM4P payload across pyimg4 <=0.8.8 and >=0.8.9.

    pyimg4 <= 0.8.8 (including 0.8.6 on Python 3.8) passes the 0x180-byte
    complzss header into lzss.decompress(), shifting every decompressed offset.
    """
    raw = bytes(payload.data)
    if raw.startswith(b"complzss") and len(raw) >= 0x180:
        import lzss

        cmp_len = int.from_bytes(raw[0x10:0x14], "big")
        end = (0x180 + cmp_len) if cmp_len > 0 else len(raw)
        return bytes(lzss.decompress(raw[0x180:end]))
    comp = getattr(payload, "compression", None)
    if comp is not None:
        import pyimg4

        if comp != pyimg4.Compression.NONE:
            payload.decompress()
    else:
        try:
            payload.decompress()
        except Exception:
            pass
    return bytes(payload.data)
