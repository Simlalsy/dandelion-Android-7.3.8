#!/usr/bin/env python3
"""Offline unit tests for device tree helper scripts (no Android tree or device needed)."""
import gzip
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REAL_DT = Path(__file__).resolve().parents[1]


class DeviceTreeToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dt_tools_test_"))
        self.dt = self.tmp / "device/xiaomi/dandelion"
        ignore = shutil.ignore_patterns("prebuilt", "__pycache__", "dandelion-7.3.8.config")
        shutil.copytree(REAL_DT, self.dt, ignore=ignore)
        # Also remove tracked configs/kernel copy in temp copy so prepare_prebuilt generates fresh
        (self.dt / "configs/kernel/dandelion-7.3.8.config").unlink(missing_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, script, *args, expect_rc=0):
        r = subprocess.run([sys.executable, str(self.dt / script), *map(str, args)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, expect_rc, f"{script} rc={r.returncode}\nSTDOUT:{r.stdout}\nSTDERR:{r.stderr}")
        return r.stdout

    def test_sync_check_and_drift_detection(self):
        # Build fake kernel repo canonical userspace by using the canonical repo if present, else synthetic
        repo = self.tmp / "repo"
        dt_scripts = (self.dt / "scripts/sync_device_tree.py").read_text()
        import re
        pairs = re.findall(r'\("([^"]+)",\s*"([^"]+)"\)', dt_scripts)
        for src_rel, dst_rel in pairs:
            src = repo / src_rel
            src.parent.mkdir(parents=True, exist_ok=True)
            data = (self.dt / dst_rel).read_bytes()
            src.write_bytes(data)
        out = self.run_script("scripts/sync_device_tree.py", "--repo-root", repo, "--check")
        self.assertIn(f"VERIFIED {len(pairs)} files", out)

        # Corrupt a synced file -> --check must exit 1
        (self.dt / "configs/wifi/wpa_supplicant.conf").write_bytes(b"drifted\n")
        self.run_script("scripts/sync_device_tree.py", "--repo-root", repo, "--check", expect_rc=1)
        self.run_script("scripts/sync_device_tree.py", "--repo-root", repo)
        out = self.run_script("scripts/sync_device_tree.py", "--repo-root", repo, "--check")
        self.assertIn(f"VERIFIED {len(pairs)} files", out)

        # Explicit bad repo root must exit 2 (not silent skip)
        self.run_script("scripts/sync_device_tree.py", "--repo-root", self.tmp / "nope", expect_rc=2)

    def test_prepare_prebuilt_and_sanity(self):
        ksrc = self.tmp / "ksrc"
        kout = self.tmp / "kout"
        (kout / "arch/arm64/boot").mkdir(parents=True)
        (ksrc / "drivers/misc").mkdir(parents=True)
        dtb = b"\xd0\x0d\xfe\xed" + bytes(range(256)) * 10
        # Minimal fake ARM64 Image with 'ARMd' at offset 56 and dtb embedded
        img = bytearray(b"\x00" * 4096)
        img[56:60] = b"ARMd"
        img[1024:1024 + len(dtb)] = dtb
        (kout / "arch/arm64/boot/Image").write_bytes(bytes(img))
        hdr = "#pragma once\nconst unsigned char b[] = {" + ",".join(f"0x{x:02x}" for x in dtb) + "};\n"
        (ksrc / "drivers/misc/bringup_fdt_blob.h").write_text(hdr)
        cfg = b'CONFIG_LOCKDEP=y\nCONFIG_LOCALVERSION="-userxd"\nCONFIG_EXFAT_FS=y\n'
        (kout / ".config").write_bytes(cfg)

        out = self.run_script("scripts/prepare_prebuilt.py", "--kernel-out", kout, "--kernel-src", ksrc)
        self.assertIn("board.dtb", out)
        gz = (self.dt / "prebuilt/kernel/Image.gz").read_bytes()
        self.assertEqual(gzip.decompress(gz), bytes(img))
        self.assertEqual((self.dt / "prebuilt/dtb/board.dtb").read_bytes(), dtb)
        self.assertEqual((self.dt / "configs/kernel/dandelion-7.3.8.config").read_bytes(), cfg)
        out2 = self.run_script("scripts/test_device_tree_sanity.py")
        self.assertIn("DEVICE_TREE_HOST_SANITY_OK", out2)

        # Corrupt config (LOCKDEP off -> DDK ABI incompatible) must fail prepare_prebuilt
        (kout / ".config").write_bytes(b'CONFIG_LOCALVERSION="-userxd"\n')
        self.run_script("scripts/prepare_prebuilt.py", "--kernel-out", kout, "--kernel-src", ksrc, expect_rc=1)

    def test_make_vendor_tree(self):
        listf = self.tmp / "prop.txt"
        listf.write_text(
            "# comment\n"
            "/vendor/lib/modules/pvrsrvkm.ko\n"
            "/vendor/firmware/rgx.fw:vendor/firmware/custom_rgx.fw\n"
            "/vendor/lib64/missing_optional.so\n"
        )
        froot = self.tmp / "froot"
        (froot / "vendor/lib/modules").mkdir(parents=True)
        (froot / "vendor/firmware").mkdir(parents=True)
        (froot / "vendor/lib/modules/pvrsrvkm.ko").write_bytes(b"\x7fELF-fake-ko")
        (froot / "vendor/firmware/rgx.fw").write_bytes(b"fake-fw-bytes")

        outdir = self.tmp / "vendor/xiaomi/dandelion"
        out = self.run_script("scripts/make-vendor-tree.py", "--list", listf,
                              "--from-dir", froot, "--out-dir", outdir, "--allow-missing")
        self.assertIn("files=2 skipped_missing=1", out)
        mk = (outdir / "dandelion-vendor.mk").read_text()
        self.assertIn("vendor/xiaomi/dandelion/proprietary/vendor/lib/modules/pvrsrvkm.ko:vendor/lib/modules/pvrsrvkm.ko", mk)
        self.assertIn("vendor/firmware/custom_rgx.fw", mk)
        self.assertNotIn("$(LOCAL_PATH)", mk)
        self.assertTrue((outdir / "BoardConfigVendor.mk").is_file())
        self.assertTrue((outdir / "proprietary/vendor/lib/modules/pvrsrvkm.ko").is_file())

        # Strict mode (without --allow-missing) must fail on missing entries
        self.run_script("scripts/make-vendor-tree.py", "--list", listf,
                        "--from-dir", froot, "--out-dir", outdir, expect_rc=1)

        # Duplicate destination entries must be rejected
        dupf = self.tmp / "prop_dup.txt"
        dupf.write_text("/vendor/firmware/rgx.fw\n/vendor/firmware/rgx.fw\n")
        self.run_script("scripts/make-vendor-tree.py", "--list", dupf,
                        "--from-dir", froot, "--out-dir", outdir, expect_rc=1)

    def test_install_libcamera_and_connectivity(self):
        import struct

        def fake_dso(machine=183, etype=3):
            ident = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
            hdr = struct.pack("<16sHHIQQQIHHHHHH", ident, etype, machine, 1, 0, 0, 0, 64, 56, 0, 0, 0, 0, 64)
            return hdr

        ld = self.tmp / "libs"
        ld.mkdir()
        for name in ["camera.libcamera.so", "libcamera.so", "libcamera-base.so", "ipa_soft_simple.so"]:
            (ld / name).write_bytes(fake_dso())
        vx = self.tmp / "cam.xml"
        vx.write_bytes(b"<manifest><hal><name>android.hardware.camera.provider</name></hal></manifest>")
        self.run_script("scripts/install-libcamera-hal.py", "--lib-dir", ld, "--vintf-xml", vx)
        self.assertEqual((self.dt / "prebuilt/libcamera/camera.redroid.so").read_bytes(), fake_dso())
        self.assertEqual((self.dt / "prebuilt/libcamera/ipa/ipa_soft_simple.so").read_bytes(), fake_dso())

        # Wrong architecture (x86_64) or wrong ELF type (ET_REL) must be rejected
        (ld / "libcamera.so").write_bytes(fake_dso(machine=62))
        self.run_script("scripts/install-libcamera-hal.py", "--lib-dir", ld, "--vintf-xml", vx, expect_rc=1)
        (ld / "libcamera.so").write_bytes(fake_dso(etype=1))
        self.run_script("scripts/install-libcamera-hal.py", "--lib-dir", ld, "--vintf-xml", vx, expect_rc=1)

        ch = self.tmp / "conn"
        ch.mkdir()
        for n in ["a.so", "b.so", "w.xml", "btservice"]:
            (ch / n).write_bytes(b"\x7fELF" + n.encode() if n != "w.xml" else b"<WifiVendorHal/>")
        self.run_script("scripts/install-connectivity-hal.py",
                        "--libwifi-hal", ch / "a.so", "--libwifi-hal-r1", ch / "b.so",
                        "--wifi-xml", ch / "w.xml", "--bt-service", ch / "btservice")
        self.assertEqual((self.dt / "prebuilt/connectivity/libwifi-hal-dandelion.xml").read_bytes(), b"<WifiVendorHal/>")
        (ch / "ws").write_bytes(b"\x7fELFwifi-service")
        (ch / "ws.rc").write_text("service vendor.wifi_hal_legacy /vendor/bin/hw/android.hardware.wifi@1.0-service\n")
        (ch / "wpa").write_bytes(b"\x7fELFwpa")
        (ch / "wpa.rc").write_text("service wpa_supplicant /vendor/bin/hw/wpa_supplicant\n")
        (ch / "hapd").write_bytes(b"\x7fELFhostapd")
        (ch / "hapd.rc").write_text("service hostapd /vendor/bin/hw/hostapd\n")
        (ch / "btrc").write_text("service bt /vendor/bin/hw/android.hardware.bluetooth@1.1-service\n")
        self.run_script("scripts/install-connectivity-hal.py",
                        "--libwifi-hal", ch / "a.so", "--libwifi-hal-r1", ch / "b.so",
                        "--wifi-xml", ch / "w.xml", "--bt-service", ch / "btservice",
                        "--wifi-service", ch / "ws", "--wifi-service-rc", ch / "ws.rc",
                        "--wpa-supplicant", ch / "wpa", "--wpa-supplicant-rc", ch / "wpa.rc",
                        "--hostapd", ch / "hapd", "--hostapd-rc", ch / "hapd.rc",
                        "--bt-rc", ch / "btrc", "--bt-mac", "22:67:65:00:00:43")
        self.assertEqual((self.dt / "prebuilt/connectivity/dandelion.bdaddr").read_bytes(), b"22:67:65:00:00:43\n")
        # Invalid / multicast / ROM-default MAC must be rejected
        self.run_script("scripts/install-connectivity-hal.py",
                        "--libwifi-hal", ch / "a.so", "--libwifi-hal-r1", ch / "b.so",
                        "--wifi-xml", ch / "w.xml", "--bt-service", ch / "btservice",
                        "--bt-mac", "01:63:76:46:00:00", expect_rc=1)
        out_san = self.run_script("scripts/test_device_tree_sanity.py")
        self.assertIn("DEVICE_TREE_HOST_SANITY_OK", out_san)

    def test_connectivity_patch_and_overlay(self):
        import hashlib
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "pcs", self.dt / "scripts" / "prepare_connectivity_sources.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # Reconstruct minimal original file from unified diff hunk (- and space) lines and git apply
        patch = self.dt / "patches" / "wifi" / "wmt-power.patch"
        patch_text = patch.read_text(encoding="utf-8")
        chunks = []
        for block in patch_text.split("\n@@")[1:]:
            body = block.split("\n", 1)[1]
            lines = []
            for ln in body.splitlines():
                if ln.startswith("@@"):
                    break
                if ln.startswith("-") or ln.startswith(" "):
                    lines.append(ln[1:])
            chunks.append("\n".join(lines) + "\n\n// hunk separator\n")
        (self.dt / "wtest" / "wifi_hal_common.cpp").parent.mkdir(parents=True, exist_ok=True)
        (self.dt / "wtest" / "wifi_hal_common.cpp").write_bytes("\n".join(chunks).encode("utf-8"))
        subprocess.run(["git", "apply", str(patch.resolve())],
                       cwd=str(self.dt / "wtest"), check=True, timeout=10)
        out = (self.dt / "wtest" / "wifi_hal_common.cpp").read_text(encoding="utf-8")
        self.assertIn("O_NOFOLLOW", out)
        self.assertIn("is_driver_loaded", out)

        # Synthetic BT overlay anchors verify span logic and rc rename
        src = self.dt / "btsynth" / "packages/modules/Bluetooth/system/vendor_libs/linux/interface"
        src.mkdir(parents=True)
        hdr = '#include "async_fd_watcher.h"\nnamespace android\n  async::AsyncFdWatcher fd_watcher_;\n  const uint8_t HCI_DATA_TYPE_COMMAND\n  int waitHciDev(\n  void sendDataToController(\n'
        cc = ('#define BTPROTO_HCI\nnamespace android\nint BluetoothHci::openBtHci()\n'
              'class BluetoothDeathRecipient :\nReturn<void> BluetoothHci::initialize_impl(\n'
              'Return<void> BluetoothHci::sendHciCommand(\nvoid BluetoothHci::sendDataToController(\n'
              'IBluetoothHci* HIDL_FETCH_IBluetoothHci\n')
        scc = 'int main(){ configureRpcThreadpool(1, true); }\n'
        (src / "bluetooth_hci.h").write_bytes(hdr.encode("utf-8"))
        (src / "bluetooth_hci.cc").write_bytes(cc.encode("utf-8"))
        (src / "service.cc").write_bytes(scc.encode("utf-8"))
        mod.BT_UPSTREAM_SHA = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in
                               (("bluetooth_hci.h", hdr), ("bluetooth_hci.cc", cc), ("service.cc", scc))}
        bt_files = {
            "bt_data.cpp": b"// bt_data\n",
            "bt_data.h": b"// bt_data.h\n",
            "btlinux_data.inc": b"// inc\n",
            "android.hardware.bluetooth@1.1-service.btlinux.rc":
                b"service vendor.bluetooth-1-1 /vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux\n",
        }
        res = mod.overlay_bt(self.dt / "btsynth", bt_files, self.dt)
        self.assertIn("btlinux_data.inc", res["bluetooth_hci.cc"].decode())
        self.assertIn("configureRpcThreadpool(4, true)", res["service.cc"].decode())
        self.assertIn("android.hardware.bluetooth@1.1-service-dandelion",
                      res["android.hardware.bluetooth@1.1-service-dandelion.rc"].decode())
        self.assertNotIn("android.hardware.bluetooth@1.1-service.btlinux.rc", res)

    def test_prepare_kernel_modules(self):
        kout = self.tmp / "kmods"
        kout.mkdir()
        header = bytearray(64)
        header[:4] = b"\x7fELF"
        header[4] = 2
        header[5] = 1
        header[16:18] = (1).to_bytes(2, "little")   # ET_REL
        header[18:20] = (183).to_bytes(2, "little")  # EM_AARCH64
        good = bytes(header) + b"\x00" * 64 + b"vermagic=7.3.8-userxd+ SMP preempt mod_unload aarch64\x00"
        for name in ("wmt_drv.ko", "wmt_chrdev_wifi.ko", "wlan_drv_gen4m.ko",
                     "mtk_btif_drv.ko", "btmtk_wmt.ko", "gps_drv.ko", "mt6357-auxadc.ko", "gc5035.ko"):
            (kout / name).write_bytes(good)
        out = self.run_script("scripts/prepare_kernel_modules.py", "--kernel-out", kout)
        self.assertIn("KERNEL_MODULES_PREPARED_OK count=8", out)
        for name in ("wmt_drv.ko", "gc5035.ko", "mt6357-auxadc.ko"):
            self.assertEqual((self.dt / "prebuilt/modules" / name).read_bytes(), good)

        # Bad vermagic must be rejected
        (kout / "wmt_drv.ko").write_bytes(bytes(header) + b"vermagic=wrong\x00")
        self.run_script("scripts/prepare_kernel_modules.py", "--kernel-out", kout, expect_rc=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
