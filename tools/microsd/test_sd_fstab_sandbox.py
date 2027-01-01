#!/usr/bin/env python3
"""Sandbox tests for install_sd_fstab.sh using real sh in a temporary fake root.

Runs on Linux / WSL (needs POSIX sh). Never touches real /vendor or block devices.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_sd_fstab.sh"
EXPECTED_LINE = (
    "/devices/platform/soc/11240000.mmc/mmc_host/mmc1/*/block/mmcblk1 auto vfat defaults "
    "voldmanaged=sdcard1:auto,encryptable=userdata\n"
)


@unittest.skipUnless(shutil.which("sh"), "POSIX sh required (run under Linux or WSL)")
class SdFstabScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sd_fstab_test_")
        self.root = Path(self.tmp.name)
        (self.root / "vendor" / "etc").mkdir(parents=True)
        self.target = self.root / "vendor" / "etc" / "fstab.redroid"

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args, extra_env=None):
        env = dict(os.environ)
        env["DAND_ROOT"] = str(self.root)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["sh", str(SCRIPT), *args],
            capture_output=True, text=True, timeout=15, env=env,
        )

    def test_install_idempotent_check_and_uninstall(self):
        r1 = self.run_script()
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("SD_FSTAB_INSTALLED", r1.stdout)
        self.assertEqual(self.target.read_text(encoding="utf-8"), EXPECTED_LINE)

        r2 = self.run_script()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("SD_FSTAB_ALREADY_INSTALLED", r2.stdout)

        rc = self.run_script("--check")
        self.assertEqual(rc.returncode, 0, rc.stderr)

        ru = self.run_script("--uninstall")
        self.assertEqual(ru.returncode, 0, ru.stderr)
        self.assertFalse(self.target.exists())

        rc2 = self.run_script("--check")
        self.assertNotEqual(rc2.returncode, 0)

    def test_refuses_overwrite_and_removal_of_foreign_fstab(self):
        self.target.write_text("/dev/block/other /vendor ext4 ro 0 0\n", encoding="utf-8")
        r = self.run_script()
        self.assertEqual(r.returncode, 20, r.stdout + r.stderr)
        self.assertIn("REFUSING_TO_OVERWRITE", r.stderr)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "/dev/block/other /vendor ext4 ro 0 0\n")

        ru = self.run_script("--uninstall")
        self.assertEqual(ru.returncode, 21)
        self.assertTrue(self.target.exists())

    def test_refuses_internal_emmc_controller(self):
        r = self.run_script(extra_env={"SD_HOST_SYSFS_ADDR": "11230000.mmc"})
        self.assertEqual(r.returncode, 12)
        self.assertIn("REFUSE_EMMC_CONTROLLER", r.stderr)
        self.assertFalse(self.target.exists())

    def test_script_contains_no_destructive_commands(self):
        src = SCRIPT.read_text(encoding="utf-8")
        for bad in ("mkfs", "sm partition", "sm format", "dd ", "sgdisk", "fdisk"):
            self.assertNotIn(bad, src, bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
