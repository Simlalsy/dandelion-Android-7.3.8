#!/usr/bin/env python3
"""Build zz930-thermal-service (HIDL thermal@2.0/@1.0 HAL) against AOSP 13 VNDK 33.

Requirements (host):
  * Linux with python3 and access to an AOSP 13 source tree + Soong out dir
    (validated on AOSP android-13.0.0_r84 with VNDK 33).
  * clang-r450784d prebuilt inside AOSP prebuilts (default; override via --clang).
  * Android NDK sysroot crtbegin_dynamic.o / crtend_android.o (or pass --crt-dir).
  * Device's own shared libraries to link against (9 files listed in LINK_LIB_NAMES).
    Pass --link-libs-dir with those .so files, or --pull-from-device <serial> to fetch
    them read-only from a connected device with `adb exec-out cat` (SHA-256 checked).

Produces <work-dir>/zz930-thermal-service with deterministic SHA-256 across build dirs
(-ffile-prefix-map). Verified output for the reference build:
  size=68768 sha256=5eb6bfee404fd55c71c256ccc7811c28dc461b3a7468960dbd047b755c8fe46a
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp

LINK_LIB_SOURCES = [
    "/vendor/lib64/android.hardware.thermal@2.0.so",
    "/vendor/lib64/android.hardware.thermal@1.0.so",
    "/system/apex/com.android.vndk.current/lib64/libhidlbase.so",
    "/system/apex/com.android.vndk.current/lib64/libutils.so",
    "/system/apex/com.android.vndk.current/lib64/libbase.so",
    "/system/apex/com.android.vndk.current/lib64/libc++.so",
    "/apex/com.android.runtime/lib64/bionic/libc.so",
    "/apex/com.android.runtime/lib64/bionic/libm.so",
    "/apex/com.android.runtime/lib64/bionic/libdl.so",
]
LINK_LIB_NAMES = [s.rsplit("/", 1)[1] for s in LINK_LIB_SOURCES]


def pull_link_libs(serial, dest):
    dest.mkdir(parents=True, exist_ok=True)
    adb = ["adb"] + (["-s", serial] if serial and serial != "auto" else [])
    for src in LINK_LIB_SOURCES:
        r = sp.run(adb + ["exec-out", "cat", src], capture_output=True, check=True, timeout=60)
        data = r.stdout
        assert data[:4] == b"\x7fELF", f"{src} is not ELF"
        name = src.rsplit("/", 1)[1]
        local_sha = hashlib.sha256(data).hexdigest()
        chk = sp.run(adb + ["shell", "-T", "sha256sum", src], capture_output=True, text=True,
                     check=True, timeout=30).stdout.split()[0]
        assert local_sha == chk, f"sha mismatch on {src}"
        (dest / name).write_bytes(data)
        print(f"PULLED {name} size={len(data)} sha={local_sha[:16]}", flush=True)


def build(work, link_libs_dir, aosp_root, aosp_out, clang_name, crt_dir):
    root = Path(aosp_root)
    out = Path(aosp_out)
    work = Path(work)
    gen_soong = out / "soong/.intermediates"
    tool = root / "prebuilts/clang/host/linux-x86" / clang_name
    crt = Path(crt_dir)
    here = Path(__file__).resolve().parent

    work.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(work)
    gen = work / "gen"
    if gen.exists():
        shutil.rmtree(gen)
    gen.mkdir(parents=True)
    hg = out / "host/linux-x86/bin/hidl-gen"
    sp.run([
        str(hg), "-o", str(gen), "-Lc++-headers",
        "-r", f"android.hardware:{root}/hardware/interfaces",
        "-r", f"android.hidl:{root}/system/libhidl/transport",
        "android.hardware.thermal@2.0",
    ], cwd=root, check=True, timeout=60)
    assert (gen / "android/hardware/thermal/2.0/IThermal.h").is_file()

    includes = [work, gen, here, "system/libhidl/base/include", "system/libhidl/transport/include",
                "system/libhidl/libhidlmemory/include", "system/libfmq/base", "system/libfmq/include",
                "system/libhwbinder/include", "system/libbase/include", "external/fmtlib/include",
                "system/core/libutils/include", "system/unwinding/libbacktrace/include",
                "system/core/libcutils/include_outside_system", "system/logging/liblog/include_vndk",
                "system/core/libprocessgroup/include", "system/core/libsystem/include",
                "system/core/libcutils/include", "external/libcxxabi/include", "external/libcxx/include"]
    system = [gen_soong / "bionic/libc/libc/android_vendor.33_arm64_armv8-a_shared/gen/include",
              "bionic/libc/kernel/uapi/asm-arm64", "bionic/libc/kernel/uapi",
              "bionic/libc/kernel/android/scsi", "bionic/libc/kernel/android/uapi",
              gen_soong / "hardware/interfaces/thermal/1.0/android.hardware.thermal@1.0_genc++_headers/gen"]
    for ns, base, versions in [
        ("hidl.base", "system/libhidl/transport/base", ("1.0",)),
        ("hidl.manager", "system/libhidl/transport/manager", ("1.0", "1.1", "1.2")),
    ]:
        for v in versions:
            system.append(gen_soong / base / v / f"android.{ns}@{v}_genc++_headers/gen")

    target = "--target=aarch64-linux-android33"
    args = [str(tool / "bin/clang++"), target, "-std=gnu++17", "-march=armv8-a", "-fno-exceptions", "-fno-rtti",
            "-D__ANDROID_VNDK__", "-D__ANDROID_VENDOR__", "-DANDROID", "-DANDROID_STRICT",
            "-D__compiler_offsetof=__builtin_offsetof", "-fno-strict-aliasing", "-fstack-protector-strong",
            "-fvisibility-inlines-hidden", "-D_FORTIFY_SOURCE=2", "-fPIE", "-ffunction-sections",
            "-fdata-sections", "-O2", "-nostdlibinc", "-nostdinc++", "-Wall", "-Wno-deprecated-declarations",
            "-Wno-inconsistent-missing-override", "-ffile-prefix-map=" + str(work) + "=."]
    args += ["-I" + str(p) for p in includes]
    args += [t for p in system for t in ("-isystem", str(p))]

    obj = work / "zz930_thermal_hal.o"
    sp.run(args + ["-c", str(here / "zz930_thermal_hal.cpp"), "-o", str(obj)], cwd=root, check=True, timeout=60)

    lib_dir = work / "lib"
    lib_dir.mkdir(exist_ok=True)
    for n in LINK_LIB_NAMES:
        src = Path(link_libs_dir) / n
        assert src.is_file(), f"missing link lib {src}"
        shutil.copyfile(src, lib_dir / n)

    rt = tool / "lib64/clang/14.0.6/lib/linux/libclang_rt.builtins-aarch64-android.a"
    out_bin = work / "zz930-thermal-service"
    sp.run([
        str(tool / "bin/clang++"), target, "-fuse-ld=lld", "-nostdlib", "-pie",
        "-Wl,--dynamic-linker,/system/bin/linker64",
        "-Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1",
        str(crt / "crtbegin_dynamic.o"), str(obj), str(rt),
        *[str(lib_dir / n) for n in LINK_LIB_NAMES],
        str(crt / "crtend_android.o"), "-o", str(out_bin),
    ], check=True, timeout=40)
    sp.run([str(tool / "bin/llvm-strip"), "--strip-unneeded", str(out_bin)], check=True, timeout=10)
    elf = sp.check_output([str(tool / "bin/llvm-readelf"), "-hd", str(out_bin)], text=True)
    assert "AArch64" in elf and "RUNPATH" not in elf and "TEXTREL" not in elf
    needed = re.findall(r"Shared library: \[([^\]]+)\]", elf)
    data = out_bin.read_bytes()
    info = {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "needed": needed,
        "path": str(out_bin),
    }
    print("THERMAL_BUILD_OK", json.dumps(info), flush=True)
    (work / "built.json").write_text(json.dumps(info, indent=2) + "\n")
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--link-libs-dir", default=None)
    ap.add_argument("--pull-from-device", default=None,
                    help="ADB serial (or 'auto' for sole device) to pull the 9 link .so files from read-only")
    ap.add_argument("--aosp-root", default="/home/builder/aosp")
    ap.add_argument("--aosp-out", default="/home/builder/aosp-out/aosp")
    ap.add_argument("--clang", default="clang-r450784d")
    ap.add_argument("--crt-dir", default="/mnt/f/9a/work/ndk/android-ndk-r29/toolchains/llvm/prebuilt/windows-x86_64/sysroot/usr/lib/aarch64-linux-android/33")
    args = ap.parse_args()
    link_dir = args.link_libs_dir or str(Path(args.work_dir) / "link-libs")
    if args.pull_from_device:
        pull_link_libs(args.pull_from_device, Path(link_dir))
    assert Path(link_dir).is_dir(), "provide --link-libs-dir or --pull-from-device"
    build(args.work_dir, link_dir, args.aosp_root, args.aosp_out, args.clang, args.crt_dir)


if __name__ == "__main__":
    main()
