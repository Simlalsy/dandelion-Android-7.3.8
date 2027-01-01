#!/usr/bin/env python3
"""Offline unit tests for wifi_pno_layer.py (no phone, no adb)."""
import unittest

import wifi_pno_layer as wpl


class FakePD:
    def __init__(self, kind="regular", sha=wpl.MANAGED_RRO_SHA):
        self.state = (kind, sha)
        self.scripts = []

    def p41_mount_script(self, body):
        return "MOUNT_P41\n" + body

    def run_rec_script(self, t, script, timeout=60):
        self.scripts.append(script)
        out = ["P41_MOUNT_SESSION_OK"]
        tag = "WP_PRE_ST" if "WP_PRE_ST" in script else "WP_ST"
        kind, sha = self.state
        if kind == "absent":
            out.append(f"{tag} 0 ABSENT")
        elif kind == "nonregular":
            out.append(f"{tag} 0 NONREG")
        else:
            out.append(f"{tag} 0 REG {sha}")
        if "WP_ALL_REMOVED_OK" in script:
            out.append("WP_ALL_REMOVED_OK")
        return "\n".join(out)

    @staticmethod
    def check(cond, msg):
        if not cond:
            raise RuntimeError(msg)


class WifiPnoLayerTest(unittest.TestCase):
    def states(self, kind="regular", sha=wpl.MANAGED_RRO_SHA):
        return {wpl.RRO_REL: (kind, sha)}

    def test_absent_is_noop(self):
        self.assertEqual(wpl.plan_wifi_pno_rollback(self.states(kind="absent", sha=None)), [])

    def test_managed_removed(self):
        self.assertEqual(wpl.plan_wifi_pno_rollback(self.states()), [wpl.RRO_REL])

    def test_modified_rejected(self):
        with self.assertRaises(ValueError):
            wpl.plan_wifi_pno_rollback(self.states(sha="0" * 64))

    def test_symlink_rejected(self):
        with self.assertRaises(ValueError):
            wpl.plan_wifi_pno_rollback(self.states(kind="nonregular", sha=None))

    def test_precheck_performs_zero_writes(self):
        pd = FakePD()
        r = wpl.precheck_wifi_pno_layer(pd, "t")
        self.assertEqual(r["to_remove"], [wpl.RRO_REL])
        for s in pd.scripts:
            self.assertNotIn("rm -f \"$R/", s)
            self.assertNotIn("mv -f", s)

    def test_rollback_refuses_modified_without_write_script(self):
        pd = FakePD(sha="f" * 64)
        with self.assertRaises(ValueError):
            wpl.rollback_wifi_pno_layer(pd, "t")
        self.assertEqual(len(pd.scripts), 1)
        self.assertIn("WP_ST", pd.scripts[0])
        self.assertNotIn("WP_ALL_REMOVED_OK", pd.scripts[0])

    def test_rollback_absent_no_write(self):
        pd = FakePD(kind="absent", sha=None)
        self.assertEqual(wpl.rollback_wifi_pno_layer(pd, "t"), "absent")
        self.assertEqual(len(pd.scripts), 1)

    def test_rollback_managed_script_removes_and_rmdirs(self):
        pd = FakePD()
        self.assertEqual(wpl.rollback_wifi_pno_layer(pd, "t"), "removed")
        script = pd.scripts[-1]
        self.assertIn("rm -f", script)
        self.assertIn("rmdir", script)
        self.assertIn("WP_ALL_REMOVED_OK", script)


if __name__ == "__main__":
    unittest.main(verbosity=2)
