import importlib.util
import io
import json
import os
import plistlib
import py_compile
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def make_minimal_macho64(sec_offset: int = 4096) -> bytes:
    # 32-byte mach_header_64 + 152-byte LC_SEGMENT_64 (72-byte seg + 80-byte section_64)
    seg_cmdsize = 72 + 80
    hdr = struct.pack(
        "<IIIIIIII",
        0xFEEDFACF,  # MH_MAGIC_64
        0x0100000C,  # CPU_TYPE_ARM64
        0,           # cpusubtype
        2,           # MH_EXECUTE
        1,           # ncmds
        seg_cmdsize, # sizeofcmds
        0,           # flags
        0,           # reserved
    )
    seg = struct.pack(
        "<II16sQQQQIIII",
        0x19,        # LC_SEGMENT_64
        seg_cmdsize,
        b"__TEXT\x00" + b"\x00" * 9,
        0x100000000, # vmaddr
        0x4000,      # vmsize
        0,           # fileoff
        0x4000,      # filesize
        5,           # maxprot
        5,           # initprot
        1,           # nsects
        0,           # flags
    )
    sect = struct.pack(
        "<16s16sQQIIIIIIII",
        b"__text\x00" + b"\x00" * 9,
        b"__TEXT\x00" + b"\x00" * 9,
        0x100000000 + sec_offset, # addr
        16,                       # size
        sec_offset,               # offset
        2,                        # align
        0, 0, 0x80000400, 0, 0, 0
    )
    blob = bytearray(max(sec_offset + 64, 512))
    blob[0:32] = hdr
    blob[32 : 32 + 72] = seg
    blob[32 + 72 : 32 + 72 + 80] = sect
    return bytes(blob)


class TestVersionAndParity(unittest.TestCase):
    def test_version_file_format(self):
        ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(ver, r"^\d+\.\d+(?:\.\d+)?$")

    def test_readme_matches_version(self):
        import os
        ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertRegex(readme, r"# yigitzra1n v\d+\.\d+(?:\.\d+)?")
        if os.environ.get("YIGITZRA1N_RELEASE_CHECK") == "1":
            self.assertIn(f"# yigitzra1n v{ver}", readme)
            self.assertTrue(
                f"## What's new in v{ver}" in readme or f"### v{ver}" in readme,
                f"Missing English release notes heading for v{ver}",
            )
            self.assertTrue(
                f"## v{ver} ile neler yeni?" in readme or readme.count(f"### v{ver}") >= 2,
                f"Missing Turkish release notes heading for v{ver}",
            )

    def test_macos_app_plist_matches_version(self):
        ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        plist_path = ROOT / "yigitzra1n.app/Contents/Info.plist"
        if not plist_path.is_file():
            self.skipTest("macOS app bundle not present")
        with plist_path.open("rb") as f:
            pl = plistlib.load(f)
        self.assertEqual(pl.get("CFBundleShortVersionString"), ver)

    def test_ios_app_zip_parity_and_archive_safety(self):
        ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        zpath = ROOT / "targets/d111_ios18/assets/yigitzra1n-app.zip"
        self.assertTrue(zpath.is_file(), "Missing d111 yigitzra1n-app.zip asset")
        with zipfile.ZipFile(zpath) as zf:
            names = zf.namelist()
            for name in names:
                self.assertFalse(name.startswith("/"), f"Absolute path in zip: {name}")
                parts = Path(name).parts
                self.assertNotIn("..", parts, f"Path traversal in zip: {name}")
            self.assertIn("yigitzra1n.app/libyigitzra1n_sb.dylib", names)
            pl = plistlib.loads(zf.read("yigitzra1n.app/Info.plist"))
            self.assertEqual(pl.get("CFBundleShortVersionString"), ver)

    def test_macos_payload_source_parity(self):
        import os
        if os.environ.get("YIGITZRA1N_RELEASE_CHECK") != "1":
            self.skipTest("Run with YIGITZRA1N_RELEASE_CHECK=1 to enforce payload parity")
        payload = ROOT / "yigitzra1n.app/Contents/Resources/payload"
        for rel in (
            "VERSION",
            "README.md",
            "config/targets.json",
            "scripts/06_build_rootfs.sh",
            "scripts/linux_build_rootfs.py",
            "scripts/patch_pmu.py",
            "scripts/build_ota_release.py",
            "scripts/verify_macho_sig.py",
            "scripts/validate_carrier_bundles.py",
            "src/yigitzra1n_app/yigitzra1n_helper.m",
            "src/yigitzra1n_app/AppModels.swift",
            "targets/d111_ios18/assets/yigitzra1n-app.zip",
        ):
            src = ROOT / rel
            dst = payload / rel
            self.assertTrue(dst.is_file(), f"Missing payload file: {rel}")
            self.assertEqual(src.read_bytes(), dst.read_bytes(), f"Payload drift: {rel}")


class TestVersionComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        cls.patch_pmu = load_module("test_patch_pmu", "scripts/patch_pmu.py")

    def test_parse_ver_ordering(self):
        pv = self.patch_pmu.parse_ver
        self.assertEqual(pv("5.4.14"), (5, 4, 14))
        self.assertEqual(pv("v2.6.0"), (2, 6))
        self.assertEqual(pv("2.6.0"), pv("2.6"))
        self.assertGreater(pv("5.4.14"), pv("5.4.9"))
        self.assertGreater(pv("12.0"), pv("7.5"))
        self.assertEqual(pv(""), (0,))
        self.assertEqual(pv("non-numeric"), (0,))

    def test_needs_patch_logic(self):
        np = self.patch_pmu.needs_patch
        empty = {"patches": {}}
        need, cur, target = np(empty, "posterboard_alpha_fix")
        self.assertTrue(need)
        self.assertEqual(cur, "")
        self.assertTrue(target)

        up_to_date = {"patches": {"posterboard_alpha_fix": {"version": target}}}
        need2, cur2, _ = np(up_to_date, "posterboard_alpha_fix")
        self.assertFalse(need2)
        self.assertEqual(cur2, target)

        need3, _, _ = np(up_to_date, "posterboard_alpha_fix", force=True)
        self.assertTrue(need3)


class TestMachOInjectDylib(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inj = load_module("test_inject_dylib", "scripts/inject_dylib.py")

    def test_inject_weak_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            in_p = Path(td) / "bin.in"
            out1 = Path(td) / "bin.out1"
            out2 = Path(td) / "bin.out2"
            in_p.write_bytes(make_minimal_macho64(4096))

            self.inj.inject_dylib(str(in_p), "/usr/lib/libtest_weak.dylib", str(out1), weak=True)
            b1 = out1.read_bytes()
            _, _, _, _, ncmds1, sizeofcmds1, _, _ = struct.unpack_from("<IIIIIIII", b1, 0)
            self.assertEqual(ncmds1, 2)
            self.assertEqual(sizeofcmds1 % 8, 0)
            lc_cmd, lc_size = struct.unpack_from("<II", b1, 32 + 152)
            self.assertEqual(lc_cmd, self.inj.LC_LOAD_WEAK_DYLIB)
            self.assertIn(b"/usr/lib/libtest_weak.dylib\x00", b1[32 : 32 + sizeofcmds1])

            # Second injection of the same dylib must be a no-op
            self.inj.inject_dylib(str(out1), "/usr/lib/libtest_weak.dylib", str(out2), weak=True)
            self.assertEqual(out2.read_bytes(), b1)

    def test_reject_non_macho_and_tight_padding(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "not_macho"
            out = Path(td) / "out"
            bad.write_bytes(b"NOT_A_MACHO" * 16)
            with self.assertRaises(SystemExit):
                self.inj.inject_dylib(str(bad), "/usr/lib/libx.dylib", str(out), weak=True)

            tight = Path(td) / "tight_macho"
            tight.write_bytes(make_minimal_macho64(sec_offset=32 + 152 + 8))
            with self.assertRaises(SystemExit):
                self.inj.inject_dylib(str(tight), "/usr/lib/libx_too_long_name.dylib", str(out), weak=True)


class TestSecurityDefaults(unittest.TestCase):
    def test_sshd_default_listen_is_localhost(self):
        src = (ROOT / "src/ios16_sshd_launcher.c").read_text(encoding="utf-8")
        self.assertIn('"ListenAddress 127.0.0.1\\n"', src)
        self.assertNotIn('"ListenAddress 0.0.0.0\\n"', src)

    def test_external_url_scheme_validation(self):
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        gb = load_module("test_gui_bridge", "scripts/gui_bridge.py")
        for bad in ("", "file:///etc/passwd", "javascript:alert(1)", "ftp://example.com", "ssh://127.0.0.1"):
            self.assertFalse(gb._open_external_url(bad), f"Should reject URL: {bad}")

    def test_html_helpers(self):
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        gb = load_module("test_gui_bridge_html", "scripts/gui_bridge.py")
        html = '<input type="hidden" name="csrf" value="abc123">'
        self.assertEqual(gb._extract_input_value(html, "csrf"), "abc123")
        self.assertEqual(gb._extract_input_value(html, "missing"), "")

    def test_passive_usb_classifier_and_v6_targets(self):
        import json
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        gb = load_module("test_gui_bridge_usb", "scripts/gui_bridge.py")
        self.assertEqual(gb._classify_passive_mode({0x4141}), "PongoOS")
        self.assertEqual(gb._classify_passive_mode({0x1227}), "DFU")
        self.assertEqual(gb._classify_passive_mode({0x1281}), "Recovery")
        self.assertEqual(gb._classify_passive_mode({0x12A8}), "Normal")
        self.assertIsNone(gb._classify_passive_mode(set()))

        cfg = json.loads((ROOT / "config/targets.json").read_text(encoding="utf-8"))
        tgts = cfg["targets"]
        for tid in ("n71_ios16", "n66_ios16", "d111_ios18", "d101_ios18", "d11_ios18", "d10_ios18"):
            self.assertIn(tid, tgts)
        self.assertFalse(tgts["n66_ios16"].get("experimental", False))
        self.assertEqual(tgts["n66_ios16"]["boards"], ["N66AP", "N66mAP"])
        self.assertTrue(tgts["d11_ios18"].get("experimental", False))
        self.assertTrue(tgts["d10_ios18"].get("experimental", False))

    def test_a10_board_meta_and_qc_relinker_no_json(self):
        a10_tools = str(ROOT / "targets/d111_ios18/tools")
        if a10_tools not in sys.path:
            sys.path.insert(0, a10_tools)
        ap = load_module("test_a10_pipeline", "targets/d111_ios18/tools/a10_pipeline.py")
        rqc = load_module("test_relink_qc", "targets/d111_ios18/tools/relink_qc_baseband_a10.py")
        for b, want_kc, want_qc in [
            ("d111ap", "kernelcache_d111_18.7.12.im4p", False),
            ("d101ap", "kernelcache_d111_18.7.12.im4p", False),
            ("d11ap", "kernelcache_d11_qc_18.7.12.im4p", True),
            ("d10ap", "kernelcache_d11_qc_18.7.12.im4p", True),
        ]:
            m = ap.board_meta(b)
            self.assertEqual(m["kc_im4p"], want_kc)
            self.assertEqual(bool(m["is_qc"]), want_qc)
        self.assertEqual(len(rqc.QCOM_DONOR_KEXTS), 4)
        src = (ROOT / "targets/d111_ios18/tools/relink_qc_baseband_a10.py").read_text(encoding="utf-8")
        self.assertNotIn(".json", src)

    def test_auto_update_enabled_and_no_downgrade(self):
        su = load_module("test_self_update", "scripts/self_update.py")
        self.assertGreater(su._parse_semver_tuple("6.0.3"), su._parse_semver_tuple("6.0.2"))
        self.assertTrue(callable(getattr(su, "get_remote_version", None)))
        su_src = (ROOT / "scripts/self_update.py").read_text(encoding="utf-8")
        self.assertNotIn("fetch_remote_version", su_src)
        sh = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn("NO_UPDATE=0", sh)
        self.assertIn("YIGITZRA1N_NO_UPDATE", sh)

    def test_v603_guards_and_bundle_grouping(self):
        sp = load_module("test_stage_procursus", "scripts/stage_procursus_debs.py")
        jb = Path("/tmp/jb_test")
        self.assertEqual(
            sp._bundle_root_for_path(jb / "Applications/Sileo.app/Sileo", jb),
            jb / "Applications/Sileo.app",
        )
        self.assertEqual(
            sp._bundle_root_for_path(jb / "Applications/Sileo.app/Frameworks/Foo.framework/Foo", jb),
            jb / "Applications/Sileo.app",
        )
        self.assertIsNone(sp._bundle_root_for_path(jb / "usr/bin/ssh", jb))
        sh = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn("uses the A9 SSH RamDisk flow", sh)
        self.assertIn("WARNING: restoring stock iOS erases all data", sh)
        pb = (ROOT / "scripts/pongo_boot.py").read_text(encoding="utf-8")
        self.assertIn("iboot-2696", pb)
        env_sh = (ROOT / "scripts/00_check_env.sh").read_text(encoding="utf-8")
        self.assertIn("install-app", env_sh)

    def test_a9_ipsw_globs_exclude_iphone7_p3(self):
        import fnmatch
        env_txt = (ROOT / "config/firmware_urls.env").read_text(encoding="utf-8")
        globs = {}
        for line in env_txt.splitlines():
            if line.startswith(("IPSW_6S_1588_GLOB=", "IPSW_6SP_1588_GLOB=")):
                k, v = line.split("=", 1)
                globs[k] = v.strip().strip('"')
        self.assertTrue(fnmatch.fnmatch("iPhone_4.7_15.8.8_19H422_Restore.ipsw", globs["IPSW_6S_1588_GLOB"]))
        self.assertFalse(fnmatch.fnmatch("iPhone_4.7_P3_15.8.8_19H422_Restore.ipsw", globs["IPSW_6S_1588_GLOB"]))
        self.assertTrue(fnmatch.fnmatch("iPhone_5.5_15.8.8_19H422_Restore.ipsw", globs["IPSW_6SP_1588_GLOB"]))
        self.assertFalse(fnmatch.fnmatch("iPhone_5.5_P3_15.8.8_19H422_Restore.ipsw", globs["IPSW_6SP_1588_GLOB"]))
        ap_src = (ROOT / "targets/d111_ios18/tools/a10_pipeline.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(ap_src.count("_run_a10_boot_with_stale_recovery("), 4)

    def test_verify_macho_sig_checks_id_and_entitlements(self):
        import plistlib
        import struct
        from typing import Optional
        vms = load_module("test_verify_macho_sig", "scripts/verify_macho_sig.py")

        def make_der(inner: bytes = b"\x02\x01\x01") -> bytes:
            return b"\x70" + bytes([len(inner)]) + inner

        def build_signed_macho(
            ident: str,
            flags: int,
            ent_dict: Optional[dict],
            *,
            include_der: bool = True,
            sizeofcmds_override: Optional[int] = None,
            cs_datasize_override: Optional[int] = None,
            duplicate_slot: Optional[int] = None,
            bad_utf8: bool = False,
            overlap_blobs: bool = False,
            der_payload: Optional[bytes] = None,
        ) -> bytes:
            id_bytes = (b"\xff\xfe" if bad_utf8 else ident.encode("utf-8")) + b"\x00"
            cd_hdr_len = 88  # v0x20400 CodeDirectory
            hash_off = cd_hdr_len + len(id_bytes)
            cd_len = hash_off  # 0 code slots for minimal fixture
            cd_body = struct.pack(
                ">IIIIII",
                0xFADE0C02, cd_len, 0x20400, flags, hash_off, cd_hdr_len,
            ).ljust(cd_hdr_len, b"\x00") + id_bytes
            blobs: list[tuple[int, bytes]] = [(0, cd_body)]
            if ent_dict is not None:
                xml = plistlib.dumps(ent_dict, fmt=plistlib.FMT_XML)
                blobs.append((5, struct.pack(">II", 0xFADE7171, 8 + len(xml)) + xml))
            if include_der:
                der = make_der() if der_payload is None else der_payload
                blobs.append((7, struct.pack(">II", 0xFADE7172, 8 + len(der)) + der))
            if duplicate_slot is not None:
                blobs.append((duplicate_slot, blobs[0][1]))
            sb_hdr_len = 12 + len(blobs) * 8
            cur = sb_hdr_len
            index = bytearray()
            payload = bytearray()
            for idx_i, (stype, bdata) in enumerate(blobs):
                soff = (cur - 4) if (overlap_blobs and idx_i == 1) else cur
                index += struct.pack(">II", stype, soff)
                payload += bdata
                cur += len(bdata)
            sb = struct.pack(">III", 0xFADE0CC0, cur, len(blobs)) + bytes(index) + bytes(payload)
            cs_off = 32 + 16
            cs_sz = len(sb) if cs_datasize_override is None else cs_datasize_override
            lc_cs = struct.pack("<IIII", 0x1D, 16, cs_off, cs_sz)
            sc = 16 if sizeofcmds_override is None else sizeofcmds_override
            hdr = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, sc, 0, 0)
            return hdr + lc_cs + sb

        ent_ok = {"application-identifier": "com.apple.coretelephony", "flag": True, "count": 1}
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            orig = td / "CommCenter.orig"
            good = td / "CommCenter.good"
            orig.write_bytes(build_signed_macho("com.apple.coretelephony", 0x2, ent_ok))
            good.write_bytes(build_signed_macho("com.apple.coretelephony", 0x2, ent_ok))

            info = vms.verify_signed_macho(good, "com.apple.coretelephony", orig_path=orig, require_entitlements=True, require_adhoc=True)
            self.assertEqual(info["identifier"], "com.apple.coretelephony")
            self.assertTrue(info["has_der_ent"])

            bad_cases = {
                "bad_id": build_signed_macho("com.apple.commcenter", 0x2, ent_ok),
                "bad_ent_value": build_signed_macho("com.apple.coretelephony", 0x2, {"application-identifier": "wrong", "flag": True, "count": 1}),
                "bool_vs_int": build_signed_macho("com.apple.coretelephony", 0x2, {"application-identifier": "com.apple.coretelephony", "flag": 1, "count": True}),
                "no_xml": build_signed_macho("com.apple.coretelephony", 0x2, None),
                "no_der": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, include_der=False),
                "bad_der": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, der_payload=b"\x30\x10\x01"),
                "bad_nested_der": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, der_payload=b"\x70\x04\x30\x05\x02\x01"),
                "sizeofcmds_0": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, sizeofcmds_override=0),
                "datasize_1": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, cs_datasize_override=1),
                "dup_slot": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, duplicate_slot=0),
                "bad_utf8": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, bad_utf8=True),
                "overlap": build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, overlap_blobs=True),
            }
            for label, blob in bad_cases.items():
                bp = td / f"{label}.bin"
                bp.write_bytes(blob)
                with self.assertRaises(ValueError, msg=f"case {label} should have failed"):
                    vms.verify_signed_macho(bp, "com.apple.coretelephony", orig_path=orig, require_entitlements=True, require_adhoc=True)

            # Explicit XML-only policy still allowed when requested without DER requirement.
            xml_only = td / "xml_only.bin"
            xml_only.write_bytes(build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, include_der=False))
            vms.verify_signed_macho(xml_only, "com.apple.coretelephony", require_entitlements=True, require_der=False, require_adhoc=True)
            # Changed DER bytes caught when compare_der_bytes=True
            der_changed = td / "der_changed.bin"
            der_changed.write_bytes(build_signed_macho("com.apple.coretelephony", 0x2, ent_ok, der_payload=make_der(b"\x02\x01\x02")))
            with self.assertRaises(ValueError):
                vms.verify_signed_macho(der_changed, "com.apple.coretelephony", orig_path=orig, require_entitlements=True, compare_der_bytes=True, require_adhoc=True)
            # Version-specific CodeDirectory header size check (v0x20500 requires >= 96B)
            self.assertEqual(vms._min_cd_header_len(0x20500), 96)
            self.assertEqual(vms._min_cd_header_len(0x20400), 88)

    def test_validate_carrier_bundles_checks_hashes_symlinks_pri(self):
        import plistlib
        import shutil
        vcb = load_module("test_validate_carrier_bundles", "scripts/validate_carrier_bundles.py")

        def make_root(root: Path) -> None:
            cb = root / "System/Library/Carrier Bundles/iPhone"
            cn = root / "System/Library/CountryBundles/iPhone"
            tm = cb / "TMobile_US.bundle"
            (tm / "signatures").mkdir(parents=True)
            (tm / "carrier.plist").write_bytes(plistlib.dumps({"CarrierName": "T-Mobile"}))
            (tm / "overrides_D20_D21_D22.plist").write_bytes(
                plistlib.dumps({"DerPriFileName": "overrides_D20_D21_D22.der.pri"})
            )
            (tm / "overrides_D20_D21_D22.der.pri").write_bytes(b"PRI-DATA")
            (tm / "signatures/overrides_D20_D21_D22.plist").write_bytes(b"SIG")
            (cb / "310260_GID1-54").symlink_to("TMobile_US.bundle")

            mx = cn / "Mexico.bundle"
            (mx / "signatures").mkdir(parents=True)
            (mx / "carrier.plist").write_bytes(plistlib.dumps({"Country": "MX"}))
            (mx / "overrides_N66_N71.plist").write_bytes(plistlib.dumps({"IMSConfig": {}}))
            (mx / "signatures/overrides_N66_N71.plist").write_bytes(b"MXSIG")

        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            donor = td / "donor"
            target = td / "target"
            make_root(donor)
            make_root(target)

            res = vcb.validate_carrier_trees(target, donor)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["trees"]["System/Library/CountryBundles/iPhone"]["n_series_overrides"], 2)

            # Mutated file hash must fail
            (target / "System/Library/Carrier Bundles/iPhone/TMobile_US.bundle/overrides_D20_D21_D22.der.pri").write_bytes(b"BAD")
            self.assertFalse(vcb.validate_carrier_trees(target, donor)["ok"])
            shutil.rmtree(target)
            make_root(target)

            # Missing DerPriFileName target must fail
            (target / "System/Library/Carrier Bundles/iPhone/TMobile_US.bundle/overrides_D20_D21_D22.der.pri").unlink()
            self.assertFalse(vcb.validate_carrier_trees(target, None)["ok"])
            shutil.rmtree(target)
            make_root(target)

            # PRI symlink pointing to a directory must fail
            pri_p = target / "System/Library/Carrier Bundles/iPhone/TMobile_US.bundle/overrides_D20_D21_D22.der.pri"
            pri_p.unlink()
            (target / "System/Library/Carrier Bundles/iPhone/TMobile_US.bundle/not_a_file").mkdir()
            pri_p.symlink_to("not_a_file")
            self.assertFalse(vcb.validate_carrier_trees(target, None)["ok"])
            shutil.rmtree(target)
            make_root(target)

            # Symlink cycle must fail
            (target / "System/Library/Carrier Bundles/iPhone/cycA.bundle").symlink_to("cycB.bundle")
            (target / "System/Library/Carrier Bundles/iPhone/cycB.bundle").symlink_to("cycA.bundle")
            self.assertFalse(vcb.validate_carrier_trees(target, None)["ok"])
            shutil.rmtree(target)
            make_root(target)

            # Missing intermediate directory followed by .. must fail
            bad_rel, bad_err = vcb._resolve_virtual_path(target, "System/Library/Carrier Bundles/iPhone/nope/../TMobile_US.bundle")
            self.assertIsNone(bad_rel)
            self.assertIsNotNone(bad_err)
            # Regular file followed by .. must also fail
            bad_file_rel, bad_file_err = vcb._resolve_virtual_path(
                target, "System/Library/Carrier Bundles/iPhone/TMobile_US.bundle/carrier.plist/../overrides_D20_D21_D22.plist"
            )
            self.assertIsNone(bad_file_rel)
            self.assertIsNotNone(bad_file_err)
            # Relative symlink escaping virtual root must fail
            (target / "System/Library/Carrier Bundles/iPhone/esc.bundle").symlink_to("../../../../../../etc/passwd")
            self.assertFalse(vcb.validate_carrier_trees(target, None)["ok"])
            shutil.rmtree(target)
            make_root(target)

            # CountryBundles/iPhone symlink -> iPad must fail
            cn = target / "System/Library/CountryBundles/iPhone"
            shutil.rmtree(cn)
            (target / "System/Library/CountryBundles/iPad").mkdir(parents=True, exist_ok=True)
            cn.symlink_to("iPad")
            self.assertFalse(vcb.validate_carrier_trees(target, donor)["ok"])

            # Wrong symlink target must fail
            shutil.rmtree(target)
            make_root(target)
            link = target / "System/Library/Carrier Bundles/iPhone/310260_GID1-54"
            link.unlink()
            link.symlink_to("Wrong.bundle")
            self.assertFalse(vcb.validate_carrier_trees(target, donor)["ok"])

    def test_baseband_p0_signing_and_override_regressions(self):
        pmu = load_module("test_patch_pmu_p0", "scripts/patch_pmu.py")
        self.assertEqual(pmu.COMMCENTER_BID, "com.apple.coretelephony")
        self.assertEqual(pmu.PATCH_VERSIONS["bbvoice_fix"], "1.1")
        self.assertNotIn(
            "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter",
            [p for p, _ in pmu.ADHOC_SIGN_TARGETS],
        )
        # Legacy string manifest entry or missing local_dylib must NOT pass is_bbvoice_fix_installed_ssh
        self.assertFalse(pmu.is_bbvoice_fix_installed_ssh("127.0.0.1", "", [], manifest={"patches": {"bbvoice_fix": "installed"}}))
        self.assertFalse(pmu.is_bbvoice_fix_installed_ssh("127.0.0.1", "", [], manifest=None))
        self.assertFalse(
            pmu.is_bbvoice_fix_installed_ssh(
                "127.0.0.1", "", [],
                manifest={"patches": {"bbvoice_fix": {"version": "1.1", "commcenter_id": "com.apple.coretelephony", "entitlements_verified": True, "binary_sha256": "a" * 64}}},
                local_dylib=None,
            )
        )
        init_m = pmu.build_initial_manifest(ROOT)
        self.assertTrue(init_m["patches"]["bbvoice_fix"].get("entitlements_verified"))
        self.assertEqual(init_m["patches"]["bbvoice_fix"].get("commcenter_id"), "com.apple.coretelephony")
        # Contaminated backup must NOT pass _is_clean_stock_commcenter
        self.assertFalse(pmu._is_clean_stock_commcenter(b"libn71m_bbvoice.dylib" + b"\x00" * 1024))
        for rel in (
            "scripts/06_build_rootfs.sh",
            "scripts/linux_build_rootfs.py",
            "scripts/patch_pmu.py",
            "src/yigitzra1n_app/yigitzra1n_helper.m",
        ):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("com.apple.commcenter", txt, rel)
            self.assertNotIn('ln -sfn "iPad"', txt, rel)
            self.assertNotIn('ln -sfn iPad "/System/Library/CountryBundles/iPhone"', txt, rel)
            self.assertNotIn('os.symlink("iPad"', txt, rel)
            self.assertNotIn('symlink("iPad"', txt, rel)
        self.assertNotIn("-print -delete", (ROOT / "scripts/patch_pmu.py").read_text(encoding="utf-8"))
        helper_txt = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn("readingLiveBin && hasDylib && existingAdhoc && identOk", helper_txt)
        self.assertIn("!xmlEntBlob || !derEntBlob || !xmlOk || !derStructOk", helper_txt)
        self.assertNotIn('overrides_n71', helper_txt.split("patch_commcenter_bbvoice")[1].split("inspect_carrier_trees_summary")[0])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(readme.count("https://github.com/gmdz666/yigitzra1n-n66ap"), 2)


class TestA10Stage1DirectPongo(unittest.TestCase):
    def _run_stage1(self, preconnected: bool):
        import importlib.util
        from unittest import mock

        mod_path = ROOT / "targets/d111_ios18/tools/a10_boot.py"
        spec = importlib.util.spec_from_file_location("a10_boot_test_mod", str(mod_path))
        a10_boot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(a10_boot)

        events = []

        class FakePongo:
            def __init__(self, timeout_sec=30.0):
                events.append(("open", timeout_sec))

            def upload_file(self, path, label=""):
                events.append(("upload", label, Path(path).name))

            def cmd(self, line, wait=True):
                events.append(("cmd", line, wait))

            def close(self, after_bootx=False):
                events.append(("close", after_bootx))

        pal_calls = []

        def fake_pal(cmd, timeout=90, check=False):
            pal_calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="PongoOS ready\n", stderr=""), False

        probe_state = {"calls": 0}

        def fake_probe():
            probe_state["calls"] += 1
            if preconnected:
                return (True, 0, True)
            # First call before wait_for_dfu -> False; after palera1n -> True
            return (False, -5, False) if probe_state["calls"] == 1 else (True, 0, True)

        with tempfile.TemporaryDirectory() as td:
            kpf = Path(td) / "checkra1n-kpf-pongo"
            rd = Path(td) / "rd1.dmg"
            kpf.write_bytes(b"KPF")
            rd.write_bytes(b"RD1")
            with (
                mock.patch.object(a10_boot, "KPF_PONGO", str(kpf)),
                mock.patch.object(a10_boot, "A10_BOOTLOGO_MOD", str(Path(td) / "missing_logo.bin")),
                mock.patch.object(a10_boot, "_cleanup_stale_boot_procs"),
                mock.patch.object(a10_boot, "_prepare_linux_usb_env"),
                mock.patch.object(a10_boot, "_use_turdusra1n", return_value=False),
                mock.patch.object(a10_boot, "is_pongo_connected", return_value=preconnected),
                mock.patch.object(a10_boot, "probe_pongo_usb", side_effect=fake_probe),
                mock.patch.object(a10_boot, "wait_for_dfu"),
                mock.patch.object(a10_boot, "_run_palera1n", side_effect=fake_pal),
                mock.patch.object(a10_boot, "PongoSession", FakePongo),
                mock.patch.object(a10_boot.time, "sleep"),
            ):
                a10_boot.boot_a10(
                    None,
                    None,
                    rd_dmg=str(rd),
                    with_overlay=False,
                    expected_ecid="0x1234",
                    direct_pongo=True,
                    board="d101ap",
                )
        return pal_calls, events, a10_boot

    def test_stage1_clean_pongo_uploads_kpf_and_ramdisk(self):
        pal_calls, events, a10_boot = self._run_stage1(preconnected=False)
        self.assertEqual(pal_calls, [[a10_boot.PALERA1N, "-l", "-p"]])
        self.assertIn(("upload", "checkra1n-kpf-pongo", "checkra1n-kpf-pongo"), events)
        self.assertIn(("cmd", "modload", True), events)
        self.assertIn(("cmd", f"palera1n_flags {a10_boot.P1_RAMDISK_FLAGS}", True), events)
        self.assertIn(("upload", "rd1.dmg", "rd1.dmg"), events)
        self.assertIn(("cmd", "ramdisk", True), events)
        self.assertIn(("cmd", "bootx", False), events)
        self.assertIn(("close", True), events)

    def test_stage1_preconnected_pongo_still_uploads_kpf_and_ramdisk(self):
        pal_calls, events, a10_boot = self._run_stage1(preconnected=True)
        self.assertEqual(pal_calls, [])
        self.assertIn(("upload", "checkra1n-kpf-pongo", "checkra1n-kpf-pongo"), events)
        self.assertIn(("upload", "rd1.dmg", "rd1.dmg"), events)
        self.assertIn(("cmd", "ramdisk", True), events)
        self.assertIn(("cmd", "bootx", False), events)


class TestV607Fixes(unittest.TestCase):
    def test_qc_xml_normalization_strips_space_self_closing_tags(self):
        import importlib.util

        mod_path = ROOT / "targets/d111_ios18/tools/relink_qc_baseband_a10.py"
        spec = importlib.util.spec_from_file_location("relink_qc_test_mod", str(mod_path))
        rqc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rqc)

        sample_xml = (
            "<dict><key>_PrelinkInfoDictionary</key><array>"
            "<dict><key>CFBundleIdentifier</key><string>com.apple.test.qc</string>"
            "<key>Flag</key><true/><key>EmptyDict</key><dict></dict>"
            "<key>EmptyArr</key><array></array><key>EmptyStr</key><string></string>"
            "<key>RefSource</key><string ID=\"1\">hello</string>"
            "<key>RefUse</key><string IDREF=\"1\"/></dict>"
            "</array></dict>"
        )
        out = rqc.resolve_xml_ids_in_dict(sample_xml, "com.apple.test.qc")
        self.assertNotIn(b" />", out)
        self.assertNotIn(b"<dict/>", out)
        self.assertNotIn(b"<array/>", out)
        self.assertNotIn(b"<string/>", out)
        self.assertIn(b"<true/>", out)
        self.assertIn(b"<dict></dict>", out)
        self.assertIn(b"<array></array>", out)
        self.assertIn(b"<string></string>", out)
        self.assertIn(b"<string>hello</string>", out)

    def test_a10_stale_recovery_retry_sequences_and_device_nonc(self):
        import importlib.util
        from unittest import mock

        mod_path = ROOT / "targets/d111_ios18/tools/a10_pipeline.py"
        spec = importlib.util.spec_from_file_location("a10_pipe_test_mod", str(mod_path))
        pipe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pipe)

        self.assertEqual(pipe._normalize_apnonce_hex("0x" + "AB" * 32), "ab" * 32)
        self.assertIsNone(pipe._normalize_apnonce_hex("short"))

        with tempfile.TemporaryDirectory() as td:
            # Case [0]: 1 call, no rebuild
            with (
                mock.patch.object(pipe.subprocess, "call", return_value=0) as m_call,
                mock.patch.object(pipe, "ensure_a10_boot_bundle") as m_ens,
            ):
                pipe._run_a10_boot_with_stale_recovery(["a10_boot"], {}, td, td, "1234", "d101ap")
                self.assertEqual(m_call.call_count, 1)
                self.assertEqual(m_ens.call_count, 0)

            # Case [44, 0]: 2 calls, passes cached device NONC to ensure_a10_boot_bundle
            dev_nonc = "a1" * 32
            (Path(td) / ".last_device_nonc").write_text(dev_nonc + "\n", encoding="utf-8")
            with (
                mock.patch.object(pipe.subprocess, "call", side_effect=[44, 0]) as m_call,
                mock.patch.object(pipe, "ensure_a10_boot_bundle") as m_ens,
            ):
                pipe._run_a10_boot_with_stale_recovery(["a10_boot"], {}, td, td, "1234", "d101ap")
                self.assertEqual(m_call.call_count, 2)
                self.assertEqual(m_ens.call_count, 1)
                self.assertEqual(m_ens.call_args.kwargs.get("apnonce_hex"), dev_nonc)
                self.assertFalse((Path(td) / ".last_device_nonc").exists())

            # Case [44, 44]: bounded at 2 calls, raises RuntimeError
            with (
                mock.patch.object(pipe.subprocess, "call", side_effect=[44, 44]) as m_call,
                mock.patch.object(pipe, "ensure_a10_boot_bundle") as m_ens,
                mock.patch.object(pipe, "_read_live_or_cached_nonc", return_value=dev_nonc),
            ):
                with self.assertRaises(RuntimeError):
                    pipe._run_a10_boot_with_stale_recovery(["a10_boot"], {}, td, td, "1234", "d101ap")
                self.assertEqual(m_call.call_count, 2)
                self.assertEqual(m_ens.call_count, 1)

            # Case [1]: 1 call, raises CalledProcessError
            with (
                mock.patch.object(pipe.subprocess, "call", return_value=1) as m_call,
                mock.patch.object(pipe, "ensure_a10_boot_bundle") as m_ens,
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    pipe._run_a10_boot_with_stale_recovery(["a10_boot"], {}, td, td, "1234", "d101ap")
                self.assertEqual(m_call.call_count, 1)
                self.assertEqual(m_ens.call_count, 0)

    def test_rootfs_codesign_der_and_verifier_dump_xml(self):
        rootfs_src = (ROOT / "scripts/06_build_rootfs.sh").read_text(encoding="utf-8")
        self.assertIn("--generate-entitlement-der", rootfs_src)
        self.assertIn("--dump-xml-ent", rootfs_src)
        self.assertIn("verify_macho_sig_failed", rootfs_src)
        build_all_src = (ROOT / "scripts/build_all.sh").read_text(encoding="utf-8")
        self.assertIn("--generate-entitlement-der", build_all_src)

    def test_a10_boot_query_irecovery_ex_distinguishes_timeout(self):
        import importlib.util
        from unittest import mock

        mod_path = ROOT / "targets/d111_ios18/tools/a10_boot.py"
        spec = importlib.util.spec_from_file_location("a10_boot_qex_mod", str(mod_path))
        a10_boot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(a10_boot)

        with mock.patch.object(a10_boot.subprocess, "run", side_effect=subprocess.TimeoutExpired(["irecovery"], 5.0)):
            info, err = a10_boot._query_irecovery_ex()
            self.assertEqual(info, {})
            self.assertEqual(err, "timeout")


class TestV611Fixes(unittest.TestCase):
    def test_verify_macho_sig_reports_reason_and_rootfs_prefers_dump_xml(self):
        import scripts.verify_macho_sig as vms

        info, reason = vms.parse_macho_cs_info_ex(b"not-a-macho")
        self.assertIsNone(info)
        self.assertIn("64-bit Mach-O", reason)

        rootfs_sh = (ROOT / "scripts/06_build_rootfs.sh").read_text(encoding="utf-8")
        idx_dump = rootfs_sh.find('--dump-xml-ent "$orig_copy"')
        idx_cs = rootfs_sh.find('codesign -d --entitlements :- "$target"')
        self.assertGreater(idx_dump, 0)
        self.assertGreater(idx_cs, idx_dump)
        self.assertIn("plistlib.loads", rootfs_sh)

    def test_qc_stale_kernel_rebuild_and_kaslr_order(self):
        pipe_src = (ROOT / "targets/d111_ios18/tools/a10_pipeline.py").read_text(encoding="utf-8")
        self.assertIn(".qc_relink_v3", pipe_src)
        self.assertIn("_stale_out(kc_qc_im4p, qc_script, kc_base_bin)", pipe_src)
        qc_src = (ROOT / "targets/d111_ios18/tools/relink_qc_baseband_a10.py").read_text(encoding="utf-8")
        self.assertIn("list(koffs18) + sorted(", qc_src)

    def test_a10_boot_defers_bnch_quarantine_until_second_recovery(self):
        boot_src = (ROOT / "targets/d111_ios18/tools/a10_boot.py").read_text(encoding="utf-8")
        self.assertIn("if bnch_mismatch and recovery_hits >= 2:", boot_src)
        self.assertIn("im4m.device_apticket.bak", boot_src)

    def test_a10_motion_ar_and_d101_camera_and_ota_warnings_wiring(self):
        import plistlib

        c_path = ROOT / "targets/d111_ios18/src/dylibs/libygr_motion_ar.c"
        p_path = ROOT / "targets/d111_ios18/src/dylibs/libygr_motion_ar.plist"
        self.assertTrue(c_path.is_file())
        self.assertTrue(p_path.is_file())
        c_txt = c_path.read_text(encoding="utf-8")
        self.assertNotIn("//", c_txt)
        self.assertNotIn("/*", c_txt)
        self.assertIn("IOHIDEventGetVendorDefinedData", c_txt)
        self.assertIn("CV3DSLAMCalibrationDetectRuntimeHardware", c_txt)
        pl = plistlib.loads(p_path.read_bytes())
        bundles = pl["Filter"]["Bundles"]
        self.assertNotIn("com.apple.coremotion", bundles)
        for bid in ("com.apple.ARKit", "com.apple.AppleCV3D", "com.apple.compass", "com.apple.measure"):
            self.assertIn(bid, bundles)
        ota_src = (ROOT / "scripts/build_ota_release.py").read_text(encoding="utf-8")
        self.assertIn('"id": "a10_motion_ar_fix"', ota_src)
        self.assertIn('"version": "1.1.0"', ota_src)
        helper_src = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn("needsPhotoTNR", helper_src)
        self.assertIn("StereoFusionSupported", helper_src)
        self.assertIn("restart_compass_measure", helper_src)
        models_src = (ROOT / "src/yigitzra1n_app/AppModels.swift").read_text(encoding="utf-8")
        self.assertIn("var warnings: [String]?", models_src)
        updates_src = (ROOT / "src/yigitzra1n_app/UpdatesView.swift").read_text(encoding="utf-8")
        self.assertIn("state.otaWarnings", updates_src)

    def test_ota_dst_paths_match_helper_allowlist_and_overlay_has_no_target_dir(self):
        import re

        helper_src = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        m_fn = re.search(r"static BOOL ota_path_matches_allowlist\(NSString \*path\)\s*\{(.*?)\n\}", helper_src, re.S)
        self.assertIsNotNone(m_fn)
        fn_body = m_fn.group(1)
        prefixes = re.findall(r'@"(/(?:[^"\\]|\\.)+/)"', fn_body)
        exact = re.findall(r'isEqualToString:@"(/(?:[^"\\]|\\.)+)"', fn_body)
        self.assertIn("/private/var/jb/usr/lib/TweakInject/", prefixes)

        ota_src = (ROOT / "scripts/build_ota_release.py").read_text(encoding="utf-8")
        dsts = re.findall(r'"dst"\s*:\s*"(/[^"{}]+)"', ota_src)
        self.assertGreater(len(dsts), 10)
        for dst in dsts:
            ok = dst in exact or any(dst.startswith(p) for p in prefixes)
            self.assertTrue(ok, f"OTA dst {dst!r} is not covered by ota_path_matches_allowlist()")

        ov_src = (ROOT / "targets/d111_ios18/tools/build_overlay_a10.py").read_text(encoding="utf-8")
        self.assertNotIn("TARGET_DIR", ov_src)
        self.assertIn('os.path.join(BASE, "src", "dylibs", "libygr_motion_ar.plist")', ov_src)

    def test_v613_quick_fixes_regressions(self):
        helper_src = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn("resolve_mg_plist_path", helper_src)
        self.assertIn("MCMMetadataIdentifier", helper_src)
        self.assertIn("resolve_mg_backup_path", helper_src)

        boot_src = (ROOT / "targets/d111_ios18/tools/a10_boot.py").read_text(encoding="utf-8")
        self.assertNotIn("post_stage1_not_pwnd", boot_src)
        self.assertIn("post_llb_recovery_random_nonc", boot_src)
        self.assertNotIn("#", "\n".join(ln for ln in boot_src.splitlines() if ln.lstrip().startswith("#") and not ln.startswith("#!")))

        panic_src = (ROOT / "scripts/panic_tools.py").read_text(encoding="utf-8")
        self.assertNotIn("| sort -u", panic_src)
        self.assertIn("/var/jb/usr/bin", panic_src)

        env_src = (ROOT / "scripts/00_check_env.sh").read_text(encoding="utf-8")
        self.assertIn("zlib-ng-compat", env_src)

        rootfs_sh = (ROOT / "scripts/06_build_rootfs.sh").read_text(encoding="utf-8")
        self.assertNotIn('codesign -d --entitlements - --xml "$VA_BIN"', rootfs_sh)
        self.assertNotIn('codesign -d --entitlements - --xml "$MNT_R16/usr/libexec/backboardd"', rootfs_sh)

        sys.path.insert(0, str(ROOT / "scripts"))
        import patch_pmu
        self.assertEqual(patch_pmu.detect_board_from_text("iPhone8,2\ntarget-type: J71s"), "n66ap")
        self.assertEqual(patch_pmu.detect_board_from_text("iPhone8,2\ntarget-type: J71t"), "n66map")
        self.assertEqual(patch_pmu.detect_board_from_text("N66AP\nJ71s"), "n66ap")
        self.assertEqual(patch_pmu.detect_board_from_text("iPhone8,1\ntarget-type: J71s"), "n71ap")

        inst_src = (ROOT / "scripts/install_yigitzra1n_app.py").read_text(encoding="utf-8")
        self.assertIn("Failed to read SpringBoard binary over SSH", inst_src)
        self.assertIn("/var/jb/usr/bin", inst_src)

    def test_n66_virtualaudio_audio_patches_parity(self):
        import re

        sys.path.insert(0, str(ROOT / "scripts"))
        import patch_virtualaudio_vspd as pva

        self.assertEqual(len(pva.N66_AUDIO_PATCHES), 8)
        helper_src = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn("is_n66_host", helper_src)
        self.assertIn("kN66VirtualAudioPatches", helper_src)
        m = re.search(r"kN66VirtualAudioPatches\[\]\s*=\s*\{(.*?)\};", helper_src, re.S)
        self.assertIsNotNone(m)
        c_entries = re.findall(r"\{\s*(0x[0-9A-Fa-f]+)U,\s*(\d+),\s*(0x[0-9A-Fa-f]+)U,\s*(0x[0-9A-Fa-f]+)U\s*\}", m.group(1))
        self.assertEqual(len(c_entries), len(pva.N66_AUDIO_PATCHES))
        import struct as _st
        for (_lbl, off, fmt, orig, pat), (c_off, c_sz, c_orig, c_pat) in zip(pva.N66_AUDIO_PATCHES, c_entries):
            self.assertEqual(int(c_off, 16), off)
            self.assertEqual(int(c_sz), _st.calcsize(fmt))
            self.assertEqual(int(c_orig, 16), orig)
            self.assertEqual(int(c_pat, 16), pat)
        # Ensure SW4 product-name string table entry (0x4991c0 = "n66") is NOT patched
        self.assertNotIn(0x4991C0, [off for _, off, _, _, _ in pva.N66_AUDIO_PATCHES])
        import patch_pmu
        self.assertEqual(patch_pmu.PATCH_VERSIONS["siri_mic_fix"], "1.1")


class TestV615Fixes(unittest.TestCase):
    def test_fedora_libusb_and_ostree_detection(self):
        env_sh = (ROOT / "scripts/00_check_env.sh").read_text(encoding="utf-8")
        self.assertIn("/usr/lib64/libusb-1.0.so.0", env_sh)
        self.assertIn("pkg-config --exists libusb-1.0", env_sh)
        self.assertIn("/sbin/ldconfig -p", env_sh)
        self.assertIn("rpm-ostree install", env_sh)

    def test_a10_patch_guard_and_preboot_firmware_priority(self):
        sh_src = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn("is not used on $A10_LABEL", sh_src)
        self.assertIn('if [ -n "$active_h" ] && [ -f "$d/$active_h/usr/standalone/firmware/sep-firmware.img4" ]; then', sh_src)

    def test_a10_tar_create_atomic_and_nonempty(self):
        sys.path.insert(0, str(ROOT / "targets/d111_ios18/tools"))
        import a10_host
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            src.mkdir()
            (src / "hello.txt").write_text("ok\n", encoding="utf-8")
            out_tar = Path(td) / "nested" / "out.tar"
            a10_host.tar_create(str(out_tar), str(src))
            self.assertTrue(out_tar.is_file())
            self.assertGreater(out_tar.stat().st_size, 0)
            self.assertFalse(list((Path(td) / "nested").glob("*.tmp.*")))

    def test_helper_remove_restore_jb_preserves_a10_gmr(self):
        helper_src = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertGreaterEqual(helper_src.count("if (!isA10 && gmrPid > 1)"), 2)
        self.assertIn('symlink("/Applications/Sileo.app", "/var/jb/Applications/Sileo.app")', helper_src)


class TestA10LinuxTurdusra1nAndPipelineFixes(unittest.TestCase):
    def _load_mod(self, name: str, rel: str):
        import importlib.util
        mod_path = ROOT / rel
        spec = importlib.util.spec_from_file_location(name, str(mod_path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_turdusra1n_stage1_and_llb_boot_and_disable_toggle(self):
        import os
        from unittest import mock

        a10_boot = self._load_mod("a10_boot_tr_test", "targets/d111_ios18/tools/a10_boot.py")

        with tempfile.TemporaryDirectory() as td:
            tr_bin = Path(td) / "turdusra1n"
            tr_bin.write_bytes(b"#!/bin/sh\n")
            tr_bin.chmod(0o755)
            with mock.patch.object(a10_boot.a10_host, "IS_LINUX", True), mock.patch.object(a10_boot, "TURDUSRA1N", str(tr_bin)):
                with mock.patch.dict(os.environ, {"YIGITZRA1N_NO_TURDUSRA1N": "0"}):
                    self.assertTrue(a10_boot._use_turdusra1n())
                with mock.patch.dict(os.environ, {"YIGITZRA1N_NO_TURDUSRA1N": "1"}):
                    self.assertFalse(a10_boot._use_turdusra1n())

            pongo_f = Path(td) / "Pongo.bin"
            llb_f = Path(td) / "llb.img4"
            sep_f = Path(td) / "custom_sep.im4p"
            sep_racer_f = Path(td) / "sep_racer"
            kpf_f = Path(td) / "checkra1n-kpf-pongo"
            rd_f = Path(td) / "ramdisk.dmg"
            bp_f = Path(td) / "ygr_binpack.dmg"
            for f in (pongo_f, llb_f, sep_f, sep_racer_f, kpf_f, rd_f, bp_f):
                f.write_bytes(b"TEST")

            tr_calls = []
            events = []

            class FakePongo:
                def __init__(self, timeout_sec=30.0):
                    events.append(("open", timeout_sec))

                def upload_file(self, path, label=""):
                    events.append(("upload", label, Path(path).name))

                def cmd(self, line, wait=True):
                    events.append(("cmd", line, wait))

                def close(self, after_bootx=False):
                    events.append(("close", after_bootx))

            pongo_state = {"up": False}

            def fake_tr(cmd, timeout=90):
                tr_calls.append(list(cmd))
                pongo_state["up"] = True
                return subprocess.CompletedProcess(cmd, 0, stdout="boot image sent\nSent 238128 bytes\n", stderr=""), ""

            with (
                mock.patch.object(a10_boot, "TURDUSRA1N", str(tr_bin)),
                mock.patch.object(a10_boot, "PONGO_BIN", str(pongo_f)),
                mock.patch.object(a10_boot, "SEP_RACER", str(sep_racer_f)),
                mock.patch.object(a10_boot, "KPF_PONGO", str(kpf_f)),
                mock.patch.object(a10_boot, "PALERA1N_RD", str(rd_f)),
                mock.patch.object(a10_boot, "BINPACK_DMG", str(bp_f)),
                mock.patch.object(a10_boot, "A10_BOOTLOGO_MOD", str(Path(td) / "no_logo.bin")),
                mock.patch.object(a10_boot, "_cleanup_stale_boot_procs"),
                mock.patch.object(a10_boot, "_prepare_linux_usb_env"),
                mock.patch.object(a10_boot, "_use_turdusra1n", return_value=True),
                mock.patch.object(a10_boot, "is_pongo_connected", side_effect=lambda: pongo_state["up"]),
                mock.patch.object(a10_boot, "_is_pongo_visible_sysfs", return_value=False),
                mock.patch.object(a10_boot, "probe_pongo_usb", side_effect=lambda: (True, 0, True) if pongo_state["up"] else (False, -5, False)),
                mock.patch.object(a10_boot, "wait_for_dfu", return_value={"MODE": "DFU"}),
                mock.patch.object(a10_boot, "_run_turdusra1n", side_effect=fake_tr),
                mock.patch.object(a10_boot, "PongoSession", FakePongo),
                mock.patch.object(a10_boot.time, "sleep"),
            ):
                a10_boot.boot_a10(str(llb_f), str(sep_f), with_overlay=True, board="d111ap")
                self.assertEqual(tr_calls[-1], [str(tr_bin), "-t", str(llb_f), "-k", str(pongo_f), "-E"])
                self.assertIn(("cmd", "bootx", False), events)

                pongo_state["up"] = False
                a10_boot.boot_a10(None, None, rd_dmg=str(rd_f), with_overlay=False, direct_pongo=True, board="d101ap")
                self.assertEqual(tr_calls[-1], [str(tr_bin), "-T", "-k", str(pongo_f), "-E"])

    def test_openra1n_early_failure_skips_llb_upload(self):
        from unittest import mock

        a10_boot = self._load_mod("a10_boot_openra1n_test", "targets/d111_ios18/tools/a10_boot.py")
        calls = []

        def fake_quiet(cmd, timeout=45):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 1, stdout="Stage 1 failed: failed to leak data\n", stderr="")

        with tempfile.TemporaryDirectory() as td:
            llb_f = Path(td) / "llb.img4"
            sep_f = Path(td) / "sep.im4p"
            llb_f.write_bytes(b"LLB")
            sep_f.write_bytes(b"SEP")
            with (
                mock.patch.object(a10_boot, "_cleanup_stale_boot_procs"),
                mock.patch.object(a10_boot, "_prepare_linux_usb_env"),
                mock.patch.object(a10_boot, "_use_turdusra1n", return_value=False),
                mock.patch.object(a10_boot, "is_pongo_connected", return_value=False),
                mock.patch.object(a10_boot, "_is_pongo_visible_sysfs", return_value=False),
                mock.patch.object(a10_boot, "query_irecovery", return_value={}),
                mock.patch.object(a10_boot, "wait_for_dfu", return_value={"MODE": "DFU", "CPID": "0x8010", "SRTG": "iBoot-2696", "NONC": "aa" * 32}),
                mock.patch.object(a10_boot, "_run_quiet", side_effect=fake_quiet),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    a10_boot.boot_a10(str(llb_f), str(sep_f), board="d111ap")
            self.assertIn("openra1n_stage1_failed", str(ctx.exception))
            self.assertFalse(any("-f" in c for c in calls))

    def test_pipeline_nonc_recovery_only_boot_only_ipv4_and_turdus_extract(self):
        import hashlib
        import shutil
        import tarfile
        from unittest import mock

        ap = self._load_mod("a10_pipeline_fixes_test", "targets/d111_ios18/tools/a10_pipeline.py")
        valid_nonc = "ab" * 32

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(ap, "find_host_bin", return_value="/usr/bin/irecovery"):
                with mock.patch.object(
                    ap.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(["irecovery", "-q"], 0, stdout=f"MODE: DFU\nNONC: {valid_nonc}\n", stderr=""),
                ):
                    self.assertIsNone(ap._read_live_or_cached_nonc(td))
                with mock.patch.object(
                    ap.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(["irecovery", "-q"], 0, stdout=f"MODE: Recovery\nNONC: {valid_nonc}\n", stderr=""),
                ):
                    self.assertEqual(ap._read_live_or_cached_nonc(td), valid_nonc)

            curl_cmds = []

            def fake_curl(cmd):
                curl_cmds.append(list(cmd))
                if "-4" not in cmd:
                    raise subprocess.CalledProcessError(6, cmd)
                out_idx = cmd.index("-o") + 1
                Path(cmd[out_idx]).write_bytes(b"OK_IPV4")

            dst_f = Path(td) / "dl.bin"
            with mock.patch.object(ap.subprocess, "check_call", side_effect=fake_curl):
                ap._curl_download("https://example.invalid/dl.bin", str(dst_f))
            self.assertEqual(dst_f.read_bytes(), b"OK_IPV4")
            self.assertEqual(len(curl_cmds), 2)
            self.assertIn("-4", curl_cmds[1])

            downloaded = []
            ipsw_called = []
            deps_dir = Path(td) / "deps"
            with (
                mock.patch.object(ap, "ensure_turdusra1n_cli", return_value=True),
                mock.patch.object(ap, "_find_cached_boot_tool", return_value=""),
                mock.patch.object(ap, "_curl_download", side_effect=lambda u, d, executable=False: downloaded.append(Path(d).name)),
                mock.patch.object(ap, "ensure_ipsw_cli", side_effect=lambda b: ipsw_called.append(b)),
            ):
                ap.ensure_a10_boot_tools(str(deps_dir), boot_only=True)
            self.assertEqual(ipsw_called, [])
            self.assertNotIn("binpack.dmg", downloaded)
            self.assertNotIn("hfsplus", downloaded)
            self.assertNotIn("palera1n", downloaded)

            fake_bin_payload = b"ELF_TURDUSRA1N_TEST"
            fake_sha = hashlib.sha256(fake_bin_payload).hexdigest()
            tar_src = Path(td) / "fake_turdus.tar.gz"
            inner_bin = Path(td) / "turdusra1n_src"
            inner_bin.write_bytes(fake_bin_payload)
            with tarfile.open(tar_src, "w:gz") as tf:
                tf.add(inner_bin, arcname="bin/turdusra1n")

            out_bin_dir = Path(td) / "out_bin"
            with (
                mock.patch.object(ap.a10_host, "IS_LINUX", True),
                mock.patch.object(ap, "find_host_bin", return_value=""),
                mock.patch.object(ap, "_find_cached_boot_tool", return_value=""),
                mock.patch.object(ap.platform, "machine", return_value="x86_64"),
                mock.patch.dict(ap.TURDUSRA1N_LINUX_RELEASES, {"x86_64": ("https://sep.lol/test.tar.gz", fake_sha)}),
                mock.patch.object(ap, "_curl_download", side_effect=lambda u, d, executable=False: shutil.copy2(tar_src, d)),
            ):
                self.assertTrue(ap.ensure_turdusra1n_cli(str(out_bin_dir)))
            self.assertEqual((out_bin_dir / "turdusra1n").read_bytes(), fake_bin_payload)

    def test_upstream_telemetry_and_autoupdate_remain_enabled(self):
        tel_sh = (ROOT / "scripts/telemetry.sh").read_text(encoding="utf-8")
        self.assertIn('YIGITZRA1N_NO_TELEMETRY="${YIGITZRA1N_NO_TELEMETRY:-0}"', tel_sh)
        self.assertFalse((ROOT / ".no_auto_update").exists())


class TestQualcommExtra1ScratchMapping(unittest.TestCase):
    def test_patch_scratch_maps_extra1_and_rebranches_cleanly(self):
        import importlib.util
        import struct

        mod_path = ROOT / "targets/d111_ios18/tools/relink_qc_baseband_a10.py"
        spec = importlib.util.spec_from_file_location("relink_qc_scratch_test", str(mod_path))
        rqc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rqc)

        sc_vm = 0xFFFFFFF007F24000
        sc_foff = 0x100
        extra1_vm = 0xFFFFFFF007F28000
        extra1_sz = 0x18C000
        orig_stub = bytes.fromhex(
            "e0edff90"
            "814880d2"
            "21cc74d3"
            "020080d2"
            "030080d2"
            "040080d2"
            "050080d2"
            "060080d2"
            "cadcd097"
            "7fdcd017"
        )
        out = bytearray(sc_foff + 0x4000)
        out[sc_foff : sc_foff + len(orig_stub)] = orig_stub
        segs18 = [("scratch", sc_vm, 0x4000, sc_foff, 0x4000, 0, 0)]

        info = rqc._patch_scratch_map_extra1(out, segs18, extra1_vm, extra1_sz)
        self.assertEqual(info["prot_fn_va"], 0xFFFFFFF00735B348)
        self.assertEqual(info["ret_va"], 0xFFFFFFF00735B220)

        # Verify extra 0 call (0x00..0x24) remained intact
        self.assertEqual(bytes(out[sc_foff : sc_foff + 0x24]), orig_stub[:0x24])

        # Decode new extra 1 stub at +0x24..+0x4C
        words = struct.unpack_from("<10I", out, sc_foff + 0x24)
        w_adrp, w_mov, w_lsl = words[0], words[1], words[2]
        self.assertEqual(w_adrp & 0x9F00001F, 0x90000000)
        immlo = (w_adrp >> 29) & 3
        immhi = (w_adrp >> 5) & 0x7FFFF
        imm21 = rqc._sign_extend((immhi << 2) | immlo, 21)
        self.assertEqual(((sc_vm + 0x24) & ~0xFFF) + (imm21 << 12), extra1_vm)

        self.assertEqual(w_mov & 0xFFE0001F, 0xD2800001)
        self.assertEqual(((w_mov >> 5) & 0xFFFF) << 12, extra1_sz)
        self.assertEqual(w_lsl, 0xD374CC21)
        self.assertEqual(words[3:8], (0xD2800002, 0xD2800003, 0xD2800004, 0xD2800005, 0xD2800006))

        w_bl, w_b = words[8], words[9]
        self.assertEqual(w_bl & 0xFC000000, 0x94000000)
        self.assertEqual((sc_vm + 0x44) + (rqc._sign_extend(w_bl & 0x03FFFFFF, 26) << 2), 0xFFFFFFF00735B348)
        self.assertEqual(w_b & 0xFC000000, 0x14000000)
        self.assertEqual((sc_vm + 0x48) + (rqc._sign_extend(w_b & 0x03FFFFFF, 26) << 2), 0xFFFFFFF00735B220)

        ap_src = (ROOT / "targets/d111_ios18/tools/a10_pipeline.py").read_text(encoding="utf-8")
        self.assertIn(".qc_relink_v3", ap_src)
        self.assertIn("kernelcache source changed for", ap_src)
        sh_src = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn(".qc_relink_v3", sh_src)


class TestV622Fixes(unittest.TestCase):
    def test_udev_rules_v5_parity_across_scripts(self):
        for rel in (
            "scripts/00_check_env.sh",
            "scripts/doctor.py",
            "targets/d111_ios18/tools/a10_pipeline.py",
        ):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("yigitzra1n-udev-v5", txt, f"{rel} missing yigitzra1n-udev-v5")
            self.assertNotIn("yigitzra1n-udev-v4", txt, f"{rel} still references legacy yigitzra1n-udev-v4")
            self.assertIn('ATTR{idProduct}=="12ab"' if rel.endswith(".sh") else 'ATTR{{idProduct}}=="12ab"', txt)
            self.assertIn('ENV{GVFS_IGNORE}="1"', txt)

    def test_pyimg4_compat_complzss_skips_0x180_header(self):
        import types
        from unittest import mock

        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import pyimg4_compat

        class BrokenOldPyimg4Payload:
            def __init__(self, data: bytes):
                self.data = data
                self.compression = 1
                self.decompress_called = False

            def decompress(self):
                self.decompress_called = True
                self.data = b"CORRUPTED_BY_OLD_PYIMG4"

        plain = b"\xcf\xfa\xed\xfe" + b"KERNEL_PAYLOAD_TEST_" * 16
        try:
            import lzss as real_lzss

            comp = real_lzss.compress(plain)
            hdr = bytearray(b"complzss")
            hdr += (0).to_bytes(4, "big")
            hdr += len(plain).to_bytes(4, "big")
            hdr += len(comp).to_bytes(4, "big")
            hdr += (1).to_bytes(4, "big")
            hdr += bytearray(0x180 - len(hdr))
            p = BrokenOldPyimg4Payload(bytes(hdr) + comp + b"\x00" * 32)
            out = pyimg4_compat.decompress_im4p_payload(p)
            self.assertFalse(p.decompress_called)
            self.assertEqual(out, plain)
        except ImportError:
            fake_comp = b"FAKE_LZSS_STREAM_BYTES"
            hdr = bytearray(b"complzss")
            hdr += (0).to_bytes(4, "big")
            hdr += len(plain).to_bytes(4, "big")
            hdr += len(fake_comp).to_bytes(4, "big")
            hdr += (1).to_bytes(4, "big")
            hdr += bytearray(0x180 - len(hdr))
            seen = []
            fake_mod = types.SimpleNamespace(decompress=lambda b: (seen.append(b), plain)[1])
            p = BrokenOldPyimg4Payload(bytes(hdr) + fake_comp + b"TRAILING")
            with mock.patch.dict(sys.modules, {"lzss": fake_mod}):
                out = pyimg4_compat.decompress_im4p_payload(p)
            self.assertFalse(p.decompress_called)
            self.assertEqual(seen, [fake_comp])
            self.assertEqual(out, plain)

        for rel in (
            "scripts/03_build_kernel.py",
            "scripts/04_build_dtree.py",
            "scripts/05_build_ramdisk.py",
            "scripts/relink_baseband_mav13.py",
            "scripts/patch_pmu.py",
            "scripts/linux_build_rootfs.py",
        ):
            self.assertIn("decompress_im4p_payload", (ROOT / rel).read_text(encoding="utf-8"), rel)
        self.assertIn("pyimg4>=0.8.9", (ROOT / "scripts/00_check_env.sh").read_text(encoding="utf-8"))

    def test_a10_prepare_llb_alone_does_not_mark_install_done(self):
        import tempfile
        from unittest import mock

        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import gui_bridge

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "VERSION").write_text("6.2.2\n", encoding="utf-8")
            a10_dir = root / "build/d111_ios18"
            a10_dir.mkdir(parents=True)
            (a10_dir / "ygr_binpack.dmg").write_bytes(b"0" * (2 * 1024 * 1024))
            (a10_dir / "ygr_a10_stage1_rd.dmg").write_bytes(b"0" * (21 * 1024 * 1024))
            (a10_dir / "ygr_a10_installer_rd.dmg").write_bytes(b"0" * (21 * 1024 * 1024))
            (a10_dir / "ygr_overlay_d101.tar").write_bytes(b"0" * (51 * 1024 * 1024))
            bsub = a10_dir / "boot/AABBCCDDEEFF"
            bsub.mkdir(parents=True)
            (bsub / "llb.img4").write_bytes(b"0" * (120 * 1024))
            (bsub / ".board").write_text("d101ap\n", encoding="utf-8")

            dev_a = {"connected": True, "target_id": "d101_ios18", "ecid": "0xAABBCCDDEEFF"}
            with mock.patch.object(gui_bridge, "derive_client_id", return_value="test"):
                st_prep = gui_bridge.compute_workspace_status(root, dev_override=dev_a)
            self.assertTrue(st_prep["prepare_ready_a10_d101"])
            self.assertFalse(st_prep["has_a10_bundle_d101"])

            (bsub / ".install_done").write_text('{"board":"d101ap"}\n', encoding="utf-8")
            with mock.patch.object(gui_bridge, "derive_client_id", return_value="test"):
                st_done = gui_bridge.compute_workspace_status(root, dev_override=dev_a)
            self.assertTrue(st_done["has_a10_bundle_d101"])

            dev_other = {"connected": True, "target_id": "d101_ios18", "ecid": "0x112233445566"}
            with mock.patch.object(gui_bridge, "derive_client_id", return_value="test"):
                st_other = gui_bridge.compute_workspace_status(root, dev_override=dev_other)
            self.assertFalse(st_other["has_a10_bundle_d101"])

    def test_gui_cable_banner_markup_and_reduced_motion(self):
        html = (ROOT / "gui/ui/index.html").read_text(encoding="utf-8")
        css = (ROOT / "gui/ui/style.css").read_text(encoding="utf-8")
        js = (ROOT / "gui/ui/app.js").read_text(encoding="utf-8")
        self.assertIn('id="cable-banner"', html)
        self.assertIn('class="cable-svg"', html)
        self.assertIn("@media (prefers-reduced-motion: no-preference)", css)
        self.assertIn("parseScriptLineForCable", js)
        self.assertIn("a9OnStock15", js)
        self.assertIn('id="opt-force"', html)
        self.assertIn('args.push("--force")', js)
        sh_src = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn('"$CMD" == "prepare" || "$CMD" == "upgrade" || "$CMD" == "boot"', sh_src)
        self.assertIn('id="whats-new-dialog"', html)
        cur_ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertIn(f"ygr_whats_new_seen_v{cur_ver}", js)
        self.assertIn("/api/ui_prefs", js)
        gb_src = (ROOT / "scripts" / "gui_bridge.py").read_text(encoding="utf-8")
        self.assertIn("def save_gui_prefs(", gb_src)
        self.assertIn('if path == "/api/ui_prefs":', gb_src)
        hlp_src = (ROOT / "src" / "yigitzra1n_app" / "yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn("needs_appstore_reboot", hlp_src)
        app_src = (ROOT / "src" / "yigitzra1n_app" / "Yigitzra1nApp.swift").read_text(encoding="utf-8")
        self.assertIn("needsAppStoreReboot", app_src)
        self.assertIn('id="ios26-beta-close"', html)
        self.assertIn("iPhone 7 / 7 Plus call microphone", html)
        wn_swift = (ROOT / "src" / "yigitzra1n_app" / "WhatsNewView.swift").read_text(encoding="utf-8")
        self.assertIn('static let targetVersion = "7.5.0"', wn_swift)
        self.assertIn("static let lockDurationSeconds = 5", wn_swift)
        self.assertIn(".interactiveDismissDisabled(true)", wn_swift)
        self.assertIn("DevicePlatform.isA10Hardware", wn_swift)
        self.assertNotIn("activeTarget(", js)
        self.assertIn("No command will run automatically.", js)
        self.assertIn('id="dfu-start-btn">Start Guided DFU</button>', html)
        self.assertIn('id="topic-form"', html)
        self.assertIn('id="topic-private"', html)
        self.assertIn('id="btn-open-telegram"', html)
        self.assertIn("/api/forum_topic_create", js)
        self.assertIn("/api/forum_topics", js)


class TestV7iOS26AndEdgeCases(unittest.TestCase):
    """v7.0.0 iOS 26.7.5 & cross-target edge-case hardening tests (T01-T17)."""

    @staticmethod
    def _load_ios26_tools():
        for p in (
            str(ROOT / "targets/d111_ios26/tools"),
            str(ROOT / "targets/d111_ios18/tools"),
            str(ROOT / "scripts"),
        ):
            if p not in sys.path:
                sys.path.insert(0, p)
        import a10_pipeline as p18
        import a10_pipeline_ios26 as p26
        import fetch_deps_ios26 as fd26
        return p18, p26, fd26

    @staticmethod
    def _sparse_file(path: Path, size: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            os.ftruncate(fh.fileno(), size)

    def _populate_ios26_prepared(self, base: Path, p26, board: str = "d111ap", include_install: bool = True) -> dict[str, Path]:
        bm = p26.board_meta(board)
        build_dir = base / "build" / "d111_ios26"
        built_dir = build_dir / "deps" / "built"
        raw_dir = base / "deps_ios26" / "raw"
        img_dir = build_dir / "26images"
        self._sparse_file(built_dir / bm["llb_out"], 2048)
        self._sparse_file(built_dir / bm["dt_im4p"], 2048)
        self._sparse_file(built_dir / bm["kc_im4p"], 2 * 1024 * 1024)
        self._sparse_file(raw_dir / f"aop_{bm['board']}.im4p", 2048)
        self._sparse_file(built_dir / "AVE26.im4p", 2048)
        self._sparse_file(built_dir / "sep_d111_ios26.im4p", 2048)
        self._sparse_file(build_dir / "ygr_binpack.dmg", 2 * 1024 * 1024)
        self._sparse_file(build_dir / "ygr_ramdisk_26.dmg", 2 * 1024 * 1024)
        for cx_fn in p26.CRYPTEX_META_FILES:
            self._sparse_file(img_dir / cx_fn, 64)
        if bm["is_qc"]:
            (built_dir / p26.QC_STAMP_NAME).write_text("ok\n", encoding="utf-8")
        if include_install:
            self._sparse_file(build_dir / bm["overlay"], p26.OVERLAY_MIN_BYTES)
            self._sparse_file(build_dir / "rd_stage1_15.dmg", 2 * 1024 * 1024)
            self._sparse_file(build_dir / "rd_stage2_17.dmg", 2 * 1024 * 1024)
            for name in ("root.dmg", "os.dmg", "app.dmg"):
                self._sparse_file(img_dir / name, p26.IMAGE_MIN_BYTES[name])
                (img_dir / f".{name}.retargeted").write_text(p26._image_stamp(name), encoding="utf-8")
        return {
            "build_dir": build_dir,
            "built_dir": built_dir,
            "raw_dir": raw_dir,
            "img_dir": img_dir,
        }

    def test_t01_all_v7_python_and_shell_syntax(self):
        py_files = sorted(
            list((ROOT / "scripts").glob("*.py"))
            + list((ROOT / "targets/d111_ios18/tools").glob("*.py"))
            + list((ROOT / "targets/d111_ios26/tools").glob("*.py"))
        )
        self.assertGreater(len(py_files), 40)
        for p in py_files:
            py_compile.compile(str(p), doraise=True)
        r = subprocess.run(["bash", "-n", str(ROOT / "yigitzra1n.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, f"bash -n failed: {r.stderr}")

    def test_t02_t03_boot_guards_ios26_and_ios18(self):
        import tempfile
        from unittest import mock

        p18, p26, _ = self._load_ios26_tools()
        ecid = "0xAABBCCDDEEFF"

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dirs = self._populate_ios26_prepared(base, p26, board="d111ap", include_install=True)
            empty_build = base / "empty_build"
            empty_build.mkdir()
            with (
                mock.patch.object(p26, "BUILD_DIR", empty_build),
                mock.patch.object(p26, "BUILT_DIR", empty_build / "deps" / "built"),
                mock.patch.object(p26, "RAW_DIR", empty_build / "raw"),
                mock.patch.object(p26, "IMG26_OUT", empty_build / "26images"),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    p26.verify_prepare_complete("d111ap", mode="boot", ecid=ecid)
                self.assertIn("prepare --target d111_ios26", str(ctx.exception))

            with (
                mock.patch.object(p26, "BUILD_DIR", dirs["build_dir"]),
                mock.patch.object(p26, "BUILT_DIR", dirs["built_dir"]),
                mock.patch.object(p26, "RAW_DIR", dirs["raw_dir"]),
                mock.patch.object(p26, "IMG26_OUT", dirs["img_dir"]),
                mock.patch.object(p26, "detect_connected_ecid", return_value=""),
            ):
                # T03: prepared but missing .install_done -> refuse unless --force
                with self.assertRaises(SystemExit) as ctx:
                    p26.verify_prepare_complete("d111ap", mode="boot", ecid=ecid)
                self.assertIn("install --target d111_ios26", str(ctx.exception))

                # --force overrides missing .install_done
                self.assertEqual(p26.verify_prepare_complete("d111ap", mode="boot", ecid=ecid, force=True), [])

                # Wrong board in .install_done -> refuse
                norm_ecid = p18.normalize_ecid(ecid)
                bdir = dirs["build_dir"] / "boot" / norm_ecid
                bdir.mkdir(parents=True)
                (bdir / ".board").write_text("d111ap\n", encoding="utf-8")
                (bdir / ".install_done").write_text(json.dumps({"ecid": norm_ecid, "board": "d101ap"}), encoding="utf-8")
                with self.assertRaises(SystemExit) as ctx:
                    p26.verify_prepare_complete("d111ap", mode="boot", ecid=ecid)
                self.assertIn("board mismatch", str(ctx.exception))

                # Matching ecid + board -> accept
                (bdir / ".install_done").write_text(json.dumps({"ecid": norm_ecid, "board": "d111ap"}), encoding="utf-8")
                self.assertEqual(p26.verify_prepare_complete("d111ap", mode="boot", ecid=ecid), [])

        # iOS 18 a10_pipeline.cmd_boot guards
        with tempfile.TemporaryDirectory() as td:
            b18 = Path(td) / "build_18"
            deps18 = b18 / "deps"
            boot18 = b18 / "boot" / ecid
            boot18.mkdir(parents=True)
            deps18.mkdir(parents=True)
            with (
                mock.patch.object(p18, "ensure_v5_a10_workspace", return_value=(str(deps18), str(boot18))),
                mock.patch.object(p18, "ensure_a10_boot_tools", side_effect=AssertionError("must refuse before boot tools")),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    p18.cmd_boot(ecid, None, board="d111ap", force=False)
                self.assertIn("install --target d111_ios18", str(ctx.exception))

            (boot18 / ".install_done").write_text(json.dumps({"board": "d111ap"}), encoding="utf-8")
            with (
                mock.patch.object(p18, "ensure_v5_a10_workspace", return_value=(str(deps18), str(boot18))),
                mock.patch.object(p18, "ensure_a10_boot_tools") as mock_tools,
                mock.patch.object(p18, "ensure_a10_boot_bundle"),
                mock.patch.object(p18, "verify_manifest"),
                mock.patch.object(p18, "_run_a10_boot_with_stale_recovery"),
            ):
                rc = p18.cmd_boot(ecid, None, board="d111ap", force=False)
                self.assertEqual(rc, 0)
                mock_tools.assert_called_once()

    def test_t04_t05_t06_t07_install_preflight_and_artifact_validation(self):
        import tempfile
        from unittest import mock

        _, p26, _ = self._load_ios26_tools()

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # T04: empty workspace fails install pre-flight
            empty = base / "empty"
            empty.mkdir()
            with (
                mock.patch.object(p26, "BUILD_DIR", empty),
                mock.patch.object(p26, "BUILT_DIR", empty / "deps" / "built"),
                mock.patch.object(p26, "RAW_DIR", empty / "raw"),
                mock.patch.object(p26, "IMG26_OUT", empty / "26images"),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    p26.verify_prepare_complete("d111ap", mode="install")
                self.assertIn("prepare --target d111_ios26", str(ctx.exception))

            # T05: valid prepared workspace passes, then deleting/truncating each critical artifact fails
            dirs = self._populate_ios26_prepared(base, p26, board="d111ap", include_install=True)
            with (
                mock.patch.object(p26, "BUILD_DIR", dirs["build_dir"]),
                mock.patch.object(p26, "BUILT_DIR", dirs["built_dir"]),
                mock.patch.object(p26, "RAW_DIR", dirs["raw_dir"]),
                mock.patch.object(p26, "IMG26_OUT", dirs["img_dir"]),
            ):
                self.assertEqual(p26.verify_prepare_complete("d111ap", mode="install"), [])

                for rel_parent, name in [
                    ("img_dir", "root.dmg"),
                    ("img_dir", "os.dmg"),
                    ("img_dir", "app.dmg"),
                    ("img_dir", ".root.dmg.retargeted"),
                    ("img_dir", ".os.dmg.retargeted"),
                    ("img_dir", ".app.dmg.retargeted"),
                    ("build_dir", "ygr_overlay_d111ap.tar"),
                ]:
                    target = dirs[rel_parent] / name
                    orig_size = target.stat().st_size
                    orig_bytes = target.read_bytes() if orig_size < 4096 else None
                    # Truncate to 0-byte (T05 + T06)
                    with target.open("wb") as fh:
                        os.ftruncate(fh.fileno(), 0)
                    with self.assertRaises(SystemExit, msg=f"0-byte {name} should fail install pre-flight"):
                        p26.verify_prepare_complete("d111ap", mode="install")
                    # Remove completely
                    target.unlink()
                    with self.assertRaises(SystemExit, msg=f"missing {name} should fail install pre-flight"):
                        p26.verify_prepare_complete("d111ap", mode="install")
                    # Restore
                    if orig_bytes is not None:
                        target.write_bytes(orig_bytes)
                    else:
                        self._sparse_file(target, orig_size)

                # T07: stale stamps fail _image_current()
                for name in ("root.dmg", "os.dmg", "app.dmg"):
                    dmg_p = dirs["img_dir"] / name
                    st_p = dirs["img_dir"] / f".{name}.retargeted"
                    self.assertTrue(p26._image_current(dmg_p, st_p))
                    st_p.write_text("old-v0\n", encoding="utf-8")
                    self.assertFalse(p26._image_current(dmg_p, st_p))
                    st_p.write_text(p26._image_stamp(name), encoding="utf-8")
                    self.assertTrue(p26._image_current(dmg_p, st_p))

                # T06: _valid_file() rejects 0-byte and truncated files
                probe = base / "probe.bin"
                probe.write_bytes(b"")
                self.assertFalse(p26._valid_file(probe, 1))
                probe.write_bytes(b"abc")
                self.assertFalse(p26._valid_file(probe, 4))
                self.assertTrue(p26._valid_file(probe, 3))

    def test_t09_doctor_strict_rejects_missing_or_non_executable_tools(self):
        import io
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock

        _, p26, _ = self._load_ios26_tools()

        with tempfile.TemporaryDirectory() as td:
            fake_tool = Path(td) / "ipsw"
            fake_tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_tool.chmod(0o644)  # non-executable
            with (
                mock.patch.object(p26, "_find_tool", return_value=None),
                mock.patch.object(p26.shutil, "which", return_value=None),
                mock.patch.object(p26, "_log_disk", return_value=100.0),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as err,
            ):
                rc = p26.cmd_doctor("d111ap", td, strict=True)
            self.assertEqual(rc, 1)
            self.assertIn("Missing required host tools", err.getvalue())

            # Non-executable file in host_bin/boot_tools fails _find_tool
            boot_bin = Path(td) / "boot_tools" / "bin"
            boot_bin.mkdir(parents=True)
            nx = boot_bin / "hfsplus"
            nx.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            nx.chmod(0o644)
            with (
                mock.patch.object(p26, "DEPS_DIR", Path(td)),
                mock.patch.object(p26.a10_host, "find_host_bin", return_value=""),
                mock.patch.object(p26.shutil, "which", return_value=None),
            ):
                self.assertIsNone(p26._find_tool("hfsplus"))
                nx.chmod(0o755)
                self.assertEqual(p26._find_tool("hfsplus"), str(nx))

    def test_t11_t12_t13_board_mismatch_bdid_regex_and_missing_board(self):
        import tempfile
        from unittest import mock

        p18, p26, _ = self._load_ios26_tools()

        # T11: connected n71ap or d101ap refuses immediately when target is d111ap
        for bad_dev, expected_hint in [
            ({"mode": "DFU", "cpid": "0x8000", "bdid": "0x04", "prod": "iPhone8,1", "board": "n71ap", "name": "iPhone 6s", "suggested_target": "n71_ios16", "ecid": "0x1111"}, "n71_ios16"),
            ({"mode": "DFU", "cpid": "0x8010", "bdid": "0x0c", "prod": "iPhone9,3", "board": "d101ap", "name": "iPhone 7 Intel", "suggested_target": "d101_ios26", "ecid": "0x2222"}, "d101_ios26"),
        ]:
            with mock.patch.object(p26, "detect_connected_device", return_value=bad_dev):
                with self.assertRaises(SystemExit) as ctx:
                    p26.resolve_ecid_strict(None, board="d111ap", required=True)
                self.assertIn(bad_dev["board"], str(ctx.exception))
                self.assertIn(expected_hint, str(ctx.exception))

            with (
                mock.patch.object(p18, "detect_connected_ecid", return_value=""),
                mock.patch.object(p18, "detect_connected_device", return_value={"board": bad_dev["board"], "desc": bad_dev["name"], "target": expected_hint, "ecid": bad_dev["ecid"]}),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    p18.resolve_ecid(None, required=True, board="d111ap")
                self.assertIn(bad_dev["board"], str(ctx.exception))

        # T12: anchored BDID regex in yigitzra1n.sh rejects 0x0e0 and 0x08f
        sh_txt = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn('grep -qiE "BDID: ${want_bdid}([[:space:]]|$)"', sh_txt)
        for want_bdid, bad_val in [("0x0e", "0x0e0"), ("0x08", "0x08f")]:
            r = subprocess.run(
                ["bash", "-c", f'echo "CPID: 0x8010\nBDID: {bad_val}" | grep -qiE "BDID: {want_bdid}([[:space:]]|$)"'],
                capture_output=True,
            )
            self.assertNotEqual(r.returncode, 0, f"{want_bdid} must not match {bad_val}")
            r_good = subprocess.run(
                ["bash", "-c", f'echo "CPID: 0x8010\nBDID: {want_bdid}" | grep -qiE "BDID: {want_bdid}([[:space:]]|$)"'],
                capture_output=True,
            )
            self.assertEqual(r_good.returncode, 0)

        # T13: missing .board in cached boot/<ecid>/ never defaults to d111ap
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "boot" / "AABBCCDDEEFF"
            bdir.mkdir(parents=True)
            (bdir / ".stage1_done").write_text("1\n", encoding="utf-8")
            # No .board file!
            with (
                mock.patch.object(p26, "BUILD_DIR", Path(td)),
                mock.patch.object(p26, "detect_connected_ecid", return_value=""),
            ):
                self.assertEqual(p26.resolve_ecid_strict(None, board="d111ap", required=False), "")
            with (
                mock.patch.object(p18, "BUILD_DIR", str(td)),
                mock.patch.object(p18, "detect_connected_ecid", return_value=""),
            ):
                self.assertEqual(p18.resolve_ecid(None, required=False, board="d111ap"), "")

    def test_t14_validate_local_ipsw_and_verify_ipsw_cli(self):
        import plistlib
        import tempfile
        import zipfile

        _, _, fd26 = self._load_ios26_tools()
        verify_py = str(ROOT / "scripts/verify_ipsw.py")

        def make_ipsw(path: Path, ver: str, build: str, prods: list[str]) -> None:
            manifest = plistlib.dumps({
                "ProductVersion": ver,
                "ProductBuildVersion": build,
                "SupportedProductTypes": prods,
            })
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("BuildManifest.plist", manifest)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            z0 = d / "zero.ipsw"
            z0.write_bytes(b"")
            with self.assertRaises(ValueError):
                fd26._validate_local_ipsw(z0, "ipad_pro_26.7.5")
            self.assertNotEqual(subprocess.run([sys.executable, verify_py, str(z0), "test"]).returncode, 0)

            zn = d / "notzip.ipsw"
            zn.write_text("not a zip archive", encoding="utf-8")
            with self.assertRaises(ValueError):
                fd26._validate_local_ipsw(zn, "ipad_pro_26.7.5")
            self.assertEqual(subprocess.run([sys.executable, verify_py, str(zn), "test"]).returncode, 22)

            zw_ver = d / "wrong_ver.ipsw"
            make_ipsw(zw_ver, "16.7.16", "20H392", ["iPhone8,1"])
            with self.assertRaises(ValueError):
                fd26._validate_local_ipsw(zw_ver, "ipad_pro_26.7.5")
            self.assertEqual(
                subprocess.run([sys.executable, verify_py, str(zw_ver), "test", "--expect-version", "26.7.5"]).returncode,
                24,
            )

            zw_build = d / "wrong_build.ipsw"
            make_ipsw(zw_build, "26.7.5", "23H999", ["iPad8,1"])
            with self.assertRaises(ValueError):
                fd26._validate_local_ipsw(zw_build, "ipad_pro_26.7.5")
            self.assertEqual(
                subprocess.run([sys.executable, verify_py, str(zw_build), "test", "--expect-build", "23H250"]).returncode,
                24,
            )

            zw_prod = d / "wrong_prod.ipsw"
            make_ipsw(zw_prod, "26.7.5", "23H250", ["iPhone9,4"])
            with self.assertRaises(ValueError):
                fd26._validate_local_ipsw(zw_prod, "ipad_pro_26.7.5")
            self.assertEqual(
                subprocess.run([sys.executable, verify_py, str(zw_prod), "test", "--expect-product", "iPad8,1"]).returncode,
                24,
            )

            z_ok = d / "good.ipsw"
            make_ipsw(z_ok, "26.7.5", "23H250", ["iPad8,1", "iPad8,3"])
            fd26._validate_local_ipsw(z_ok, "ipad_pro_26.7.5")
            self.assertEqual(
                subprocess.run([
                    sys.executable, verify_py, str(z_ok), "test",
                    "--expect-version", "26.7.5",
                    "--expect-build", "23H250",
                    "--expect-product", "iPad8,1",
                ]).returncode,
                0,
            )

    def test_t16_clean_removes_both_overlay_names_and_preserves_boot(self):
        import tempfile

        sh_lines = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8").splitlines()
        start = next(i for i, ln in enumerate(sh_lines) if ln.startswith("cmd_clean()"))
        end = next(i for i in range(start + 1, len(sh_lines)) if sh_lines[i] == "}")
        cmd_clean_body = "\n".join(sh_lines[start:end + 1])

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "build"
            for sub_name, tgt, short in [
                ("d111_ios26", "d101_ios26", "d101"),
                ("d111_ios26", "d11_ios26", "d11"),
                ("d111_ios26", "d10_ios26", "d10"),
                ("d111_ios18", "d101_ios18", "d101"),
                ("d111_ios18", "d11_ios18", "d11"),
                ("d111_ios18", "d10_ios18", "d10"),
            ]:
                sdir = bdir / sub_name
                sdir.mkdir(parents=True, exist_ok=True)
                ov_ap = sdir / f"ygr_overlay_{short}ap.tar"
                ov_sh = sdir / f"ygr_overlay_{short}.tar"
                ov_ap.write_text("ap", encoding="utf-8")
                ov_sh.write_text("sh", encoding="utf-8")
                keep = sdir / "boot" / "AABB" / ".install_done"
                keep.parent.mkdir(parents=True, exist_ok=True)
                keep.write_text('{"ok":true}\n', encoding="utf-8")
                script = (
                    f'set -euo pipefail\n'
                    f'ROOT_DIR="{td}"\n'
                    f'BUILD_DIR="{bdir}"\n'
                    f'TARGET_ID="{tgt}"\n'
                    f'safe_tmp="{td}"\n'
                    f'{cmd_clean_body}\n'
                    f'cmd_clean\n'
                )
                r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"clean {tgt} failed: {r.stderr}\n{r.stdout}")
                self.assertFalse(ov_ap.exists(), f"{ov_ap} should be deleted")
                self.assertFalse(ov_sh.exists(), f"{ov_sh} should be deleted")
                self.assertTrue(keep.is_file(), f"{keep} must be preserved")

    def test_t17_all_10_targets_and_qc_relink_v3_guard(self):
        targets = [
            "n71_ios16", "n66_ios16",
            "d111_ios18", "d101_ios18", "d11_ios18", "d10_ios18",
            "d111_ios26", "d101_ios26", "d11_ios26", "d10_ios26",
        ]
        tj = json.loads((ROOT / "config/targets.json").read_text(encoding="utf-8"))
        tj_targets = tj.get("targets", tj)
        for t in targets:
            self.assertIn(t, tj_targets, f"missing {t} in config/targets.json")
        for rel in ("yigitzra1n.sh", "scripts/gui_bridge.py", "gui/ui/index.html", "gui/ui/app.js"):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            for t in targets:
                self.assertIn(t, txt, f"missing {t} in {rel}")
        sh_txt = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn('.qc_relink_v3', sh_txt)
        self.assertIn('[[ "$A10_BOARD" == "d10ap" || "$A10_BOARD" == "d11ap" ]]', sh_txt)

    def test_live_fix_lockin_invariants_and_readme_voice(self):
        import re

        # 1. build_ygr_binpack.py patches try_uicache.sh cleanly & idempotently
        if str(ROOT / "targets/d111_ios18/tools") not in sys.path:
            sys.path.insert(0, str(ROOT / "targets/d111_ios18/tools"))
        import build_ygr_binpack as byb
        sample = "#!/bin/sh\nwhile [ ! -e \"$1\" ]; do\n  echo wait\ndone\n"
        once = byb._patch_try_uicache_script(sample)
        twice = byb._patch_try_uicache_script(once)
        self.assertIn(byb.TRY_UICACHE_GUARD_LINE, once)
        self.assertIn("ygr_loop_cap", once)
        self.assertEqual(once, twice, "try_uicache patch must be idempotent")

        # 2. build_overlay_a10_ios26.py + a10_overlay_plists_ios26.py invariants
        ov_txt = (ROOT / "targets/d111_ios26/tools/build_overlay_a10_ios26.py").read_text(encoding="utf-8")
        pl_txt = (ROOT / "targets/d111_ios26/tools/a10_overlay_plists_ios26.py").read_text(encoding="utf-8")
        for tok in ("direct_system_apps.json", "0:0", "libygr_ccfix.dylib", "libyigitzra1n_sb.dylib", "mobileactivationd", "gmr", "if \"awk\" in body:"):
            self.assertIn(tok, ov_txt, f"missing invariant {tok} in build_overlay_a10_ios26.py")
        self.assertIn("Generic", pl_txt)
        self.assertIn("Haptics", pl_txt)

        # 3. fetch_deps_ios26.py invariants
        fd_txt = (ROOT / "targets/d111_ios26/tools/fetch_deps_ios26.py").read_text(encoding="utf-8")
        self.assertIn("ygr_extract_18_baseband_runnable.py", fd_txt)
        self.assertIn("--include-camera", fd_txt)
        self.assertNotIn("dyld extract", fd_txt)
        self.assertNotIn('"/Volumes/', fd_txt)
        self.assertIn('"tvos26_ota"', fd_txt)
        _, _, fd26 = self._load_ios26_tools()
        self.assertIn("tvos26_ota", fd26.REMOTE_IPSW_URLS)

        # 4. Zero home_button hits across targets/d111_ios26/tools/
        for p in sorted((ROOT / "targets/d111_ios26/tools").glob("*.py")):
            self.assertNotIn("home_button", p.read_text(encoding="utf-8"), f"unexpected home_button in {p}")

        # 5. README v7.0.0 release notes strictly singular first person
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for pat in (r"## What's new in v7\.0\.0.*?(?=\n## |\Z)", r"## v7\.0\.0 ile neler yeni\?.*?(?=\n## |\Z)"):
            m = re.search(pat, readme, re.S)
            self.assertIsNotNone(m, f"missing README section {pat}")
            hits = re.findall(r"\b(we|our|ours|us|biz|bizim|bize|bizde|bizden)\b", m.group(0), re.I)
            self.assertEqual(hits, [], f"plural first-person words in v7.0.0 notes: {hits}")


class TestIos18To26UpgradeAndSmartAuto(unittest.TestCase):
    def _load_ios26_mods(self):
        tools26 = str(ROOT / "targets/d111_ios26/tools")
        tools18 = str(ROOT / "targets/d111_ios18/tools")
        for p in (tools18, tools26):
            if p not in sys.path:
                sys.path.insert(0, p)
        import a10_pipeline_ios26 as p26
        import ygr_a10_install_ios26 as inst26
        return p26, inst26

    def test_installer_c_apfs_delete_hard_whitelist(self):
        src = (ROOT / "targets/d111_ios18/src/installer/ygr_a10_installer.c").read_text(encoding="utf-8")
        self.assertIn("OP_APFS_DELETE = 13", src)
        self.assertIn("APFSVolumeDelete", src)
        self.assertIn('strcmp(probe_out, "YGRoot18") != 0 && strcmp(probe_out, "YGRoot26") != 0', src)
        self.assertIn("refusing to delete protected volume", src)
        # Keep iOS 18 OP_PING contract intact
        self.assertIn('"yigitzra1n-v5-a10-installer-native"', src)

    def test_install_done_ecid_0x_normalization_and_cryptex_meta_gate(self):
        p26, _ = self._load_ios26_mods()
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            bdir = td_p / "boot" / "525D910338F26"
            bdir.mkdir(parents=True)
            (bdir / ".install_done").write_text(
                json.dumps({"ecid": "0x000525d910338f26", "board": "d111ap"}),
                encoding="utf-8",
            )
            ok, reason = p26._install_done_matches(bdir, "525D910338F26", "d111ap")
            self.assertTrue(ok, f"0x-prefixed ECID should match normalized ECID: {reason}")
            ok2, _ = p26._install_done_matches(bdir, "DEADBEEF", "d111ap")
            self.assertFalse(ok2, "Different ECID must still be rejected")

            # Verify missing cryptex metadata fails verify_prepare_complete for install, upgrade, and boot
            fake_build = td_p / "build26"
            fake_built = fake_build / "deps" / "built"
            fake_raw = td_p / "deps26" / "raw"
            fake_raw_img = td_p / "deps26" / "26images"
            fake_out_img = fake_build / "26images"
            for d in (fake_built, fake_raw, fake_raw_img, fake_out_img):
                d.mkdir(parents=True, exist_ok=True)
            for fn, sz in (
                (fake_built / "llb_d111.bin", 2048),
                (fake_built / "devicetree.d111ap.im4p", 2048),
                (fake_built / "kernelcache_d111_26.7.5.im4p", 2 * 1024 * 1024),
                (fake_raw / "aop_d111ap.im4p", 2048),
                (fake_built / "AVE26.im4p", 2048),
                (fake_built / "sep_d111_ios26.im4p", 2048),
                (fake_build / "ygr_binpack.dmg", 2 * 1024 * 1024),
                (fake_build / "ygr_ramdisk_26.dmg", 2 * 1024 * 1024),
                (fake_build / "rd_stage2_17.dmg", 2 * 1024 * 1024),
                (fake_build / "rd_stage1_15.dmg", 2 * 1024 * 1024),
            ):
                fn.write_bytes(b"\x00" * sz)
            with mock.patch.object(p26, "BUILD_DIR", fake_build), \
                 mock.patch.object(p26, "BUILT_DIR", fake_built), \
                 mock.patch.object(p26, "RAW_DIR", fake_raw), \
                 mock.patch.object(p26, "RAW_IMG26", fake_raw_img), \
                 mock.patch.object(p26, "IMG26_OUT", fake_out_img):
                for mode in ("install", "upgrade", "boot"):
                    with self.assertRaises(SystemExit) as cm:
                        p26.verify_prepare_complete("d111ap", mode=mode, ecid="525D910338F26", force=True)
                    self.assertIn("app.dmg.root_hash", str(cm.exception))

    def test_seed_im4m_from_ios18(self):
        p26, _ = self._load_ios26_mods()
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            b18 = td_p / "build18"
            src = b18 / "boot" / "525D910338F26" / "im4m"
            src.parent.mkdir(parents=True)
            im4m_bytes = b"\x30\x82\x10\x00\x16\x04IM4M" + (b"A" * 2048)
            src.write_bytes(im4m_bytes)
            dst_boot = td_p / "build26" / "boot" / "525D910338F26"
            with mock.patch.object(p26, "IOS18_BUILD_DIR", b18):
                seeded = p26._seed_im4m_from_ios18(dst_boot, "0x000525d910338f26")
                self.assertTrue(seeded)
                self.assertEqual((dst_boot / "im4m").read_bytes(), im4m_bytes)
                self.assertFalse(p26._seed_im4m_from_ios18(dst_boot, "0x000525d910338f26", prefer_ios18=True))
                # Stale older iOS 26 im4m with different bytes must be replaced during upgrade
                old_im4m = b"\x30\x82\x10\x00\x16\x04IM4M" + (b"B" * 2048)
                (dst_boot / "im4m").write_bytes(old_im4m)
                (dst_boot / ".bundle_meta.json").write_text('{"im4m_source": "device_apticket"}', encoding="utf-8")
                self.assertTrue(p26._seed_im4m_from_ios18(dst_boot, "0x000525d910338f26", prefer_ios18=True))
                self.assertEqual((dst_boot / "im4m").read_bytes(), im4m_bytes)

        sh_src = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertNotIn("no auto-reboot on A10", sh_src)
        self.assertIn("auto-reboot trigger armed at 2s if you use Guided DFU", sh_src)
        js_src = (ROOT / "gui/ui/app.js").read_text(encoding="utf-8")
        self.assertIn("!knownOn18 && !inRecOrDfu && isIos26Target() && ios26InstalledForBoard()", js_src)
        main_m = (ROOT / "gui/macos/main.m").read_text(encoding="utf-8")
        self.assertNotIn("/usr/bin/ditto", main_m)
        self.assertIn("copyTreeInProcess", main_m)
        html_src = (ROOT / "gui/ui/index.html").read_text(encoding="utf-8")
        self.assertIn('id="dl-progress-step"', html_src)
        self.assertIn(r"\[YGR\d*\]", js_src)
        gb_src = (ROOT / "scripts/gui_bridge.py").read_text(encoding="utf-8")
        self.assertIn(r"\[YGR\d*\]", gb_src)

    def test_upgrade_a10_18_to_26_mock_e2e_and_safety_guards(self):
        p26, inst26 = self._load_ios26_mods()

        class FakeCli:
            def __init__(self, vols, in_progress=False, has_apps=True):
                self.vols = dict(vols)
                self.in_progress = in_progress
                self.has_apps = has_apps
                self.devs = ["disk1s1", "disk1s2", "disk1s3", "disk1s4", "disk1s5", "disk1s6", "disk1s7"]
                self.ops = []
                self.deleted = []
                self.puts = []
                self.rms = []
                self.nvram = []
                self.rebooted = False
                self.split_called = False

            def connect(self): pass
            def close(self): pass
            def reboot(self): self.rebooted = True
            def split_apfs(self):
                self.split_called = True
                return (0, "should not be called")

            def _rpc(self, op, arg, file_path=None, timeout=120.0):
                self.ops.append((op, arg.decode("utf-8", "ignore")))
                if op == inst26.OP_APFS_DELETE:
                    dev = arg.decode("utf-8")
                    bare = dev.split("/")[-1]
                    self.deleted.append(bare)
                    if bare in self.devs:
                        self.devs.remove(bare)
                    return (0, f"deleted {dev}")
                return (0, "ok")

            def listdir(self, path, check=True):
                if path == "/dev":
                    return list(self.devs)
                if path == "/mnt8":
                    return [".ygr_upgrade_in_progress"] if self.in_progress else ["Applications"]
                if path == "/mnt8/Applications":
                    return ["Preferences.app", "Camera.app"] if self.has_apps else []
                if path.endswith("/ICE16"):
                    return ["ICE16.bbfw"]
                if path.endswith("/Baseband"):
                    return ["ICE16"]
                if path.endswith("com.apple.factorydata"):
                    return ["bbcl-00000060-1", "bbcl-00000065-1"]
                if path.endswith("com.apple.kernelcaches"):
                    return ["kernelcache.ios15.bak", "kernelcachd"]
                if path == "/mnt8/System/Library/AppPlaceholders":
                    return ["Camera.app"]
                return []

            def readfile(self, path):
                if path == "/mnt6/active":
                    return "ABCD1234\n"
                return ""

            def readfile_bytes(self, path):
                if path.endswith("apticket.der"):
                    return b"\x30\x82\x10\x00\x16\x04IM4M" + (b"T" * 1500)
                return b""

            def exec(self, argv, check=True, timeout=900.0):
                if argv[0] == "/sbin/newfs_apfs":
                    self.devs.append("disk1s8")
                    return (0, "created")
                if argv[0] == "/usr/sbin/nvram":
                    self.nvram.append(argv[1])
                    return (0, "")
                return (0, "")

            def put(self, local_path, remote_path):
                self.puts.append(remote_path)

            def untar(self, tar_path, dest_dir):
                return "extracted 10 entries"

            def mkdir(self, path): pass
            def rm(self, path, check=False):
                self.rms.append(path)
            def symlink(self, tgt, lnk, check=True): pass
            def rename(self, oldp, newp): return 0

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            bdir = td_p / "build26"
            (bdir / "26images").mkdir(parents=True)
            for fn in ("root.dmg", "os.dmg", "app.dmg"):
                (bdir / "26images" / fn).write_bytes(b"img")
            boot26 = bdir / "boot" / "525D910338F26"
            boot26.mkdir(parents=True)
            (boot26 / "im4m").write_bytes(b"\x30\x82\x10\x00\x16\x04IM4M" + (b"T" * 1500))
            (boot26 / "preboot.tar").write_bytes(b"pb")
            (boot26 / "cryptex.tar").write_bytes(b"cx")
            ov = bdir / "ygr_overlay_d111ap.tar"
            with tarfile.open(ov, "w") as tf:
                ti = tarfile.TarInfo("./Applications/Camera.app/Camera")
                ti.size = 4
                tf.addfile(ti, io.BytesIO(b"TEST"))
            boot18 = td_p / "build18" / "boot" / "525D910338F26"
            boot18.mkdir(parents=True)
            (boot18 / ".install_done").write_text('{"board":"d111ap"}\n', encoding="utf-8")

            # 1. Happy path: YGRoot18 + Data + User -> deletes YGRoot18, preserves Data/User, skips split, writes .install_done
            cli_ok = FakeCli({
                "Preboot": ["disk1s3"], "Hardware": ["disk1s4"], "Data": ["disk1s2"],
                "User": ["disk1s5"], "xART": ["disk1s6"], "YGRoot18": ["disk1s7"],
            })
            with mock.patch.object(inst26.base_inst, "YgrStreamClient", return_value=cli_ok), \
                 mock.patch.object(inst26.base_inst, "discover_apfs_volumes", return_value=("disk1s", "/dev/disk1", cli_ok.vols)), \
                 mock.patch("time.sleep", return_value=None):
                inst26.upgrade_a10_18_to_26(
                    str(bdir), str(boot26), str(ov), "iproxy",
                    board="d111ap", ecid="525D910338F26", ios18_boot_dir=str(boot18),
                )
            self.assertEqual(cli_ok.deleted, ["disk1s7"])
            self.assertFalse(cli_ok.split_called, "Keep-Data upgrade must NOT re-run apfs_migrator split")
            self.assertTrue(cli_ok.rebooted)
            self.assertIn("/mnt6/cryptex1/current", cli_ok.rms)
            self.assertIn("/mnt8/.ygr_rc_hook.tar", cli_ok.puts)
            self.assertIn("p1-fakefs-rootdev=disk1s8", cli_ok.nvram)
            done_j = json.loads((boot26 / ".install_done").read_text(encoding="utf-8"))
            self.assertEqual(done_j["upgraded_from"], "18.7.12")
            self.assertEqual(done_j["volume"], "YGRoot26")
            self.assertFalse((boot18 / ".install_done").exists())
            self.assertTrue((boot18 / ".install_done.upgraded_to_ios26").is_file())

            # 2. Safety guard: missing User volume must refuse before deleting anything
            cli_no_user = FakeCli({
                "Preboot": ["disk1s3"], "Hardware": ["disk1s4"], "Data": ["disk1s2"],
                "YGRoot18": ["disk1s7"],
            })
            with mock.patch.object(inst26.base_inst, "YgrStreamClient", return_value=cli_no_user), \
                 mock.patch.object(inst26.base_inst, "discover_apfs_volumes", return_value=("disk1s", "/dev/disk1", cli_no_user.vols)):
                with self.assertRaises(RuntimeError) as cm:
                    inst26.upgrade_a10_18_to_26(str(bdir), str(boot26), str(ov), "iproxy", board="d111ap", ecid="525D910338F26")
                self.assertIn("User volume not found", str(cm.exception))
            self.assertEqual(cli_no_user.deleted, [])

            # 3. Safety guard: completed YGRoot26 must NOT be deleted
            cli_done26 = FakeCli({
                "Preboot": ["disk1s3"], "Hardware": ["disk1s4"], "Data": ["disk1s2"],
                "User": ["disk1s5"], "YGRoot26": ["disk1s7"],
            }, in_progress=False, has_apps=True)
            with mock.patch.object(inst26.base_inst, "YgrStreamClient", return_value=cli_done26), \
                 mock.patch.object(inst26.base_inst, "discover_apfs_volumes", return_value=("disk1s", "/dev/disk1", cli_done26.vols)):
                with self.assertRaises(RuntimeError) as cm:
                    inst26.upgrade_a10_18_to_26(str(bdir), str(boot26), str(ov), "iproxy", board="d111ap", ecid="525D910338F26")
                self.assertIn("already has a completed YGRoot26", str(cm.exception))
            self.assertEqual(cli_done26.deleted, [])

            # 4. Safety guard: _apfs_delete_volume refuses Data/User/Preboot in Python layer too
            with self.assertRaises(ValueError):
                inst26._apfs_delete_volume(cli_ok, "disk1s2", "Data")

    def test_smart_auto_ios_variant_selection(self):
        scripts_dir = str(ROOT / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import gui_bridge as gb

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            b18 = root / "build" / "d111_ios18" / "boot" / "525D910338F26"
            b26 = root / "build" / "d111_ios26" / "boot" / "525D910338F26"
            b18.mkdir(parents=True)
            b26.mkdir(parents=True)
            (b18 / ".board").write_text("d111ap\n", encoding="utf-8")
            (b26 / ".board").write_text("d111ap\n", encoding="utf-8")

            # Neither has .install_done -> default ios18 when both build dirs exist
            self.assertEqual(gb._resolve_a10_ios_variant(root, "d111ap", ecid="0x000525d910338f26"), "ios18")
            # Only iOS 26 has .install_done -> smart auto picks ios26 even when build/d111_ios18 exists!
            (b26 / ".install_done").write_text('{"board":"d111ap"}\n', encoding="utf-8")
            self.assertEqual(gb._resolve_a10_ios_variant(root, "d111ap", ecid="0x000525d910338f26"), "ios26")
            # Decimal UniqueChipID (from ideviceinfo) matches hex ECID folder too
            dec_ecid = str(int("525D910338F26", 16))
            self.assertEqual(gb._resolve_a10_ios_variant(root, "d111ap", ecid=dec_ecid), "ios26")
            # Live iOS version overrides marker
            self.assertEqual(gb._resolve_a10_ios_variant(root, "d111ap", ecid=dec_ecid, ios_version="18.7.12"), "ios18")
            self.assertEqual(gb._resolve_a10_ios_variant(root, "d111ap", ecid=dec_ecid, ios_version="26.7.5"), "ios26")

        # Also check gui_bridge ALLOWED_CMDS & USB_EXCLUSIVE_CMDS include upgrade
        self.assertIn("upgrade", gb.ALLOWED_CMDS)
        self.assertIn("upgrade", gb.USB_EXCLUSIVE_CMDS)

    def test_cli_upgrade_guards_a9_and_a10_preflight(self):
        # A9 must reject upgrade cleanly
        r_a9 = subprocess.run(
            ["bash", str(ROOT / "yigitzra1n.sh"), "upgrade", "--target", "n71_ios16", "--no-update"],
            capture_output=True, text=True, env={**os.environ, "YIGITZRA1N_NO_GUI_INSTALL": "1"},
        )
        self.assertNotEqual(r_a9.returncode, 0)
        self.assertIn("only for A10", r_a9.stderr)

    def test_ios26_dt_disables_trm_for_usb_finder(self):
        dt_src = (ROOT / "targets/d111_ios26/tools/build_dt_a10_ios26.py").read_text(encoding="utf-8")
        self.assertIn('base[defaults_path].props["trm-enabled"] = (CELL.pack(0), 0)', dt_src)

    def test_ios26_release_v7_guards_and_parity(self):
        # 1. Stage 1 & Stage 2 install guard against existing YGRoot18 / YGRoot26
        inst26_src = (ROOT / "targets/d111_ios26/tools/ygr_a10_install_ios26.py").read_text(encoding="utf-8")
        self.assertIn("Existing yigitzra1n iOS 18", inst26_src)
        self.assertGreaterEqual(inst26_src.count("vols.get(IOS18_VOLUME_NAME"), 2)

        # 2. Per-family Stage-1 ramdisk paths separate d111/d11 vs d101/d10
        sys.path.insert(0, str(ROOT / "targets/d111_ios26/tools"))
        import a10_pipeline_ios26 as p26
        self.assertEqual(p26._rd_stage1_path("d111ap").name, "rd_stage1_15.dmg")
        self.assertEqual(p26._rd_stage1_path("d101ap").name, "rd_stage1_15_d101.dmg")
        self.assertEqual(p26._rd_stage1_path("d10ap").name, "rd_stage1_15_d101.dmg")

        # 3. CommCenter + libygr_cellular.dylib wired with com.apple.coretelephony
        ov26_src = (ROOT / "targets/d111_ios26/tools/build_overlay_a10_ios26.py").read_text(encoding="utf-8")
        inj26_src = (ROOT / "targets/d111_ios26/tools/ygr_inject_dylibs_26.py").read_text(encoding="utf-8")
        self.assertIn("CoreTelephony.framework/Support/CommCenter", ov26_src)
        self.assertIn("stage_intel_carrier_files", ov26_src)
        self.assertIn("libygr_cellular.dylib", inj26_src)
        self.assertIn("com.apple.coretelephony", inj26_src)

        # 4. pyimg4<=0.8.8 complzss 0x180 header guard in iOS 26 tools
        dt26_src = (ROOT / "targets/d111_ios26/tools/build_dt_a10_ios26.py").read_text(encoding="utf-8")
        kc26_src = (ROOT / "targets/d111_ios26/tools/kc26.py").read_text(encoding="utf-8")
        self.assertIn('raw.startswith(b"complzss")', dt26_src)
        self.assertIn("0x180", kc26_src)

        # 5. Prebuilt fakedyld_ios26 present and .gitignore tracks compiled/*.dylib
        self.assertTrue((ROOT / "targets/d111_ios26/compiled/fakedyld_ios26").is_file())
        gi_src = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("!targets/d111_ios26/compiled/*.dylib", gi_src)
        self.assertIn("deps_ios26/", gi_src)

        # 6. GUI app.js preserves ios26 suffix in parseScriptLineForDfu
        app_js = (ROOT / "gui/ui/app.js").read_text(encoding="utf-8")
        self.assertIn("const lineIs26 =", app_js)
        self.assertIn("d111_${suf}", app_js)

        # 7. QC manifest invalidation detects Intel KC change
        import relink_qc_baseband_a10_ios26 as rqc26
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            f_intel = tdp / "intel.im4p"
            f_donor = tdp / "donor.im4p"
            f_out = tdp / "qc.im4p"
            f_st = tdp / ".qc_relink_v3"
            f_intel.write_bytes(b"intel_v1")
            f_donor.write_bytes(b"donor_v1")
            f_out.write_bytes(b"qc_v1")
            f_st.write_text(json.dumps({
                "format": "qc_relink_v3_manifest",
                "intel_kc_sha256": rqc26._sha256_file(f_intel),
                "donor_kc_sha256": rqc26._sha256_file(f_donor),
                "relinker_sha256": rqc26._relinker_fingerprint(),
                "out_im4p_sha256": rqc26._sha256_file(f_out),
                "wx_clean": True,
                "vtable_upgrade": True,
            }), encoding="utf-8")
            self.assertTrue(rqc26.verify_qc_stamp_manifest(f_st, f_intel, f_donor, f_out))
            f_st.write_text(json.dumps({
                "format": "qc_relink_v3_manifest",
                "intel_kc_sha256": rqc26._sha256_file(f_intel),
                "donor_kc_sha256": rqc26._sha256_file(f_donor),
                "relinker_sha256": rqc26._relinker_fingerprint(),
                "out_im4p_sha256": rqc26._sha256_file(f_out),
                "wx_clean": False,
                "vtable_upgrade": True,
            }), encoding="utf-8")
            self.assertFalse(rqc26.verify_qc_stamp_manifest(f_st, f_intel, f_donor, f_out))
            f_intel.write_bytes(b"intel_v2")
            self.assertFalse(rqc26.verify_qc_stamp_manifest(f_st, f_intel, f_donor, f_out))


class TestSyntaxChecks(unittest.TestCase):
    def test_all_python_scripts_compile(self):
        py_files = sorted(
            list((ROOT / "scripts").glob("*.py"))
            + list((ROOT / "targets/d111_ios18/tools").glob("*.py"))
            + list((ROOT / "targets/d111_ios26/tools").glob("*.py"))
        )
        self.assertGreater(len(py_files), 15)
        for p in py_files:
            py_compile.compile(str(p), doraise=True)

    def test_all_shell_scripts_parse(self):
        sh_files = sorted(
            [ROOT / "yigitzra1n.sh"]
            + list((ROOT / "scripts").glob("*.sh"))
            + list((ROOT / "gui/macos").glob("*.sh"))
            + list((ROOT / "gui/linux").glob("*.sh"))
        )
        for p in sh_files:
            if not p.is_file():
                continue
            r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"bash -n failed on {p}: {r.stderr}")


    def test_a10_volte_call_mic_ota_and_patch_wiring(self):
        helper = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn("generate_a10_d79_tunings", helper)
        self.assertIn("restart_commcenter", helper)
        ota = (ROOT / "scripts/build_ota_release.py").read_text(encoding="utf-8")
        self.assertIn('"generate_a10_d79_tunings"', ota)
        self.assertIn('"id": "a10_cellular_fix"', ota)
        self.assertIn('"id": "a10_volte_carrier_fix"', ota)
        pipe = (ROOT / "targets/d111_ios18/tools/a10_pipeline.py").read_text(encoding="utf-8")
        self.assertIn("def cmd_patch(", pipe)
        self.assertNotIn("get_board_meta(", pipe)
        self.assertNotIn('"--deps-dir"', pipe)
        self.assertIn("bm = board_meta(board)", pipe)
        self.assertIn("_tar_root_owner", pipe)
        self.assertIn("/usr/local/share/yigitzra1n/patches.json", pipe)
        self.assertIn('"patch"', pipe)
        sh = (ROOT / "yigitzra1n.sh").read_text(encoding="utf-8")
        self.assertIn("doctor|prepare|install|upgrade|boot|update-os|patch)", sh)
        self.assertIn('TELEMETRY_STEP="A10_PATCH"', sh)
        js = (ROOT / "gui/ui/app.js").read_text(encoding="utf-8")
        self.assertIn("rowPatch.hidden = ios26", js)

    def test_forum_device_token_helper_persistence(self):
        helper = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn('YG_FORUM_TOKENS_PATH "/usr/local/share/yigitzra1n/forum_tokens.json"', helper)
        self.assertIn("cmd_get_forum_token", helper)
        self.assertIn("cmd_save_forum_token", helper)
        self.assertIn("cmd_delete_forum_token", helper)
        self.assertIn('@"forum_device_token": forumTok', helper)
        net = (ROOT / "src/yigitzra1n_app/NetworkService.swift").read_text(encoding="utf-8")
        self.assertNotIn("if !kcOK, let url = fallbackFileURL", net)
        self.assertIn("writeFallbackFile(clientId: cid, token: tok)", net)
        self.assertIn("HelperBridge.shared.saveForumToken(clientId: cid, token: tok)", net)
        self.assertIn("HelperBridge.shared.getForumToken(clientId: cid)", net)
        for rel in (
            "scripts/06_build_rootfs.sh",
            "scripts/linux_build_rootfs.py",
            "scripts/install_yigitzra1n_app.py",
            "targets/d111_ios18/tools/a10_pipeline.py",
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("forum_tokens.json", src, f"{rel} missing forum_tokens.json sync")

    def test_v753_sileo_ota_fallback_and_motion_ar_filter(self):
        import plistlib

        helper = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn('/cores/binpack/usr/sbin/pwd_mkdb', helper)
        self.assertIn('Skipped %@: %@', helper)
        self.assertIn('if (patchSkipped) continue;', helper)
        pl = plistlib.loads((ROOT / "targets/d111_ios18/src/dylibs/libygr_motion_ar.plist").read_bytes())
        flt = pl["Filter"]
        self.assertEqual(flt.get("Mode"), "any")
        self.assertIn("com.apple.compass", flt.get("Bundles", []))
        self.assertIn("com.apple.measure", flt.get("Bundles", []))
        self.assertNotIn("com.apple.CoreMotion", flt.get("Bundles", []))

    def test_ios26_tvos_agx_excludes_driverkit_dsc(self):
        import plistlib

        src = (ROOT / "targets/d111_ios26/tools/fetch_deps_ios26.py").read_text(encoding="utf-8")
        self.assertIn('"DriverKit" not in p.parts', src)
        self.assertIn('"com.apple.dyld" in p.parts', src)
        self.assertIn("str(src_dsc)", src)
        ov26 = (ROOT / "targets/d111_ios26/tools/build_overlay_a10_ios26.py").read_text(encoding="utf-8")
        self.assertNotIn("TARGET_DIR", ov26)
        self.assertIn('BASE_DIR / "src" / "dylibs" / "libygr_motion_ar_26.plist"', ov26)
        pl26 = plistlib.loads((ROOT / "targets/d111_ios26/src/dylibs/libygr_motion_ar_26.plist").read_bytes())
        self.assertEqual(pl26["Filter"].get("Mode"), "any")
        self.assertNotIn("com.apple.coremotion", pl26["Filter"].get("Bundles", []))
        helper = (ROOT / "src/yigitzra1n_app/yigitzra1n_helper.m").read_text(encoding="utf-8")
        self.assertIn('write_data_atomic_fsync(mpData, @"/var/jb/etc/master.passwd", 0, 0, 0600)', helper)


if __name__ == "__main__":
    unittest.main()
