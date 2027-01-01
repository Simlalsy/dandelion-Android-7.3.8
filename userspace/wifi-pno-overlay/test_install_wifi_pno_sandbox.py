#!/usr/bin/env python3
"""Real-/bin/sh sandbox tests for userspace/wifi-pno-overlay/install_device.sh."""
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
APK_SHA = "e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2"
REL = "vendor/overlay/zz930WifiPnoOverlay/zz930WifiPnoOverlay.apk"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class WifiPnoSandboxTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name) / "root"
        (self.root / "vendor" / "overlay").mkdir(parents=True)
        (self.root / "data").mkdir(parents=True)
        self.pkg = Path(self.td.name) / "pkg"
        self.pkg.mkdir()
        shutil.copyfile(HERE / "install_device.sh", self.pkg / "install_device.sh")
        (self.pkg / "files").mkdir()
        shutil.copyfile(HERE / "files" / "zz930WifiPnoOverlay.apk", self.pkg / "files" / "zz930WifiPnoOverlay.apk")
        self.dest = self.root / REL

    def tearDown(self):
        self.td.cleanup()

    def run_sh(self, mode):
        env = dict(os.environ)
        env["DAND_ROOT"] = str(self.root)
        return subprocess.run(["/bin/sh", str(self.pkg / "install_device.sh"), mode, "--from-dir", str(self.pkg)], env=env, capture_output=True, text=True)

    def test_01_install_verify_and_manifest(self):
        r = self.run_sh("install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("WIFI_PNO_OVERLAY_INSTALL_OK", r.stdout)
        self.assertTrue(self.dest.is_file())
        self.assertEqual(sha(self.dest), APK_SHA)
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.dest.parent.stat().st_mode & 0o777, 0o755)
        manifest = (self.root / "data/vendor/wifi_pno_overlay_backup/manifest.tsv").read_text()
        self.assertIn("\t0\t-", manifest)
        rv = self.run_sh("verify")
        self.assertEqual(rv.returncode, 0, rv.stdout + rv.stderr)
        self.assertIn("WIFI_PNO_OVERLAY_VERIFY_OK", rv.stdout)

    def test_02_idempotent_reinstall(self):
        self.assertEqual(self.run_sh("install").returncode, 0)
        r = self.run_sh("install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sha(self.dest), APK_SHA)

    def test_03_tampered_target_refused_zero_writes(self):
        self.assertEqual(self.run_sh("install").returncode, 0)
        self.dest.write_bytes(self.dest.read_bytes() + b"X")
        tampered = sha(self.dest)
        r = self.run_sh("install")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing (zero writes)", r.stderr)
        self.assertEqual(sha(self.dest), tampered)
        self.assertFalse((self.dest.parent / ".zz930WifiPnoOverlay.apk.tmp").exists())

    def test_04_rollback_removes_file_and_dir(self):
        self.assertEqual(self.run_sh("install").returncode, 0)
        r = self.run_sh("rollback")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("WIFI_PNO_OVERLAY_ROLLBACK_OK", r.stdout)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.dest.parent.exists())

    def test_05_rollback_tampered_aborts_zero_writes(self):
        self.assertEqual(self.run_sh("install").returncode, 0)
        self.dest.write_bytes(b"bad")
        r = self.run_sh("rollback")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ROLLBACK_ABORT_ZERO_WRITES", r.stderr)
        self.assertTrue(self.dest.exists())
        self.assertEqual(self.dest.read_bytes(), b"bad")

    def test_06_verify_missing_fails(self):
        r = self.run_sh("verify")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("WIFI_PNO_OVERLAY_VERIFY_FAILED", r.stderr)

    def test_07_symlink_refused(self):
        self.dest.parent.mkdir(parents=True)
        os.symlink("/tmp/nonexistent", self.dest)
        r = self.run_sh("install")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.dest.is_symlink())
        rr = self.run_sh("rollback")
        self.assertNotEqual(rr.returncode, 0)
        self.assertTrue(self.dest.is_symlink())


if __name__ == "__main__":
    unittest.main(verbosity=2)
