#!/usr/bin/env python3
"""Sandbox install/verify/rollback tests for userspace/perf-tuning/install_device.sh (no phone)."""
import hashlib, os, subprocess, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_device.sh"
SH_SRC = HERE / "zz930-perf-tuning.sh"
RC_SRC = HERE / "zz930-perf-tuning.rc"
SH_SHA = "067e03be91a04bb6ba3ae25636fb1f3dfa8bfb1241841e39b490ba0827bd4ffa"
RC_SHA = "20fd27ca9805f35b6542c1cf139314806f6b80aa0b984586bc6e34aacce7deff"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class PerfTuningInstallerSandboxTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name) / "root"
        (self.root / "vendor" / "bin").mkdir(parents=True)
        (self.root / "vendor" / "etc" / "init").mkdir(parents=True)
        (self.root / "data" / "vendor").mkdir(parents=True)

    def tearDown(self):
        self.td.cleanup()

    def run_sh(self, *args):
        env = dict(os.environ)
        env["DAND_ROOT"] = str(self.root)
        return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)

    def test_sources_match_constants(self):
        self.assertEqual(sha(SH_SRC), SH_SHA)
        self.assertEqual(sha(RC_SRC), RC_SHA)

    def test_install_verify_idempotent_rollback(self):
        r = self.run_sh("install")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PERF_TUNING_INSTALL_OK", r.stdout)
        sh_dst = self.root / "vendor/bin/zz930-perf-tuning.sh"
        rc_dst = self.root / "vendor/etc/init/zz930-perf-tuning.rc"
        self.assertEqual(sha(sh_dst), SH_SHA)
        self.assertEqual(sha(rc_dst), RC_SHA)
        self.assertTrue(os.access(sh_dst, os.X_OK))
        self.assertTrue((self.root / "data/vendor/perf_tuning_backup/manifest.tsv").is_file())
        self.assertEqual(self.run_sh("verify").returncode, 0)
        r2 = self.run_sh("install")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        r3 = self.run_sh("rollback")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("PERF_TUNING_ROLLBACK_OK", r3.stdout)
        self.assertFalse(sh_dst.exists())
        self.assertFalse(rc_dst.exists())
        self.assertNotEqual(self.run_sh("verify").returncode, 0)
        r4 = self.run_sh("rollback")
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertIn("PERF_TUNING_ROLLBACK_NOTHING_TO_DO", r4.stdout)

    def test_verify_detects_tamper(self):
        self.assertEqual(self.run_sh("install").returncode, 0)
        sh_dst = self.root / "vendor/bin/zz930-perf-tuning.sh"
        sh_dst.write_text(sh_dst.read_text() + "\n# tampered\n")
        r = self.run_sh("verify")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("PERF_TUNING_VERIFY_FAILED", r.stderr)

    def test_install_refuses_foreign_target_zero_writes(self):
        sh_dst = self.root / "vendor/bin/zz930-perf-tuning.sh"
        sh_dst.write_text("foreign user script\n")
        before = sh_dst.read_text()
        r = self.run_sh("install")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(sh_dst.read_text(), before)
        self.assertFalse((self.root / "vendor/etc/init/zz930-perf-tuning.rc").exists())

    def test_rollback_refuses_modified_target_zero_writes(self):
        self.assertEqual(self.run_sh("install").returncode, 0)
        sh_dst = self.root / "vendor/bin/zz930-perf-tuning.sh"
        rc_dst = self.root / "vendor/etc/init/zz930-perf-tuning.rc"
        sh_dst.write_text(sh_dst.read_text() + "\n# user edit\n")
        before_sh = sh_dst.read_text()
        before_rc = rc_dst.read_text()
        r = self.run_sh("rollback")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("PERF_TUNING_ROLLBACK_ABORT_ZERO_WRITES", r.stderr)
        self.assertEqual(sh_dst.read_text(), before_sh)
        self.assertEqual(rc_dst.read_text(), before_rc)

    def test_install_refuses_symlink_target(self):
        target = self.root / "vendor/etc/init/zz930-perf-tuning.rc"
        real = self.root / "real_rc"
        real.write_text("x\n")
        target.symlink_to(real)
        r = self.run_sh("install")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.root / "vendor/bin/zz930-perf-tuning.sh").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
