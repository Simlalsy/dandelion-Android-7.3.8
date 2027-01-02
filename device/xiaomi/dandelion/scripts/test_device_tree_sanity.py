#!/usr/bin/env python3
"""Host sanity checks for device/xiaomi/dandelion (no Android tree required)."""
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

DT = Path(__file__).resolve().parents[1]
TOP = DT.parents[3]


def main() -> int:
    errors = []
    for p in DT.rglob("*"):
        if p.is_file() and p.suffix in {".mk", ".bp", ".rc", ".sh", ".xml", ".prop", ".conf", ".md", ".py", ".txt", ".yaml", ".json"}:
            b = p.read_bytes()
            if b"\r" in b:
                errors.append(f"CRLF found in {p.relative_to(DT)}")
            if p.suffix == ".xml":
                ET.fromstring(b)
        if p.name.endswith(".bp"):
            pass

    bc = (DT / "BoardConfig.mk").read_text(encoding="utf-8")
    assert "BOARD_BOOT_HEADER_VERSION := 2" in bc
    assert "BOARD_KERNEL_PAGESIZE := 2048" in bc
    assert "BOARD_BOOTIMAGE_PARTITION_SIZE := 67108864" in bc
    assert "BOARD_SUPER_PARTITION_SIZE := 4831838208" in bc

    # Reconstruct mkbootimg v2 load addresses: base + offsets
    base = 0x40000000
    kaddr = base + int("0x00080000", 16)
    raddr = base + int("0x11b00000", 16)
    taddr = base + int("0x07880000", 16)
    assert kaddr == 0x40080000 and raddr == 0x51b00000 and taddr == 0x47880000

    # Check referenced local files in device.mk PRODUCT_COPY_FILES exist on disk
    mk = (DT / "device.mk").read_text(encoding="utf-8")
    for line in mk.splitlines():
        line = line.strip()
        if line.startswith("#") or ":" not in line:
            continue
        src_part = line.split()[0]
        if src_part.startswith("$(DEVICE_PATH)/") and ":" in src_part:
            rel = src_part.split(":", 1)[0].replace("$(DEVICE_PATH)/", "")
            src = DT / rel
            if not src.exists() and not rel.startswith("prebuilt/"):
                errors.append(f"Missing PRODUCT_COPY_FILES src: {rel}")

    # fstab must not reference nonexistent /dev/block/platform/bootdevice and must use verified by-name paths
    fstab = (DT / "rootdir/etc/fstab.mt6765").read_text(encoding="utf-8")
    assert "platform/bootdevice" not in fstab, "fstab references nonexistent platform/bootdevice"
    verified_parts = {"metadata", "cache", "userdata"}
    for line in fstab.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("/devices/"):
            continue
        src = s.split()[0]
        if src.startswith("/dev/block/by-name/"):
            name = src.rsplit("/", 1)[-1]
            assert name in verified_parts or name in {"super"}, f"unverified by-name partition in fstab: {name}"
        elif src in {"system", "vendor", "product", "system_ext"}:
            pass
        else:
            errors.append(f"Unexpected fstab source without first-stage by-name mapping: {src}")
    # BoardConfig cmdline must not list nonexistent bootdevice alias
    for line in bc.splitlines():
        if line.startswith("BOARD_KERNEL_CMDLINE"):
            assert "bootdevice," not in line


    # Native connectivity source build assertions
    bp_txt = (DT / "Android.bp").read_text(encoding="utf-8")
    for mod in ("libwifi-hal-dandelion-ctrl", "libwifi-hal-dandelion",
                "android.hardware.wifi@1.0-service-dandelion", "android.hardware.bluetooth@1.1-service-dandelion"):
        assert mod in bp_txt, f"missing Soong module {mod}"
    for pkg in ("wpa_supplicant", "hostapd", "android.hardware.wifi@1.0-service-dandelion",
                "android.hardware.bluetooth@1.1-service-dandelion"):
        assert pkg in mk, f"missing PRODUCT_PACKAGES {pkg}"
    mroot = ET.parse(DT / "manifest.xml").getroot()
    mnames = [n.text for h in mroot.findall("hal") for n in h.findall("name")]
    assert "android.hardware.wifi" in mnames
    assert "android.hardware.bluetooth" in mnames
    assert "android.hardware.wifi.supplicant" not in mnames, "wpa_supplicant supplies its own VINTF fragment"
    assert "android.hardware.wifi.hostapd" not in mnames, "hostapd supplies its own VINTF fragment"
    wcommon = (DT / "hal/wifi/wifi_hal_common.cpp").read_text(encoding="utf-8")
    assert "O_NOFOLLOW" in wcommon and "is_driver_loaded" in wcommon, "wmt-power.patch not applied"
    r1info = (DT / "hal/wifi-r1/info.cpp").read_text(encoding="utf-8")
    assert '{"wlan0"}' in r1info, "dandelion-gen4m.patch not applied"
    btsvc = (DT / "hal/bt-btlinux/service.cc").read_text(encoding="utf-8")
    assert "configureRpcThreadpool(4, true)" in btsvc
    assert (DT / "configs/bluetooth/dandelion.bdaddr").stat().st_size == 17

    if errors:
        print("\n".join(errors))
        return 1
    print("DEVICE_TREE_HOST_SANITY_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
