#!/usr/bin/env python3
"""Install GPL companion kernel modules (.ko) into device/xiaomi/dandelion/prebuilt/modules/.

Built from the same 7.3.8-userxd+ kernel tree/config (in-tree WMT/WLAN/BT/GPS/AUXADC
modules via `make modules`, plus gc5035.ko via an external M= wrapper). Validates
AArch64 relocatable ELF and exact vermagic before copying.

Usage:
  python3 scripts/prepare_kernel_modules.py --kernel-out /path/to/out \
      --gc5035-ko /path/to/gc5035.ko [--strip]
"""
import argparse
import shutil
import struct
import subprocess
import sys
from pathlib import Path

DT = Path(__file__).resolve().parents[1]
VERMAGIC = b"vermagic=7.3.8-userxd+ SMP preempt mod_unload aarch64"
IN_TREE_MODULES = (
    "wmt_drv.ko",
    "wmt_chrdev_wifi.ko",
    "wlan_drv_gen4m.ko",
    "mtk_btif_drv.ko",
    "btmtk_wmt.ko",
    "gps_drv.ko",
    "mt6357-auxadc.ko",
)
ALL_MODULES = IN_TREE_MODULES + ("gc5035.ko",)


def validate_ko(data: bytes) -> None:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise SystemExit("not an ELF file")
    if data[4] != 2 or data[5] != 1:
        raise SystemExit("not a 64-bit little-endian ELF")
    e_type = struct.unpack_from("<H", data, 16)[0]
    e_machine = struct.unpack_from("<H", data, 18)[0]
    if e_type != 1 or e_machine != 183:
        raise SystemExit(f"expected AArch64 ET_REL module, got e_type={e_type} e_machine={e_machine}")
    if VERMAGIC not in data:
        raise SystemExit("vermagic does not match 7.3.8-userxd+ SMP preempt mod_unload aarch64")


def strip_debug(data: bytes, tmp_dir: Path, name: str) -> bytes:
    for tool in ("llvm-strip-18", "llvm-strip", "aarch64-linux-gnu-strip", "strip"):
        exe = shutil.which(tool)
        if not exe:
            continue
        src = tmp_dir / ("pre_" + name)
        dst = tmp_dir / ("post_" + name)
        src.write_bytes(data)
        r = subprocess.run([exe, "--strip-debug", str(src), "-o", str(dst)], capture_output=True)
        if r.returncode == 0 and dst.is_file():
            out = dst.read_bytes()
            validate_ko(out)
            return out
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel-out", type=Path, required=True)
    ap.add_argument("--gc5035-ko", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, default=DT / "prebuilt" / "modules")
    ap.add_argument("--strip", action="store_true", help="strip debug sections (keeps symtab/modinfo)")
    args = ap.parse_args()

    kout = args.kernel_out.resolve()
    found = {}
    for name in IN_TREE_MODULES:
        hits = sorted(kout.rglob(name))
        if not hits:
            raise SystemExit(f"missing built module {name} under {kout}; build with `make ... modules` first")
        found[name] = hits[0]
    if args.gc5035_ko is not None:
        if not args.gc5035_ko.is_file():
            raise SystemExit(f"missing --gc5035-ko {args.gc5035_ko}")
        found["gc5035.ko"] = args.gc5035_ko.resolve()
    else:
        hits = sorted(kout.rglob("gc5035.ko"))
        if not hits:
            raise SystemExit("missing gc5035.ko; pass --gc5035-ko built via external M= wrapper")
        found["gc5035.ko"] = hits[0]

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    for name in ALL_MODULES:
        src = found[name]
        data = src.read_bytes()
        validate_ko(data)
        if args.strip:
            import tempfile
            with tempfile.TemporaryDirectory(prefix="ko_strip_") as td:
                data = strip_debug(data, Path(td), name)
        dest = out_dir / name
        if not dest.is_file() or dest.read_bytes() != data:
            dest.write_bytes(data)
        total += len(data)
    print(f"KERNEL_MODULES_PREPARED_OK count={len(ALL_MODULES)} bytes={total} out={out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
