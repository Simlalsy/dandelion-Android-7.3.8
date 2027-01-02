#!/usr/bin/env python3
"""Install cleanly-built OSS libcamera libraries into device tree prebuilt/libcamera.

Expected input directory (--lib-dir) produced by a clean build of userspace/hal/camera:
  camera.redroid.so  (or camera.libcamera.so with --map-hal-name)
  libcamera.so
  libcamera-base.so
  ipa_soft_simple.so (or ipa/ipa_soft_simple.so)

And --vintf-xml pointing to userspace/hal/camera/dandelion-camera.xml (HIDL camera.provider@2.4 XML).
"""
import argparse
import hashlib
import shutil
import struct
from pathlib import Path

DT = Path(__file__).resolve().parents[1]


def check_aarch64_dso(p: Path) -> bytes:
    b = p.read_bytes()
    if len(b) < 64 or b[:4] != b"\x7fELF":
        raise SystemExit(f"Not ELF: {p}")
    if b[4] != 2 or b[5] != 1:
        raise SystemExit(f"Not ELF64 little-endian: {p}")
    e_type, e_machine = struct.unpack_from("<HH", b, 16)
    if e_type != 3 or e_machine != 183:
        raise SystemExit(f"Not an AArch64 shared library (ET_DYN=3, EM_AARCH64=183), got e_type={e_type} e_machine={e_machine}: {p}")
    return b


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib-dir", type=Path, required=True)
    ap.add_argument("--ipa", type=Path, help="Path to ipa_soft_simple.so if not inside --lib-dir")
    ap.add_argument("--vintf-xml", type=Path, default=None,
                    help="Default: <repo>/userspace/hal/camera/etc/vintf/reference-camera-provider-2.4.xml")
    args = ap.parse_args()
    vxml = args.vintf_xml
    if vxml is None:
        for cand in [
            DT.parents[2] / "userspace/hal/camera/etc/vintf/reference-camera-provider-2.4.xml",
            DT.parents[3] / "userspace/hal/camera/etc/vintf/reference-camera-provider-2.4.xml" if len(DT.parents) > 3 else DT,
        ]:
            if cand.is_file():
                vxml = cand
                break
    if vxml is None:
        raise SystemExit("Pass --vintf-xml explicitly (cannot auto-find reference-camera-provider-2.4.xml)")

    lib_dir = args.lib_dir
    hal = lib_dir / "camera.redroid.so"
    if not hal.is_file():
        alt = lib_dir / "camera.libcamera.so"
        if alt.is_file():
            hal = alt
    required = {
        "camera.redroid.so": hal,
        "libcamera.so": lib_dir / "libcamera.so",
        "libcamera-base.so": lib_dir / "libcamera-base.so",
    }
    ipa = args.ipa or (lib_dir / "ipa/ipa_soft_simple.so" if (lib_dir / "ipa/ipa_soft_simple.so").is_file() else lib_dir / "ipa_soft_simple.so")
    dest = DT / "prebuilt/libcamera"
    (dest / "ipa").mkdir(parents=True, exist_ok=True)
    for name, p in required.items():
        if not p.is_file():
            raise SystemExit(f"Missing {p}")
        b = check_aarch64_dso(p)
        (dest / name).write_bytes(b)
        print(f"{name} size={len(b)} sha256={hashlib.sha256(b).hexdigest()}")
    if not ipa.is_file():
        raise SystemExit(f"Missing ipa_soft_simple.so ({ipa})")
    b = check_aarch64_dso(ipa)
    (dest / "ipa/ipa_soft_simple.so").write_bytes(b)
    print(f"ipa_soft_simple.so size={len(b)} sha256={hashlib.sha256(b).hexdigest()}")

    vx = vxml.read_bytes()
    assert b"camera.provider" in vx
    (dest / "dandelion-camera.xml").write_bytes(vx)
    print("libcamera prebuilt staged OK (run device.mk include to package).")


if __name__ == "__main__":
    main()
