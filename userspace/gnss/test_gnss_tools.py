#!/usr/bin/env python3
"""Offline self-tests for the GNSS PC tools (no phone, no network, no bundled firmware).

Run:  python test_gnss_tools.py
Optional local-only real-data check (never required for the public repo):
  set DAND_TEST_LIBMNL=<your extracted vendor libmnl.so>
All temporary files are created inside this directory and removed automatically.
"""
import contextlib
import hashlib
import io
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import extract_gps_fw as xfw  # noqa: E402
import gnss_live_feed as glf  # noqa: E402


class ExtractToolTest(unittest.TestCase):
    def test_help_works(self):
        p = subprocess.run([sys.executable, str(HERE / "extract_gps_fw.py"), "--help"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--libmnl", p.stdout)
        self.assertIn("--out", p.stdout)

    def test_fake_random_input_is_rejected_and_output_untouched(self):
        rng = random.Random(930)
        fake = rng.randbytes(xfw.RECORD_OFFSET + xfw.RECORD_LEN)  # guaranteed wrong SHA-256
        with tempfile.TemporaryDirectory(dir=str(HERE), prefix="_selftest_gnss_") as td:
            lib = Path(td) / "fake_libmnl.so"
            lib.write_bytes(fake)
            out = Path(td) / "should_not_exist.bin"
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(io.StringIO()):
                rc = xfw.main(["--libmnl", str(lib), "--out", str(out)])
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists(), "extractor wrote output despite hash mismatch")
            self.assertIn("SHA-256 mismatch", buf.getvalue())
            out2 = Path(td) / "existing.bin"
            out2.write_bytes(b"sentinel-do-not-overwrite")
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                rc2 = xfw.main(["--libmnl", str(lib), "--out", str(out2)])
            self.assertEqual(rc2, 2)
            self.assertEqual(out2.read_bytes(), b"sentinel-do-not-overwrite")
            small = Path(td) / "small.so"
            small.write_bytes(b"\x00" * 4096)
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                rc3 = xfw.main(["--libmnl", str(small), "--out", str(out)])
            self.assertEqual(rc3, 2)
            self.assertFalse(out.exists())

    @unittest.skipUnless(os.environ.get("DAND_TEST_LIBMNL") and Path(os.environ["DAND_TEST_LIBMNL"]).is_file(), "local libmnl.so not provided")
    def test_real_libmnl_extracts_verified_payload(self):
        with tempfile.TemporaryDirectory(dir=str(HERE), prefix="_selftest_gnss_") as td:
            out = Path(td) / "gps_fw_payload.bin"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = xfw.main(["--libmnl", os.environ["DAND_TEST_LIBMNL"], "--out", str(out)])
            self.assertEqual(rc, 0)
            payload = out.read_bytes()
            self.assertEqual(len(payload), 63882)
            self.assertEqual(hashlib.sha256(payload).hexdigest(), xfw.PAYLOAD_SHA256)
            self.assertEqual(glf.load_fw_payload(out), payload)
            self.assertEqual(glf.plan_fw(payload), glf.EXPECTED_FRAGS)
            self.assertEqual(sum(glf.plan_fw(payload)), 63882)
            bad = bytearray(payload)
            bad[0] ^= 0xFF
            badp = Path(td) / "tampered.bin"
            badp.write_bytes(bytes(bad))
            with self.assertRaises(SystemExit):
                glf.load_fw_payload(badp)


class GnssToolSafetyTest(unittest.TestCase):
    def test_new_tool_help_and_brdc_name(self):
        import datetime
        import gnss_live_gnss_only as gno
        self.assertEqual(gno.brdc_name_for_date(datetime.date(2027, 1, 1)), "BRDC00WRD_S_20270010000_01D_MN.rnx.gz")
        self.assertEqual(gno.brdc_name_for_date(datetime.date(2026, 12, 31)), "BRDC00WRD_S_20263650000_01D_MN.rnx.gz")
        p = subprocess.run([sys.executable, str(HERE / "gnss_live_gnss_only.py"), "--help"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--fw-bin", p.stdout)
        self.assertIn("--headless-sleep", p.stdout)

    def test_redact_location_text_strips_coordinates(self):
        import gnss_live_gnss_only as gno
        s1 = "last location=Location[gps 12.3456,98.7654 hAcc=35.0]"
        s2 = "lat=12.3456, lon=98.7654"
        r1 = gno.redact_location_text(s1)
        r2 = gno.redact_location_text(s2)
        self.assertNotIn("12.3456", r1)
        self.assertNotIn("98.7654", r1)
        self.assertNotIn("12.3456", r2)
        self.assertNotIn("98.7654", r2)

    def test_gnss_tools_never_mock_location_or_restart_camera(self):
        import re
        for fname in ("gnss_live_gnss_only.py", "gnss_live_agps_feed.py", "gnss_live_feed.py"):
            src = (HERE / fname).read_text(encoding="utf-8")
            self.assertNotIn("set-test-provider-location", src, fname)
            self.assertNotIn("mock_location", src, fname)
            self.assertNotIn("Restored LiveView camera preview", src, fname)
            # EVERY `am start` command string must pass --ez gnss_test true (never opens camera path)
            matches = re.findall(r'am start[^"\'\n]*', src)
            for m in matches:
                self.assertIn("--ez gnss_test true", m, f"{fname} has camera-starting am start: {m}")

    def test_cleanup_calls_sleep_and_force_stop(self):
        for fname in ("gnss_live_gnss_only.py", "gnss_live_agps_feed.py"):
            src = (HERE / fname).read_text(encoding="utf-8")
            idx = src.rfind("    finally:")
            self.assertGreater(idx, 0, fname)
            tail = src[idx:]
            self.assertIn("am force-stop", tail, fname)
            self.assertIn("KEYCODE_SLEEP", tail, fname)
            self.assertNotIn("am start", tail, f"{fname} must not launch any activity after cleanup")


if __name__ == "__main__":
    unittest.main(verbosity=2)
