#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpuset_cgroup_layer as ccl  # noqa: E402


class FakePd:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.bodies = []

    def check(self, cond, msg=""):
        if not cond:
            raise RuntimeError(msg)

    def p41_mount_script(self, b):
        return b

    def run_rec_script(self, t, s, timeout=60):
        self.bodies.append(s)
        return self.outputs.pop(0) if self.outputs else "P41_MOUNT_SESSION_OK"


def out_for(tag, cg, tp):
    def fmt(rel_idx, item):
        kind, sha = item
        if kind == "absent":
            return f"{tag} {rel_idx} ABSENT"
        if kind == "nonregular":
            return f"{tag} {rel_idx} NONREG"
        return f"{tag} {rel_idx} REG {sha}"
    return "P41_MOUNT_SESSION_OK\n" + fmt(0, cg) + "\n" + fmt(1, tp) + "\n"


class CpusetCgroupLayerTest(unittest.TestCase):
    def test_planner_states(self):
        s_abs = {ccl.CG_REL: ("absent", None), ccl.TP_REL: ("absent", None)}
        self.assertEqual(ccl.plan_cpuset_cgroup_rollback(s_abs), [])

        s_both = {ccl.CG_REL: ("regular", ccl.MANAGED_CG_SHA), ccl.TP_REL: ("regular", ccl.MANAGED_TP_SHA)}
        self.assertEqual(ccl.plan_cpuset_cgroup_rollback(s_both), [ccl.CG_REL, ccl.TP_REL])

        s_one = {ccl.CG_REL: ("absent", None), ccl.TP_REL: ("regular", ccl.MANAGED_TP_SHA)}
        self.assertEqual(ccl.plan_cpuset_cgroup_rollback(s_one), [ccl.TP_REL])

        for bad in [
            {ccl.CG_REL: ("regular", "0" * 64), ccl.TP_REL: ("absent", None)},
            {ccl.CG_REL: ("absent", None), ccl.TP_REL: ("regular", "f" * 64)},
            {ccl.CG_REL: ("nonregular", None), ccl.TP_REL: ("absent", None)},
        ]:
            with self.assertRaises(ValueError):
                ccl.plan_cpuset_cgroup_rollback(bad)

    def test_precheck_read_only_and_raises_on_dirty(self):
        p = FakePd([out_for("CP_PRE_ST", ("regular", ccl.MANAGED_CG_SHA), ("absent", None))])
        r = ccl.precheck_cpuset_cgroup_layer(p, object())
        self.assertEqual(r["to_remove"], [ccl.CG_REL])
        self.assertEqual(len(p.bodies), 1)
        self.assertNotIn("rm -f", p.bodies[0])

        p2 = FakePd([out_for("CP_PRE_ST", ("regular", "a" * 64), ("absent", None))])
        with self.assertRaises(ValueError):
            ccl.precheck_cpuset_cgroup_layer(p2, object())
        self.assertEqual(len(p2.bodies), 1)
        self.assertNotIn("rm -f", p2.bodies[0])

    def test_rollback_zero_write_script_on_dirty(self):
        p = FakePd([out_for("CP_ST", ("regular", ccl.MANAGED_CG_SHA), ("regular", "b" * 64))])
        with self.assertRaises(ValueError):
            ccl.rollback_cpuset_cgroup_layer(p, object())
        self.assertEqual(len(p.bodies), 1, "only the initial read-only query may run")
        self.assertNotIn("rm -f", p.bodies[0])

    def test_rollback_clean_and_absent_paths(self):
        p0 = FakePd([out_for("CP_ST", ("absent", None), ("absent", None))])
        self.assertEqual(ccl.rollback_cpuset_cgroup_layer(p0, object()), "absent")
        self.assertEqual(len(p0.bodies), 1)
        self.assertNotIn("rm -f", p0.bodies[0])

        p = FakePd([
            out_for("CP_ST", ("regular", ccl.MANAGED_CG_SHA), ("regular", ccl.MANAGED_TP_SHA)),
            "P41_MOUNT_SESSION_OK\nCP_RM_0_OK\nCP_RM_1_OK\nCP_ALL_REMOVED_OK\n",
        ])
        self.assertEqual(ccl.rollback_cpuset_cgroup_layer(p, object()), "removed")
        self.assertEqual(len(p.bodies), 2)
        self.assertIn(f'rm -f "$R/{ccl.CG_REL}"', p.bodies[1])
        self.assertIn(f'rm -f "$R/{ccl.TP_REL}"', p.bodies[1])
        self.assertIn("sync", p.bodies[1])

    def test_rollback_all_source_order(self):
        ra = Path(__file__).resolve().parent / "rollback_all.py"
        src = ra.read_text(encoding="utf-8")
        main_src = src[src.index("def main():"):]
        self.assertIn("ccl.precheck_cpuset_cgroup_layer(pd, t)", main_src)
        self.assertIn("ccl.rollback_cpuset_cgroup_layer(pd, t)", main_src)
        self.assertLess(main_src.index("ccl.precheck_cpuset_cgroup_layer(pd, t)"), main_src.index("pd.rollback()"))
        self.assertLess(main_src.index("ccl.rollback_cpuset_cgroup_layer(pd, t)"), main_src.index("pd.rollback()"))


class CpusetCgroupLayerRealShTest(unittest.TestCase):
    def setUp(self):
        import os
        import shutil as _sh
        if os.name == "nt" or _sh.which("sh") is None:
            self.skipTest("real /bin/sh only (run in WSL/Linux)")
        import tempfile
        self.td = tempfile.TemporaryDirectory(prefix="cpuset_layer_sh_")
        self.root = Path(self.td.name)
        (self.root / "vendor/etc").mkdir(parents=True)
        layer_dir = Path(__file__).resolve().parents[2] / "userspace/cgroup-cpuset"
        self.src_cg = layer_dir / "cgroups.json"
        self.src_tp = layer_dir / "task_profiles.json"
        import shutil
        self.shutil = shutil
        self.shutil.copyfile(self.src_cg, self.root / ccl.CG_REL)
        self.shutil.copyfile(self.src_tp, self.root / ccl.TP_REL)

    def tearDown(self):
        self.td.cleanup()

    def make_pd(self):
        import subprocess as _sp
        root_str = str(self.root).replace("'", "'\''")
        class RealPd:
            def __init__(self):
                self.bodies = []
            def check(self, cond, msg=""):
                if not cond:
                    raise RuntimeError(msg)
            def p41_mount_script(self, b):
                return b
            def run_rec_script(self, t, s, timeout=60):
                self.bodies.append(s)
                full = f"R='{root_str}'\n" + s + "\nrc=$?\necho P41_MOUNT_SESSION_OK\nexit $rc\n"
                p = _sp.run(["sh", "-c", full], capture_output=True, text=True, timeout=30)
                if p.returncode != 0:
                    raise RuntimeError(f"real sh failed rc={p.returncode}: {p.stdout}\n{p.stderr}")
                return p.stdout
        return RealPd()

    def test_real_sh_rollback_removes_exact_files(self):
        pd = self.make_pd()
        pre = ccl.precheck_cpuset_cgroup_layer(pd, object())
        self.assertEqual(len(pre["to_remove"]), 2)
        self.assertTrue((self.root / ccl.CG_REL).exists())
        self.assertTrue((self.root / ccl.TP_REL).exists())
        res = ccl.rollback_cpuset_cgroup_layer(pd, object())
        self.assertEqual(res, "removed")
        self.assertFalse((self.root / ccl.CG_REL).exists())
        self.assertFalse((self.root / ccl.TP_REL).exists())

    def test_real_sh_dirty_file_zero_files_removed(self):
        tp_p = self.root / ccl.TP_REL
        tp_p.write_bytes(tp_p.read_bytes() + b"\n")
        pd = self.make_pd()
        with self.assertRaises(ValueError):
            ccl.rollback_cpuset_cgroup_layer(pd, object())
        # Only read query ran, clean CG file must still exist on disk untouched
        self.assertEqual(len(pd.bodies), 1)
        self.assertTrue((self.root / ccl.CG_REL).exists())
        self.assertTrue(tp_p.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
