#!/usr/bin/env python3
"""Stage prebuilt OSS Wi-Fi / Bluetooth HAL binaries into prebuilt/connectivity for full custom ROM builds.

Inputs (from clean builds of userspace/hal/wifi, userspace/hal/bt-btlinux and AOSP wpa_supplicant_8):
  --libwifi-hal PATH          (libwifi-hal.so built from AOSP libwifi_hal + wmt-power.patch) [required]
  --libwifi-hal-r1 PATH       (libwifi-hal-dandelion.so built from R1 wifi_hal + dandelion-gen4m.patch) [required]
  --wifi-xml PATH             (userspace/hal/wifi/libwifi-hal-dandelion.xml -> /vendor/etc/wifi/vendor_hals/) [required]
  --bt-service PATH           (userspace/hal/bt-btlinux android.hardware.bluetooth@1.1-service.btlinux) [required]
Optional extras for a complete native Wi-Fi/BT ROM (recommended; copied with matching .rc into vendor):
  --wifi-service PATH         (android.hardware.wifi@1.0-service built with patched libwifi-hal)
  --wifi-service-rc PATH      (android.hardware.wifi@1.0-service.rc for above binary)
  --wpa-supplicant PATH       (AOSP13 wpa_supplicant binary with AIDL support)
  --wpa-supplicant-rc PATH    (wpa_supplicant.rc using AIDL ISupplicant interface)
  --hostapd PATH              (hostapd binary built from userspace/wifi/softap or AOSP hostapd)
  --hostapd-rc PATH           (hostapd.rc using AIDL IHostapd interface)
  --bt-rc PATH                (bluetooth@1.1 HIDL service .rc for --bt-service; installs to vendor/etc/init/)
  --bt-mac XX:XX:XX:XX:XX:XX  (Bluetooth public BD_ADDR specific to YOUR board -> vendor/etc/bluetooth/dandelion.bdaddr)
"""
import argparse
import re
from pathlib import Path

DT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    for opt in ("libwifi-hal", "libwifi-hal-r1", "wifi-xml", "bt-service"):
        ap.add_argument(f"--{opt}", type=Path, required=True)
    for opt in ("wifi-service", "wifi-service-rc", "wpa-supplicant", "wpa-supplicant-rc",
                "hostapd", "hostapd-rc", "bt-rc"):
        ap.add_argument(f"--{opt}", type=Path, default=None)
    ap.add_argument("--bt-mac", type=str, default=None)
    args = ap.parse_args()

    dest = DT / "prebuilt/connectivity"
    dest.mkdir(parents=True, exist_ok=True)

    # Note on Soong/check-elf prebuilt: files in bin/ or lib/ installed via PRODUCT_COPY_FILES
    # require BUILD_BROKEN_ELF_PREBUILT_PRODUCT_COPY_FILES (enabled in BoardConfig.mk).
    items = [
        ("libwifi-hal.so", args.libwifi_hal, True),
        ("libwifi-hal-dandelion.so", args.libwifi_hal_r1, True),
        ("libwifi-hal-dandelion.xml", args.wifi_xml, False),
        ("android.hardware.bluetooth@1.1-service", args.bt_service, True),
    ]
    optional_map = {
        "wifi_service": ("android.hardware.wifi@1.0-service", True),
        "wifi_service_rc": ("android.hardware.wifi@1.0-service.rc", False),
        "wpa_supplicant": ("wpa_supplicant", True),
        "wpa_supplicant_rc": ("wpa_supplicant.rc", False),
        "hostapd": ("hostapd", True),
        "hostapd_rc": ("hostapd.rc", False),
        "bt_rc": ("android.hardware.bluetooth@1.1-service.rc", False),
    }
    for attr, (name, is_elf) in optional_map.items():
        p = getattr(args, attr)
        if p is not None:
            items.append((name, p, is_elf))

    for name, src, is_elf in items:
        b = src.read_bytes()
        if is_elf and b[:4] != b"\x7fELF":
            raise SystemExit(f"Not ELF: {src}")
        if not is_elf:
            b = b.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        (dest / name).write_bytes(b)
        print(f"staged {name} bytes={len(b)}")

    if args.bt_mac:
        mac = args.bt_mac.strip().upper()
        if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", mac) or mac in ("00:00:00:00:00:00", "01:63:76:46:00:00") or int(mac.split(":")[0], 16) & 1:
            raise SystemExit(f"Invalid unicast BD_ADDR: {mac}")
        (dest / "dandelion.bdaddr").write_bytes((mac + "\n").encode("ascii"))
        print(f"staged dandelion.bdaddr={mac}")


if __name__ == "__main__":
    main()
