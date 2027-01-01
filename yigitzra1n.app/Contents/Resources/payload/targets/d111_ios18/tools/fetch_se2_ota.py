#!/usr/bin/env python3
from __future__ import annotations
import concurrent.futures
import lzma
import os
import shutil
import struct
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE))
DEPS_DIR = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(V5_ROOT, "build", "d111_ios18", "deps")
sys.path.insert(0, os.path.join(BASE, "tools"))
import fetch_deps as fd

OTA_URL = "https://updates.cdn-apple.com/2026WinterFCS/patches/122-58490/E684DFDC-ADB9-4F8C-B10D-A2E05A324021/com_apple_MobileAsset_SoftwareUpdate/75ae41e13eb475497a4d2052576474246fb7fd8a.zip"
OUT_ROOT = os.path.join(DEPS_DIR, "se2_18", "extracted")
MARKER = os.path.join(DEPS_DIR, "se2_18", ".complete.v4")

INCLUDE_PREFIXES = [
    "Applications/CarPlaySettings.app",
    "Applications/CarPlaySplashScreen.app",
    "Applications/CarPlayWallpaper.app",
    "Applications/MobilePhone.app",
    "Applications/SIMSetupUIService.app/Localizable.loctable",
    "usr/sbin/fairplayd.H2",
    "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver",
    "System/Library/CoreServices/CarPlay.app",
    "System/Library/CoreServices/CarPlayTemplateUIHost.app",
    "System/Library/LaunchDaemons/com.apple.CarPlayApp.plist",
    "System/Library/LaunchDaemons/com.apple.carkitd.plist",
    "System/Library/PreferenceBundles/CarKitSettings.bundle",
    "Library/Wallpaper/Collections",
    "Library/Wallpaper/DefaultWallpapers~iphone.plist",
    "System/Library/AppPlaceholders/Passbook.app",
    "System/Library/Carrier Bundles/iPhone",
    "System/Library/CountryBundles/iPhone",
    "System/Library/CoreServices/IconsetResources.bundle",
    "System/Library/CoreServices/SpringBoard.app",
    "System/Library/Frameworks/CoreTelephony.framework",
    "System/Library/LocationBundles/Oos.bundle/InfoPlist.loctable",
    "System/Library/LocationBundles/Wea.bundle/InfoPlist.loctable",
    "System/Library/LocationBundles/WifiCalling.bundle/InfoPlist.loctable",
    "System/Library/PreferenceBundles/AccountSettings/AppleAccountSettings.bundle",
    "System/Library/PreferenceBundles/AccountSettings/DAVSettings.bundle/DAVAdvancedSetup.loctable",
    "System/Library/PreferenceBundles/AccountSettings/LDAPSettings.bundle/LDAPAccountSetup.loctable",
    "System/Library/PreferenceBundles/AirPortSettings.bundle/AirPort.loctable",
    "System/Library/PreferenceBundles/CallingLineIdRestrictionTelephonySettings.bundle/CallingLineIdRestriction.loctable",
    "System/Library/PreferenceBundles/CarrierSettings.bundle/Carrier.loctable",
    "System/Library/PreferenceBundles/KeyboardSettings.bundle/Keyboard.loctable",
    "System/Library/PreferenceBundles/KeyboardSettings.bundle/Preferences_hwr.loctable",
    "System/Library/PreferenceBundles/VPNPreferences.bundle/MobileVPN.loctable",
    "System/Library/PrivateFrameworks/BiometricKitUI.framework",
    "System/Library/PrivateFrameworks/MobileIcons.framework",
    "System/Library/PrivateFrameworks/MobileStoreUI.framework",
    "System/Library/PrivateFrameworks/NanoTimeKit.framework",
    "System/Library/PrivateFrameworks/NanoUniverse.framework",
    "System/Library/PrivateFrameworks/PhotoLibrary.framework",
    "System/Library/PrivateFrameworks/PhotoLibraryServices.framework",
    "System/Library/PrivateFrameworks/Preferences.framework/Assets.car",
    "System/Library/PrivateFrameworks/PreferencesUI.framework/Assets.car",
    "System/Library/PrivateFrameworks/ProgressUI.framework",
    "System/Library/PrivateFrameworks/PromotedContentUI.framework",
    "System/Library/PrivateFrameworks/SIMSetupSupport.framework/Localizable.loctable",
    "System/Library/PrivateFrameworks/Settings/DisplayAndBrightnessSettings.framework",
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Aries.loctable",
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Assets.car",
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Cellular.loctable",
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/VONR-D63.loctable",
    "System/Library/PrivateFrameworks/StoreKitUI.framework",
    "System/Library/PrivateFrameworks/TelephonyPreferences.framework/SubscriptionLabel.loctable",
    "System/Library/PrivateFrameworks/TelephonyUI.framework/Assets.car",
    "System/Library/PrivateFrameworks/TextInputUI.framework",
    "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework",
    "System/Library/PrivateFrameworks/Widgets.framework",
    "System/Library/PrivateFrameworks/WirelessDiagnostics.framework/InfoPlist.loctable",
    "System/Library/PrivateFrameworks/iTunesStoreUI.framework",
    "System/Library/ProductDocuments/Notices/BuiltInApps.bundle",
    "System/Library/ProductDocuments/RegulatoryImages",
    "System/Library/ThermalMonitor",
    "System/Library/TextInput/KBLayouts_iPhone.dat",
]

class YaaStreamExtractor:
    def __init__(self, out_root: str, prefixes: list[str]):
        self.out_root = out_root
        self.prefixes = tuple(p.strip("/") for p in prefixes if p.strip("/"))
        self.buf = bytearray()
        self.pos = 0
        self.state = "HDR"
        self.skip_blobs: list[tuple[str, int]] = []
        self.cur_file = None
        self.extracted = 0

    def _matches(self, rel: str) -> bool:
        rel = rel.lstrip("./").rstrip("/")
        if not rel or ".." in rel.split("/"):
            return False
        for pref in self.prefixes:
            if rel == pref or rel.startswith(pref + "/"):
                return True
        return False

    def _compact(self) -> None:
        if self.pos > 1048576:
            del self.buf[: self.pos]
            self.pos = 0

    def write(self, data: bytes) -> None:
        self.buf.extend(data)
        self._pump()
        self._compact()

    def _pump(self) -> None:
        while True:
            avail = len(self.buf) - self.pos
            if self.state == "BLOB":
                kind, rem = self.skip_blobs[0]
                if avail == 0:
                    return
                take = min(avail, rem)
                if kind == "DAT" and self.cur_file is not None:
                    self.cur_file.write(memoryview(self.buf)[self.pos : self.pos + take])
                self.pos += take
                rem -= take
                if rem == 0:
                    if kind == "DAT" and self.cur_file is not None:
                        self.cur_file.close()
                        self.cur_file = None
                    self.skip_blobs.pop(0)
                    if not self.skip_blobs:
                        self.state = "HDR"
                else:
                    self.skip_blobs[0] = (kind, rem)
                continue

            if avail < 6:
                return
            magic = bytes(self.buf[self.pos : self.pos + 4])
            if magic not in (b"YAA1", b"AA01"):
                raise RuntimeError(f"Unexpected YAA stream magic {magic!r} at pos={self.pos}")
            hdr_sz = struct.unpack_from("<H", self.buf, self.pos + 4)[0]
            if avail < hdr_sz:
                return
            hdr = bytes(self.buf[self.pos + 6 : self.pos + hdr_sz])
            self.pos += hdr_sz
            self._handle_header(hdr)

    def _handle_header(self, hdr: bytes) -> None:
        i = 0
        n = len(hdr)
        typ = ""
        pat = ""
        lnk = ""
        mode = None
        blobs: list[tuple[str, int]] = []
        while i + 4 <= n:
            key = hdr[i : i + 3].decode("ascii", "replace")
            ft = chr(hdr[i + 3])
            i += 4
            if ft == "*":
                continue
            elif ft == "1":
                val = hdr[i]
                i += 1
                if key == "TYP":
                    typ = chr(val)
                elif key == "MOD":
                    mode = val
            elif ft == "2":
                val = struct.unpack_from("<H", hdr, i)[0]
                i += 2
                if key == "MOD":
                    mode = val
            elif ft == "4":
                i += 4
            elif ft == "8":
                i += 8
            elif ft == "P":
                slen = struct.unpack_from("<H", hdr, i)[0]
                i += 2
                sval = hdr[i : i + slen].decode("utf-8", "surrogateescape")
                i += slen
                if key == "PAT":
                    pat = sval
                elif key == "LNK":
                    lnk = sval
            elif ft == "A":
                sz = struct.unpack_from("<H", hdr, i)[0]
                i += 2
                if sz > 0:
                    blobs.append((key, sz))
            elif ft == "B":
                sz = struct.unpack_from("<I", hdr, i)[0]
                i += 4
                if sz > 0:
                    blobs.append((key, sz))
            elif ft == "C":
                sz = struct.unpack_from("<Q", hdr, i)[0]
                i += 8
                if sz > 0:
                    blobs.append((key, sz))
            elif ft == "S":
                i += 8
            elif ft == "T":
                i += 12
            elif ft == "F":
                i += 4
            elif ft == "G":
                i += 8
            elif ft == "H":
                i += 16
            elif ft == "I":
                i += 20
            elif ft == "J":
                i += 32
            elif ft == "K":
                i += 48
            elif ft == "L":
                i += 64
            else:
                raise RuntimeError(f"Unsupported YAA field {key}{ft} in header")

        rel = pat.lstrip("./")
        want = self._matches(rel)
        if want:
            dst = os.path.join(self.out_root, rel)
            if typ == "D":
                os.makedirs(dst, exist_ok=True)
                self.extracted += 1
            elif typ == "L":
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if os.path.lexists(dst):
                    if os.path.isdir(dst) and not os.path.islink(dst):
                        shutil.rmtree(dst)
                    else:
                        os.remove(dst)
                os.symlink(lnk, dst)
                self.extracted += 1
            elif typ == "F":
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if os.path.lexists(dst):
                    os.remove(dst)
                self.cur_file = open(dst, "wb")
                if mode is not None:
                    try:
                        os.chmod(dst, mode & 0o7777)
                    except OSError:
                        pass
                has_dat = any(k == "DAT" for k, _ in blobs)
                if not has_dat:
                    self.cur_file.close()
                    self.cur_file = None
                self.extracted += 1
        if blobs:
            self.skip_blobs = blobs
            self.state = "BLOB"

    def close(self) -> None:
        self._pump()
        if self.cur_file is not None:
            self.cur_file.close()
            self.cur_file = None

def feed_pbzx(pbzx_path: str, sink) -> int:
    written = 0
    workers = min(8, max(2, os.cpu_count() or 4))
    with open(pbzx_path, "rb") as f:
        magic = f.read(4)
        if magic != b"pbzx":
            raise RuntimeError(f"Not pbzx: {magic!r}")
        _flags0 = struct.unpack(">Q", f.read(8))[0]
        pending = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            def _dec(blob: bytes) -> bytes:
                return lzma.decompress(blob) if blob[:6] == b"\xfd7zXZ\x00" else blob

            while True:
                hdr = f.read(16)
                if len(hdr) < 16:
                    break
                _cf, c_len = struct.unpack(">QQ", hdr)
                cdata = f.read(c_len)
                if len(cdata) != c_len:
                    break
                pending.append(ex.submit(_dec, cdata))
                if len(pending) >= workers * 2:
                    raw = pending.pop(0).result()
                    sink.write(raw)
                    written += len(raw)
            for fut in pending:
                raw = fut.result()
                sink.write(raw)
                written += len(raw)
    return written

def main():
    if os.path.exists(MARKER):
        print("SKIP deps/se2_18 (already extracted)", flush=True)
        return
    tmp_dir = os.path.join(DEPS_DIR, "se2_18", "_tmp")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir, exist_ok=True)
    os.makedirs(OUT_ROOT, exist_ok=True)

    prefix_file = os.path.join(tmp_dir, "include_prefixes.txt")
    with open(prefix_file, "w") as f:
        for p in INCLUDE_PREFIXES:
            f.write(p + "\n")

    print("[*] Reading SE 2 18.7.8 OTA ZIP directory...", flush=True)
    ent = fd.parse_zip_cd(OTA_URL)
    shards = sorted([k for k in ent if k.startswith("AssetData/payloadv2/payload.") and k[-1].isdigit()])

    use_native_aa = sys.platform == "darwin" and os.path.isfile("/usr/bin/aa")
    if use_native_aa:
        print(f"[*] Streaming {len(shards)} ordered shards into continuous /usr/bin/aa pipe...", flush=True)
        proc = subprocess.Popen(
            ["/usr/bin/aa", "extract", "-d", OUT_ROOT, "-include-path-list", prefix_file, "-ignore-eperm"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        sink = proc.stdin
    else:
        print(f"[*] Streaming {len(shards)} ordered shards into pure-Python YAA1 extractor...", flush=True)
        proc = None
        sink = YaaStreamExtractor(OUT_ROOT, INCLUDE_PREFIXES)

    def fetch_one(name: str) -> str:
        dst = os.path.join(tmp_dir, os.path.basename(name))
        fd.fetch_member(OTA_URL, ent, name, dst)
        return dst

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futs: dict[int, concurrent.futures.Future] = {}
        for j in range(min(2, len(shards))):
            futs[j] = ex.submit(fetch_one, shards[j])

        _scripts_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "scripts")
        if _scripts_dir not in sys.path:
            sys.path.insert(0, _scripts_dir)
        try:
            import ygr_dl as _ygr_dl  # type: ignore
        except Exception:
            _ygr_dl = None
        _ota_t0 = time.monotonic()

        for i in range(len(shards)):
            if i + 2 < len(shards):
                futs[i + 2] = ex.submit(fetch_one, shards[i + 2])
            path = futs.pop(i).result()
            try:
                nb = feed_pbzx(path, sink)
                print(f"  [{i+1:2d}/{len(shards)}] streamed {os.path.basename(path)} ({nb/1048576:.1f} MB raw)", flush=True)
                if _ygr_dl is not None:
                    _ygr_dl.emit_dl_progress(
                        "SE 2 18.7.8 OTA", i + 1, len(shards), _ota_t0,
                        unit_label="shards", done=(i + 1 == len(shards)), force=(i + 1 == len(shards))
                    )
            finally:
                if os.path.exists(path):
                    os.remove(path)

    if proc is not None:
        proc.stdin.close()
        proc.stdin = None
        _, err = proc.communicate()
        if proc.returncode != 0:
            print(f"  [aa rc={proc.returncode}] {err.decode('utf-8', 'replace')[:300]}", flush=True)
    else:
        sink.close()
        print(f"  [yaa] extracted {sink.extracted} matching entries", flush=True)

    shutil.rmtree(tmp_dir, ignore_errors=True)

    reqs = [
        "Applications/MobilePhone.app/MobilePhone",
        "usr/sbin/fairplayd.H2",
        "System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat",
        "System/Library/ThermalMonitor/D79AP-Info.plist",
        "System/Library/Carrier Bundles/iPhone/Default.bundle",
        "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Cellular.loctable",
        "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver/CarPlayHalogen",
        "Applications/CarPlaySettings.app/CarPlaySettings",
        "System/Library/CoreServices/CarPlay.app/CarPlay",
        "System/Library/PreferenceBundles/CarKitSettings.bundle/CarKitSettings",
        "System/Library/LaunchDaemons/com.apple.CarPlayApp.plist",
        "System/Library/LaunchDaemons/com.apple.carkitd.plist",
    ]
    missing = [r for r in reqs if not os.path.exists(os.path.join(OUT_ROOT, r))]
    if missing:
        raise RuntimeError(f"Missing critical SE 2 files: {missing}")

    ctry_dir = os.path.join(OUT_ROOT, "System/Library/CountryBundles/iPhone")
    ctry_cnt = sum(len(fs) for _, _, fs in os.walk(ctry_dir)) if os.path.isdir(ctry_dir) else 0
    if ctry_cnt == 0:
        print("WARN SE 2 CountryBundles/iPhone not present in OTA", flush=True)

    iphone_cnt = 0
    for r, _, fs in os.walk(OUT_ROOT):
        for fn in fs:
            rel = os.path.relpath(os.path.join(r, fn), OUT_ROOT)
            if "~iphone" in rel.lower() or "iphone" in fn.lower():
                iphone_cnt += 1
    print(f"OK SE 2 18.7.8 extraction complete! ({iphone_cnt} iPhone resources + {ctry_cnt} CountryBundles + Cellular.loctable + MobilePhone + fairplayd.H2 + KBLayouts)", flush=True)
    open(MARKER, "w").write("v2\n")

if __name__ == "__main__":
    main()
