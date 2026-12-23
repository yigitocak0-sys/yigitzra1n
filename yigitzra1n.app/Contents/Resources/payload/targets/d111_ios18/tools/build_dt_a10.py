#!/usr/bin/env python3
from __future__ import annotations
import argparse
import copy
import os
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE_DIR))

def _find_img4() -> str:
    return a10_host.find_host_bin("img4") or "img4"

def extract_im4p_payload(im4p_path: str) -> bytes:
    try:
        import pyimg4
        with open(im4p_path, "rb") as f:
            im4p = pyimg4.IM4P(f.read())
        if im4p.payload.compression:
            im4p.payload.decompress()
        return bytes(im4p.payload.data)
    except Exception:
        img4_bin = _find_img4()
        tmp = im4p_path + ".raw.tmp"
        subprocess.check_call([img4_bin, "-i", im4p_path, "-o", tmp], env=a10_host.tool_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(tmp, "rb") as f:
            data = f.read()
        os.remove(tmp)
        return data

class DTNode:
    def __init__(self):
        self.props: dict[str, tuple[bytes, int]] = {}
        self.children: list[DTNode] = []

    @property
    def name(self) -> str:
        raw = self.props.get("name", (b"", 0))[0]
        return raw.split(b"\x00", 1)[0].decode("latin1", errors="replace")

def parse_dt(data: bytes, offset: int = 0) -> tuple[DTNode, int]:
    n_props, n_children = struct.unpack_from("<II", data, offset)
    offset += 8
    node = DTNode()
    for _ in range(n_props):
        name = data[offset : offset + 32].split(b"\x00", 1)[0].decode("latin1", errors="replace")
        length_flags = struct.unpack_from("<I", data, offset + 32)[0]
        length = length_flags & 0x7FFFFFFF
        flags = length_flags & 0x80000000
        offset += 36
        node.props[name] = (data[offset : offset + length], flags)
        offset = (offset + length + 3) & ~3
    for _ in range(n_children):
        child, offset = parse_dt(data, offset)
        node.children.append(child)
    return node, offset

def serialize_dt(node: DTNode) -> bytes:
    out = bytearray(struct.pack("<II", len(node.props), len(node.children)))
    for name, (val, flags) in node.props.items():
        nb = name.encode("latin1")[:31]
        out += nb + b"\x00" * (32 - len(nb))
        out += struct.pack("<I", len(val) | flags)
        out += val + b"\x00" * ((4 - (len(val) & 3)) & 3)
    for c in node.children:
        out += serialize_dt(c)
    return bytes(out)

def index_dt(node: DTNode, prefix: str = "", out: dict[str, DTNode] | None = None) -> dict[str, DTNode]:
    if out is None:
        out = {}
    cur = f"{prefix}/{node.name}" if prefix else f"/{node.name}"
    out[cur] = node
    for c in node.children:
        index_dt(c, cur, out)
    return out

def max_phandle(node: DTNode) -> int:
    m = 0
    if "AAPL,phandle" in node.props and len(node.props["AAPL,phandle"][0]) == 4:
        m = max(m, struct.unpack("<I", node.props["AAPL,phandle"][0])[0])
    for c in node.children:
        m = max(m, max_phandle(c))
    return m

def renumber_phandles(node: DTNode, counter: list[int]) -> None:
    if "AAPL,phandle" in node.props and len(node.props["AAPL,phandle"][0]) == 4:
        _, flags = node.props["AAPL,phandle"]
        node.props["AAPL,phandle"] = (struct.pack("<I", counter[0]), flags)
        counter[0] += 1
    for c in node.children:
        renumber_phandles(c, counter)

def get_phandle(node: DTNode) -> int | None:
    if "AAPL,phandle" in node.props and len(node.props["AAPL,phandle"][0]) == 4:
        return struct.unpack("<I", node.props["AAPL,phandle"][0])[0]
    return None

def rename_prop(node: DTNode, old: str, new: str) -> bool:
    if old not in node.props:
        return False
    items = [(new if k == old else k, v) for k, v in node.props.items()]
    node.props = dict(items)
    return True

PROPS_17 = [
    ("/device-tree", "device-tree-tag"),
    ("/device-tree/filesystems", "e-apfs"),
    ("/device-tree/product", "app-macho-architecture"),
    ("/device-tree/product", "partition-style"),
    ("/device-tree/defaults", "trm-enabled"),
    ("/device-tree/defaults", "trm-profile"),
    ("/device-tree/chosen", "cl4-entropy"),
    ("/device-tree/chosen", "host-os-information"),
    ("/device-tree/arm-io/ave", "reg"),
]
NODES_17 = [
    "/device-tree/chosen/dynamic-object-map",
    "/device-tree/machine-timeouts",
]

PROPS_18 = [
    ("/device-tree", "device-tree-tag"),
    ("/device-tree/chosen", "darwinos-security-environment"),
    ("/device-tree/chosen", "repair-environment"),
    ("/device-tree/chosen", "repair-history"),
    ("/device-tree/chosen", "sidp-rom-manifest-hash"),
    ("/device-tree/chosen", "unrestricted-subsystem-root"),
    ("/device-tree/product", "has-virtualization"),
    ("/device-tree/product", "exclaves-enabled"),
    ("/device-tree/product", "has-exclaves"),
    ("/device-tree/product/audio", "supports-auto-mic-mode"),
]
NODES_18 = [
    "/device-tree/osenvironments/embedded-darwinos-environment",
    "/device-tree/osenvironments/macos-darwinos-environment",
    "/device-tree/osenvironments/trusted-darwinos-environment",
    "/device-tree/osenvironments/repair-environment",
    "/device-tree/osenvironments/recovery-environment/image4-allow-magazine-updates",
]

def build_dt(base_im4p: str, dt17_im4p: str, dt18_im4p: str, out_bin: str, eapfs: bool = True, watch_off: bool = True) -> None:
    base_root, _ = parse_dt(extract_im4p_payload(base_im4p))
    d17_root, _  = parse_dt(extract_im4p_payload(dt17_im4p))
    d18_root, _  = parse_dt(extract_im4p_payload(dt18_im4p))

    B = index_dt(base_root)
    D17 = index_dt(d17_root)
    D18 = index_dt(d18_root)
    counter = [max_phandle(base_root) + 1]

    for path, prop in PROPS_17:
        if prop == "e-apfs" and not eapfs:
            continue
        if path not in B or path not in D17 or prop not in D17[path].props:
            raise RuntimeError(f"DT17 missing {path}:{prop}")
        B[path].props[prop] = D17[path].props[prop]

    for path in NODES_17:
        if path in B:
            continue
        parent = path.rsplit("/", 1)[0]
        if parent not in B or path not in D17:
            raise RuntimeError(f"DT17 missing node {path} or parent {parent}")
        clone = copy.deepcopy(D17[path])
        renumber_phandles(clone, counter)
        B[parent].children.append(clone)
        index_dt(clone, parent, B)

    renames = [
        ("/device-tree/product", "gps-capable", "gps-capable-off"),
        ("/device-tree/arm-io/uart2/gps", "compatible", "compatible-off"),
        ("/device-tree/arm-io/uart2/gps", "device_type", "device_type-off"),
    ]
    if watch_off:
        renames.insert(0, ("/device-tree/product", "watch-companion", "watch-companion-off"))
    for path, old, new in renames:
        if path in B:
            rename_prop(B[path], old, new)

    for path, prop in PROPS_18:
        if path not in B or path not in D18 or prop not in D18[path].props:
            raise RuntimeError(f"DT18 missing {path}:{prop}")
        B[path].props[prop] = D18[path].props[prop]

    src_sd = D18["/device-tree/defaults"].props["serial-device"]
    donor_ph = struct.unpack("<I", src_sd[0])[0]
    target_path = next((p for p, n in D18.items() if get_phandle(n) == donor_ph), None)
    if not target_path or target_path not in B or get_phandle(B[target_path]) is None:
        raise RuntimeError(f"DT18 cannot remap serial-device phandle {donor_ph:#x} ({target_path})")
    base_ph = get_phandle(B[target_path])
    B["/device-tree/defaults"].props["serial-device"] = (struct.pack("<I", base_ph), src_sd[1])
    print(f"DT18 serial-device remapped: {target_path} ({donor_ph:#x} -> {base_ph:#x})")

    for path in NODES_18:
        if path in B:
            continue
        parent = path.rsplit("/", 1)[0]
        if parent not in B or path not in D18:
            raise RuntimeError(f"DT18 missing node {path} or parent {parent}")
        clone = copy.deepcopy(D18[path])
        renumber_phandles(clone, counter)
        B[parent].children.append(clone)
        index_dt(clone, parent, B)

    raw = serialize_dt(base_root)
    chk, end_off = parse_dt(raw)
    assert end_off == len(raw), f"DT roundtrip mismatch {end_off} != {len(raw)}"
    os.makedirs(os.path.dirname(os.path.abspath(out_bin)), exist_ok=True)
    with open(out_bin, "wb") as f:
        f.write(raw)
    model_str = B["/device-tree"].props["model"][0].rstrip(b"\x00").decode("latin1")
    print(f"OK built {out_bin} ({len(raw)} bytes, model={model_str}, phandles up to {counter[0]-1})")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--dt17", required=True)
    ap.add_argument("--dt18", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-eapfs", action="store_true")
    args = ap.parse_args()
    build_dt(args.base, args.dt17, args.dt18, args.out, eapfs=not args.no_eapfs)
