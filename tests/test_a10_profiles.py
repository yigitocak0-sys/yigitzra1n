import importlib.util
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("a10", ROOT / "targets/d111_ios26/tools/a10_perf_opt_ios26.py")
perf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(perf)


class ProfileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.stage = Path(temp.name) / "stage"
        self.root = Path(temp.name) / "donor"
        self.ld = self.stage / perf.DAEMONS
        self.ld.mkdir(parents=True)
        (self.root / perf.DAEMONS).mkdir(parents=True)
        self.jobs = {**perf.POLICY["balanced"], **perf.POLICY["ultra"]}
        for label, program in self.jobs.items():
            d = dict(Label=label, ProgramArguments=[program], KeepAlive=True, RunAtLoad=True)
            (self.root / perf.DAEMONS / (label + ".plist")).write_bytes(plistlib.dumps(d))
        self.protected = {"com.apple." + name: {"ActiveSoftMemoryLimit": 4000}
                          for name in perf.PROTECTED}
        jetsam = {"Version4": {"Daemon": {"Override": {
            **self.protected, "com.apple.realitycamerad": {
                "ActiveSoftMemoryLimit": 3600, "InactiveHardMemoryLimit": -1}}}}}
        self.original = plistlib.dumps(jetsam)
        for tag in ("D111", "D101"):
            (self.ld / f"com.apple.jetsamproperties.{tag}.plist").write_bytes(self.original)

    def apply(self, profile):
        return perf.apply_a10_perf_profile("d111ap", self.root, self.stage, profile)

    def test_profile_transitions(self):
        self.assertGreaterEqual(len(self.jobs), 44)
        self.assertTrue(self.jobs.keys().isdisjoint(self.protected))
        for _ in range(2):
            self.assertEqual(len(self.apply("ultra")["disabled_daemons"]), len(self.jobs))
        self.assertNotIn("com.apple.adid", self.jobs)
        self.assertNotIn("com.apple.amsengagementd", self.jobs)
        for tag, cap in (("D111", 160), ("D101", 96)):
            data = (self.ld / f"com.apple.jetsamproperties.{tag}.plist").read_bytes()
            jobs = plistlib.loads(data)["Version4"]["Daemon"]["Override"]
            camera = jobs.pop("com.apple.realitycamerad")
            self.assertEqual(jobs, self.protected)
            self.assertEqual(camera, dict(ActiveSoftMemoryLimit=cap, InactiveHardMemoryLimit=-1))
        self.apply("balanced")
        for name in self.jobs:
            data = (self.ld / (name + ".plist")).read_bytes()
            self.assertEqual(plistlib.loads(data).get("Disabled", False), name in perf.POLICY["balanced"])
        self.apply("stock")
        self.apply("stock")
        for path in self.ld.glob("*.plist"):
            orig = self.original if "jetsamproperties" in path.name else (self.root / perf.DAEMONS / path.name).read_bytes()
            self.assertEqual(path.read_bytes(), orig)
            self.assertEqual(Path(str(path) + ".ygr.orig").read_bytes(), orig)

    def test_standalone_donor_and_external_change(self):
        active = self.ld / "com.apple.jetsamproperties.D111.plist"
        active.rename(self.root / perf.DAEMONS / "com.apple.jetsamproperties.J317.plist")
        self.apply("balanced")
        self.assertEqual(Path(str(active) + ".ygr.orig").read_bytes(), self.original)
        active.write_bytes(plistlib.dumps(dict(Version4={"custom": True})))
        with self.assertRaises(ValueError):
            self.apply("stock")

    def test_mismatch_rejected_before_writes(self):
        label = next(iter(self.jobs))
        path = self.root / perf.DAEMONS / (label + ".plist")
        path.write_bytes(plistlib.dumps(dict(Label=label, Program="/usr/sbin/CommCenter")))
        with self.assertRaises(ValueError):
            self.apply("ultra")
        self.assertFalse(list(self.ld.glob("*.orig")))

    def test_rollback_and_missing_backup(self):
        self.apply("balanced")
        snapshot = {p: p.read_bytes() for p in self.ld.glob("*.plist")}
        publish = perf._publish

        def fail_manifest(path, data, **options):
            if path.name == "perf_profile.json":
                raise OSError("manifest unavailable")
            publish(path, data, **options)

        with patch.object(perf, "_publish", fail_manifest), self.assertRaises(OSError):
            self.apply("ultra")
        self.assertEqual(snapshot, {p: p.read_bytes() for p in self.ld.glob("*.plist")})
        (self.ld / "com.apple.jetsamproperties.D111.plist.ygr.orig").unlink()
        with self.assertRaises(ValueError):
            self.apply("stock")


if __name__ == "__main__":
    unittest.main()
