from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import a10_host


ROOT = "/device-tree"
HANDLE = "AAPL,phandle"
HEADER = struct.Struct("<II")
PROPERTY = struct.Struct("<32sI")
CELL = struct.Struct("<I")
INDIRECT = 1 << 31


def extract_im4p_payload(im4p_path: str) -> bytes:
    try:
        import pyimg4
        payload = pyimg4.IM4P(Path(im4p_path).read_bytes()).payload
        raw = bytes(payload.data)
        if raw.startswith(b"complzss") and len(raw) >= 0x180:
            import lzss
            cmp_len = int.from_bytes(raw[0x10:0x14], "big")
            return bytes(lzss.decompress(raw[0x180 : (0x180 + cmp_len) if cmp_len > 0 else len(raw)]))
        if payload.compression:
            payload.decompress()
        return bytes(payload.data)
    except Exception:
        tool = a10_host.find_host_bin("img4") or "img4"
        with TemporaryDirectory() as folder:
            raw = Path(folder) / "tree.bin"
            subprocess.run([tool, "-i", im4p_path, "-o", str(raw)], check=True,
                           env=a10_host.tool_env(), stdout=subprocess.DEVNULL)
            return raw.read_bytes()


def _string(raw: bytes) -> str:
    return raw.partition(b"\0")[0].decode("latin1")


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
        node.props[name] = data[start:end], size & INDIRECT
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


def _paths(node: DTNode, prefix: str = ""):
    path = f"{prefix}/{node.name}"
    yield path, node
    for child in node.children:
        yield from _paths(child, path)


def _handles(root: DTNode) -> dict[int, str]:
    paths = {}
    for path, node in _paths(root):
        handle = get_phandle(node)
        if handle is None:
            continue
        if handle in (0, 0xffffffff) or handle in paths:
            raise ValueError(f"Invalid or duplicate phandle {handle} at {path}")
        paths[handle] = path
    return paths


def max_phandle(node: DTNode) -> int:
    return max(get_phandle(n) or 0 for n in node.walk())


def renumber_phandles(node: DTNode, counter: list[int]) -> None:
    for entry in node.walk():
        if HANDLE in entry.props:
            entry.props[HANDLE] = CELL.pack(counter[0]), entry.props[HANDLE][1]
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
            "cl4-entropy", "sidp-rom-manifest-hash", "darwinos-security-environment",
            "unrestricted-subsystem-root",
        }
    if branch == "defaults":
        return key.startswith("trm-")
    if branch == "product":
        if key.startswith(("ui-", "artwork-", "medusa-")) or "-cam-" in key:
            return False
        return key in {
            "partition-style", "app-macho-architecture", "has-virtualization",
            "has-exclaves", "exclaves-enabled",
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
    for branch in ("chosen", "defaults", "filesystems", "product", "product/audio",
                   "osenvironments", "machine-timeouts"):
        path = f"{ROOT}/{branch}"
        source = donor[path].props
        target = base[path].props
        additions = source.keys() - target.keys()
        for key in sorted(additions, key=lambda k: ("exclaves" in k, k)):
            if _os_property(branch, key, eapfs):
                target[key] = source[key]


def _extend_ave(base: Tree, older: Tree, newer: Tree) -> None:
    path = f"{ROOT}/arm-io/ave"
    registers = base[path].props["reg"][0]
    proposed = older[path].props["reg"]
    if proposed != newer[path].props["reg"] or not proposed[0].startswith(registers):
        raise ValueError("Donor AVE register map conflicts with existing ranges")
    if len(proposed[0]) % 16 or not registers:
        raise ValueError("Malformed AVE register map")
    base[path].props["reg"] = proposed


def _remap_serial(base: Tree, donor: Tree) -> None:
    defaults = f"{ROOT}/defaults"
    raw, flags = donor[defaults].props["serial-device"]
    if len(raw) != CELL.size:
        raise ValueError("Malformed serial-device reference")
    original, = CELL.unpack(raw)
    path = _handles(donor[ROOT]).get(original)
    if path not in base or not path.removeprefix(f"{ROOT}/arm-io/uart").isdigit():
        raise ValueError(f"Unresolved donor serial device {original:#x} at {path}")
    handle = get_phandle(base[path])
    if handle is None:
        raise ValueError(f"Missing base phandle for {path}")
    base[defaults].props["serial-device"] = CELL.pack(handle), flags
    print(f"DT18 serial-device remapped: {path} ({original:#x} -> {handle:#x})")


def _disable_peripherals(base: Tree, watch_off: bool) -> None:
    product = base[f"{ROOT}/product"]
    rename_prop(product, "gps-capable", "gps-capable-off")
    if watch_off:
        rename_prop(product, "watch-companion", "watch-companion-off")
    gps = base.get(f"{ROOT}/arm-io/uart2/gps")
    if gps is not None:
        for key in ("compatible", "device_type"):
            rename_prop(gps, key, key + "-off")


def _load_tree(path: str) -> dict[str, DTNode]:
    data = extract_im4p_payload(path)
    root, end = parse_dt(data)
    if end != len(data) or root.name != "device-tree":
        raise ValueError(f"Unexpected DeviceTree payload in {path}")
    return index_dt(root)


def build_dt(base_im4p: str, dt17_im4p: str, dt18_im4p: str, out_bin: str,
             eapfs: bool = True, watch_off: bool = True) -> None:
    base = _load_tree(base_im4p)
    older = _load_tree(dt17_im4p)
    newer = _load_tree(dt18_im4p)
    root = base[ROOT]
    counter = [max_phandle(root) + 1]
    root.props["device-tree-tag"] = newer[ROOT].props["device-tree-tag"]
    for donor in (older, newer):
        _merge_os(base, donor, counter, eapfs)
    _extend_ave(base, older, newer)
    _remap_serial(base, newer)
    _disable_peripherals(base, watch_off)
    handles = _handles(root)
    model = _string(root.props["model"][0])
    data = serialize_dt(root)
    decoded, end = parse_dt(data)
    if end != len(data) or decoded != root:
        raise ValueError("DeviceTree failed round-trip validation")
    output = Path(out_bin)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    print(f"OK built {output} ({len(data)} bytes, model={model}, phandles up to {max(handles)})")


def main() -> None:
    parser = argparse.ArgumentParser()
    for option in ("base", "dt17", "dt18", "out"):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--no-eapfs", action="store_true")
    args = parser.parse_args()
    build_dt(args.base, args.dt17, args.dt18, args.out, eapfs=not args.no_eapfs)


if __name__ == "__main__":
    main()
