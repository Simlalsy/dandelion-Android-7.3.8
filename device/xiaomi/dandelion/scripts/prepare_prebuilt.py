#!/usr/bin/env python3
"""Populate device/xiaomi/dandelion/prebuilt from a dandelion 7.3.8 kernel repo/out dir.

Produces (deterministic, never writes outside the device tree):
  prebuilt/kernel/Image.gz   - gzip.compress(kernel Image, level=9, mtime=0) (exact gzip -n -9 payload)
  prebuilt/dtb/board.dtb     - canonical FDT bytes embedded in bringup_fdt_blob.h (matches .dts via sync_fdt.py)
  configs/kernel/dandelion-7.3.8.config - copy of kernel .config

Usage:
  python3 scripts/prepare_prebuilt.py --kernel-out /path/to/kernel/out --kernel-src /path/to/kernel/src
"""
import argparse
import gzip
import hashlib
import re
from pathlib import Path

DT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel-out", type=Path, required=True)
    ap.add_argument("--kernel-src", type=Path, required=True)
    args = ap.parse_args()

    img_path = args.kernel_out / "arch/arm64/boot/Image"
    img = img_path.read_bytes()
    assert img[56:60] == b"ARMd", "kernel Image is not an ARM64 Image"
    hdr_txt = (args.kernel_src / "drivers/misc/bringup_fdt_blob.h").read_text(encoding="utf-8")
    arr = hdr_txt[hdr_txt.index("{"):hdr_txt.rindex("}")]
    dtb = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-f]{2})", arr))
    assert dtb[:4] == b"\xd0\x0d\xfe\xed" and dtb in img, "embedded board FDT missing from Image"
    cfg = (args.kernel_out / ".config").read_bytes()
    assert b"CONFIG_LOCKDEP=y" in cfg and b'CONFIG_LOCALVERSION="-userxd"' in cfg

    kg = gzip.compress(img, compresslevel=9, mtime=0)
    assert kg[:2] == b"\x1f\x8b"

    (DT / "prebuilt/kernel").mkdir(parents=True, exist_ok=True)
    (DT / "prebuilt/dtb").mkdir(parents=True, exist_ok=True)
    (DT / "configs/kernel").mkdir(parents=True, exist_ok=True)
    (DT / "prebuilt/kernel/Image.gz").write_bytes(kg)
    (DT / "prebuilt/dtb/board.dtb").write_bytes(dtb)
    (DT / "configs/kernel/dandelion-7.3.8.config").write_bytes(cfg)

    print(f"Image.gz bytes={len(kg)} sha256={hashlib.sha256(kg).hexdigest()}")
    print(f"board.dtb bytes={len(dtb)} sha256={hashlib.sha256(dtb).hexdigest()}")
    print(f".config sha256={hashlib.sha256(cfg).hexdigest()}")


if __name__ == "__main__":
    main()
