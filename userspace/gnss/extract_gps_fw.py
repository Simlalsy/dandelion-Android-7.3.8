#!/usr/bin/env python3
"""Extract the MT6765 GPS-core firmware payload from the user's OWN vendor libmnl.so.

No proprietary firmware is stored in this repository. This is a b43-fwcutter-style
extractor: bring your own legally obtained device file (MIUI vendor partition
libmnl.so) and the utility cuts the embedded GPS core record out of it locally.

Record location in libmnl.so (verified against the dandelion MIUI vendor image):
  offset 0x1d7b34, total length 0xf992 (63,890) bytes
  SHA-256 of the whole 63,890-byte record:
      8e2eb1c2e65c3321ffc133bf7ef619a8c2c82926b1e183dc432a573dd6758165
  first 8 bytes: c57c008004807b00
  trailing tag: MT6765_DSP_0015_0148

The output is the pure 63,882-byte payload (8-byte header removed), SHA-256:
      065aca38ea66c88b179525844a5ff121e36234284caaa50f62dcb1ce81ff3523

Validation happens completely in memory before any output path is touched; a
mismatch exits non-zero and never writes or overwrites --out.

Usage:
  python extract_gps_fw.py --libmnl <local libmnl.so> --out gps_fw_payload.bin
(--libmnl may instead come from env DAND_LIBMNL.)
"""
import argparse
import hashlib
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORD_OFFSET = 0x1D7B34
RECORD_LEN = 0xF992
RECORD_SHA256 = "8e2eb1c2e65c3321ffc133bf7ef619a8c2c82926b1e183dc432a573dd6758165"
PAYLOAD_LEN = 63882
PAYLOAD_SHA256 = "065aca38ea66c88b179525844a5ff121e36234284caaa50f62dcb1ce81ff3523"
HEADER = bytes.fromhex("c57c008004807b00")
TAIL_TAG = b"MT6765_DSP_0015_0148"
TAIL_BYTES = TAIL_TAG + b"\x00"


class ExtractError(RuntimeError):
    pass


def extract_payload(libmnl_path):
    """Validate and return (record_sha256, payload_bytes). Raises ExtractError on any mismatch."""
    p = Path(libmnl_path)
    if not p.is_file():
        raise ExtractError(f"libmnl.so not found: {p}")
    size = p.stat().st_size
    need = RECORD_OFFSET + RECORD_LEN
    if size < need:
        raise ExtractError(f"input too small: {size} bytes, need at least {need} (0x{need:x})")
    with p.open("rb") as f:
        f.seek(RECORD_OFFSET)
        record = f.read(RECORD_LEN)
    if len(record) != RECORD_LEN:
        raise ExtractError(f"short read at 0x{RECORD_OFFSET:x}: got {len(record)} bytes, expected {RECORD_LEN}")
    got_sha = hashlib.sha256(record).hexdigest()
    if got_sha != RECORD_SHA256:
        raise ExtractError(f"record SHA-256 mismatch at offset 0x{RECORD_OFFSET:x}: got {got_sha}, expected {RECORD_SHA256}; refusing to write output")
    if record[:len(HEADER)] != HEADER:
        raise ExtractError(f"record header mismatch: got {record[:8].hex()}, expected {HEADER.hex()}")
    if record[-len(TAIL_BYTES):] != TAIL_BYTES:
        shown = record[-96:].decode("ascii", "replace").replace("\x00", ".")
        raise ExtractError(f"trailing {TAIL_TAG.decode()} tag not found at record end (tail ascii={shown!r})")
    payload = record[len(HEADER):]
    if len(payload) != PAYLOAD_LEN:
        raise ExtractError(f"payload size {len(payload)} != {PAYLOAD_LEN}")
    payload_sha = hashlib.sha256(payload).hexdigest()
    if payload_sha != PAYLOAD_SHA256:
        raise ExtractError(f"payload SHA-256 mismatch: got {payload_sha}, expected {PAYLOAD_SHA256}")
    return got_sha, payload


def write_atomic(out_path, payload):
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=out.name + ".", suffix=".tmp", dir=str(out.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, out)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description="Extract + SHA-256 verify the MT6765 GPS firmware payload from a user-supplied vendor libmnl.so (no firmware is bundled).")
    ap.add_argument("--libmnl", default=os.environ.get("DAND_LIBMNL"), help="Path to your own extracted vendor libmnl.so (default env DAND_LIBMNL)")
    ap.add_argument("--out", required=True, help="Output path for the 63,882-byte pure payload (written only after all checks pass)")
    args = ap.parse_args(argv)
    if not args.libmnl:
        ap.error("--libmnl is required (or set DAND_LIBMNL)")
    try:
        record_sha, payload = extract_payload(args.libmnl)
    except ExtractError as e:
        print(f"extract_gps_fw: ERROR: {e}", file=sys.stderr)
        return 2
    write_atomic(args.out, payload)
    payload_sha = hashlib.sha256(payload).hexdigest()
    print(f"record_sha256={record_sha} (verified)")
    print(f"record_offset=0x{RECORD_OFFSET:x} record_len={RECORD_LEN}")
    print(f"header={HEADER.hex()} tail_tag={TAIL_TAG.decode()}")
    print(f"payload_len={len(payload)} payload_sha256={payload_sha}")
    print(f"written={Path(args.out).resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
