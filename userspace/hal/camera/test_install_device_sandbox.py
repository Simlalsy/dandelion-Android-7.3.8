#!/usr/bin/env python3
# Offline sandbox tests that execute the REAL install_device.sh under /bin/sh.
# Uses DAND_ROOT pointing to a temporary fake root plus mock am/setprop/getprop/sleep
# commands on PATH (no phone, no adb, no real /vendor modifications). Run on Linux/WSL:
#   python3 test_install_device_sandbox.py
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_device.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("sh") and shutil.which("sha256sum"),
                     "POSIX /bin/sh + sha256sum required (run in WSL/Linux)")
class InstallDeviceScriptSandboxTest(unittest.TestCase):
    def setUp(self):
        self.td_obj = tempfile.TemporaryDirectory(dir=str(HERE), prefix="_sandbox_cam_")
        self.td = Path(self.td_obj.name)
        self.root = self.td / "root"
        self.stage = self.td / "stage"
        self.mockbin = self.td / "mockbin"
        for d in (self.root / "vendor/bin", self.root / "vendor/lib/modules-930", self.root / "vendor/etc/init", self.stage / "configs", self.mockbin):
            d.mkdir(parents=True, exist_ok=True)

        (self.root / "vendor/bin/zz930hal-prep.sh").write_text("#!/system/bin/sh\necho BASE_PREP_ORIG\n", encoding="utf-8")
        (self.root / "vendor/lib/modules-930/wmt_drv.ko").write_bytes(b"BASE_WMT_KO")
        (self.root / "vendor/lib/modules-930/dandelion_normal_reboot.ko").write_bytes(b"BASE_NORM_KO")
        (self.root / "vendor/etc/init/zz930hal.rc").write_text("service base\n", encoding="utf-8")

        for cmd, body in {
            "am": "#!/bin/sh\nexit 0\n",
            "setprop": "#!/bin/sh\nexit 0\n",
            "getprop": "#!/bin/sh\necho running\n",
            "sleep": "#!/bin/sh\nexit 0\n",
        }.items():
            p = self.mockbin / cmd
            p.write_text(body, encoding="utf-8")
            p.chmod(0o755)

        self.pre_files = self._snapshot_files(self.root)

    def tearDown(self):
        self.td_obj.cleanup()

    def _snapshot_files(self, base):
        out = {}
        for p in sorted(base.rglob("*")):
            rel = p.relative_to(base).as_posix()
            if p.is_file():
                out[rel] = p.read_bytes()
            elif p.is_dir():
                out[rel + "/"] = None
        return out

    def _write_stage(self, tag, with_front=True):
        for name in ("libcamera-base.so", "libcamera.so", "ipa_soft_simple.so", "camera.redroid.so"):
            (self.stage / name).write_text(f"{tag}:{name}\n", encoding="utf-8")
        for name in ("configuration.yaml", "camera_hal.yaml", "hi1337.yaml"):
            (self.stage / "configs" / name).write_text(f"{tag}:configs/{name}\n", encoding="utf-8")
        (self.stage / "zz930hal-prep.sh").write_text(f"#!/bin/sh\necho CAM_PREP_{tag}\n", encoding="utf-8")
        (self.stage / "dandelion-camera.rc").write_text("service vendor.camera-provider-2-4\n    exec - root root -- /vendor/bin/zz930-gc5035-load.sh\n", encoding="utf-8")
        if with_front:
            (self.stage / "gc5035.ko").write_bytes(f"{tag}:gc5035.ko".encode())
            (self.stage / "zz930-gc5035-load.sh").write_text(f"#!/bin/sh\necho LOAD_{tag}\n", encoding="utf-8")
            (self.stage / "configs" / "gc5035.yaml").write_text(f"{tag}:gc5035.yaml\n", encoding="utf-8")

    def _run(self, mode="install"):
        env = dict(os.environ)
        env["DAND_ROOT"] = str(self.root)
        env["PATH"] = str(self.mockbin) + os.pathsep + env.get("PATH", "")
        return subprocess.run(["sh", str(SCRIPT), str(self.stage), mode], env=env, capture_output=True, text=True, timeout=30)

    def test_1_install_upgrade_and_rollback_restores_exact_pre_install_tree(self):
        self._write_stage("v1", with_front=True)
        r1 = self._run("install")
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        self.assertIn("INSTALL_DONE", r1.stdout)
        self.assertTrue((self.root / "vendor/lib/modules-930/gc5035.ko").is_file())
        self.assertTrue((self.root / "vendor/etc/libcamera/ipa/simple/gc5035.yaml").is_file())
        self.assertIn("/vendor/bin/zz930-gc5035-load.sh", (self.root / "vendor/etc/init/dandelion-camera.rc").read_text())

        self._write_stage("v2_UPGRADE", with_front=True)
        r2 = self._run("install")
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        bk = self.root / "data/vendor/cam930_backup"
        self.assertIn(b"BASE_PREP_ORIG", (bk / "vendor/bin/zz930hal-prep.sh").read_bytes())

        rb = self._run("rollback")
        self.assertEqual(rb.returncode, 0, rb.stderr + rb.stdout)
        self.assertIn("ROLLBACK_DONE", rb.stdout)
        post_files = self._snapshot_files(self.root)
        vendor_pre = {k: v for k, v in self.pre_files.items() if k.startswith("vendor/")}
        vendor_post = {k: v for k, v in post_files.items() if k.startswith("vendor/")}
        self.assertEqual(vendor_post, vendor_pre, f"vendor tree differs after rollback! diff={set(vendor_post) ^ set(vendor_pre)}")
        self.assertEqual((self.root / "vendor/bin/zz930hal-prep.sh").read_bytes(), b"#!/system/bin/sh\necho BASE_PREP_ORIG\n")
        self.assertFalse((self.root / "vendor/etc/libcamera").exists())

        rb2 = self._run("rollback")
        self.assertNotEqual(rb2.returncode, 0)
        vendor_post2 = {k: v for k, v in self._snapshot_files(self.root).items() if k.startswith("vendor/")}
        self.assertEqual(vendor_post2, vendor_pre)

    def test_2_preexisting_gc5035_files_are_restored_not_deleted(self):
        (self.root / "vendor/etc/libcamera/ipa/simple").mkdir(parents=True, exist_ok=True)
        (self.root / "vendor/etc/libcamera/ipa/simple/gc5035.yaml").write_text("PREEXISTING_GC_YAML\n", encoding="utf-8")
        (self.root / "vendor/bin/zz930-gc5035-load.sh").write_text("PREEXISTING_LOADER\n", encoding="utf-8")
        (self.root / "vendor/lib/modules-930/gc5035.ko").write_bytes(b"PREEXISTING_KO")

        self._write_stage("install_over", with_front=True)
        r = self._run("install")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertNotIn("PREEXISTING_GC_YAML", (self.root / "vendor/etc/libcamera/ipa/simple/gc5035.yaml").read_text())

        rb = self._run("rollback")
        self.assertEqual(rb.returncode, 0, rb.stderr + rb.stdout)
        self.assertEqual((self.root / "vendor/etc/libcamera/ipa/simple/gc5035.yaml").read_text(), "PREEXISTING_GC_YAML\n")
        self.assertEqual((self.root / "vendor/bin/zz930-gc5035-load.sh").read_text(), "PREEXISTING_LOADER\n")
        self.assertEqual((self.root / "vendor/lib/modules-930/gc5035.ko").read_bytes(), b"PREEXISTING_KO")

    def test_3_partial_front_stage_does_not_install_front_module(self):
        self._write_stage("nofront", with_front=False)
        (self.stage / "gc5035.ko").write_bytes(b"lonely-ko")
        r = self._run("install")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("front_gc5035=0", r.stdout)
        self.assertFalse((self.root / "vendor/lib/modules-930/gc5035.ko").exists())
        self.assertFalse((self.root / "vendor/etc/libcamera/ipa/simple/gc5035.yaml").exists())

    def test_4_missing_backup_dir_fails_cleanly_without_modifying_files(self):
        rb = self._run("rollback")
        self.assertNotEqual(rb.returncode, 0)
        self.assertEqual(self._snapshot_files(self.root), self.pre_files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
