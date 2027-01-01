#!/usr/bin/env python3
"""Real /bin/sh sandbox tests for SD fstab rollback removal (no phone required).

Runs camhal_layer.remove_managed_sd_fstab generated shell commands against a
temporary fake root ($R) directory using real sh, sha256sum, rm and symlink tests.
Skips automatically on hosts without sh (e.g. stock Windows without WSL).
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
import sys
sys.path.insert(0, str(HERE))
import camhal_layer as cam  # noqa: E402


class RealShPd:
    def __init__(self, root):
        self.root = str(root)
        self.calls = 0

    def p41_mount_script(self, body):
        return f'R="{self.root}"\n' + body + "\n"

    def run_rec_script(self, t, body, timeout=0):
        self.calls += 1
        p = subprocess.run(["sh"], input=body.encode("utf-8"), capture_output=True, timeout=20)
        out = p.stdout.decode("utf-8", "replace")
        err = p.stderr.decode("utf-8", "replace")
        if p.returncode != 0:
            return f"SH_EXIT={p.returncode}\n{err}\n{out}"
        return "P41_MOUNT_SESSION_OK\n" + out

    @staticmethod
    def check(cond, msg):
        if not cond:
            raise RuntimeError(str(msg))


@unittest.skipUnless(shutil.which("sh"), "sh is required for sandbox execution")
class SdFstabRealShSandboxTest(unittest.TestCase):
    def _run_case(self, content, expected_status, expect_removed):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            (root / "vendor/etc").mkdir(parents=True)
            target = root / "vendor/etc/fstab.redroid"
            if content is not None:
                target.write_bytes(content)
            pd = RealShPd(root)
            got = cam.remove_managed_sd_fstab(pd, object())
            self.assertEqual(got, expected_status)
            if expect_removed:
                self.assertFalse(target.exists() and not target.is_symlink(), "managed fstab should be deleted")
            elif content is not None:
                self.assertTrue(target.is_file() and not target.is_symlink(), "file must still exist")
                self.assertEqual(target.read_bytes(), content, "unmanaged content must not change")

    def test_absent_is_noop(self):
        self._run_case(None, "absent", False)

    def test_exact_line_without_trailing_lf_removed(self):
        self._run_case(cam.sd_fstab_expected_line().encode("utf-8"), "removed", True)

    def test_exact_line_with_trailing_lf_removed(self):
        self._run_case((cam.sd_fstab_expected_line() + "\n").encode("utf-8"), "removed", True)

    def test_user_modified_file_preserved(self):
        self._run_case((cam.sd_fstab_expected_line() + "\n# user addition\n").encode("utf-8"), "preserved_modified", False)

    def test_other_controller_line_preserved(self):
        self._run_case(
            b"/devices/platform/soc/deadbeef.mmc/mmc_host/mmc1/*/block/mmcblk1 auto vfat defaults voldmanaged=sdcard1:auto\n",
            "preserved_modified",
            False,
        )

    def test_symlink_preserved_and_target_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            (root / "vendor/etc").mkdir(parents=True)
            outside = Path(td) / "outside.fstab"
            line_bytes = cam.sd_fstab_expected_line().encode("utf-8")
            outside.write_bytes(line_bytes)
            link = root / "vendor/etc/fstab.redroid"
            os.symlink(str(outside), str(link))
            pd = RealShPd(root)
            got = cam.remove_managed_sd_fstab(pd, object())
            self.assertEqual(got, "preserved_nonregular")
            self.assertTrue(link.is_symlink())
            self.assertEqual(outside.read_bytes(), line_bytes)
            self.assertEqual(pd.calls, 1, "no write script must run for symlink")

    def test_fail_closed_if_removal_confirmation_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            (root / "vendor/etc").mkdir(parents=True)
            (root / "vendor/etc/fstab.redroid").write_bytes(cam.sd_fstab_expected_line().encode("utf-8"))
            pd = RealShPd(root)
            orig_run = pd.run_rec_script

            def bad_second(t, body, timeout=0):
                if "SD_FSTAB_STATE" in body:
                    return orig_run(t, body, timeout)
                return "P41_MOUNT_SESSION_OK\nSD_FSTAB_SHA_CHANGED\n"

            pd.run_rec_script = bad_second
            with self.assertRaises(RuntimeError):
                cam.remove_managed_sd_fstab(pd, object())


if __name__ == "__main__":
    unittest.main(verbosity=2)
