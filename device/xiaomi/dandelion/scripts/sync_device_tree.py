#!/usr/bin/env python3
"""Sync canonical OSS HAL sources and configs from kernel repo into device tree.

Keeps a single source of truth (userspace/hal, userspace/hardware-features,
userspace/cgroup-cpuset at the repository root). Use --check in CI / pre-push
checks to verify committed copies are byte-identical to canonical sources.

Usage:
  python3 device/xiaomi/dandelion/scripts/sync_device_tree.py            # sync in place
  python3 device/xiaomi/dandelion/scripts/sync_device_tree.py --check    # verify only (exit 1 on drift)
  python3 device/xiaomi/dandelion/scripts/sync_device_tree.py --repo-root /path/to/kernel/repo
"""
import argparse
import hashlib
import sys
from pathlib import Path

DT = Path(__file__).resolve().parents[1]

MAPPING = [
    ("userspace/hal/power/zz930_power.cpp", "hal/power/zz930_power.cpp"),
    ("userspace/hal/lights/zz930_lights.cpp", "hal/lights/zz930_lights.cpp"),
    ("userspace/hal/gnss/zz930_gnss.cpp", "hal/gnss/zz930_gnss.cpp"),
    ("userspace/hal/vibrator/VibratorFf.cpp", "hal/vibrator/VibratorFf.cpp"),
    ("userspace/hal/thermal/zz930_thermal_hal.cpp", "hal/thermal/zz930_thermal_hal.cpp"),
    ("userspace/hardware-features/files/zz930-camera-and-touch.xml", "configs/permissions/zz930-camera-and-touch.xml"),
    ("userspace/hardware-features/files/zz930-unavailable-sensors.xml", "configs/permissions/zz930-unavailable-sensors.xml"),
    ("userspace/hal/gnss/android.hardware.location.gps.xml", "configs/permissions/android.hardware.location.gps.xml"),
    ("userspace/hal/wifi/wpa_supplicant.conf", "configs/wifi/wpa_supplicant.conf"),
    ("userspace/hal/camera/configs/camera_hal.yaml", "configs/libcamera/camera_hal.yaml"),
    ("userspace/hal/camera/configs/configuration.yaml", "configs/libcamera/configuration.yaml"),
    ("userspace/hal/camera/configs/ipa/simple/hi1337.yaml", "configs/libcamera/ipa/simple/hi1337.yaml"),
    ("userspace/hal/camera/configs/ipa/simple/gc5035.yaml", "configs/libcamera/ipa/simple/gc5035.yaml"),
    ("userspace/cgroup-cpuset/cgroups.json", "configs/cgroups.json"),
    ("userspace/cgroup-cpuset/task_profiles.json", "configs/task_profiles.json"),
    ("userspace/hal/wifi/wmt-power.patch", "patches/wifi/wmt-power.patch"),
    ("userspace/hal/wifi/dandelion-gen4m.patch", "patches/wifi/dandelion-gen4m.patch"),
    ("userspace/hal/wifi/libwifi-hal-dandelion.xml", "configs/wifi/libwifi-hal-dandelion.xml"),
    ("userspace/hal/bt-btlinux/bt_data.cpp", "hal/bt-btlinux/bt_data.cpp"),
    ("userspace/hal/bt-btlinux/bt_data.h", "hal/bt-btlinux/bt_data.h"),
    ("userspace/hal/bt-btlinux/btlinux_data.inc", "hal/bt-btlinux/btlinux_data.inc"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="verify copies match canonical sources without writing")
    ap.add_argument("--repo-root", type=Path, default=None, help="kernel repository root (default: auto-detect)")
    args = ap.parse_args()

    if args.repo_root is not None:
        repo = args.repo_root.resolve()
        if not (repo / "userspace").is_dir():
            print(f"ERROR: explicit --repo-root has no userspace/ directory: {repo}", file=sys.stderr)
            return 2
    else:
        # Auto-detect: parent repo when device tree lives at <repo>/device/xiaomi/dandelion or device/xiaomi/dandelion
        candidates = [DT.parents[2], DT.parents[3] if len(DT.parents) > 3 else DT.parents[2]]
        repo = next((c for c in candidates if (c / "userspace").is_dir()), None)
        if repo is None:
            print("SKIP_SYNC: standalone device tree without canonical userspace/ tree (copies are self-contained)")
            return 0
    mismatches = []
    synced = 0
    for src_rel, dst_rel in MAPPING:
        src = repo / src_rel
        dst = DT / dst_rel
        if not src.is_file():
            print(f"MISSING canonical source: {src}", file=sys.stderr)
            return 2
        data = src.read_bytes()
        if b"\r" in data:
            print(f"CRLF in canonical source {src_rel}", file=sys.stderr)
            return 2
        if args.check:
            if not dst.is_file() or dst.read_bytes() != data:
                mismatches.append(dst_rel)
            else:
                synced += 1
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            synced += 1

    if mismatches:
        print("DRIFT in synced files (run sync_device_tree.py): " + ", ".join(mismatches), file=sys.stderr)
        return 1

    verb = "VERIFIED" if args.check else "SYNCED"
    print(f"{verb} {synced} files against {repo}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
