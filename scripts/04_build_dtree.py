#!/usr/bin/env python3
from __future__ import annotations
import argparse
import hashlib
import struct
import sys
import zipfile
from pathlib import Path
import pyimg4

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
from pyimg4_compat import decompress_im4p_payload

class DTNode:
    def __init__(self):
        self.props = {}
        self.children = []

    @property
    def name(self) -> str:
        raw = self.props.get("name", (b"", 0))[0]
        return raw.split(b"\x00", 1)[0].decode("latin1", errors="replace")

def parse_dt(data: bytes, offset: int = 0):
    n_props, n_children = struct.unpack_from("<II", data, offset)
    offset += 8
    node = DTNode()
    for _ in range(n_props):
        name = data[offset : offset + 32].split(b"\x00", 1)[0].decode("latin1", errors="replace")
        length_flags = struct.unpack_from("<I", data, offset + 32)[0]
        length = length_flags & 0x7FFFFFFF
        offset += 36
        node.props[name] = (data[offset : offset + length], length_flags & 0x80000000)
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

def build_path_map(node: DTNode, prefix: str = "", out=None) -> dict:
    if out is None:
        out = {}
    cur = f"{prefix}/{node.name}" if prefix else f"/{node.name}"
    out[cur] = node
    for c in node.children:
        build_path_map(c, cur, out)
    return out

def chrp_checksum(hdr16: bytearray) -> int:
    s = hdr16[0] + sum(hdr16[2:16])
    while s > 0xFF:
        s = (s >> 8) + (s & 0xFF)
    return s

def make_chrp_header(sig: int, blocks16: int, name: bytes) -> bytes:
    hdr = bytearray(16)
    hdr[0] = sig
    struct.pack_into("<H", hdr, 2, blocks16)
    hdr[4 : 4 + len(name)] = name[:12]
    hdr[1] = chrp_checksum(hdr)
    return bytes(hdr)

def build_valid_chrp_nvram(size: int = 0x2000) -> bytes:
    buf = bytearray(size)
    buf[0:16] = make_chrp_header(0x5A, 2, b"nvram")
    struct.pack_into("<I", buf, 20, 1)
    common_blocks = 0x80
    buf[0x20:0x30] = make_chrp_header(0x70, common_blocks, b"common")
    sys_off = 0x20 + (common_blocks << 4)
    sys_blocks = (size - sys_off) >> 4
    buf[sys_off : sys_off + 16] = make_chrp_header(0x70, sys_blocks, b"system")
    s1, s2 = 1, 0
    for b in buf[0x14:size]:
        s1 = (s1 + b) % 65521
        s2 = (s2 + s1) % 65521
    struct.pack_into("<I", buf, 0x10, ((s2 << 16) | s1) & 0xFFFFFFFF)
    return bytes(buf)

def extract_dt_from_ipsw(ipsw_path: Path, member: str) -> bytes:
    try:
        with zipfile.ZipFile(ipsw_path, "r") as zf:
            im = pyimg4.IM4P(zf.read(member))
    except zipfile.BadZipFile as exc:
        raise RuntimeError(
            f"Corrupted or incomplete IPSW archive: {ipsw_path.name} ({exc}). "
            f"Delete this file from ipsw/ and re-run prepare."
        ) from None
    except KeyError:
        raise RuntimeError(
            f"Missing '{member}' inside {ipsw_path.name}. "
            f"This IPSW is either corrupted or for the wrong device (e.g. iPhone 6s Plus instead of 4.7-inch iPhone 6s). "
            f"Delete it from ipsw/ and let prepare download the stock IPSW."
        ) from None
    return decompress_im4p_payload(im.payload)

def build_hybrid_dt_legacy(raw15: bytes, raw16: bytes) -> bytes:
    _ = raw16
    root15, end15 = parse_dt(raw15)
    assert end15 == len(raw15) and serialize_dt(root15) == raw15, "15.8.8 DT round-trip failed"
    m15 = build_path_map(root15)

    if "/device-tree/arm-io/usb-complex" in m15:
        m15["/device-tree/arm-io/usb-complex"].props["no-pmu"] = (struct.pack("<I", 1), 0)
    if "/device-tree/arm-io/wdt" in m15:
        m15["/device-tree/arm-io/wdt"].props["no-pmu"] = (struct.pack("<I", 1), 0)

    if "/device-tree/arm-io/usb-complex/usb-device" in m15:
        usb_dev = m15["/device-tree/arm-io/usb-complex/usb-device"]
        usb_dev.props.pop("function-usb_500_100", None)
        usb_dev.props.pop("function-dock_parent", None)
        usb_dev.props["disable-charger-detect"] = (struct.pack("<I", 1), 0)
        usb_dev.props["ncm-interrupt-ep-disabled"] = (struct.pack("<I", 1), 0)

    if "/device-tree/arm-io/i2c1/tristar" in m15 and "/device-tree/charger" in m15:
        chg_ph = m15["/device-tree/charger"].props["AAPL,phandle"][0][:4]
        m15["/device-tree/arm-io/i2c1/tristar"].props["function-power_supply_change"] = (
            chg_ph + b"Iump\x00\x00\x00\x00",
            0,
        )

    if "/device-tree/charger" in m15:
        chg = m15["/device-tree/charger"]
        chg.props["num-docks"] = (struct.pack("<I", 0), 0)
        chg.props.pop("function-dock_parent", None)

    if "/device-tree/arm-io/mipi-dsim" in m15:
        mipi = m15["/device-tree/arm-io/mipi-dsim"]
        for sac_k in ("sac-enable", "function-saca", "function-saca_lpm"):
            mipi.props.pop(sac_k, None)

    dead_phandles = set()
    for dead_p in (
        "/device-tree/sacm",
        "/device-tree/dock",
        "/device-tree/arm-io/aop/iop-aop-nub/spherecontrol",
    ):
        if dead_p in m15 and "AAPL,phandle" in m15[dead_p].props:
            dead_phandles.add(struct.unpack_from("<I", m15[dead_p].props["AAPL,phandle"][0])[0])

    if dead_phandles:
        for node in m15.values():
            for k in list(node.props.keys()):
                if k.startswith("function-") and len(node.props[k][0]) >= 4:
                    if struct.unpack_from("<I", node.props[k][0])[0] in dead_phandles:
                        node.props.pop(k)

    if "/device-tree/arm-io/apcie/pci-bridge2" in m15:
        m15["/device-tree/arm-io/apcie/pci-bridge2"].props["compatible"] = (b"apcie-bridge\x00", 0)

    if "/device-tree/baseband" in m15 and "/device-tree/arm-io/gpio" in m15:
        bb_node = m15["/device-tree/baseband"]
        gpio_ph_bytes = m15["/device-tree/arm-io/gpio"].props["AAPL,phandle"][0][:4]
        if "interrupt-parent" in bb_node.props and len(bb_node.props["interrupt-parent"][0]) == 8:
            assert bb_node.props["interrupt-parent"][0][:4] == gpio_ph_bytes
            bb_node.props["interrupt-parent"] = (gpio_ph_bytes, bb_node.props["interrupt-parent"][1])
        if "interrupts" in bb_node.props and len(bb_node.props["interrupts"][0]) == 12:
            bb_node.props["interrupts"] = (bb_node.props["interrupts"][0][:8], bb_node.props["interrupts"][1])

    if "/device-tree/arm-io/spi2/multi-touch" in m15:
        m15["/device-tree/arm-io/spi2/multi-touch"].props["Placement"] = (struct.pack("<I", 1), 0)

    if "/device-tree/chosen" in m15:
        chosen = m15["/device-tree/chosen"]
        chosen.props["nvram-bank-size"] = (struct.pack("<I", 0x2000), 0)
        chosen.props["nvram-bank-count"] = (struct.pack("<I", 2), 0)
        chosen.props["nvram-current-bank"] = (struct.pack("<I", 0), 0)
        chosen.props["nvram-proxy-data"] = (build_valid_chrp_nvram(0x2000), 0)

    return serialize_dt(root15)

def build_dtree(raw15: bytes, raw16: bytes, board: str = "n71map", ramdisk_mode: bool = False, enable_usb_charger_detect: bool = True) -> bytes:
    root15, end15 = parse_dt(raw15)
    assert end15 == len(raw15) and serialize_dt(root15) == raw15, "15.8.8 DT round-trip failed"
    root16, _ = parse_dt(raw16)
    m15, m16 = build_path_map(root15), build_path_map(root16)

    pmu_path = "/device-tree/arm-io/i2c0/pmu"
    isp_path = "/device-tree/arm-io/isp"
    skip_merge_paths = {
        pmu_path,
        "/device-tree/charger",
        "/device-tree/arm-io/i2c1/tigris",
        "/device-tree/arm-io/spi1/audio-codec",
        "/device-tree/arm-io/uart1",
    }

    for path, n15 in m15.items():
        if path not in m16 or path in skip_merge_paths:
            continue
        for k, v in m16[path].props.items():
            if k in n15.props:
                continue
            if k.startswith("function-"):
                continue
            if path == "/device-tree/defaults" and k == "sep-size":
                continue
            if path == "/device-tree" and k == "target-sub-type":
                if board == "n66ap":
                    sub = b"N66AP\x00"
                elif board == "n66map":
                    sub = b"N66mAP\x00"
                elif board == "n71ap":
                    sub = b"N71AP\x00"
                else:
                    sub = b"N71mAP\x00"
                n15.props[k] = (sub, v[1])
            else:
                n15.props[k] = v

    is_n66 = board in ("n66ap", "n66map")
    is_samsung = board in ("n71ap", "n66ap")
    root15.props["target-type"] = (b"J71s\x00" if is_samsung else b"J71t\x00", 0)

    if "/device-tree/arm-io/apcie/pci-bridge2" in m15:
        m15["/device-tree/arm-io/apcie/pci-bridge2"].props["compatible"] = (b"apcie-bridge\x00", 0)

    if "/device-tree/baseband" in m15 and "/device-tree/arm-io/gpio" in m15:
        bb_node = m15["/device-tree/baseband"]
        gpio_ph_bytes = m15["/device-tree/arm-io/gpio"].props["AAPL,phandle"][0][:4]
        if "interrupt-parent" in bb_node.props and len(bb_node.props["interrupt-parent"][0]) == 8:
            assert bb_node.props["interrupt-parent"][0][:4] == gpio_ph_bytes
            bb_node.props["interrupt-parent"] = (gpio_ph_bytes, bb_node.props["interrupt-parent"][1])
        if "interrupts" in bb_node.props and len(bb_node.props["interrupts"][0]) == 12:
            bb_node.props["interrupts"] = (bb_node.props["interrupts"][0][:8], bb_node.props["interrupts"][1])

    disp = m15["/device-tree/arm-io/disp0"]
    if is_n66:
        disp.props["display-timing-info"] = (
            struct.pack("<8I", 1080, 16, 16, 16, 1920, 16, 4, 16),
            0,
        )
    else:
        disp.props["display-timing-info"] = (
            struct.pack("<8I", 750, 16, 16, 16, 1334, 16, 4, 16),
            0,
        )
    mipi = m15["/device-tree/arm-io/mipi-dsim"]
    for sac_k in ("sac-enable", "function-saca", "function-saca_lpm"):
        mipi.props.pop(sac_k, None)

    pmu = m15[pmu_path]
    pmu.props["compatible"] = (b"pmu,d2255\x00", pmu.props["compatible"][1])

    if "/device-tree/arm-io/wdt" in m15:
        m15["/device-tree/arm-io/wdt"].props["no-pmu"] = (struct.pack("<I", 1), 0)

    usb_dev = m15["/device-tree/arm-io/usb-complex/usb-device"]
    if not enable_usb_charger_detect:
        m15["/device-tree/arm-io/usb-complex"].props["no-pmu"] = (struct.pack("<I", 1), 0)
        usb_dev.props.pop("function-usb_500_100", None)
        usb_dev.props.pop("function-dock_parent", None)
        usb_dev.props["disable-charger-detect"] = (struct.pack("<I", 1), 0)
    usb_dev.props["ncm-interrupt-ep-disabled"] = (struct.pack("<I", 1), 0)

    if "/device-tree/arm-io/i2c1/tristar" in m15 and "/device-tree/charger" in m15:
        chg_ph = m15["/device-tree/charger"].props["AAPL,phandle"][0][:4]
        m15["/device-tree/arm-io/i2c1/tristar"].props["function-power_supply_change"] = (
            chg_ph + b"Iump\x00\x00\x00\x00",
            0,
        )

    if "/device-tree/charger" in m15:
        chg = m15["/device-tree/charger"]
        chg.props["num-docks"] = (struct.pack("<I", 1), 0)

    dead_phandles = set()
    for dead_p in (
        "/device-tree/arm-io/i2c1/charger",
        "/device-tree/sacm",
        "/device-tree/arm-io/aop/iop-aop-nub/spherecontrol",
    ):
        if dead_p in m15 and "AAPL,phandle" in m15[dead_p].props:
            dead_phandles.add(struct.unpack_from("<I", m15[dead_p].props["AAPL,phandle"][0])[0])

    for p_node, node in m15.items():
        if p_node == "/device-tree/arm-io/mipi-dsim/lcd":
            continue
        for k in list(node.props.keys()):
            if k.startswith("function-") and len(node.props[k][0]) >= 4:
                if struct.unpack_from("<I", node.props[k][0])[0] in dead_phandles:
                    node.props.pop(k)

    if "/device-tree/arm-io/spi3/mesa" in m15:
        mesa = m15["/device-tree/arm-io/spi3/mesa"]
        mesa.props.pop("function-mesa_pwr", None)
        mesa.props.pop("function-mesa_pwr1v8", None)

    if "/device-tree/arm-io/spi1/audio-codec" in m15:
        m15["/device-tree/arm-io/spi1/audio-codec"].props.pop("function-mbus_dock_parent", None)
        m15["/device-tree/arm-io/spi1/audio-codec"].props.pop("function-digitalldo_pulldown", None)

    if "/device-tree/baseband" in m15:
        m15["/device-tree/baseband"].props.pop("function-bb_uart_mux", None)
        m15["/device-tree/baseband"].props.pop("function-bb_usb_mux", None)

    mt = m15["/device-tree/arm-io/spi2/multi-touch"]
    mt_compat = b"multi-touch,n66,2\x00" if is_n66 else b"multi-touch,n71,2\x00multi-touch,j72\x00"
    mt.props["compatible"] = (mt_compat, mt.props["compatible"][1])
    mt.props["Placement"] = (struct.pack("<I", 1), 0)
    if is_n66:
        assert "function-power_ana" in mt.props, "N66 multi-touch function-power_ana missing (Chestnut rail)"

    chosen = m15["/device-tree/chosen"]
    chosen.props["nvram-bank-size"] = (struct.pack("<I", 0x2000), 0)
    chosen.props["nvram-bank-count"] = (struct.pack("<I", 2), 0)
    chosen.props["nvram-current-bank"] = (struct.pack("<I", 0), 0)
    chosen.props["nvram-proxy-data"] = (build_valid_chrp_nvram(0x2000), 0)
    if ramdisk_mode:
        chosen.props["sepfw-load-at-boot"] = (struct.pack("<I", 1), 0)
        chosen.props["protected-data-access"] = (struct.pack("<I", 1), 0)
    else:
        chosen.props["sepfw-load-at-boot"] = (struct.pack("<I", 0), 0)
        chosen.props["protected-data-access"] = (struct.pack("<I", 0), 0)

    if "/device-tree/arm-io/sep" in m15 and not ramdisk_mode:
        m15["/device-tree/arm-io/sep"].props.pop("sepfw-loaded", None)

    if "/device-tree/product" in m15:
        prod = m15["/device-tree/product"]
        prod.props.pop("boot-ios-diagnostics", None)
        for drop_k in (
            "hearingaid-audio-equalization",
            "location-reminders",
            "low-power-wallet-mode",
            "ui-reachability",
            "watch-companion",
        ):
            prod.props.pop(drop_k, None)

    if "/device-tree/defaults" in m15:
        if ramdisk_mode:
            m15["/device-tree/defaults"].props.pop("no-effaceable-storage", None)
        else:
            m15["/device-tree/defaults"].props["no-effaceable-storage"] = (struct.pack("<I", 1), 0)

    return serialize_dt(root15)

def write_dt_im4p(out_raw: bytes, out_path: Path, label: str) -> None:
    root_chk, end_chk = parse_dt(out_raw)
    assert end_chk == len(out_raw), f"{label} trailing bytes"

    im4p = pyimg4.IM4P(fourcc="dtre", payload=out_raw)
    im4p.payload.compress(pyimg4.Compression.LZFSE)
    out_bytes = im4p.output()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out_bytes)

    chk = pyimg4.IM4P(out_bytes)
    assert chk.fourcc == "dtre" and decompress_im4p_payload(chk.payload) == out_raw, f"{label} LZFSE round-trip failed"

    print(f"[+] Built {label}: {out_path} (raw={len(out_raw)} B, im4p={len(out_bytes)} B, sha256={hashlib.sha256(out_bytes).hexdigest()[:16]})")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ipsw-1588", required=True, help="Stock iPhone 6s / 6s Plus 15.8.8 IPSW")
    ap.add_argument("--ipsw-ipad5", required=True, help="Stock iPad 5 16.7.16 IPSW")
    ap.add_argument("--out", required=True, help="Output IM4P path (e.g. build/DeviceTree.n71map.im4p)")
    ap.add_argument("--out-ramdisk", default="", help="Optional Maintenance SSH RamDisk IM4P path (SEP/Effaceable enabled)")
    ap.add_argument("--board", choices=["n71map", "n71ap", "n66map", "n66ap"], default="n71map")
    args = ap.parse_args()

    dt15_member = f"Firmware/all_flash/DeviceTree.{args.board}.im4p"
    dt16_member = "Firmware/all_flash/DeviceTree.j71sap.im4p" if args.board in ("n71ap", "n66ap") else "Firmware/all_flash/DeviceTree.j71tap.im4p"

    print(f"[*] Extracting {dt15_member} and {dt16_member}...")
    raw15 = extract_dt_from_ipsw(Path(args.ipsw_1588), dt15_member)
    raw16 = extract_dt_from_ipsw(Path(args.ipsw_ipad5), dt16_member)

    out_raw = build_dtree(raw15, raw16, board=args.board, ramdisk_mode=True, enable_usb_charger_detect=True)
    write_dt_im4p(out_raw, Path(args.out), "DeviceTree (Real-SEP + AppleD2255PMU + SN2400 USB charger-detect)")

    if args.out_ramdisk:
        rd_raw = build_dtree(raw15, raw16, board=args.board, ramdisk_mode=True, enable_usb_charger_detect=False)
        write_dt_im4p(rd_raw, Path(args.out_ramdisk), "DeviceTree RamDisk (SEP+Effaceable)")

if __name__ == "__main__":
    main()
