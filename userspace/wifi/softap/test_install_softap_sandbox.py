#!/usr/bin/env python3
"""Sandbox tests for install_device.sh using real POSIX sh on a temporary DAND_ROOT (no phone)."""
import hashlib
import os
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_device.sh"


class InstallSoftapSandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="softap_sbx_"))
        self.root = self.tmp / "root"
        (self.root / "vendor/bin").mkdir(parents=True)
        prep = (
            "#!/system/bin/sh\n"
            'logp "PREP_START uptime=1"\n'
            'exit 0\n'
        )
        self.prep_orig = prep.encode("utf-8")
        (self.root / "vendor/bin/zz930hal-prep.sh").write_bytes(self.prep_orig)
        os.chmod(self.root / "vendor/bin/zz930hal-prep.sh", 0o755)
        self.bin_src = self.tmp / "hostapd_built"
        self.bin_src.write_bytes(b"\x7fELF" + b"X" * 160000)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sh(self, *args):
        env = dict(os.environ, DAND_ROOT=str(self.root))
        return sp.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)

    def test_install_upgrade_rollback_restores_exact_state(self):
        before_vendor_files = sorted(str(p.relative_to(self.root)) for p in (self.root / "vendor").rglob("*") if p.is_file())
        before_vendor_bytes = {str(p.relative_to(self.root)): p.read_bytes() for p in (self.root / "vendor").rglob("*") if p.is_file()}

        r1 = self.run_sh("install", str(self.bin_src))
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("INSTALL_SOFTAP_OK", r1.stdout)
        prep1 = (self.root / "vendor/bin/zz930hal-prep.sh").read_text(encoding="utf-8")
        self.assertEqual(prep1.count("ro.vendor.wifi.sap.interface ap0"), 1)
        self.assertTrue((self.root / "vendor/bin/hw/hostapd").is_file())
        self.assertTrue((self.root / "vendor/etc/init/android.hardware.wifi.hostapd-service.rc").is_file())
        self.assertTrue((self.root / "vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml").is_file())

        # Re-install upgrade must be idempotent and keep original manifest
        r2 = self.run_sh("install", str(self.bin_src))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        prep2 = (self.root / "vendor/bin/zz930hal-prep.sh").read_text(encoding="utf-8")
        self.assertEqual(prep2.count("ro.vendor.wifi.sap.interface ap0"), 1)

        rr = self.run_sh("rollback")
        self.assertEqual(rr.returncode, 0, rr.stderr)
        self.assertIn("ROLLBACK_SOFTAP_OK", rr.stdout)
        self.assertEqual((self.root / "vendor/bin/zz930hal-prep.sh").read_bytes(), self.prep_orig)
        self.assertFalse((self.root / "vendor/bin/hw/hostapd").exists())
        self.assertFalse((self.root / "vendor/etc/init/android.hardware.wifi.hostapd-service.rc").exists())
        self.assertFalse((self.root / "vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml").exists())

        after_vendor_files = sorted(str(p.relative_to(self.root)) for p in (self.root / "vendor").rglob("*") if p.is_file())
        after_vendor_bytes = {str(p.relative_to(self.root)): p.read_bytes() for p in (self.root / "vendor").rglob("*") if p.is_file()}
        self.assertEqual(before_vendor_files, after_vendor_files, "vendor file set after rollback differs from pre-install")
        self.assertEqual(before_vendor_bytes, after_vendor_bytes, "vendor file bytes after rollback differ from pre-install")
        # Backup dir itself must be gone (renamed to .rolledback.*), preventing a second rollback
        self.assertFalse((self.root / "data/vendor/wifi_softap_backup").exists())
        rr2 = self.run_sh("rollback")
        self.assertNotEqual(rr2.returncode, 0, "second rollback must be rejected")
        self.assertIn("NO_BACKUP_MANIFEST", rr2.stderr)

    def test_preexisting_hostapd_files_restored_not_deleted(self):
        # Simulate a user who already had some files (only .rc pre-existing)
        rc_dest = self.root / "vendor/etc/init/android.hardware.wifi.hostapd-service.rc"
        rc_dest.parent.mkdir(parents=True, exist_ok=True)
        rc_dest.write_bytes(b"# user original rc\n")
        ri = self.run_sh("install", str(self.bin_src))
        self.assertEqual(ri.returncode, 0, ri.stderr)
        rr = self.run_sh("rollback")
        self.assertEqual(rr.returncode, 0, rr.stderr)
        self.assertEqual(rc_dest.read_bytes(), b"# user original rc\n")
        self.assertFalse((self.root / "vendor/bin/hw/hostapd").exists())
        self.assertFalse((self.root / "vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml").exists())

    def test_rollback_without_manifest_zero_changes(self):
        rc_dest = self.root / "vendor/etc/init/android.hardware.wifi.hostapd-service.rc"
        rc_dest.parent.mkdir(parents=True, exist_ok=True)
        rc_dest.write_bytes(b"keep me\n")
        rr = self.run_sh("rollback")
        self.assertNotEqual(rr.returncode, 0)
        self.assertIn("NO_BACKUP_MANIFEST", rr.stderr)
        self.assertEqual(rc_dest.read_bytes(), b"keep me\n")

    def test_bad_arguments_fail_without_partial_install(self):
        bad = self.tmp / "tiny.bin"
        bad.write_bytes(b"tiny")
        r1 = self.run_sh("install", str(bad))
        self.assertNotEqual(r1.returncode, 0)
        self.assertFalse((self.root / "vendor/bin/hw/hostapd").exists())
        r2 = self.run_sh("install")
        self.assertNotEqual(r2.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
