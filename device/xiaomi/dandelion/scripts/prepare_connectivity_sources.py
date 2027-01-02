#!/usr/bin/env python3
"""Prepare patched open-source Wi-Fi / Bluetooth HAL sources for native Soong build.

Reads upstream AOSP sources (+ optional R1 gen4m Wi-Fi HAL checkout) and our
userspace patches / bt-btlinux sources, applies patches in an isolated temp dir,
and writes the resulting sources into device/xiaomi/dandelion/hal/. No AOSP source
file outside device/xiaomi/dandelion is modified.

Usage:
  python3 scripts/prepare_connectivity_sources.py \
      --aosp-root /path/to/aosp \
      --r1-wifi-dir /path/to/r1/connectivity/wifi_hal \
      [--bt-src-dir /path/to/userspace/hal/bt-btlinux]
  python3 scripts/prepare_connectivity_sources.py --check --aosp-root /path/to/aosp
"""
import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BT_UPSTREAM_SHA = {
    "bluetooth_hci.cc": "7fd648857a8075476ec947bf14b9a3d4fddf1bb76fe1fa38681d09fcea475221",
    "bluetooth_hci.h": "ac083357c3009a71f94a9c9a559ae08980c70758a9f94e80b5381f75751ca7fa",
    "service.cc": "13e72aa11542a0a12b94b687025eeeb592b2bcdb1a5bc474d5aad5bfd9e5eca2",
}
R1_CPPS = ("eventloop.cpp", "halstate.cpp", "info.cpp", "interface.cpp", "nl80211.cpp", "wifi_hal.cpp")
R1_HDRS = (
    "eventloop.h", "halstate.h", "info.h", "interface.h", "nl80211.h", "gen4m_vendor.h", "log.h",
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_apply_patch(work: Path, patch: Path) -> None:
    if not patch.is_file():
        raise SystemExit(f"missing patch: {patch}")
    subprocess.run(["git", "apply", "--check", str(patch)], cwd=str(work), check=True)
    subprocess.run(["git", "apply", str(patch)], cwd=str(work), check=True)


def replace_span(text: str, start: str, end: str, replacement: str) -> str:
    a = text.index(start)
    b = text.index(end, a + len(start))
    return text[:a] + replacement + text[b:]


def overlay_bt(aosp_src: Path, bt_files: dict[str, bytes], work: Path) -> dict[str, bytes]:
    src = aosp_src / "packages/modules/Bluetooth/system/vendor_libs/linux/interface"
    got = {name: sha256((src / name).read_bytes()) for name in BT_UPSTREAM_SHA}
    if got != BT_UPSTREAM_SHA:
        bad = [k for k in BT_UPSTREAM_SHA if got[k] != BT_UPSTREAM_SHA[k]]
        raise SystemExit(f"unexpected AOSP bluetooth interface source SHA for {bad}; pin Android 13 r84 sources")

    header = (src / "bluetooth_hci.h").read_text(encoding="utf-8")
    code = (src / "bluetooth_hci.cc").read_text(encoding="utf-8")
    header = replace_span(header, '#include "async_fd_watcher.h"', "namespace android",
                          "#include <functional>\n#include <thread>\n\n")
    header = replace_span(header, "  async::AsyncFdWatcher fd_watcher_;",
                          "  const uint8_t HCI_DATA_TYPE_COMMAND",
                          "  int bt_soc_fd_ = -1;\n  int wake_fd_ = -1;\n  std::thread worker_;\n\n")
    header = replace_span(header, "  int waitHciDev(", "  void sendDataToController(", "")
    code = replace_span(code, "#define BTPROTO_HCI", "namespace android",
                        '#include <sys/eventfd.h>\n#include <mutex>\n#include <unistd.h>\n#include "bt_data.h"\n\n')
    code = replace_span(code, "int BluetoothHci::openBtHci()", "class BluetoothDeathRecipient :", "")
    code = replace_span(code, "Return<void> BluetoothHci::initialize_impl(",
                        "Return<void> BluetoothHci::sendHciCommand(",
                        '#include "btlinux_data.inc"\n\n')
    code = replace_span(code, "void BluetoothHci::sendDataToController(",
                        "IBluetoothHci* HIDL_FETCH_IBluetoothHci", "")

    svc = (src / "service.cc").read_text(encoding="utf-8")
    if svc.count("configureRpcThreadpool(1, true)") != 1:
        raise SystemExit("unexpected service.cc configureRpcThreadpool pattern")
    svc = svc.replace("configureRpcThreadpool(1, true)", "configureRpcThreadpool(4, true)")

    out = dict(bt_files)
    out["bluetooth_hci.h"] = header.encode("utf-8")
    out["bluetooth_hci.cc"] = code.encode("utf-8")
    out["service.cc"] = svc.encode("utf-8")
    rc = out["android.hardware.bluetooth@1.1-service.btlinux.rc"].decode("utf-8")
    rc_d = rc.replace("/vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux",
                      "/vendor/bin/hw/android.hardware.bluetooth@1.1-service-dandelion")
    if rc_d == rc and "android.hardware.bluetooth@1.1-service-dandelion" not in rc:
        raise SystemExit("bluetooth rc did not contain expected service binary path")
    out.pop("android.hardware.bluetooth@1.1-service.btlinux.rc", None)
    out["android.hardware.bluetooth@1.1-service-dandelion.rc"] = rc_d.encode("utf-8")
    return out


def build_expected(args) -> dict[str, bytes]:
    aosp = Path(args.aosp_root).resolve()
    dev = Path(args.device_dir).resolve()
    out: dict[str, bytes] = {}

    libw = aosp / "frameworks/opt/net/wifi/libwifi_hal"
    patch_dir = dev / "patches" / "wifi"
    with tempfile.TemporaryDirectory(prefix="dand_conn_") as td:
        tmp = Path(td)
        wdir = tmp / "wctrl"
        wdir.mkdir()
        for name in ("driver_tool.cpp", "hal_tool.cpp", "wifi_hal_fallback.cpp", "wifi_hal_common.cpp"):
            shutil.copyfile(libw / name, wdir / name)
        git_apply_patch(wdir, patch_dir / "wmt-power.patch")
        for name in ("driver_tool.cpp", "hal_tool.cpp", "wifi_hal_fallback.cpp", "wifi_hal_common.cpp"):
            out[f"hal/wifi/{name}"] = (wdir / name).read_bytes()

        bt_files = {}
        bt_src_dir = Path(args.bt_src_dir).resolve() if args.bt_src_dir else None
        for name in ("bt_data.cpp", "bt_data.h", "btlinux_data.inc",
                     "android.hardware.bluetooth@1.1-service.btlinux.rc"):
            if bt_src_dir is not None:
                bt_files[name] = (bt_src_dir / name).read_bytes()
            else:
                # Reuse committed local bt_data files and canonical rc name.
                local_name = "android.hardware.bluetooth@1.1-service-dandelion.rc" if name.endswith("service.btlinux.rc") else name
                if name == "android.hardware.bluetooth@1.1-service.btlinux.rc":
                    content = (dev / "hal/bt-btlinux" / local_name).read_text(encoding="utf-8")
                    content = content.replace("/vendor/bin/hw/android.hardware.bluetooth@1.1-service-dandelion",
                                              "/vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux")
                    bt_files[name] = content.encode("utf-8")
                else:
                    bt_files[name] = (dev / "hal/bt-btlinux" / name).read_bytes()
        bt_out = overlay_bt(aosp, bt_files, tmp)
        for name, data in bt_out.items():
            out[f"hal/bt-btlinux/{name}"] = data

        # R1 vendor HAL library (optional refresh)
        r1_names = list(R1_CPPS) + list(R1_HDRS)
        if args.r1_wifi_dir:
            r1 = Path(args.r1_wifi_dir).resolve()
            rdir = tmp / "r1"
            rdir.mkdir()
            for name in r1_names:
                shutil.copyfile(r1 / name, rdir / name)
            git_apply_patch(rdir, patch_dir / "dandelion-gen4m.patch")
            for name in r1_names:
                out[f"hal/wifi-r1/{name}"] = (rdir / name).read_bytes()
        else:
            for name in r1_names:
                p = dev / "hal/wifi-r1" / name
                if not p.is_file():
                    raise SystemExit(f"missing {p}; pass --r1-wifi-dir on first generation")
                out[f"hal/wifi-r1/{name}"] = p.read_bytes()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve().parent
    default_dev = here.parent
    default_aosp = default_dev.parents[2] if (default_dev.parents[2] / "frameworks/opt/net/wifi").is_dir() else None
    ap.add_argument("--aosp-root", default=str(default_aosp) if default_aosp else None)
    ap.add_argument("--device-dir", default=str(default_dev))
    ap.add_argument("--r1-wifi-dir", default=None)
    ap.add_argument("--bt-src-dir", default=None)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if not args.aosp_root:
        raise SystemExit("cannot auto-detect AOSP root; pass --aosp-root")
    dev = Path(args.device_dir).resolve()

    # Resolve patches into dev/patches/wifi if running from repo via --patches-from, else already present
    expected = build_expected(args)
    mismatches = []
    for rel, data in sorted(expected.items()):
        p = dev / rel
        if args.check:
            if not p.is_file() or p.read_bytes() != data:
                mismatches.append(rel)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.is_file() or p.read_bytes() != data:
                p.write_bytes(data)
    if mismatches:
        for m in mismatches:
            print("MISMATCH:", m, file=sys.stderr)
        return 1
    print(f"CONNECTIVITY_SOURCES_{'CHECK_OK' if args.check else 'PREPARED_OK'} ({len(expected)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
