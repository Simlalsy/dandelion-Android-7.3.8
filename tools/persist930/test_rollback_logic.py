#!/usr/bin/env python3
"""Offline rollback consistency tests (no adb, no phone, no real device files).

Builds a fake vendor/ tree in a temporary directory inside this tool directory,
applies every entry of ALL_NEW_FILES from persist_device.py, then replays the
rollback deletion set (ALL_NEW_FILES + RMDIR_ORDER) and checks:
  * vendor/etc/init, vintf/manifest, permissions, bin/hw and lib64 listings are
    byte-for-byte identical to the pre-install snapshot stored in persist-state.json
  * protected existing files and their SHA-256 values are untouched
  * libwifi-hal.so and sim.rc originals are restored
  * none of the four legacy infrared files are in the manifest
  * a legacy machine that still carries the 4 old IR files fails the directory
    comparison until those files are removed and sync'ed (documented upgrade step)
"""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import persist_device as pd

SCRIPT_DIR = Path(__file__).resolve().parent
IR_LEGACY = [
    "vendor/bin/zz930-ir-service",
    "vendor/etc/init/zz930-ir.rc",
    "vendor/etc/vintf/manifest/zz930-ir.xml",
    "vendor/etc/permissions/android.hardware.consumerir.xml",
]
FORBIDDEN_TOKENS = ("zz930-ir", "android.hardware.consumerir")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(root: Path, dirs=None):
    dirs = dirs or pd.DIR_LISTS
    out = {}
    for key, d in dirs:
        p = root / d
        out[f"PRE_{key.upper()}"] = sorted(x.name for x in p.iterdir()) if p.is_dir() else []
    return out


def base_tree(root: Path):
    for _key, d in pd.DIR_LISTS:
        (root / d).mkdir(parents=True, exist_ok=True)
    for d in ["vendor/bin", "vendor/etc", "vendor/lib64"]:
        (root / d).mkdir(parents=True, exist_ok=True)
    baseline = list(pd.PROTECTED_EXISTING) + [pd.LIBWIFI_REL, pd.SIM_RC_REL]
    # A few stock neighbours in each listed directory so ordering/retention is exercised too.
    baseline += [
        "vendor/etc/init/android.hardware.gatekeeper@1.0-service.rc",
        "vendor/etc/vintf/manifest/android.hardware.gatekeeper@1.0.xml",
        "vendor/etc/permissions/android.hardware.bluetooth.xml",
        "vendor/bin/hw/android.hardware.gatekeeper@1.0-service",
        "vendor/lib64/libbase.so",
    ]
    for rel in baseline:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(("stock:" + rel).encode())
    return baseline


def apply_manifest(root: Path):
    for d in pd.MKDIR_ORDER:
        (root / d).mkdir(parents=True, exist_ok=True)
    for rel in pd.ALL_NEW_FILES:
        p = root / rel
        assert not p.exists(), f"collision in fake apply: {rel}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(("dropin:" + rel).encode())
    os.replace(root / pd.SIM_RC_REL, root / pd.SIM_BAK_REL)
    (root / pd.LIBWIFI_REL).write_bytes(b"new-wifi-hal")


def rollback_new_files(root: Path, state: dict):
    """Same deletion set/order as persist_device.rollback() for the persist layer."""
    (root / pd.LIBWIFI_REL).write_bytes(b"orig-libwifi-hal")
    if (root / pd.SIM_BAK_REL).exists():
        os.replace(root / pd.SIM_BAK_REL, root / pd.SIM_RC_REL)
    for rel in pd.ALL_NEW_FILES:
        p = root / rel
        if p.exists():
            p.unlink()
        assert not p.exists(), f"not absent after rollback: {rel}"
    for d in pd.RMDIR_ORDER:
        p = root / d
        if p.exists():
            p.rmdir()  # raises OSError if legacy leftovers / unknown files remain
            assert not p.exists(), f"new dir still exists after rollback: {d}"
    for rel, want in state["prot_shas"].items():
        assert sha((root / rel).read_bytes()) == want, f"protected SHA changed: {rel}"
    post = snapshot(root)
    diffs = {}
    for k, want in state["pre_lists"].items():
        if sorted(post.get(k, [])) != sorted(want):
            diffs[k] = sorted(set(post.get(k, [])) ^ set(want))
    return diffs, post


class RollbackLogicTest(unittest.TestCase):
    def test_manifest_contains_no_ir_entries(self):
        all_str = [rel for rel, *_ in pd.P_DROPINS + pd.P_SPECIAL_NEW]
        self.assertEqual(all_str, pd.ALL_NEW_FILES)
        self.assertEqual(len(pd.ALL_NEW_FILES), len(set(pd.ALL_NEW_FILES)), "duplicate destination entries")
        # 25 base drop-ins + 6 fixed special files + 7 kernel modules
        self.assertEqual(len(pd.ALL_NEW_FILES), 38)
        for rel in pd.ALL_NEW_FILES:
            low = rel.lower()
            for tok in FORBIDDEN_TOKENS:
                self.assertNotIn(tok, low, f"forbidden IR entry leaked into manifest: {rel}")
        for name in ("zz930-ir-service", "zz930-ir.rc", "zz930-ir.xml", "android.hardware.consumerir.xml"):
            self.assertNotIn(name, [Path(r).name for r in pd.ALL_NEW_FILES])
        self.assertNotIn("vendor/etc/init/zz930-ir.rc", pd.ALL_NEW_FILES)
        self.assertNotIn("vendor/bin/zz930-ir-service", pd.ALL_NEW_FILES)
        self.assertIn("vendor/bin/zz930-reboot-android", pd.ALL_NEW_FILES)
        self.assertIn("vendor/bin/zz930-reboot-recovery", pd.ALL_NEW_FILES)
        self.assertIn("vendor/lib/modules-930/gps_drv.ko", pd.ALL_NEW_FILES)

    def test_rollback_restores_pre_lists_and_protected_files(self):
        with tempfile.TemporaryDirectory(dir=str(SCRIPT_DIR), prefix="_selftest_rollback_") as td:
            root = Path(td) / "vendor_root"
            backup = Path(td) / "persist-backup"
            base_tree(root)
            backup.mkdir()
            (backup / "libwifi-hal.so.orig").write_bytes(b"orig-libwifi-hal")
            pre_lists = snapshot(root)
            prot_shas = {rel: sha((root / rel).read_bytes()) for rel in pd.PROTECTED_EXISTING}
            for rel in pd.ALL_NEW_FILES:
                self.assertFalse((root / rel).exists(), f"target exists before apply: {rel}")
            apply_manifest(root)

            state = {
                "boot_id_at_apply": "00000000-0000-0000-0000-000000000000",
                "lw_mode": "644", "lw_owner": "0:0",
                "prot_shas": prot_shas, "pre_lists": pre_lists,
                "expected_writes": [[f"f{i:02d}", rel, mode, owner, sha(("dropin:" + rel).encode())]
                                    for i, (rel, _local, mode, owner) in enumerate(pd.P_DROPINS + pd.P_SPECIAL_NEW)],
                "persist_boot_sha": "00" * 32, "orig219_sha": pd.ORIG219_SHA,
            }
            state_path = Path(td) / "persist-state.json"
            state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
            loaded = json.loads(state_path.read_text(encoding="utf-8"))

            diffs, post = rollback_new_files(root, loaded)
            self.assertEqual(diffs, {}, f"directory lists differ from pre_lists after rollback: {diffs}")
            self.assertEqual(post, pre_lists)
            for rel, want in prot_shas.items():
                self.assertEqual(sha((root / rel).read_bytes()), want, rel)
            self.assertEqual((root / pd.LIBWIFI_REL).read_bytes(), b"orig-libwifi-hal")
            self.assertFalse((root / pd.SIM_BAK_REL).exists())
            self.assertTrue((root / pd.SIM_RC_REL).is_file())
            for d in pd.NEW_DIRS:
                self.assertFalse((root / d).exists(), d)
            for rel in pd.ALL_NEW_FILES:
                self.assertFalse((root / rel).exists(), rel)
            # RMDIR_ORDER really is deepest-first so nested NEW_DIRS can be removed.
            for a, b in zip(pd.RMDIR_ORDER, pd.RMDIR_ORDER[1:]):
                self.assertGreaterEqual(a.count("/"), b.count("/"))

    def test_legacy_ir_leftovers_require_cleanup_before_new_rollback(self):
        with tempfile.TemporaryDirectory(dir=str(SCRIPT_DIR), prefix="_selftest_rollback_") as td:
            root = Path(td) / "vendor_root"
            base_tree(root)
            pre_lists = snapshot(root)
            prot_shas = {rel: sha((root / rel).read_bytes()) for rel in pd.PROTECTED_EXISTING}
            apply_manifest(root)
            for rel in IR_LEGACY:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(("legacy-ir:" + rel).encode())
            state = {"prot_shas": prot_shas, "pre_lists": pre_lists}

            diffs, _post = rollback_new_files(root, state)
            self.assertIn("PRE_INIT", diffs)
            self.assertIn("PRE_VINTF_MANIFEST", diffs)
            self.assertIn("PRE_PERMISSIONS", diffs)
            self.assertIn("zz930-ir.rc", diffs["PRE_INIT"])
            self.assertIn("zz930-ir.xml", diffs["PRE_VINTF_MANIFEST"])
            self.assertIn("android.hardware.consumerir.xml", diffs["PRE_PERMISSIONS"])
            # vendor/bin is not one of DIR_LISTS, so its stale IR service is invisible to ls checks.
            self.assertTrue((root / "vendor/bin/zz930-ir-service").exists())

            # Documented migration: delete the 4 old IR files (and sync) before running new apply/rollback.
            for rel in IR_LEGACY:
                (root / rel).unlink(missing_ok=True)
            diffs2, post2 = rollback_new_files(root, state)
            self.assertEqual(diffs2, {})
            self.assertEqual(sorted(post2["PRE_INIT"]), sorted(pre_lists["PRE_INIT"]))
            for rel in IR_LEGACY + pd.ALL_NEW_FILES:
                self.assertFalse((root / rel).exists(), rel)


if __name__ == "__main__":
    unittest.main(verbosity=2)
