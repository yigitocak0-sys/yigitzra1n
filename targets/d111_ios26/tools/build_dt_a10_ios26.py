#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = "/device-tree"
HANDLE = "AAPL,phandle"
HEADER = struct.Struct("<II")
PROPERTY = struct.Struct("<32sI")
CELL = struct.Struct("<I")
INDIRECT = 1 << 31

BOARD_CONFIGS: dict[str, dict[str, str]] = {
    "d111ap": {
        "model": "D111AP",
        "product_type": "iPhone9,4",
        "platform": "t8010",
    },
    "d101ap": {
        "model": "D101AP",
        "product_type": "iPhone9,3",
        "platform": "t8010",
    },
    "d11ap": {
        "model": "D11AP",
        "product_type": "iPhone9,2",
        "platform": "t8010",
    },
    "d10ap": {
        "model": "D10AP",
        "product_type": "iPhone9,1",
        "platform": "t8010",
    },
}


def _find_img4_bin() -> str | None:
    try:
        tools_dir = Path(__file__).resolve().parent
        v5_root = tools_dir.parents[2]
        sys.path.insert(0, str(v5_root / "targets" / "d111_ios18" / "tools"))
        import a10_host
        found = a10_host.find_host_bin("img4")
        if found:
            return found
    except Exception:
        pass
    import shutil
    return shutil.which("img4")


def _der_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _der_tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(body)) + body


def _der_read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset >= len(data):
        raise ValueError(f"Truncated DER tag at {offset}")
    tag = data[offset]
    offset += 1
    if offset >= len(data):
        raise ValueError(f"Truncated DER length at {offset}")
    first = data[offset]
    offset += 1
    if first < 0x80:
        length = first
    else:
        count = first & 0x7F
        if count == 0 or offset + count > len(data):
            raise ValueError(f"Unsupported or truncated DER length at {offset}")
        length = int.from_bytes(data[offset:offset + count], "big")
        offset += count
    end = offset + length
    if end > len(data):
        raise ValueError(f"Truncated DER value at {offset}")
    return tag, data[offset:end], end


def wrap_im4p(payload: bytes, fourcc: str = "dtre", description: str = "EmbeddedDeviceTrees") -> bytes:
    tag_bytes = fourcc.encode("ascii")
    if len(tag_bytes) != 4:
        raise ValueError(f"IM4P type must be 4 ASCII chars, got {fourcc!r}")
    desc_bytes = description.encode("ascii", errors="replace")
    body = (
        _der_tlv(0x16, b"IM4P")
        + _der_tlv(0x16, tag_bytes)
        + _der_tlv(0x16, desc_bytes)
        + _der_tlv(0x04, payload)
    )
    return _der_tlv(0x30, body)


def parse_im4p_der(blob: bytes) -> tuple[str, str, bytes]:
    seq_tag, seq_body, seq_end = _der_read_tlv(blob, 0)
    if seq_tag != 0x30 or seq_end != len(blob):
        raise ValueError("Invalid IM4P outer SEQUENCE")
    magic_tag, magic, off = _der_read_tlv(seq_body, 0)
    if magic_tag != 0x16 or magic != b"IM4P":
        raise ValueError("Not an IM4P container")
    type_tag, fourcc, off = _der_read_tlv(seq_body, off)
    if type_tag != 0x16 or len(fourcc) != 4:
        raise ValueError("Invalid IM4P type")
    desc_tag, desc, off = _der_read_tlv(seq_body, off)
    if desc_tag != 0x16:
        raise ValueError("Invalid IM4P description")
    pay_tag, payload, off = _der_read_tlv(seq_body, off)
    if pay_tag != 0x04:
        raise ValueError("Invalid IM4P payload octet string")
    return fourcc.decode("ascii"), desc.decode("ascii", errors="replace"), payload


def extract_dt_payload(input_path: str) -> bytes:
    raw_bytes = Path(input_path).read_bytes()
    # Check if already a raw DeviceTree binary rather than DER IM4P
    if raw_bytes[:1] != b"\x30":
        return raw_bytes
    try:
        import pyimg4
        payload = pyimg4.IM4P(raw_bytes).payload
        raw = bytes(payload.data)
        if raw.startswith(b"complzss") and len(raw) >= 0x180:
            import lzss
            cmp_len = int.from_bytes(raw[0x10:0x14], "big")
            end = (0x180 + cmp_len) if cmp_len > 0 else len(raw)
            return bytes(lzss.decompress(raw[0x180:end]))
        if payload.compression:
            payload.decompress()
        return bytes(payload.data)
    except Exception:
        pass
    img4_tool = _find_img4_bin()
    if img4_tool:
        with TemporaryDirectory() as folder:
            out_bin = Path(folder) / "tree.bin"
            subprocess.run(
                [img4_tool, "-i", input_path, "-o", str(out_bin)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return out_bin.read_bytes()
    _, _, payload_bytes = parse_im4p_der(raw_bytes)
    return payload_bytes


def _string(raw: bytes) -> str:
    return raw.partition(b"\0")[0].decode("latin1")


def _cstr(text: str) -> bytes:
    return text.encode("latin1") + b"\0"


@dataclass
class DTNode:
    props: dict[str, tuple[bytes, int]] = field(default_factory=dict)
    children: list[DTNode] = field(default_factory=list)

    @property
    def name(self) -> str:
        return _string(self.props.get("name", (b"", 0))[0])

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


def parse_dt(data: bytes, offset: int = 0) -> tuple[DTNode, int]:
    if offset < 0 or offset + HEADER.size > len(data):
        raise ValueError(f"Missing node header at {offset}")
    properties, children = HEADER.unpack_from(data, offset)
    offset += HEADER.size
    node = DTNode()
    for _ in range(properties):
        if offset + PROPERTY.size > len(data):
            raise ValueError(f"Truncated property header at {offset}")
        raw, size = PROPERTY.unpack_from(data, offset)
        name = _string(raw)
        if not name or name in node.props:
            raise ValueError(f"Invalid or repeated property {name!r} at {offset}")
        start = offset + PROPERTY.size
        end = start + (size & ~INDIRECT)
        offset = (end + 3) & ~3
        if offset > len(data):
            raise ValueError(f"Truncated value for {name} at {start}")
        node.props[name] = (data[start:end], size & INDIRECT)
    for _ in range(children):
        child, offset = parse_dt(data, offset)
        node.children.append(child)
    return node, offset


def serialize_dt(node: DTNode) -> bytes:
    result = bytearray()
    for entry in node.walk():
        result.extend(HEADER.pack(len(entry.props), len(entry.children)))
        for key, (value, flags) in entry.props.items():
            encoded = key.encode("latin1")
            if len(encoded) > 32 or b"\0" in encoded:
                raise ValueError(f"Invalid property name {key!r}")
            result.extend(PROPERTY.pack(encoded, flags | len(value)))
            result.extend(value)
            result.extend(bytes(-len(value) % 4))
    return bytes(result)


def _paths(node: DTNode, prefix: str = ""):
    path = f"{prefix}/{node.name}"
    yield path, node
    for child in node.children:
        yield from _paths(child, path)


def index_dt(node: DTNode, prefix: str = "", out: dict[str, DTNode] | None = None) -> dict[str, DTNode]:
    result = {} if out is None else out
    for path, entry in _paths(node, prefix):
        if "/" in entry.name or not entry.name:
            raise ValueError(f"Ambiguous DeviceTree path {path}")
        result[path] = entry
    return result


def get_phandle(node: DTNode) -> int | None:
    if HANDLE not in node.props:
        return None
    raw, _ = node.props[HANDLE]
    if len(raw) != CELL.size:
        raise ValueError(f"Malformed phandle on {node.name}")
    return CELL.unpack(raw)[0]


def _handles(root: DTNode) -> dict[int, str]:
    paths: dict[int, str] = {}
    for path, node in _paths(root):
        handle = get_phandle(node)
        if handle is None:
            continue
        if handle in (0, 0xFFFFFFFF) or handle in paths:
            raise ValueError(f"Invalid or duplicate phandle {handle} at {path}")
        paths[handle] = path
    return paths


def max_phandle(node: DTNode) -> int:
    return max(get_phandle(n) or 0 for n in node.walk())


def renumber_phandles(node: DTNode, counter: list[int]) -> None:
    for entry in node.walk():
        if HANDLE in entry.props:
            entry.props[HANDLE] = (CELL.pack(counter[0]), entry.props[HANDLE][1])
            counter[0] += 1


def rename_prop(node: DTNode, old: str, new: str) -> bool:
    if old not in node.props:
        return False
    if new in node.props:
        raise ValueError(f"Property {new} already exists on {node.name}")
    node.props = {new if k == old else k: v for k, v in node.props.items()}
    return True


def _os_property(branch: str, key: str, eapfs: bool) -> bool:
    if branch == "chosen":
        if key in {"unique-device-id", "boot-type"}:
            return False
        return key.startswith(("host-os-", "repair-")) or key in {
            "cl4-entropy",
            "sidp-rom-manifest-hash",
            "darwinos-security-environment",
            "unrestricted-subsystem-root",
            "image4-cert-type",
        }
    if branch == "defaults":
        return key.startswith("trm-")
    if branch == "product":
        if key.startswith(("ui-", "artwork-", "medusa-")) or "-cam-" in key:
            return False
        return key in {
            "partition-style",
            "app-macho-architecture",
            "has-virtualization",
            "has-exclaves",
            "exclaves-enabled",
        }
    if branch == "product/audio":
        return key == "supports-auto-mic-mode"
    if branch == "filesystems":
        return eapfs and key == "e-apfs"
    if branch == "machine-timeouts":
        return key.startswith(("interrupt-masked", "sched-preemption-disable"))
    return False


def _node_priority(branch: str) -> int | None:
    if branch in {"chosen/dynamic-object-map", "machine-timeouts"}:
        return 0
    if branch.startswith("osenvironments/"):
        name = branch.split("/", 1)[1]
        if "/" not in name and name.endswith("-darwinos-environment"):
            return 1
        if name == "repair-environment":
            return 2
        if name == "recovery-environment/image4-allow-magazine-updates":
            return 3
    return None


def _copy_os_node(branch: str, source: DTNode) -> DTNode:
    copied = DTNode()
    for key, value in source.props.items():
        if key in {"name", HANDLE} or _os_property(branch, key, True):
            copied.props[key] = value
        elif branch.startswith("osenvironments/") and key in {"property_name", "value"}:
            copied.props[key] = value
    if branch.startswith("osenvironments/") and branch.count("/") == 1:
        environment = source.name.removesuffix("-environment") + "-env"
        for child in source.children:
            target = _string(child.props.get("property_name", (b"", 0))[0])
            if child.name not in {f"set-{environment}", "set-unrestricted-subsystem-root"}:
                continue
            if "value" not in child.props or not _os_property("chosen", target, True):
                raise ValueError(f"Invalid environment property at {branch}/{child.name}")
            copied.children.append(_copy_os_node(f"{branch}/{child.name}", child))
    return copied


Tree = dict[str, DTNode]


def _add_os_nodes(base: Tree, donor: Tree, counter: list[int]) -> None:
    additions = []
    for path in donor.keys() - base.keys():
        branch = path.removeprefix(ROOT + "/")
        priority = _node_priority(branch)
        if priority is not None:
            additions.append((priority, branch, path))
    for _, branch, path in sorted(additions):
        parent = path.rpartition("/")[0]
        if parent not in base:
            raise ValueError(f"Missing base parent {parent}")
        subtree = _copy_os_node(branch, donor[path])
        renumber_phandles(subtree, counter)
        base[parent].children.append(subtree)
        index_dt(subtree, parent, base)


def _merge_os(base: Tree, donor: Tree, counter: list[int], eapfs: bool) -> None:
    _add_os_nodes(base, donor, counter)
    for branch in (
        "chosen",
        "defaults",
        "filesystems",
        "product",
        "product/audio",
        "osenvironments",
        "machine-timeouts",
    ):
        path = f"{ROOT}/{branch}"
        if path not in donor or path not in base:
            continue
        source = donor[path].props
        target = base[path].props
        additions = source.keys() - target.keys()
        for key in sorted(additions, key=lambda k: ("exclaves" in k, k)):
            if _os_property(branch, key, eapfs):
                target[key] = source[key]


def _extend_ave(base: Tree, donor18: Tree) -> None:
    path = f"{ROOT}/arm-io/ave"
    registers = base[path].props["reg"][0]
    proposed = donor18[path].props["reg"]
    if not proposed[0].startswith(registers):
        raise ValueError("Donor AVE register map conflicts with existing ranges")
    if len(proposed[0]) % 16 or not registers:
        raise ValueError("Malformed AVE register map")
    base[path].props["reg"] = proposed


def _remap_serial(base: Tree, donor18: Tree) -> None:
    defaults = f"{ROOT}/defaults"
    raw, flags = donor18[defaults].props["serial-device"]
    if len(raw) != CELL.size:
        raise ValueError("Malformed serial-device reference")
    (original,) = CELL.unpack(raw)
    path = _handles(donor18[ROOT]).get(original)
    if path not in base or not path.removeprefix(f"{ROOT}/arm-io/uart").isdigit():
        raise ValueError(f"Unresolved donor serial device {original:#x} at {path}")
    handle = get_phandle(base[path])
    if handle is None:
        raise ValueError(f"Missing base phandle for {path}")
    base[defaults].props["serial-device"] = (CELL.pack(handle), flags)
    print(f"DT18 serial-device remapped: {path} ({original:#x} -> {handle:#x})")


def _apply_ios26_deltas(base: Tree, board_cfg: dict[str, str], donor26: Tree | None) -> None:
    apcie_path = f"{ROOT}/arm-io/apcie"
    if apcie_path in base and "domain-id" not in base[apcie_path].props:
        val = (CELL.pack(0), 0)
        if donor26 is not None and apcie_path in donor26 and "domain-id" in donor26[apcie_path].props:
            val = donor26[apcie_path].props["domain-id"]
        base[apcie_path].props["domain-id"] = val

    wlan_path = f"{ROOT}/arm-io/apcie/pci-bridge2/wlan"
    if wlan_path in base and "built-in" not in base[wlan_path].props:
        base[wlan_path].props["built-in"] = (b"", 0)

    pmp_path = f"{ROOT}/arm-io/pmp"
    if pmp_path in base and "sram-index" not in base[pmp_path].props:
        val = (CELL.pack(1), 0)
        if donor26 is not None and pmp_path in donor26 and "sram-index" in donor26[pmp_path].props:
            val = donor26[pmp_path].props["sram-index"]
        base[pmp_path].props["sram-index"] = val

    chosen = base[f"{ROOT}/chosen"].props
    if "image4-cert-type" not in chosen:
        val = (CELL.pack(0), 0)
        if donor26 is not None and f"{ROOT}/chosen" in donor26 and "image4-cert-type" in donor26[f"{ROOT}/chosen"].props:
            val = donor26[f"{ROOT}/chosen"].props["image4-cert-type"]
        chosen["image4-cert-type"] = val

    target_seed_len = 256
    if donor26 is not None and f"{ROOT}/chosen" in donor26 and "random-seed" in donor26[f"{ROOT}/chosen"].props:
        donor_seed_len = len(donor26[f"{ROOT}/chosen"].props["random-seed"][0])
        if donor_seed_len > target_seed_len:
            target_seed_len = donor_seed_len
    seed_raw, seed_flags = chosen.get("random-seed", (b"", 0))
    if len(seed_raw) < target_seed_len:
        chosen["random-seed"] = (seed_raw.ljust(target_seed_len, b"\x00"), seed_flags)

    product = base[f"{ROOT}/product"].props
    identity_props = {
        "fdr-product-type": _cstr(board_cfg["product_type"]),
        "sub-product-type": _cstr(board_cfg["product_type"]),
        "unique-model": _cstr(board_cfg["model"]),
    }
    for key, raw_val in identity_props.items():
        if key not in product:
            product[key] = (raw_val, 0)

    # iOS 17.7 SEP lacks iOS 26 ACM TRM properties, causing IOAccessoryTRM to fail closed
    # (SupervisedTransportsRestricted=Yes) and block Lightning USB enumeration/Finder.
    # Setting /defaults/trm-enabled=0 disables kIOPortFeatureTRM cleanly without kernel patches.
    defaults_path = f"{ROOT}/defaults"
    if defaults_path in base:
        base[defaults_path].props["trm-enabled"] = (CELL.pack(0), 0)


def _disable_peripherals(base: Tree, watch_off: bool) -> None:
    product = base[f"{ROOT}/product"]
    rename_prop(product, "gps-capable", "gps-capable-off")
    if watch_off:
        rename_prop(product, "watch-companion", "watch-companion-off")
    gps = base.get(f"{ROOT}/arm-io/uart2/gps")
    if gps is not None:
        for key in ("compatible", "device_type"):
            rename_prop(gps, key, key + "-off")


def _load_tree(path: str) -> Tree:
    data = extract_dt_payload(path)
    root, end = parse_dt(data)
    if end != len(data) or root.name != "device-tree":
        raise ValueError(f"Unexpected DeviceTree payload in {path} (end={end}, len={len(data)})")
    return index_dt(root)


def verify_dt_bytes(data: bytes, expected_root: DTNode | None = None) -> tuple[int, int, str, int]:
    decoded, end = parse_dt(data)
    if end != len(data):
        raise ValueError(f"Trailing bytes after DeviceTree: parsed {end} of {len(data)}")
    if decoded.name != "device-tree":
        raise ValueError(f"Unexpected root node name: {decoded.name!r}")
    if expected_root is not None and decoded != expected_root:
        raise ValueError("DeviceTree failed round-trip equality validation")
    paths = index_dt(decoded)
    handles = _handles(decoded)
    model = _string(decoded.props["model"][0])
    prop_count = sum(len(n.props) for n in decoded.walk())
    max_h = max(handles) if handles else 0
    return len(paths), prop_count, model, max_h


def build_dt_ios26(
    board: str,
    dt15_path: str,
    dt18_path: str,
    dt26_path: str | None = None,
    out_bin: str | None = None,
    out_im4p: str | None = None,
    verify_only: bool = False,
    eapfs: bool = True,
    watch_off: bool = True,
) -> bytes:
    board_cfg = BOARD_CONFIGS[board]
    base = _load_tree(dt15_path)
    donor18 = _load_tree(dt18_path)
    donor26 = _load_tree(dt26_path) if dt26_path else None

    root = base[ROOT]
    base_model = _string(root.props.get("model", (b"", 0))[0])
    if base_model != board_cfg["product_type"]:
        raise ValueError(
            f"Base DT model {base_model!r} does not match --board {board} ({board_cfg['product_type']!r})"
        )

    counter = [max_phandle(root) + 1]
    tag_prop = donor18[ROOT].props["device-tree-tag"]
    root.props["device-tree-tag"] = tag_prop
    tag_str = _string(tag_prop[0])

    _merge_os(base, donor18, counter, eapfs=eapfs)
    _extend_ave(base, donor18)
    _remap_serial(base, donor18)
    _apply_ios26_deltas(base, board_cfg, donor26)
    _disable_peripherals(base, watch_off=watch_off)

    data = serialize_dt(root)
    node_count, prop_count, model, max_h = verify_dt_bytes(data, expected_root=root)

    if verify_only:
        print(
            f"OK verified {board} ({len(data)} bytes, {node_count} nodes, "
            f"{prop_count} props, model={model}, tag={tag_str}, max_phandle={max_h})"
        )
        return data

    if out_bin:
        bin_path = Path(out_bin)
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        bin_path.write_bytes(data)
        print(f"OK wrote bin {bin_path} ({len(data)} bytes)")

    if out_im4p:
        im4p_bytes = wrap_im4p(data, fourcc="dtre", description=tag_str)
        fourcc, desc, rt_payload = parse_im4p_der(im4p_bytes)
        if fourcc != "dtre" or rt_payload != data:
            raise ValueError("IM4P round-trip verification failed")
        im4p_path = Path(out_im4p)
        im4p_path.parent.mkdir(parents=True, exist_ok=True)
        im4p_path.write_bytes(im4p_bytes)
        print(f"OK wrote im4p {im4p_path} ({len(im4p_bytes)} bytes, type={fourcc}, desc={desc})")

    print(
        f"OK built {board} ({len(data)} bytes, {node_count} nodes, "
        f"{prop_count} props, model={model}, tag={tag_str}, max_phandle={max_h})"
    )
    return data


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Dynamic iOS 26.7.5 A10 DeviceTree builder (from Apple 15.8.8 + 18.7.13 + optional 26.7.5 DTs)"
    )
    parser.add_argument("--board", required=True, choices=tuple(BOARD_CONFIGS.keys()))
    parser.add_argument("--dt15", help="Base iOS 15.8.8 DeviceTree (.im4p or raw .bin)")
    parser.add_argument("--dt18", help="Donor iPadOS 18.7.13 DeviceTree (.im4p or raw .bin)")
    parser.add_argument("--dt26", help="Optional donor iPadOS 26.7.5 DeviceTree (.im4p or raw .bin)")
    parser.add_argument("--out-bin", help="Output raw DeviceTree binary path")
    parser.add_argument("--out-im4p", help="Output IM4P (type=dtre) path")
    parser.add_argument("--verify-only", action="store_true", help="Verify only without writing outputs")
    args = parser.parse_args()

    if args.verify_only and not (args.dt15 and args.dt18):
        target = args.out_im4p or args.out_bin
        if not target:
            parser.error("--verify-only requires either (--dt15 and --dt18) or an existing --out-bin/--out-im4p")
        raw = extract_dt_payload(target)
        node_count, prop_count, model, max_h = verify_dt_bytes(raw)
        expected_model = BOARD_CONFIGS[args.board]["product_type"]
        if model != expected_model:
            raise ValueError(f"Verified model {model!r} != expected {expected_model!r}")
        print(
            f"OK verified {target} ({len(raw)} bytes, {node_count} nodes, "
            f"{prop_count} props, model={model}, max_phandle={max_h})"
        )
        return

    if not (args.dt15 and args.dt18):
        parser.error("--dt15 and --dt18 are required to build a DeviceTree")

    build_dt_ios26(
        board=args.board,
        dt15_path=args.dt15,
        dt18_path=args.dt18,
        dt26_path=args.dt26,
        out_bin=args.out_bin,
        out_im4p=args.out_im4p,
        verify_only=args.verify_only,
    )


if __name__ == "__main__":
    main()
