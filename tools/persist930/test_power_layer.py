#!/usr/bin/env python3
"""Offline unit tests for power_layer.py (no phone, no adb)."""
import unittest

import power_layer as pw


class FakePD:
    def __init__(self, rc_sha=None, bin_sha=None, rc_kind="regular", bin_kind="regular"):
        self.rc_sha = rc_sha
        self.bin_sha = bin_sha
        self.rc_kind = rc_kind
        self.bin_kind = bin_kind
        self.scripts = []

    def p41_mount_script(self, body):
        return "MOUNT_P41\n" + body

    def run_rec_script(self, t, script, timeout=60):
        self.scripts.append(script)
        write_markers = ("rm -f \"$R/", "> \"$R/", "mv -f")
        is_write = any(m in script for m in write_markers) and "PW_ST" not in script and "PW_PRE_ST" not in script
        out = ["P41_MOUNT_SESSION_OK"]
        tag = "PW_PRE_ST" if "PW_PRE_ST" in script else "PW_ST"
        for idx, (kind, sha) in enumerate(((self.rc_kind, self.rc_sha), (self.bin_kind, self.bin_sha))):
            if kind == "absent":
                out.append(f"{tag} {idx} ABSENT")
            elif kind == "nonregular":
                out.append(f"{tag} {idx} NONREG")
            else:
                out.append(f"{tag} {idx} REG {sha}")
        if is_write:
            if "restore_rc" in script or "PW_RC_RESTORED_OK" in script:
                out.append("PW_RC_RESTORED_OK")
            if "PW_BIN_REMOVED_OK" in script or "bin=" in script:
                out.append("PW_BIN_REMOVED_OK")
        return "\n".join(out)

    @staticmethod
    def check(cond, msg):
        if not cond:
            raise RuntimeError(msg)


class PowerLayerTest(unittest.TestCase):
    def states(self, rc_kind="regular", rc_sha=pw.MANAGED_POWER_RC_SHA,
               bin_kind="regular", bin_sha=pw.MANAGED_POWER_BIN_SHA):
        return {pw.POWER_RC_REL: (rc_kind, rc_sha), pw.POWER_BIN_REL: (bin_kind, bin_sha)}

    def test_stock_is_noop(self):
        self.assertEqual(pw.plan_power_rollback(self.states(rc_sha=pw.ORIG_POWER_RC_SHA, bin_kind="absent", bin_sha=None)), (False, False))

    def test_managed_restores_and_removes(self):
        self.assertEqual(pw.plan_power_rollback(self.states()), (True, True))

    def test_partial_binary_without_rc_change_only_removes_bin(self):
        self.assertEqual(pw.plan_power_rollback(self.states(rc_sha=pw.ORIG_POWER_RC_SHA)), (False, True))

    def test_modified_rc_rejected(self):
        with self.assertRaises(ValueError):
            pw.plan_power_rollback(self.states(rc_sha="0" * 64))

    def test_symlink_rc_rejected(self):
        with self.assertRaises(ValueError):
            pw.plan_power_rollback(self.states(rc_kind="nonregular", rc_sha=None))

    def test_modified_bin_rejected(self):
        with self.assertRaises(ValueError):
            pw.plan_power_rollback(self.states(bin_sha="1" * 64))

    def test_missing_rc_rejected(self):
        with self.assertRaises(ValueError):
            pw.plan_power_rollback(self.states(rc_kind="absent", rc_sha=None, bin_kind="absent", bin_sha=None))

    def test_precheck_performs_zero_writes(self):
        pd = FakePD(rc_sha=pw.MANAGED_POWER_RC_SHA, bin_sha=pw.MANAGED_POWER_BIN_SHA)
        r = pw.precheck_power_layer(pd, "t")
        self.assertEqual(r, {"restore_rc": True, "remove_bin": True})
        for s in pd.scripts:
            self.assertNotIn("rm -f \"$R/", s)
            self.assertNotIn("mv -f", s)

    def test_rollback_refuses_modified_without_sending_write_script(self):
        pd = FakePD(rc_sha="f" * 64, bin_sha=pw.MANAGED_POWER_BIN_SHA)
        with self.assertRaises(ValueError):
            pw.rollback_power_layer(pd, "t")
        self.assertEqual(len(pd.scripts), 1)
        self.assertIn("PW_ST", pd.scripts[0])
        self.assertNotIn("PW_RC_RESTORED_OK", pd.scripts[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
