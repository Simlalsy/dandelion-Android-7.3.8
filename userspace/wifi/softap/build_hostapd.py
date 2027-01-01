#!/usr/bin/env python3
"""Cross-compile AOSP Android 13 hostapd (with AIDL IHostapd/default) for arm64 vendor.

Uses AOSP's hostapd_srcs, hostapd_cflags_defaults, hostapd_headers from external/wpa_supplicant_8/hostapd/Android.bp,
adds official AIDL sources (aidl/aidl.cpp + aidl/hostapd.cpp) and -DANDROID_LIB_STUB, and links against
AIDL NDK shared library + vendor/LLNDK shared libs.

Does NOT invoke Soong `m` or `lunch` (never reconfigures AOSP build state and never touches system.img).

Run in an AOSP 13 build WSL environment (python3). All paths are explicit parameters or env vars:
  python3 build_hostapd.py \
      --aosp-root /path/to/aosp \
      --aosp-out /path/to/aosp-out/aosp \
      --ndk-sysroot /path/to/ndk/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33 \
      --wifi-stage /path/to/wifi-stage-dir-containing-inventory.json \
      [--work-dir /tmp/hostapd-work] [--out /tmp/out/hostapd] [--clang-dir /path/to/clang-r450784d]
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import subprocess as sp
import sys
from pathlib import Path

TARGET = "--target=aarch64-linux-android33"


def run(command, cwd, timeout=240):
    p = sp.run([str(c) for c in command], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(
            "CMD failed: " + " ".join(str(c) for c in command[:6]) + "\n" + p.stdout[-2000:] + "\n" + p.stderr[-3500:]
        )
    return p.stdout


class Builder:
    def __init__(self, args):
        self.root = Path(args.aosp_root)
        self.out = Path(args.aosp_out) if args.aosp_out else self.root.parent / "aosp-out" / "aosp"
        self.gen = self.out / "soong" / ".intermediates"
        self.tool = Path(args.clang_dir) if args.clang_dir else self.root / "prebuilts/clang/host/linux-x86/clang-r450784d"
        self.crt = Path(args.ndk_sysroot)
        self.align_stage = Path(args.wifi_stage)
        self.hd = self.root / "external/wpa_supplicant_8/hostapd"
        self.work = Path(args.work_dir) if args.work_dir else (Path(args.out).resolve().parent if args.out else Path.cwd() / "out") / "work"
        self.out_file = Path(args.out) if args.out else Path.cwd() / "out" / "hostapd"

        for p, label in [(self.hd, "hostapd source dir"), (self.tool / "bin" / "clang++", "clang++"),
                         (self.crt / "crtbegin_dynamic.o", "crtbegin_dynamic.o"),
                         (self.crt / "crtend_android.o", "crtend_android.o"),
                         (self.align_stage / "inventory.json", "wifi-stage inventory.json")]:
            if not p.exists():
                raise SystemExit(f"Missing required {label}: {p}")

        self.inv = json.loads((self.align_stage / "inventory.json").read_text(encoding="utf-8"))

    def flags(self, cpp):
        include = [
            "hardware/libhardware_legacy/include", "hardware/libhardware/include", "external/libnl/include",
            "system/logging/liblog/include_vndk", "system/logging/liblog/include", "system/libbase/include",
            "system/core/libcutils/include_outside_system", "system/core/libcutils/include",
            "system/core/libprocessgroup/include", "system/core/libsystem/include",
            "system/core/libutils/include", "external/fmtlib/include",
        ]
        system = [
            self.gen / "bionic/libc/libc/android_vendor.33_arm64_armv8-a_shared/gen/include",
            "bionic/libc/kernel/uapi/asm-arm64", "bionic/libc/kernel/uapi", "bionic/libc/kernel/android/scsi",
            "bionic/libc/kernel/android/uapi",
        ]
        if cpp:
            include.extend(["external/libcxxabi/include", "external/libcxx/include"])
        return [
            TARGET, "-DANDROID", "-D__ANDROID_VNDK__", "-D__ANDROID_VENDOR__", "-DANDROID_STRICT",
            "-D__compiler_offsetof=__builtin_offsetof", "-march=armv8-a", "-fno-strict-aliasing",
            "-fstack-protector-strong", "-ffunction-sections", "-fdata-sections", "-D_FORTIFY_SOURCE=2",
            "-fPIC", "-O2", "-nostdlibinc", "-Wall",
            *(["-std=gnu++17", "-fno-exceptions", "-fno-rtti", "-fvisibility-inlines-hidden", "-nostdinc++"] if cpp else ["-std=gnu11"]),
            *["-I" + str(x) for x in include], *[t for x in system for t in ("-isystem", str(x))],
        ]

    def find_lib(self, name):
        inv = self.inv
        cf = name + ".so" if not name.endswith(".so") else name
        for ns in ("llndk", "vndk"):
            if cf in inv[ns]:
                key = ("system" if ns == "llndk" else "vndk") + "/lib64/" + cf
                p = self.align_stage / key
                assert p.is_file(), f"missing {p}"
                return p
        hits = []
        k = "vendor/lib64/" + cf
        if k in inv["files"]:
            hits.append(self.align_stage / k)
        assert len(hits) == 1, f"library {name} ({cf}) resolved to {hits}"
        p = hits[0]
        assert p.is_file(), f"missing {p}"
        return p

    def compile_objects(self, name, sources, extra):
        objdir = self.work / name
        objdir.mkdir(parents=True, exist_ok=True)
        assert len({(s.parent.name, s.name) for s in sources}) == len(sources), "duplicate object names!"

        def unit(source):
            cpp = source.suffix in (".cpp", ".cc")
            obj = objdir / (source.parent.name + "_" + source.name + ".o")
            cmd = [self.tool / "bin" / ("clang++" if cpp else "clang"), *self.flags(cpp), *extra, "-c", source, "-o", obj]
            run(cmd, self.root)
            return obj

        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(unit, sources))
        print(f"{name}: compiled {len(results)} units", flush=True)
        return results

    def link(self, dest, objects, lib_paths):
        dest.parent.mkdir(parents=True, exist_ok=True)
        builtins = self.tool / "lib64/clang/14.0.6/lib/linux/libclang_rt.builtins-aarch64-android.a"
        cmd = [
            self.tool / "bin/clang++", TARGET, "-fuse-ld=lld", "-nostdlib",
            "-Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1,--as-needed",
            "-pie", "-Wl,--dynamic-linker,/system/bin/linker64",
            self.crt / "crtbegin_dynamic.o", *objects, builtins,
            *[str(p) if isinstance(p, Path) else str(self.find_lib(str(p))) for p in lib_paths],
            *[str(self.find_lib(n)) for n in ["liblog", "libc++", "libc", "libm", "libdl"]],
            self.crt / "crtend_android.o", "-o", dest,
        ]
        run(cmd, self.root)
        print(f"LINKED: {dest} ({dest.stat().st_size} bytes) sha256={hashlib.sha256(dest.read_bytes()).hexdigest()}", flush=True)

    def build(self):
        self.work.mkdir(parents=True, exist_ok=True)
        os.environ["TMPDIR"] = str(self.work)

        bp = (self.hd / "Android.bp").read_text(encoding="utf-8")

        def parse_str_list(pos, key):
            assert pos >= 0, f"missing {key} in Android.bp"
            block = bp[pos:].split(key + ": [\n", 1)[1].split("\n    ],", 1)[0].splitlines()
            out = []
            for ln in block:
                s = ln.strip().rstrip(",")
                if s.startswith('"'):
                    out.append(json.loads(s))
            return out

        files = parse_str_list(bp.find('name: "hostapd_srcs"'), "srcs")
        assert files, "hostapd_srcs empty"
        expanded = []
        for f in files:
            if "*" in f:
                for p in sorted(self.hd.glob(f)):
                    expanded.append(p.name if "/" not in f else str(p.relative_to(self.hd)))
            else:
                expanded.append(f)
        expanded = sorted(set(expanded))
        expanded = [f for f in expanded if f not in ("hostapd_cli.c", "nt_password_hash.c", "sae_pk_gen.c", "hlr_auc_gw.c")]
        assert "main.c" in expanded

        cflags = parse_str_list(bp.find('name: "hostapd_cflags_defaults"'), "cflags")
        assert "-DCONFIG_DRIVER_NL80211" in cflags and "-DCONFIG_CTRL_IFACE_AIDL" in cflags
        inc_dirs = parse_str_list(bp.find('name: "hostapd_headers"'), "export_include_dirs")

        ndk_so = self.gen / ("hardware/interfaces/wifi/hostapd/aidl/android.hardware.wifi.hostapd-V1-ndk/"
                             "android_vendor.33_arm64_armv8-a_shared/android.hardware.wifi.hostapd-V1-ndk.so")
        gen_base = self.gen / "hardware/interfaces/wifi/hostapd/aidl/android.hardware.wifi.hostapd-V1-ndk-source/gen/include"
        if not ndk_so.is_file() or not (gen_base / "aidl/android/hardware/wifi/hostapd/BnHostapd.h").is_file():
            raise SystemExit("Missing Soong-built hostapd AIDL V1-ndk vendor library or headers. Build AOSP vendor modules first.")

        extra = [
            *cflags, '-DVERSION_STR_POSTFIX="-Android13"', "-DANDROID_LIB_STUB",
            "-Wno-unused-private-field", "-Wno-deprecated-declarations",
            *["-I" + str(self.hd / p) for p in inc_dirs], "-I" + str(self.hd), "-I" + str(self.hd / "aidl"),
            "-Iexternal/boringssl/src/include",
            "-Iframeworks/native/libs/binder/ndk/include_ndk", "-Iframeworks/native/libs/binder/ndk/include_cpp",
            "-Iframeworks/native/libs/binder/ndk/include_platform", "-Iframeworks/native/libs/binder/include",
            "-Isystem/security/keystore-engine/include", "-Isystem/security/keystore/include",
            "-I" + str(self.hd / "src/drivers"), "-isystem", str(gen_base),
        ]
        sources = [self.hd / "aidl" / "aidl.cpp", self.hd / "aidl" / "hostapd.cpp"] + [self.hd / f for f in expanded]
        assert len({(s.parent.name, s.name) for s in sources}) == len(sources)
        objects = self.compile_objects("hostapd", sources, extra)

        libs = [
            ndk_so,
            "libbinder_ndk", "libbase", "libutils", "libcutils",
            "libcrypto", "libssl", "libnl", "libkeystore-wifi-hidl",
        ]
        self.link(self.out_file, objects, libs)

        readelf = self.tool / "bin/llvm-readelf"
        if readelf.is_file():
            out = run([readelf, "-d", str(self.out_file)], self.root)
            print("=== DT_NEEDED entries ===")
            for ln in out.splitlines():
                if "NEEDED" in ln or "SONAME" in ln:
                    print(ln.strip())


def main():
    ap = argparse.ArgumentParser(description="Build AOSP 13 hostapd (AIDL) for arm64 vendor")
    ap.add_argument("--aosp-root", default=os.environ.get("AOSP_ROOT", ""))
    ap.add_argument("--aosp-out", default=os.environ.get("AOSP_OUT", ""))
    ap.add_argument("--ndk-sysroot", default=os.environ.get("ANDROID_NDK_33_SYSROOT", os.environ.get("NDK_SYSROOT", "")))
    ap.add_argument("--wifi-stage", default=os.environ.get("DAND_WIFI_STAGE", ""))
    ap.add_argument("--work-dir", default=os.environ.get("DAND_HOSTAPD_WORK", ""))
    ap.add_argument("--out", default=os.environ.get("DAND_HOSTAPD_OUT", ""))
    ap.add_argument("--clang-dir", default=os.environ.get("DAND_CLANG_DIR", ""))
    args = ap.parse_args()
    for attr, env in [("aosp_root", "AOSP_ROOT"), ("ndk_sysroot", "ANDROID_NDK_33_SYSROOT"), ("wifi_stage", "DAND_WIFI_STAGE")]:
        if not getattr(args, attr):
            ap.error(f"--{attr.replace('_', '-')} (or env {env}) is required")
    Builder(args).build()


if __name__ == "__main__":
    main()
