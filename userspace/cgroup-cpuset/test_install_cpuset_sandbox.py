#!/usr/bin/env python3
"""Real /bin/sh sandbox tests for install_device.sh (uses DAND_ROOT; zero phone access)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_device.sh"
CG_REL = "vendor/etc/cgroups.json"
TP_REL = "vendor/etc/task_profiles.json"
MANAGED_CG_SHA = "3d48a6252520d2b89cc1a46906c6928757b6cc4e22f032e5cc255f086c1e4aaa"
MANAGED_TP_SHA = "f39bd4d6a52a70f7015213d0ac6d295c8296b81db6a97ec25f63c6abdcf21854"


def sha_of(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class CpusetInstallSandboxTest(unittest.TestCase):
    def setUp(self):
        if os.name == "nt" or shutil.which("sh") is None:
            self.skipTest("real POSIX /bin/sh required (run in WSL/Linux)")
        self.td = tempfile.TemporaryDirectory(prefix="cpuset_sb_")
        self.root = Path(self.td.name)
        (self.root / "vendor/etc").mkdir(parents=True)
        self.env = dict(os.environ, DAND_ROOT=str(self.root))
        self.env.pop("DAND_ALLOW_CUSTOM_CPUSET_JSON", None)

    def tearDown(self):
        self.td.cleanup()

    def run_sh(self, *args, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        p = subprocess.run(["sh", str(SCRIPT), *args, "--from-dir", str(HERE)] if args and args[0] == "install" else ["sh", str(SCRIPT), *args],
                           input=b"", capture_output=True, timeout=30, env=env)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

    def test_json_files_match_canonical_sha(self):
        cg = (HERE / "cgroups.json").read_bytes()
        tp = (HERE / "task_profiles.json").read_bytes()
        self.assertNotIn(b"\r", cg)
        self.assertNotIn(b"\r", tp)
        self.assertEqual(hashlib.sha256(cg).hexdigest(), MANAGED_CG_SHA)
        self.assertEqual(hashlib.sha256(tp).hexdigest(), MANAGED_TP_SHA)
        self.assertEqual(json.loads(cg.decode("utf-8"))["Cgroups2"]["Path"], "/sys/fs/cgroup")
        json.loads(tp.decode("utf-8"))

    def test_install_verify_rollback_cycle(self):
        rc, out, err = self.run_sh("install")
        self.assertEqual(rc, 0, (out, err))
        self.assertIn("CPSET_CGROUP_INSTALL_OK", out)
        self.assertEqual(sha_of(self.root / CG_REL), MANAGED_CG_SHA)
        self.assertEqual(sha_of(self.root / TP_REL), MANAGED_TP_SHA)

        rc, out, err = self.run_sh("verify")
        self.assertEqual(rc, 0, (out, err))
        self.assertIn("CPSET_CGROUP_VERIFY_OK", out)

        rc, out, err = self.run_sh("rollback")
        self.assertEqual(rc, 0, (out, err))
        self.assertIn("CPSET_CGROUP_ROLLBACK_OK", out)
        self.assertFalse((self.root / CG_REL).exists())
        self.assertFalse((self.root / TP_REL).exists())

        rc, out, err = self.run_sh("verify")
        self.assertNotEqual(rc, 0)

        # Second rollback is idempotent
        rc, out, err = self.run_sh("rollback")
        self.assertEqual(rc, 0, (out, err))
        self.assertIn("CPSET_CGROUP_ROLLBACK_OK", out)

    def test_install_refuses_foreign_existing_zero_writes(self):
        foreign = b'{"custom": true}\n'
        (self.root / CG_REL).write_bytes(foreign)
        rc, out, err = self.run_sh("install")
        self.assertNotEqual(rc, 0)
        self.assertEqual((self.root / CG_REL).read_bytes(), foreign)
        self.assertFalse((self.root / TP_REL).exists(), "zero writes: task_profiles.json must not be created")
        self.assertFalse((self.root / "data/vendor/cpuset_cgroup_backup/manifest.tsv").exists())

    def test_rollback_abort_on_one_modified_file_zero_writes(self):
        self.assertEqual(self.run_sh("install")[0], 0)
        tp_p = self.root / TP_REL
        cg_p = self.root / CG_REL
        modified_tp = tp_p.read_bytes() + b"\n"
        tp_p.write_bytes(modified_tp)
        cg_before = sha_of(cg_p)

        rc, out, err = self.run_sh("rollback")
        self.assertNotEqual(rc, 0)
        self.assertIn("CPSET_CGROUP_ROLLBACK_ABORT_ZERO_WRITES", err)
        self.assertTrue(cg_p.exists(), "zero writes: clean cgroups.json must NOT be removed when tp is dirty")
        self.assertEqual(sha_of(cg_p), cg_before)
        self.assertEqual(tp_p.read_bytes(), modified_tp)

        # install on modified tp must also fail with zero writes
        rc2, out2, err2 = self.run_sh("install")
        self.assertNotEqual(rc2, 0)
        self.assertTrue(cg_p.exists() and sha_of(cg_p) == cg_before)
        self.assertEqual(tp_p.read_bytes(), modified_tp)

        # Restore canonical tp, rollback succeeds cleanly
        tp_p.write_bytes((HERE / "task_profiles.json").read_bytes())
        rc3, out3, err3 = self.run_sh("rollback")
        self.assertEqual(rc3, 0, (out3, err3))
        self.assertFalse(cg_p.exists())
        self.assertFalse(tp_p.exists())

    def test_symlink_targets_rejected_everywhere(self):
        real_target = self.root / "vendor/target_keep.json"
        real_target.write_bytes(b"KEEP\n")
        os.symlink(str(real_target), str(self.root / CG_REL))

        rc, out, err = self.run_sh("install")
        self.assertNotEqual(rc, 0)
        self.assertFalse((self.root / TP_REL).exists())
        self.assertTrue((self.root / CG_REL).is_symlink())
        self.assertEqual(real_target.read_bytes(), b"KEEP\n")

        rc, out, err = self.run_sh("rollback")
        self.assertNotEqual(rc, 0)
        self.assertIn("CPSET_CGROUP_ROLLBACK_ABORT_ZERO_WRITES", err)
        self.assertTrue((self.root / CG_REL).is_symlink())
        self.assertEqual(real_target.read_bytes(), b"KEEP\n")

        rc, out, err = self.run_sh("verify")
        self.assertNotEqual(rc, 0)

    def test_reinstall_idempotent_and_preserves_first_manifest(self):
        self.assertEqual(self.run_sh("install")[0], 0)
        m_path = self.root / "data/vendor/cpuset_cgroup_backup/manifest.tsv"
        m1 = m_path.read_bytes()
        self.assertEqual(self.run_sh("install")[0], 0)
        self.assertEqual(m_path.read_bytes(), m1)
        self.assertEqual(self.run_sh("rollback")[0], 0)
        # After clean rollback and reinstall, manifest reflects clean state on new snapshot or stays valid
        self.assertEqual(self.run_sh("install")[0], 0)
        self.assertEqual(self.run_sh("verify")[0], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
