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
    (root / "vendor/lib64/hw").mkdir(parents=True, exist_ok=True)
    stock_hw = root / "vendor/lib64/hw/libbase-stock.so"
    stock_hw.write_bytes(b"stock-hw-lib")
    baseline.append("vendor/lib64/hw/libbase-stock.so")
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


import camhal_layer as cam  # noqa: E402


def apply_camera_dropins_to_fake_tree(root: Path):
    """Simulate what install_device.sh / manual camera install places into /vendor."""
    mapping = {
        "vendor/lib64/libcamera-base.so": b"cam-base",
        "vendor/lib64/libcamera.so": b"cam-core",
        "vendor/lib64/libcamera/ipa/ipa_soft_simple.so": b"cam-ipa",
        "vendor/lib64/hw/camera.redroid.so": b"cam-hal",
        "vendor/etc/libcamera/configuration.yaml": b"cfg",
        "vendor/etc/libcamera/camera_hal.yaml": b"halcfg",
        "vendor/etc/libcamera/ipa/simple/hi1337.yaml": b"hi",
        "vendor/etc/libcamera/ipa/simple/gc5035.yaml": b"gc",
        "vendor/etc/init/dandelion-camera.rc": b"rc",
        "vendor/bin/zz930-gc5035-load.sh": b"load",
        "vendor/lib/modules-930/gc5035.ko": b"gcko",
        "vendor/bin/zz930hal-prep.sh": b"cam-overwritten-prep",
        "vendor/lib64/hw/android.hardware.camera.provider@2.4-impl.so": b"impl",
        "vendor/etc/libcamera/ipa/simple/uncalibrated.yaml": b"unc",
        "vendor/etc/vintf/manifest/dandelion-camera.xml": b"camxml",
        "vendor/etc/permissions/android.hardware.camera.xml": b"camperm",
        "vendor/bin/hw/android.hardware.camera.provider@2.4-service_64": b"camprov",
    }
    for rel, data in mapping.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def base_persist_rollback_with_tree(root: Path, state: dict):
    """Faithful model of persist_device.rollback() file/dir operations on fake vendor tree."""
    (root / pd.LIBWIFI_REL).write_bytes(b"orig-libwifi-hal")
    if (root / pd.SIM_BAK_REL).exists():
        os.replace(root / pd.SIM_BAK_REL, root / pd.SIM_RC_REL)
    for rel in pd.ALL_NEW_FILES:
        p = root / rel
        if p.exists():
            p.unlink()
    for d in pd.RMDIR_ORDER:
        p = root / d
        if p.exists():
            p.rmdir()  # raises OSError if non-empty (e.g. gc5035.ko left behind)
    for rel, want in state["prot_shas"].items():
        assert sha((root / rel).read_bytes()) == want, f"protected SHA changed: {rel}"
    post = snapshot(root)
    diffs = {}
    for k, want in state["pre_lists"].items():
        if sorted(post.get(k, [])) != sorted(want):
            diffs[k] = sorted(set(post.get(k, [])) ^ set(want))
    return diffs, post


class CameraLayerRollbackOrderTest(unittest.TestCase):
    def _build_combined_tree(self, td: Path):
        root = Path(td) / "vendor_root"
        base_tree(root)
        pre_lists = snapshot(root)
        prot_shas = {rel: sha((root / rel).read_bytes()) for rel in pd.PROTECTED_EXISTING}
        apply_manifest(root)  # base persist apply
        apply_camera_dropins_to_fake_tree(root)
        state = {"prot_shas": prot_shas, "pre_lists": pre_lists}
        return root, state

    def test_old_order_without_camera_layer_fails_midway(self):
        with tempfile.TemporaryDirectory(dir=str(SCRIPT_DIR), prefix="_selftest_cam_order_old_") as td:
            root, state = self._build_combined_tree(td)
            with self.assertRaises(OSError):
                base_persist_rollback_with_tree(root, state)
            self.assertTrue((root / "vendor/etc/init/dandelion-camera.rc").exists())

    def test_new_order_manifest_plan_restores_and_removes_before_base(self):
        with tempfile.TemporaryDirectory(dir=str(SCRIPT_DIR), prefix="_selftest_cam_order_new_") as td:
            root, state = self._build_combined_tree(td)
            # Real-format 5-field manifest: all camera-only files were absent pre-install (flag 0),
            # base-owned zz930hal-prep.sh existed pre-install (flag 1 with 64-hex sha).
            m_lines = ["1\t0:0\t0755\t" + "a" * 64 + "\tvendor/bin/zz930hal-prep.sh"]
            for rel in cam.CAMERA_ONLY_REMOVE:
                m_lines.append(f"0\t0:0\t0644\t-\t{rel}")
            m_lines.append("0\t0:0\t0644\t-\tvendor/lib64/libcamera.so")
            m_lines.append("0\t0:0\t0644\t-\tvendor/lib64/libcamera-base.so")
            restore_entries, remove_rels = cam.plan_from_manifest_text("\n".join(m_lines))
            (root / "vendor/bin/zz930hal-prep.sh").write_bytes(b"dropin:vendor/bin/zz930hal-prep.sh")
            for rel in remove_rels:
                (root / rel).unlink(missing_ok=True)
            for d in cam.CAMERA_RMDIR_DIRS:
                p = root / d
                if p.is_dir():
                    p.rmdir()
            self.assertEqual(len(restore_entries), 1)
            diffs, post = base_persist_rollback_with_tree(root, state)
            self.assertEqual(diffs, {})
            self.assertEqual(post, state["pre_lists"])
            for rel in pd.ALL_NEW_FILES:
                self.assertFalse((root / rel).exists(), rel)

    def test_known_dropin_fallback_removes_camera_files_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory(dir=str(SCRIPT_DIR), prefix="_selftest_cam_known_") as td:
            root, state = self._build_combined_tree(td)
            removes, rmdirs = cam.plan_known_dropins(state["pre_lists"])
            self.assertIn("vendor/lib64/libcamera.so", removes)
            self.assertIn("vendor/lib64/libcamera-base.so", removes)
            self.assertNotIn("vendor/bin/zz930hal-prep.sh", removes)
            for rel in removes:
                (root / rel).unlink(missing_ok=True)
            (root / "vendor/bin/zz930hal-prep.sh").write_bytes(b"dropin:vendor/bin/zz930hal-prep.sh")
            for d in rmdirs:
                p = root / d
                if p.is_dir():
                    p.rmdir()
            diffs, post = base_persist_rollback_with_tree(root, state)
            self.assertEqual(diffs, {})
            self.assertEqual(post, state["pre_lists"])

        bad1 = "1\t0:0\t0644\t\t../../etc/passwd"
        with self.assertRaises(RuntimeError):
            cam.plan_from_manifest_text(bad1)
        with self.assertRaises(RuntimeError):
            cam.plan_from_manifest_text("1\t0:0\t0644\t\tsystem/bin/sh")


import camhal_layer as _camhal_for_recovery_tests


class CamhalRecoveryExecutionMockTest(unittest.TestCase):
    """Exercise camhal_layer Recovery p41 execution functions with a faithful mock `pd` facade.

    Mirrors persist_device.check (raises RuntimeError when cond is falsy) and feeds realistic
    Recovery script stdout so parsing, fail-closed confirmation and call ordering are tested.
    """

    class _FakePd:
        def __init__(self, outputs):
            self.outputs = list(outputs)
            self.bodies = []

        def p41_mount_script(self, body):
            return "MOUNT_WRAPPER_BEGIN\n" + body + "\nMOUNT_WRAPPER_END"

        def run_rec_script(self, t, body, timeout=0):
            self.bodies.append(body)
            assert self.outputs, f"unexpected extra run_rec_script call #{len(self.bodies)}"
            item = self.outputs.pop(0)
            if isinstance(item, Exception):
                raise item
            return item() if callable(item) else item

        @staticmethod
        def check(cond, msg):
            if not cond:
                raise RuntimeError(str(msg))

    def test_manifest_absent_returns_false_after_single_read(self):
        fake = self._FakePd(["P41_MOUNT_SESSION_OK\nCAM_P41_MANIFEST_ABSENT\n"])
        ok = _camhal_for_recovery_tests.rollback_from_p41_manifest(fake, object())
        self.assertFalse(ok)
        self.assertEqual(len(fake.bodies), 1)
        self.assertIn("CAM_P41_MANIFEST_ABSENT", fake.bodies[0])

    def test_manifest_present_restores_and_removes_before_base(self):
        sha_a = "a" * 64
        manifest = (
            f"1\t0:0\t0644\t{sha_a}\tvendor/etc/init/dandelion-camera.rc\n"
            "0\t0:0\t0644\t0\tvendor/lib/modules-930/gc5035.ko\n"
        )
        fake = self._FakePd([
            "P41_MOUNT_SESSION_OK\nCAM_P41_MANIFEST_FOUND\n===CAM_MANIFEST_BEGIN===\n"
            + manifest + "===CAM_MANIFEST_END===\n",
        ])

        def second_out():
            body = fake.bodies[1]
            self.assertIn("mv -f \"$R/vendor/etc/init/dandelion-camera.rc.camrtmp\"", body)
            self.assertIn('rm -f "$R/vendor/lib/modules-930/gc5035.ko"', body)
            self.assertIn("created_dirs.txt", body)
            self.assertIn("rolledback", body)
            return (
                "P41_MOUNT_SESSION_OK\nCAM_RESTORED_OK vendor/etc/init/dandelion-camera.rc\n"
                "CAM_REMOVED_OK vendor/lib/modules-930/gc5035.ko\nCAM_P41_MANIFEST_DONE\n"
            )

        fake.outputs.append(second_out)
        ok = _camhal_for_recovery_tests.rollback_from_p41_manifest(fake, object())
        self.assertTrue(ok)
        self.assertEqual(len(fake.bodies), 2)
        # Must run under the p41 mount wrapper
        for b in fake.bodies:
            self.assertTrue(b.startswith("MOUNT_WRAPPER_BEGIN") and b.endswith("MOUNT_WRAPPER_END"))

    def test_manifest_path_traversal_aborts_before_any_write_script(self):
        manifest = "0\t0:0\t0644\t0\tvendor/../data/adb/su\n"
        fake = self._FakePd([
            "P41_MOUNT_SESSION_OK\nCAM_P41_MANIFEST_FOUND\n===CAM_MANIFEST_BEGIN===\n"
            + manifest + "===CAM_MANIFEST_END===\n"
        ])
        with self.assertRaises(RuntimeError):
            _camhal_for_recovery_tests.rollback_from_p41_manifest(fake, object())
        self.assertEqual(len(fake.bodies), 1, "write script must not run on traversal")

    def test_missing_mount_session_confirmation_is_fail_closed(self):
        manifest = "0\t0:0\t0644\t0\tvendor/bin/zz930-gc5035-load.sh\n"
        fake = self._FakePd([
            "P41_MOUNT_SESSION_OK\nCAM_P41_MANIFEST_FOUND\n===CAM_MANIFEST_BEGIN===\n"
            + manifest + "===CAM_MANIFEST_END===\n",
            "CAM_REMOVED_OK vendor/bin/zz930-gc5035-load.sh\nCAM_P41_MANIFEST_DONE\n",  # NO P41_MOUNT_SESSION_OK!
        ])
        with self.assertRaises(RuntimeError):
            _camhal_for_recovery_tests.rollback_from_p41_manifest(fake, object())

    def test_known_dropins_respects_pre_lib64_and_fail_closed(self):
        pre_lists = {"PRE_LIB64": ["libcamera.so"]}
        captured = {}

        fake = self._FakePd([None])
        def make_ok():
            body = fake.bodies[0]
            captured["body"] = body
            rels = []
            for ln in body.splitlines():
                if ln.startswith('rm -f "$R/'):
                    rels.append(ln.split('rm -f "$R/', 1)[1].split('"', 1)[0])
            self.assertTrue(rels, "expected rm -f commands in generated body")
            marks = "\n".join(f"CAM_KNOWN_RM_OK {r}" for r in rels)
            return "P41_MOUNT_SESSION_OK\n" + marks + "\nCAM_KNOWN_DONE\n"

        fake.outputs[0] = make_ok
        ok = _camhal_for_recovery_tests.rollback_known_dropins(fake, object(), pre_lists)
        self.assertTrue(ok)
        body = captured["body"]
        self.assertIn('rm -f "$R/vendor/lib/modules-930/gc5035.ko"', body)
        # Pre-existing libcamera.so must NOT be removed (owned by pre-camera state)
        self.assertNotIn('rm -f "$R/vendor/lib64/libcamera.so"', body)
        # Must never touch base-owned zz930hal-prep.sh
        self.assertNotIn("zz930hal-prep.sh", body)

        fake2 = self._FakePd(["P41_MOUNT_SESSION_OK\necho ok\n"])
        with self.assertRaises(RuntimeError):
            _camhal_for_recovery_tests.rollback_known_dropins(fake2, object(), None)


class SdFstabRollbackTest(unittest.TestCase):
    def test_expected_line_matches_install_script_and_emmc_guard(self):
        line = _camhal_for_recovery_tests.sd_fstab_expected_line()
        self.assertEqual(
            line,
            "/devices/platform/soc/11240000.mmc/mmc_host/mmc1/*/block/mmcblk1 auto vfat defaults voldmanaged=sdcard1:auto,encryptable=userdata",
        )
        with self.assertRaises(ValueError):
            _camhal_for_recovery_tests.sd_fstab_expected_line("11230000.mmc")

    def _fake(self, outputs):
        FakePd = CamhalRecoveryExecutionMockTest._FakePd
        return FakePd(outputs)

    def test_absent_zero_write_scripts(self):
        fake = self._fake(["P41_MOUNT_SESSION_OK\nSD_FSTAB_STATE ABSENT\n"])
        st = _camhal_for_recovery_tests.remove_managed_sd_fstab(fake, object())
        self.assertEqual(st, "absent")
        self.assertEqual(len(fake.bodies), 1)
        self.assertNotIn("rm -f", fake.bodies[0])

    def test_modified_file_preserved_no_write_scripts(self):
        fake = self._fake(["P41_MOUNT_SESSION_OK\nSD_FSTAB_STATE MODIFIED_PRESERVED\n"])
        st = _camhal_for_recovery_tests.remove_managed_sd_fstab(fake, object())
        self.assertEqual(st, "preserved_modified")
        self.assertEqual(len(fake.bodies), 1)
        self.assertNotIn("rm -f", fake.bodies[0])

    def test_symlink_nonregular_preserved_no_write_scripts(self):
        fake = self._fake(["P41_MOUNT_SESSION_OK\nSD_FSTAB_STATE NONREG_PRESERVED\n"])
        st = _camhal_for_recovery_tests.remove_managed_sd_fstab(fake, object())
        self.assertEqual(st, "preserved_nonregular")
        self.assertEqual(len(fake.bodies), 1)
        self.assertNotIn("rm -f", fake.bodies[0])

    def test_exact_managed_removed_and_verified(self):
        fake = self._fake([
            "P41_MOUNT_SESSION_OK\nSD_FSTAB_STATE MANAGED_EXACT\n",
            "P41_MOUNT_SESSION_OK\nSD_FSTAB_REMOVED_OK\n",
        ])
        st = _camhal_for_recovery_tests.remove_managed_sd_fstab(fake, object())
        self.assertEqual(st, "removed")
        self.assertEqual(len(fake.bodies), 2)
        self.assertIn('rm -f "$target"', fake.bodies[1])
        self.assertIn(SD_TARGET_LITERAL, fake.bodies[1])
        self.assertIn("sha256sum", fake.bodies[1], "must re-verify sha before rm")

    def test_missing_remove_confirmation_fails_closed(self):
        fake = self._fake([
            "P41_MOUNT_SESSION_OK\nSD_FSTAB_STATE MANAGED_EXACT\n",
            "P41_MOUNT_SESSION_OK\n",  # missing SD_FSTAB_REMOVED_OK
        ])
        with self.assertRaises(RuntimeError):
            _camhal_for_recovery_tests.remove_managed_sd_fstab(fake, object())

    def test_eMMC_host_addr_rejected_before_any_rec_script(self):
        fake = self._fake([])
        with self.assertRaises(ValueError):
            _camhal_for_recovery_tests.remove_managed_sd_fstab(fake, object(), host_addr="11230000.mmc")
        self.assertEqual(len(fake.bodies), 0)

    def test_rollback_all_calls_sd_fstab_before_base_pd_rollback(self):
        import ast
        ra = Path(__file__).resolve().parent / "rollback_all.py"
        src = ra.read_text(encoding="utf-8")
        self.assertIn("cam.remove_managed_sd_fstab(pd, t)", src)
        self.assertLess(src.index("cam.remove_managed_sd_fstab(pd, t)"), src.index("\n    pd.rollback()"))
        ast.parse(src)


SD_TARGET_LITERAL = "vendor/etc/fstab.redroid"



class HostapdLayerRollbackTest(unittest.TestCase):
    def setUp(self):
        import hostapd_layer as hap
        self.hap = hap
        self.rels = [hap.HOSTAPD_BIN_REL, hap.HOSTAPD_RC_REL, hap.HOSTAPD_XML_REL]

    def _all_absent(self):
        return {r: ("absent", None) for r in self.rels}

    def _all_regular_match(self):
        return {r: ("regular", self.hap.HOSTAPD_MANAGED_SHA256[r]) for r in self.rels}

    def _fake_pd(self, responses):
        hap_ref = self.hap

        class FakePD:
            def __init__(self):
                self.bodies = []

            def check(self, cond, msg=""):
                if not cond:
                    raise RuntimeError(msg)

            def p41_mount_script(self, body):
                return body

            def run_rec_script(self, t, script, timeout=60):
                self.bodies.append(script)
                return responses[len(self.bodies) - 1]

        return FakePD()

    def test_plan_all_absent_returns_empty(self):
        rm = self.hap.plan_hostapd_removal(self._all_absent())
        self.assertEqual(rm, [])

    def test_plan_partial_matching_removes_only_matching(self):
        st = self._all_absent()
        st[self.rels[1]] = ("regular", self.hap.HOSTAPD_MANAGED_SHA256[self.rels[1]])
        rm = self.hap.plan_hostapd_removal(st)
        self.assertEqual(rm, [self.rels[1]])

    def test_modified_or_symlink_raises_without_write_scripts(self):
        # Probe returns one modified file -> ValueError before 2nd (write) script is sent
        st_out = (
            "P41_MOUNT_SESSION_OK\n"
            f"HAP_ST 0 REG {self.hap.HOSTAPD_MANAGED_SHA256[self.rels[0]]}\n"
            "HAP_ST 1 REG " + "f" * 64 + "\n"
            "HAP_ST 2 ABSENT\n"
        )
        fake = self._fake_pd([st_out, "P41_MOUNT_SESSION_OK\nHAP_ALL_REMOVED\n"])
        with self.assertRaises(ValueError):
            self.hap.rollback_hostapd_dropins(fake, object())
        self.assertEqual(len(fake.bodies), 1, "must not send any write script when modified file detected")
        self.assertNotIn("rm -f", fake.bodies[0])

        # Symlink/nonregular also raises before write
        st_out2 = st_out.replace("REG " + "f" * 64, "NONREG")
        fake2 = self._fake_pd([st_out2, ""])
        with self.assertRaises(ValueError):
            self.hap.rollback_hostapd_dropins(fake2, object())
        self.assertEqual(len(fake2.bodies), 1)

    def test_all_absent_returns_absent_with_one_readonly_probe(self):
        st_out = "P41_MOUNT_SESSION_OK\nHAP_ST 0 ABSENT\nHAP_ST 1 ABSENT\nHAP_ST 2 ABSENT\n"
        fake = self._fake_pd([st_out])
        self.assertEqual(self.hap.rollback_hostapd_dropins(fake, object()), "absent")
        self.assertEqual(len(fake.bodies), 1)
        self.assertNotIn("rm -f", fake.bodies[0])

    def test_all_matching_removed_two_phase_with_sha_recheck(self):
        b = self.hap.HOSTAPD_BIN_REL
        st_out = (
            "P41_MOUNT_SESSION_OK\n"
            f"HAP_ST 0 REG {self.hap.HOSTAPD_MANAGED_SHA256[self.rels[0]]}\n"
            f"HAP_ST 1 REG {self.hap.HOSTAPD_MANAGED_SHA256[self.rels[1]]}\n"
            f"HAP_ST 2 REG {self.hap.HOSTAPD_MANAGED_SHA256[self.rels[2]]}\n"
        )
        fake = self._fake_pd([
            st_out,
            f"P41_MOUNT_SESSION_OK\nHAP_RM_OK {self.rels[0]}\nHAP_RM_OK {self.rels[1]}\nHAP_RM_OK {self.rels[2]}\nHAP_ALL_REMOVED\n",
        ])
        self.assertEqual(self.hap.rollback_hostapd_dropins(fake, object()), "removed")
        self.assertEqual(len(fake.bodies), 2)
        self.assertIn('rm -f "$f"', fake.bodies[1])
        self.assertIn("sha256sum", fake.bodies[1])
        self.assertIn(self.rels[2], fake.bodies[1])

    def test_missing_remove_confirm_fails_closed(self):
        st_out = (
            "P41_MOUNT_SESSION_OK\n"
            f"HAP_ST 0 REG {self.hap.HOSTAPD_MANAGED_SHA256[self.rels[0]]}\n"
            "HAP_ST 1 ABSENT\nHAP_ST 2 ABSENT\n"
        )
        fake = self._fake_pd([st_out, "P41_MOUNT_SESSION_OK\n"])  # missing HAP_ALL_REMOVED
        with self.assertRaises(RuntimeError):
            self.hap.rollback_hostapd_dropins(fake, object())

    def test_rollback_all_calls_hostapd_before_base_pd_rollback(self):
        import ast
        ra = Path(__file__).resolve().parent / "rollback_all.py"
        src = ra.read_text(encoding="utf-8")
        self.assertIn("hap.rollback_hostapd_dropins(pd, t)", src)
        self.assertLess(src.index("hap.rollback_hostapd_dropins(pd, t)"), src.index("\n    pd.rollback()"))
        ast.parse(src)



class FeatureXmlLayerRollbackTest(unittest.TestCase):
    def setUp(self):
        import feature_xml_layer as fxl
        self.fxl = fxl
        self.rels = [fxl.FEATURE_XML_CAMERA_TOUCH_REL, fxl.FEATURE_XML_UNAVAILABLE_REL]

    def _fake_pd(self, responses):
        class FakePD:
            def __init__(self):
                self.bodies = []

            def check(self, cond, msg=""):
                if not cond:
                    raise RuntimeError(msg)

            def p41_mount_script(self, body):
                return body

            def run_rec_script(self, t, script, timeout=60):
                self.bodies.append(script)
                return responses[len(self.bodies) - 1]

        return FakePD()

    def test_plan_absent_and_partial_matching(self):
        all_abs = {r: ("absent", None) for r in self.rels}
        self.assertEqual(self.fxl.plan_feature_xml_removal(all_abs), [])
        one = dict(all_abs)
        one[self.rels[0]] = ("regular", self.fxl.FEATURE_XML_MANAGED_SHA256[self.rels[0]])
        self.assertEqual(self.fxl.plan_feature_xml_removal(one), [self.rels[0]])

    def test_modified_or_symlink_raises_without_writes(self):
        h0 = self.fxl.FEATURE_XML_MANAGED_SHA256[self.rels[0]]
        probe = f"P41_MOUNT_SESSION_OK\nFX_ST 0 REG {h0}\nFX_ST 1 REG " + "a" * 64 + "\n"
        fake = self._fake_pd([probe, "P41_MOUNT_SESSION_OK\nFX_ALL_REMOVED\n"])
        with self.assertRaises(ValueError):
            self.fxl.rollback_feature_xmls(fake, object())
        self.assertEqual(len(fake.bodies), 1)
        self.assertNotIn("rm -f", fake.bodies[0])

        probe_ln = f"P41_MOUNT_SESSION_OK\nFX_ST 0 NONREG\nFX_ST 1 ABSENT\n"
        fake2 = self._fake_pd([probe_ln, ""])
        with self.assertRaises(ValueError):
            self.fxl.rollback_feature_xmls(fake2, object())
        self.assertEqual(len(fake2.bodies), 1)

    def test_all_absent_returns_absent_single_probe(self):
        probe = "P41_MOUNT_SESSION_OK\nFX_ST 0 ABSENT\nFX_ST 1 ABSENT\n"
        fake = self._fake_pd([probe])
        self.assertEqual(self.fxl.rollback_feature_xmls(fake, object()), "absent")
        self.assertEqual(len(fake.bodies), 1)
        self.assertNotIn("rm -f", fake.bodies[0])

    def test_both_removed_two_phase_verified(self):
        probe = (
            "P41_MOUNT_SESSION_OK\n"
            f"FX_ST 0 REG {self.fxl.FEATURE_XML_MANAGED_SHA256[self.rels[0]]}\n"
            f"FX_ST 1 REG {self.fxl.FEATURE_XML_MANAGED_SHA256[self.rels[1]]}\n"
        )
        fake = self._fake_pd([
            probe,
            f"P41_MOUNT_SESSION_OK\nFX_RM_OK {self.rels[0]}\nFX_RM_OK {self.rels[1]}\nFX_ALL_REMOVED\n",
        ])
        self.assertEqual(self.fxl.rollback_feature_xmls(fake, object()), "removed")
        self.assertEqual(len(fake.bodies), 2)
        self.assertIn("sha256sum", fake.bodies[1])
        self.assertIn('rm -f "$f"', fake.bodies[1])

    def test_missing_confirm_fails_closed(self):
        probe = f"P41_MOUNT_SESSION_OK\nFX_ST 0 REG {self.fxl.FEATURE_XML_MANAGED_SHA256[self.rels[0]]}\nFX_ST 1 ABSENT\n"
        fake = self._fake_pd([probe, "P41_MOUNT_SESSION_OK\nFX_RM_OK vendor/etc/permissions/zz930-camera-and-touch.xml\n"])
        with self.assertRaises(RuntimeError):
            self.fxl.rollback_feature_xmls(fake, object())

    def test_rollback_all_calls_feature_xml_before_pd_rollback(self):
        import ast
        ra = Path(__file__).resolve().parent / "rollback_all.py"
        src = ra.read_text(encoding="utf-8")
        self.assertIn("fxl.rollback_feature_xmls(pd, t)", src)
        self.assertLess(src.index("fxl.rollback_feature_xmls(pd, t)"), src.index("\n    pd.rollback()"))
        ast.parse(src)



class RollbackPreflightAndCameraCoverageTest(unittest.TestCase):
    def test_camera_known_lists_cover_all_phone_orphans(self):
        for rel in [
            "vendor/etc/vintf/manifest/dandelion-camera.xml",
            "vendor/etc/permissions/android.hardware.camera.xml",
            "vendor/bin/hw/android.hardware.camera.provider@2.4-service_64",
            "vendor/etc/libcamera/ipa/simple/uncalibrated.yaml",
            "vendor/lib64/hw/android.hardware.camera.provider@2.4-impl.so",
        ]:
            self.assertIn(rel, cam.CAMERA_ONLY_REMOVE)
        self.assertNotIn("vendor/lib64/hw", cam.CAMERA_RMDIR_DIRS)
        # Deepest-first order for direct rmdir callers
        counts = [d.count("/") for d in cam.CAMERA_RMDIR_DIRS]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_plan_known_dropins_respects_pre_lists_all_dirs_and_preserved_rels(self):
        pre_lists = {
            "PRE_PERMISSIONS": ["android.hardware.camera.xml"],
            "PRE_VINTF_MANIFEST": ["dandelion-camera.xml"],
            "PRE_LIB64": ["libcamera.so", "libcamera-base.so"],
            "PRE_BIN_HW": ["android.hardware.camera.provider@2.4-service_64"],
            "PRE_INIT": [],
        }
        preserved = {"vendor/lib64/hw/camera.redroid.so", "vendor/etc/libcamera/ipa/simple/gc5035.yaml"}
        removes, _dirs = cam.plan_known_dropins(pre_lists, preserved_rels=preserved,
                                                extra_rels=["vendor/lib/modules-930/gc5035.ko"])
        self.assertNotIn("vendor/etc/permissions/android.hardware.camera.xml", removes)
        self.assertNotIn("vendor/etc/vintf/manifest/dandelion-camera.xml", removes)
        self.assertNotIn("vendor/lib64/libcamera.so", removes)
        self.assertNotIn("vendor/lib64/libcamera-base.so", removes)
        self.assertNotIn("vendor/bin/hw/android.hardware.camera.provider@2.4-service_64", removes)
        self.assertNotIn("vendor/lib64/hw/camera.redroid.so", removes)
        self.assertNotIn("vendor/etc/libcamera/ipa/simple/gc5035.yaml", removes)
        self.assertIn("vendor/lib/modules-930/gc5035.ko", removes)
        self.assertIn("vendor/bin/zz930-gc5035-load.sh", removes)

    def test_pure_preflight_planner_problems(self):
        pre_lists = {
            "PRE_INIT": ["a.rc", pd.SIM_RC_REL.split("/")[-1]],
            "PRE_VINTF_MANIFEST": ["v.xml"],
            "PRE_PERMISSIONS": ["p.xml"],
            "PRE_BIN_HW": [],
            "PRE_LIB64": ["libbase.so"],
        }
        st = {"pre_lists": pre_lists, "prot_shas": {"vendor/bin/prot.sh": "h1"}}
        base_blocks = {
            "PREFCHK_INIT": sorted(pre_lists["PRE_INIT"] + ["zz930-drop.rc"]),
            "PREFCHK_VINTF_MANIFEST": ["v.xml"],
            "PREFCHK_PERMISSIONS": ["p.xml"],
            "PREFCHK_BIN_HW": [],
            "PREFCHK_LIB64": ["libbase.so"],
        }
        new_files = ["vendor/etc/init/zz930-drop.rc"]
        sim_rel = pd.SIM_RC_REL
        sim_bak = pd.SIM_BAK_REL

        ok_probs = pd.plan_rollback_preflight(base_blocks, None, {"vendor/bin/prot.sh": "h1"}, st,
                                              new_files, sim_bak, sim_rel, pd.DIR_LISTS, "simsha")
        self.assertEqual(ok_probs, [])

        dirty = dict(base_blocks)
        dirty["PREFCHK_PERMISSIONS"] = ["p.xml", "user_foreign.xml"]
        probs = pd.plan_rollback_preflight(dirty, None, {"vendor/bin/prot.sh": "h1"}, st,
                                           new_files, sim_bak, sim_rel, pd.DIR_LISTS, "simsha")
        self.assertTrue(any("user_foreign.xml" in p for p in probs), probs)

        p_bak = pd.plan_rollback_preflight(base_blocks, "badsimsha", {"vendor/bin/prot.sh": "h1"}, st,
                                           new_files, sim_bak, sim_rel, pd.DIR_LISTS, "simsha")
        self.assertTrue(p_bak)

        p_prot = pd.plan_rollback_preflight(base_blocks, None, {"vendor/bin/prot.sh": "other"}, st,
                                            new_files, sim_bak, sim_rel, pd.DIR_LISTS, "simsha")
        self.assertTrue(p_prot)

    def test_pd_rollback_preflight_aborts_with_zero_write_scripts_and_no_flash(self):
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fake_root = td / "fake_vendor"
            for key, d in pd.DIR_LISTS:
                (fake_root / d).mkdir(parents=True, exist_ok=True)
            # Put baseline files corresponding to pre_lists (only SIM_RC + a stock neighbor)
            pre_lists = {}
            prot_files = ["vendor/bin/t208-adb.sh"]
            for rel in prot_files:
                fp = fake_root / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(b"protected-bytes")
            base_names = {"android.hardware.gatekeeper@1.0-service.rc", pd.SIM_RC_REL.split("/")[-1]}
            (fake_root / pd.SIM_RC_REL).write_bytes(b"sim-orig")
            (fake_root / pd.SIM_BAK_REL).write_bytes(b"sim-orig")
            for d_key, d in pd.DIR_LISTS:
                files_here = []
                if d == "vendor/etc/init":
                    files_here = sorted(base_names)
                pre_lists[f"PRE_{d_key.upper()}"] = files_here

            prot_shas = {rel: sha((fake_root / rel).read_bytes()) for rel in prot_files}
            st = {"prot_shas": prot_shas, "pre_lists": pre_lists, "lw_mode": "0644", "lw_owner": "0:0"}
            (td / "persist-state.json").write_text(json.dumps(st), encoding="utf-8")
            (td / "lw_orig").write_bytes(b"orig-libwifi-hal")
            lw_sha = sha(b"orig-libwifi-hal")

            def make_blocks(extra_perm=None):
                out = ["P41_MOUNT_SESSION_OK", "PREFLIGHT_READ_DONE"]
                for key, d in pd.DIR_LISTS:
                    k = key.upper()
                    out.append(f"===PREFCHK_{k}_BEGIN===")
                    names = list(pre_lists[f"PRE_{k}"])
                    if d == "vendor/etc/init":
                        names += [rel.split("/")[-1] for rel in pd.ALL_NEW_FILES if rel.startswith(d + "/")]
                        if pd.SIM_BAK_REL not in names:
                            names.append(pd.SIM_BAK_REL.split("/")[-1])
                    if d == "vendor/etc/permissions" and extra_perm:
                        names.append(extra_perm)
                    out.extend(sorted(set(names)))
                    out.append(f"===PREFCHK_{k}_END===")
                out.append(f"PRE_SIM_BAK {sha(b'sim-orig')}")
                for rel in prot_files:
                    out.append(f"PRE_PROT {rel} {prot_shas[rel]}")
                return "\n".join(out)

            flash_calls = []
            fake_r = mock.Mock()
            fake_r.sh.return_value = ""
            fake_r.SIZE = 4
            fake_r.identity.return_value = "u"

            # Case 1: dirty preflight -> must raise BEFORE any write script or flash_boot
            calls1 = []
            def run_rec_dirty(t, script, timeout=60):
                calls1.append(script)
                # Preflight script must be read-only
                body = script.split("R=/tmp/p41mpersist\n", 1)[1].split("\ncd /\nsync\numount", 1)[0]
                for bad_tok in ("rm ", "rmdir", "mv ", "cp ", "dd ", "mount "):
                    self.assertNotIn(bad_tok, body)
                return make_blocks(extra_perm="foreign_orphan.xml")

            with mock.patch.multiple(
                pd,
                STATE_JSON=td / "persist-state.json",
                BACKUP_DIR=td,
                ORIG_LW_SHA=lw_sha,
                ORIG_SIM_SHA=sha(b"sim-orig"),
                PROTECTED_EXISTING=prot_files,
                run_rec_script=run_rec_dirty,
                rec_transport=lambda: "tt",
                rec_precheck=lambda t: None,
                flash_boot=lambda *a, **k: flash_calls.append(a),
                r=fake_r,
            ):
                # BACKUP_DIR / libwifi-hal.so.orig needed -> write there
                (td / "libwifi-hal.so.orig").write_bytes(b"orig-libwifi-hal")
                with self.assertRaises(RuntimeError) as ctx:
                    pd.rollback()
                self.assertIn("ROLLBACK_PREFLIGHT_ABORT_ZERO_P41_WRITES", str(ctx.exception))
            self.assertEqual(len(calls1), 1, "must not execute any write script after dirty preflight")
            self.assertEqual(flash_calls, [], "must not flash boot after dirty preflight")

    def test_precheck_hostapd_and_feature_xml_zero_write_and_rollback_all_order(self):
        import hostapd_layer as hap
        import feature_xml_layer as fxl

        class F:
            def __init__(self, out):
                self.out = out
                self.bodies = []

            def check(self, cond, msg=""):
                if not cond:
                    raise RuntimeError(msg)

            def p41_mount_script(self, b):
                return b

            def run_rec_script(self, t, s, timeout=60):
                self.bodies.append(s)
                return self.out

        # Modified hostapd: precheck must raise ValueError after exactly 1 read-only call
        h_bin = hap.HOSTAPD_BIN_REL
        out_bad = (
            "P41_MOUNT_SESSION_OK\n"
            "HAP_PRE_ST 0 REG " + "f" * 64 + "\n"
            "HAP_PRE_ST 1 ABSENT\nHAP_PRE_ST 2 ABSENT\n"
        )
        fh = F(out_bad)
        with self.assertRaises(ValueError):
            hap.precheck_hostapd_dropins(fh, object())
        self.assertEqual(len(fh.bodies), 1)
        self.assertNotIn("rm -f", fh.bodies[0])

        fx_out_bad = "P41_MOUNT_SESSION_OK\nFX_PRE_ST 0 NONREG\nFX_PRE_ST 1 ABSENT\n"
        ff = F(fx_out_bad)
        with self.assertRaises(ValueError):
            fxl.precheck_feature_xmls(ff, object())
        self.assertEqual(len(ff.bodies), 1)
        self.assertNotIn("rm -f", ff.bodies[0])

        ra = Path(__file__).resolve().parent / "rollback_all.py"
        src = ra.read_text(encoding="utf-8")
        main_src = src[src.index("def main():"):]
        self.assertIn("hap.precheck_hostapd_dropins(pd, t)", main_src)
        self.assertIn("fxl.precheck_feature_xmls(pd, t)", main_src)
        self.assertIn("cam.rollback_camera_layer(pd, t, pre_lists=pre_lists, legacy_state_path=legacy_path)", main_src)
        self.assertLess(main_src.index("hap.precheck_hostapd_dropins(pd, t)"), main_src.index("cam.rollback_camera_layer("))
        self.assertLess(main_src.index("cam.rollback_camera_layer("), main_src.index("pd.rollback()"))

    def test_rollback_camera_layer_legacy_snapshot_does_not_fail_on_stale_pre_lists(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            st_path = Path(td) / "camhal-state.json"
            st_data = {
                "files": ["vendor/lib64/libcamera-base.so", "vendor/etc/init/dandelion-camera.rc",
                          "vendor/etc/vintf/manifest/dandelion-camera.xml", "vendor/etc/permissions/android.hardware.camera.xml"],
                "new_dirs": ["vendor/lib64/libcamera", "vendor/lib64/libcamera/ipa"],
                "pre_lists": {"PRE_INIT": ["zz930-ir.rc", "stale-entry"]},
                "prot_shas": {},
            }
            st_path.write_text(json.dumps(st_data), encoding="utf-8")
            captured = []

            class FakePD:
                def check(self, cond, msg=""):
                    if not cond:
                        raise RuntimeError(msg)

                def p41_mount_script(self, b):
                    return b

                def run_rec_script(self, t, s, timeout=60):
                    captured.append(s)
                    rels = [ln.split('rm -f "$R/', 1)[1].split('"', 1)[0] for ln in s.splitlines() if ln.startswith('rm -f "$R/')]
                    body_out = ["P41_MOUNT_SESSION_OK"] + [f"CAM_KNOWN_RM_OK {r}" for r in rels] + ["CAM_KNOWN_DONE"]
                    return "\n".join(body_out)

            res = cam.rollback_camera_layer(FakePD(), object(), pre_lists={}, legacy_state_path=st_path)
            self.assertTrue(res["legacy_input"])
            self.assertFalse(st_path.exists())
            self.assertTrue(list(Path(td).glob("camhal-state.rolledback*.json")))
            # Body must include snapshot files AND post-snapshot gc5035.ko
            joined = "\n".join(captured)
            self.assertIn('rm -f "$R/vendor/etc/vintf/manifest/dandelion-camera.xml"', joined)
            self.assertIn('rm -f "$R/vendor/lib/modules-930/gc5035.ko"', joined)



if __name__ == "__main__":
    unittest.main(verbosity=2)
