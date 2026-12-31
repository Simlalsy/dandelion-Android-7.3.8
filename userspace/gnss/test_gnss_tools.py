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


if __name__ == "__main__":
    unittest.main(verbosity=2)
