#!/usr/bin/env python3
"""Verify custom ROM vendor build outputs: native HAL binaries, rc validity and VINTF merge.

Usage (after m vendorimage):
  python3 device/xiaomi/dandelion/scripts/verify_vendor_artifacts.py \
      --product-out /path/to/out/target/product/dandelion \
      --host-out /path/to/out/host/linux-x86
"""
import argparse
import collections
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REQUIRED_VENDOR_FILES = [
    "bin/hw/wpa_supplicant",
    "bin/hw/hostapd",
    "bin/hw/android.hardware.wifi@1.0-service-dandelion",
    "bin/hw/android.hardware.bluetooth@1.1-service-dandelion",
    "bin/hw/android.hardware.camera.provider@2.4-service_64",
    "bin/zz930-power-service",
    "bin/zz930-lights-service",
    "bin/zz930-gnss-service",
    "bin/zz930-vibrator-service",
    "bin/zz930-thermal-service",
    "lib64/libwifi-hal-dandelion.so",
    "lib64/libwifi-hal-dandelion-ctrl.so",
    "lib64/hw/android.hardware.camera.provider@2.4-impl.so",
    "etc/wifi/wpa_supplicant.conf",
    "etc/wifi/vendor_hals/libwifi-hal-dandelion.xml",
    "etc/bluetooth/dandelion.bdaddr",
    "etc/libcamera/configuration.yaml",
    "etc/fstab.mt6765",
    "etc/init/hw/init.mt6765.rc",
    "etc/init/dandelion-730.rc",
    "etc/dandelion/load-modules.sh",
    "etc/dandelion/hal-prep.sh",
]

EXPECTED_MODULES = [
    "wmt_drv.ko",
    "wmt_chrdev_wifi.ko",
    "wlan_drv_gen4m.ko",
    "mtk_btif_drv.ko",
    "btmtk_wmt.ko",
    "gps_drv.ko",
    "mt6357-auxadc.ko",
    "gc5035.ko",
]
VERMAGIC = b"vermagic=7.3.8-userxd+ SMP preempt mod_unload aarch64"


def is_aarch64_elf(p: Path) -> bool:
    data = p.read_bytes()[:64]
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        return False
    return struct.unpack_from("<H", data, 18)[0] == 183  # EM_AARCH64


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product-out", type=Path, required=True)
    ap.add_argument("--host-out", type=Path, default=None)
    args = ap.parse_args()

    prod = args.product_out.resolve()
    vendor = prod / "vendor"
    errors = []

    for rel in REQUIRED_VENDOR_FILES:
        p = vendor / rel
        if not p.is_file():
            errors.append(f"missing {vendor / rel}")

    # Check ELF binaries among expected paths that should be native code
    for rel in REQUIRED_VENDOR_FILES:
        if rel.startswith("bin/") or rel.endswith(".so"):
            p = vendor / rel
            if p.is_file() and not is_aarch64_elf(p):
                errors.append(f"not a 64-bit AArch64 ELF: {rel}")

    # GPL companion kernel modules installed from prebuilt/modules
    for name in EXPECTED_MODULES:
        mp = vendor / "lib/modules" / name
        if not mp.is_file():
            errors.append(f"missing kernel module: lib/modules/{name}")
            continue
        data = mp.read_bytes()
        if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
            errors.append(f"not a 64-bit little-endian ELF module: {name}")
            continue
        e_type = struct.unpack_from("<H", data, 16)[0]
        e_machine = struct.unpack_from("<H", data, 18)[0]
        if e_type != 1 or e_machine != 183:
            errors.append(f"not an AArch64 ET_REL kernel module: {name} (type={e_type}, machine={e_machine})")
        if VERMAGIC not in data:
            errors.append(f"missing expected vermagic in kernel module: {name}")
    # If libcamera prebuilt HAL module is staged, the full bundle must be present and AArch64 ELF
    cam_mod = vendor / "lib64/hw/camera.libcamera.so"
    if cam_mod.is_file() or (vendor / "lib64/libcamera.so").is_file():
        for rel in (
            "lib64/hw/camera.libcamera.so",
            "lib64/libcamera.so",
            "lib64/libcamera-base.so",
            "lib64/libcamera/ipa/ipa_soft_simple.so",
        ):
            cp = vendor / rel
            if not cp.is_file():
                errors.append(f"libcamera bundle incomplete, missing {rel}")
            elif not is_aarch64_elf(cp):
                errors.append(f"libcamera bundle entry is not a 64-bit AArch64 ELF: {rel}")

    mac = vendor / "etc/bluetooth/dandelion.bdaddr"
    if mac.is_file() and len(mac.read_bytes()) != 17:
        errors.append(f"etc/bluetooth/dandelion.bdaddr must be 17 bytes, got {len(mac.read_bytes())}")

    # Inspect all vendor init rc scripts
    rc_files = sorted((vendor / "etc/init").glob("*.rc")) if (vendor / "etc/init").is_dir() else []
    hw_rc_files = sorted((vendor / "etc/init/hw").glob("*.rc")) if (vendor / "etc/init/hw").is_dir() else []
    if not rc_files:
        errors.append("no /vendor/etc/init/*.rc files found")

    svc_names = collections.Counter()
    for rc in rc_files + hw_rc_files:
        for line in rc.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("service ") and not s.startswith("#"):
                parts = s.split()
                if len(parts) < 3:
                    errors.append(f"malformed service line in {rc.name}: {s}")
                    continue
                svc_names[parts[1]] += 1
                exe = parts[2]
                if exe.startswith("/vendor/") and not (prod / exe.lstrip("/")).is_file():
                    errors.append(f"service {parts[1]} executable missing: {exe} (in {rc.name})")
    for name, cnt in sorted(svc_names.items()):
        if cnt > 1:
            errors.append(f"duplicate service name '{name}' declared {cnt} times in /vendor/etc/init")

    # host_init_verifier multi-script mode
    host_out = args.host_out.resolve() if args.host_out else prod.parents[2] / "host/linux-x86"
    hv = host_out / "bin/host_init_verifier"
    if not hv.is_file():
        candidates = list((prod.parents[2]).rglob("host_init_verifier"))
        hv = candidates[0] if candidates else hv
    if hv.is_file():
        cmd = [str(hv)]
        for part in ("system", "system_ext", "product", "vendor", "odm"):
            d = prod / part
            if d.is_dir():
                cmd.append(f"--out_{part}={d}")
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            errors.append(f"host_init_verifier failed rc={r.returncode}: {r.stdout}\n{r.stderr}")

    # VINTF assembled manifest + fragments union (deduplicated entries are expected when fragments merge)
    vdir = vendor / "etc/vintf"
    vfiles = []
    if (vdir / "manifest.xml").is_file():
        vfiles.append(vdir / "manifest.xml")
    if (vdir / "manifest").is_dir():
        vfiles.extend(sorted((vdir / "manifest").glob("*.xml")))
    hal_fq = set()
    for vf in vfiles:
        root = ET.parse(vf).getroot()
        for h in root.findall("hal"):
            name_el = h.find("name")
            if name_el is None:
                continue
            name = name_el.text or ""
            fmt = h.get("format", "hidl")
            fq_list = []
            for fq in h.findall("fqname"):
                if fq.text:
                    fq_list.append(fq.text.strip())
            for itf in h.findall("interface"):
                iname = itf.find("name")
                iinst = itf.find("instance")
                if iname is not None and iname.text:
                    fq_list.append((iname.text or "") + "/" + (iinst.text or "" if iinst is not None else "default"))
            for q in fq_list:
                hal_fq.add((fmt, name, q))
    for required in (
        ("hidl", "android.hardware.wifi", "IWifi/default"),
        ("hidl", "android.hardware.bluetooth", "IBluetoothHci/default"),
        ("aidl", "android.hardware.wifi.supplicant", "ISupplicant/default"),
        ("aidl", "android.hardware.wifi.hostapd", "IHostapd/default"),
        ("aidl", "android.hardware.power", "IPower/default"),
        ("aidl", "android.hardware.light", "ILights/default"),
        ("aidl", "android.hardware.vibrator", "IVibrator/default"),
        ("aidl", "android.hardware.gnss", "IGnss/default"),
        ("hidl", "android.hardware.camera.provider", "@2.4::ICameraProvider/legacy/0"),
        ("hidl", "android.hardware.thermal", "IThermal/default"),
        ("aidl", "android.hardware.health", "IHealth/default"),
    ):
        if required not in hal_fq:
            errors.append(f"VINTF manifest missing expected HAL: {required}")

    if errors:
        for e in errors:
            print("VERIFY_ERROR:", e, file=sys.stderr)
        return 1

    print(f"VENDOR_ARTIFACTS_VERIFY_OK (rc_files={len(rc_files)}, services={len(svc_names)}, vintf_entries={len(hal_fq)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
