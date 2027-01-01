#!/usr/bin/env python3
"""Sandbox tests for userspace/hal/thermal/install_device.sh (runs with host /bin/sh, no phone)."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_device.sh"

ORIG_RC = (
    "service vendor.thermal-hal-2-0-mock /vendor/bin/hw/android.hardware.thermal@2.0-service.mock\n"
    "    interface android.hardware.thermal@1.0::IThermal default\n"
    "    interface android.hardware.thermal@2.0::IThermal default\n"
    "    class hal\n"
    "    user system\n"
    "    group system\n"
).encode("utf-8")
ORIG_RC_SHA = hashlib.sha256(ORIG_RC).hexdigest()
RC_REL = Path("vendor/etc/init/android.hardware.thermal@2.0-service.rc")
BIN_REL = Path("vendor/bin/zz930-thermal-service")


def sha(b):
    return hashlib.sha256(b).hexdigest()


@unittest.skipIf(os.name != "posix" or not shutil.which("sh"), "requires POSIX sh")
class ThermalInstallerSandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="th_sbx_"))
        self.root = self.tmp / "fakeroot"
        (self.root / "vendor/bin/hw").mkdir(parents=True)
        (self.root / "vendor/etc/init").mkdir(parents=True)
        (self.root / "data/vendor").mkdir(parents=True)
        self.rc = self.root / RC_REL
        self.rc.write_bytes(ORIG_RC)
        self.rc.chmod(0o644)
        self.bin = self.root / BIN_REL
        self.payload = self.tmp / "built_thermal"
        # Build a >20000-byte fake payload; use DAND_ALLOW_CUSTOM_THERMAL_BIN=1 to accept test bytes
        self.payload_bytes = b"\x7fELF" + b"\x5a" * 32768
        self.payload.write_bytes(self.payload_bytes)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sh(self, *args, extra_env=None, expect_rc=0):
        env = os.environ.copy()
        env["DAND_ROOT"] = str(self.root)
        env["DAND_ALLOW_CUSTOM_THERMAL_BIN"] = "1"
        if extra_env:
            env.update(extra_env)
        r = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, expect_rc, f"args={args}\nstdout={r.stdout}\nstderr={r.stderr}")
        return r.stdout + r.stderr

    def test_01_install_verify_rollback_restores_exact_bytes(self):
        out = self.run_sh("install", str(self.payload))
        self.assertIn("THERMAL_INSTALL_OK", out)
        self.assertIn("rc_sha=7c4976f08aa0804760c84f16af7b9ebba988fc5893dd82e1725e1117b475a64a", out)
        self.assertEqual(self.bin.read_bytes(), self.payload_bytes)
        self.assertIn("THERMAL_VERIFY_OK", self.run_sh("verify"))
        # Reinstall idempotently with new binary
        p2 = self.tmp / "built_thermal_v2"
        p2.write_bytes(b"\x7fELF" + b"\x99" * 40000)
        self.run_sh("install", str(p2))
        self.assertEqual(self.bin.read_bytes(), p2.read_bytes())
        # Rollback restores original rc byte-exact and removes binary
        self.run_sh("rollback")
        self.assertEqual(self.rc.read_bytes(), ORIG_RC)
        self.assertEqual(sha(self.rc.read_bytes()), ORIG_RC_SHA)
        self.assertFalse(self.bin.exists())
        # Second rollback is idempotent no-op on clean stock
        self.assertIn("THERMAL_ALREADY_STOCK", self.run_sh("rollback"))

    def test_02_refuses_unknown_rc_before_any_write(self):
        user_rc = ORIG_RC + b"# user edit\n"
        self.rc.write_bytes(user_rc)
        self.run_sh("install", str(self.payload), expect_rc=3)
        self.assertEqual(self.rc.read_bytes(), user_rc)
        self.assertFalse(self.bin.exists())

    def test_03_refuses_modified_rc_on_rollback_with_zero_writes(self):
        self.run_sh("install", str(self.payload))
        modified = self.rc.read_bytes() + b"    # tampered\n"
        self.rc.write_bytes(modified)
        self.run_sh("rollback", expect_rc=7)
        self.assertEqual(self.rc.read_bytes(), modified)
        self.assertEqual(self.bin.read_bytes(), self.payload_bytes)

    def test_04_refuses_modified_binary_on_rollback_with_zero_writes(self):
        self.run_sh("install", str(self.payload))
        self.bin.write_bytes(b"\x7fELF" + b"\x11" * 30000)
        self.run_sh("rollback", expect_rc=7)
        self.assertEqual(self.bin.read_bytes(), b"\x7fELF" + b"\x11" * 30000)
        self.assertEqual(self.rc.read_bytes(), Path(self.rc).read_bytes())
        self.assertNotEqual(self.rc.read_bytes(), ORIG_RC)

    def test_05_strict_sha_mode_accepts_only_reference_sha(self):
        # Without DAND_ALLOW_CUSTOM_THERMAL_BIN, fake bytes must be rejected with zero writes
        self.run_sh("install", str(self.payload), extra_env={"DAND_ALLOW_CUSTOM_THERMAL_BIN": "0"}, expect_rc=3)
        self.assertEqual(self.rc.read_bytes(), ORIG_RC)
        self.assertFalse(self.bin.exists())

    def test_06_symlink_rc_rejected(self):
        real = self.tmp / "elsewhere.rc"
        real.write_bytes(ORIG_RC)
        self.rc.unlink()
        self.rc.symlink_to(real)
        self.run_sh("install", str(self.payload), expect_rc=3)
        self.assertEqual(real.read_bytes(), ORIG_RC)


if __name__ == "__main__":
    unittest.main(verbosity=2)
