#!/usr/bin/env python3
"""Sandbox tests for install_device.sh using real POSIX sh on a temporary DAND_ROOT (no phone)."""
import os
import shutil
import subprocess as sp
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "install_device.sh"
FILES = HERE / "files"


class FeatureXmlContentTest(unittest.TestCase):
    def test_camera_and_touch_declares_verified_autofocus_never_audio_or_front_af(self):
        root = ET.parse(FILES / "zz930-camera-and-touch.xml").getroot()
        self.assertEqual(root.tag, "permissions")
        feats = [el.attrib["name"] for el in root.findall("feature")]
        self.assertIn("android.hardware.camera.flash", feats)
        self.assertIn("android.hardware.camera.front", feats)
        self.assertIn("android.hardware.camera.autofocus", feats)
        self.assertIn("android.hardware.touchscreen.multitouch.jazzhand", feats)
        self.assertNotIn("android.hardware.camera.front.autofocus", feats)
        for f in feats:
            self.assertNotIn("audio", f)
            self.assertNotIn("microphone", f)

    def test_unavailable_xml_only_removes_unavailable_sensors_no_audio_touch(self):
        raw = (FILES / "zz930-unavailable-sensors.xml").read_bytes()
        self.assertNotIn(b"\r", raw)
        root = ET.fromstring(raw.decode("utf-8"))
        tags = {el.tag for el in root}
        self.assertEqual(tags, {"unavailable-feature"})
        names = [el.attrib["name"] for el in root.findall("unavailable-feature")]
        self.assertEqual(sorted(names), [
            "android.hardware.sensor.accelerometer",
            "android.hardware.sensor.compass",
        ])


class InstallFeaturesSandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="featxml_sbx_"))
        self.root = self.tmp / "root"
        (self.root / "vendor/etc/permissions").mkdir(parents=True)
        self.handheld = self.root / "vendor/etc/permissions/handheld_core_hardware.xml"
        self.handheld_orig = b'<?xml version="1.0"?>\n<permissions>\n<feature name="android.hardware.sensor.accelerometer" />\n</permissions>\n'
        self.handheld.write_bytes(self.handheld_orig)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sh(self, *args):
        env = dict(os.environ, DAND_ROOT=str(self.root))
        return sp.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)

    def test_install_twice_and_rollback_restores_permissions_dir_exactly(self):
        perm_before = {p.name: p.read_bytes() for p in (self.root / "vendor/etc/permissions").iterdir() if p.is_file()}

        r1 = self.run_sh("install")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("INSTALL_FEATURE_XML_OK", r1.stdout)
        self.assertTrue((self.root / "vendor/etc/permissions/zz930-camera-and-touch.xml").is_file())
        self.assertTrue((self.root / "vendor/etc/permissions/zz930-unavailable-sensors.xml").is_file())
        # Existing handheld_core_hardware.xml is NEVER modified
        self.assertEqual(self.handheld.read_bytes(), self.handheld_orig)

        r2 = self.run_sh("install")
        self.assertEqual(r2.returncode, 0, r2.stderr)

        rr = self.run_sh("rollback")
        self.assertEqual(rr.returncode, 0, rr.stderr)
        self.assertIn("ROLLBACK_FEATURE_XML_OK", rr.stdout)
        perm_after = {p.name: p.read_bytes() for p in (self.root / "vendor/etc/permissions").iterdir() if p.is_file()}
        self.assertEqual(perm_before, perm_after)

        # Second rollback must fail cleanly (backup dir renamed)
        rr2 = self.run_sh("rollback")
        self.assertNotEqual(rr2.returncode, 0)
        self.assertIn("NO_BACKUP_MANIFEST", rr2.stderr)

    def test_rollback_without_install_makes_zero_changes(self):
        rr = self.run_sh("rollback")
        self.assertNotEqual(rr.returncode, 0)
        perm_after = {p.name: p.read_bytes() for p in (self.root / "vendor/etc/permissions").iterdir() if p.is_file()}
        self.assertEqual(perm_after, {"handheld_core_hardware.xml": self.handheld_orig})


if __name__ == "__main__":
    unittest.main(verbosity=2)
