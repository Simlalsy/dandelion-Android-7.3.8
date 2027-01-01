#!/usr/bin/env python3
"""Offline unit tests for perf_tuning_layer.py (no phone, no adb)."""
import unittest

import perf_tuning_layer as pfl


class FakePD:
    def __init__(self, sh_kind="regular", sh_sha=pfl.MANAGED_SH_SHA, rc_kind="regular", rc_sha=pfl.MANAGED_RC_SHA):
        self.states = [(sh_kind, sh_sha), (rc_kind, rc_sha)]
        self.scripts = []

    def p41_mount_script(self, body):
        return "MOUNT_P41\n" + body

    def run_rec_script(self, t, script, timeout=60):
        self.scripts.append(script)
        out = ["P41_MOUNT_SESSION_OK"]
        tag = "PF_PRE_ST" if "PF_PRE_ST" in script else "PF_ST"
        for idx, (kind, sha) in enumerate(self.states):
            if kind == "absent":
                out.append(f"{tag} {idx} ABSENT")
            elif kind == "nonregular":
                out.append(f"{tag} {idx} NONREG")
            else:
                out.append(f"{tag} {idx} REG {sha}")
        if "PF_ALL_REMOVED_OK" in script:
            out.append("PF_ALL_REMOVED_OK")
        return "\n".join(out)

    @staticmethod
    def check(cond, msg):
        if not cond:
            raise RuntimeError(msg)


class PerfTuningLayerTest(unittest.TestCase):
    def states(self, sh_kind="regular", sh_sha=pfl.MANAGED_SH_SHA, rc_kind="regular", rc_sha=pfl.MANAGED_RC_SHA):
        return {pfl.SH_REL: (sh_kind, sh_sha), pfl.RC_REL: (rc_kind, rc_sha)}

    def test_absent_is_noop(self):
        self.assertEqual(pfl.plan_perf_tuning_rollback(self.states(sh_kind="absent", sh_sha=None, rc_kind="absent", rc_sha=None)), [])

    def test_managed_both_removed(self):
        self.assertEqual(sorted(pfl.plan_perf_tuning_rollback(self.states())), sorted([pfl.SH_REL, pfl.RC_REL]))

    def test_partial_managed_only_sh(self):
        self.assertEqual(pfl.plan_perf_tuning_rollback(self.states(rc_kind="absent", rc_sha=None)), [pfl.SH_REL])

    def test_partial_managed_only_rc(self):
        self.assertEqual(pfl.plan_perf_tuning_rollback(self.states(sh_kind="absent", sh_sha=None)), [pfl.RC_REL])

    def test_modified_sh_rejected(self):
        with self.assertRaises(ValueError):
            pfl.plan_perf_tuning_rollback(self.states(sh_sha="0" * 64))

    def test_modified_rc_rejected(self):
        with self.assertRaises(ValueError):
            pfl.plan_perf_tuning_rollback(self.states(rc_sha="1" * 64))

    def test_symlink_rejected(self):
        with self.assertRaises(ValueError):
            pfl.plan_perf_tuning_rollback(self.states(sh_kind="nonregular", sh_sha=None))

    def test_precheck_performs_zero_writes(self):
        pd = FakePD()
        r = pfl.precheck_perf_tuning_layer(pd, "t")
        self.assertEqual(sorted(r["to_remove"]), sorted([pfl.SH_REL, pfl.RC_REL]))
        for s in pd.scripts:
            self.assertNotIn("rm -f \"$R/", s)
            self.assertNotIn("mv -f", s)

    def test_rollback_refuses_modified_without_write_script(self):
        pd = FakePD(sh_sha="f" * 64)
        with self.assertRaises(ValueError):
            pfl.rollback_perf_tuning_layer(pd, "t")
        self.assertEqual(len(pd.scripts), 1)
        self.assertIn("PF_ST", pd.scripts[0])
        self.assertNotIn("PF_ALL_REMOVED_OK", pd.scripts[0])

    def test_rollback_absent_no_write(self):
        pd = FakePD(sh_kind="absent", sh_sha=None, rc_kind="absent", rc_sha=None)
        self.assertEqual(pfl.rollback_perf_tuning_layer(pd, "t"), "absent")
        self.assertEqual(len(pd.scripts), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
