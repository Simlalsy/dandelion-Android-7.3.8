#!/usr/bin/env python3
"""Complete reversible rollback of the persistent #930 stack back to stock #219.

Run on the PC with working adb. Order:
  1) while still in Android: uninstall com.dandelion.liveview (if present)
  2) graceful reboot to r48 Recovery via /vendor/bin/zz930-reboot-recovery
  3) optional camera drop-in layer: only if a local camhal-state.json snapshot is found
     (--camhal-state PATH or DAND_CAMHAL_STATE; default: next to this script). If it is
     missing the camera layer is skipped with a notice and the base persist layer is
     still rolled back cleanly. Pass --skip-camera to force-skip it.
  4) microSD fstab: remove /vendor/etc/fstab.redroid on p41 ONLY when its content matches our
     exact managed SD line (preserves user-modified/symlink files; safe with stock #219).
  5) SoftAP hostapd drop-ins: remove only exact SHA-256-matching hostapd binary/.rc/VINTF XML drop-ins on p41
     before base rollback (raises before any write if modified/non-regular so p41 is never half-mutated).
  6) hardware feature XML drop-ins: remove only exact SHA-256-matching feature XML files in vendor/etc/permissions
     before base rollback (fail-closed ValueError before any write if modified/symlink).
  7) base persist layer: persist_device.rollback() restores libwifi-hal.so & sim.rc,
     removes the #930 Wi-Fi/BT/vibrator/LiveView/GNSS/lights drop-ins, verifies exact
     pre_lists & protected SHAs, flashes #219 boot with full 64MiB readback and checks
     recovery p2 was never touched.
  8) optionally boot into Android on #219 (--boot-android).

No serial or personal path is hardcoded: target selection uses DAND_SERIAL or the
sole online adb device; local artifacts come from --work-dir / DAND_WORK_DIR.
"""
import argparse
import json
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import persist_device as pd  # noqa: E402
import camhal_layer as cam  # noqa: E402
import hostapd_layer as hap  # noqa: E402
import feature_xml_layer as fxl  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Rollback persistent #930 drop-ins on p41 and restore stock #219 boot on p33 (recovery p2 untouched).")
    ap.add_argument("--boot-android", action="store_true", help="After rollback, boot the original #219 Android and wait for sys.boot_completed")
    ap.add_argument("--camhal-state", default=None, help="Local camhal-state.json snapshot for the optional camera drop-in layer (env DAND_CAMHAL_STATE; default: ./camhal-state.json)")
    ap.add_argument("--skip-camera", action="store_true", help="Do not touch the camera drop-in layer even if camhal-state.json exists")
    ap.add_argument("--work-dir", default=None, help="Local artifacts/state directory (env DAND_WORK_DIR; default: this script's directory)")
    ap.add_argument("--boot-img", default=None, help="Local persistent #930 boot image (env DAND_BOOT_IMG)")
    ap.add_argument("--orig219-img", default=None, help="Local stock #219 64MiB boot image required to flash/verify the restore (env DAND_ORIG219_IMG)")
    ap.add_argument("--text-dir", default=None, help="Override text drop-in directory (env DAND_TEXT_DIR)")
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB)")
    ap.add_argument("--serial", default=None, help="Android adb serial if several devices attached (env DAND_SERIAL)")
    args = ap.parse_args()
    pd.configure(work_dir=args.work_dir, boot_img=args.boot_img, orig219_img=args.orig219_img,
                 text_dir=args.text_dir, adb=args.adb, serial=args.serial)

    ser = pd.find_android()
    if ser:
        rc, out = pd.run_adb_root_stdin(ser, "pm uninstall com.dandelion.liveview; sync; sleep 2; pm path com.dandelion.liveview\n", timeout=40)
        print("Uninstall LiveView out:\n", out, flush=True)
        pd.android_to_recovery(ser)
    else:
        t = pd.rec_transport()
        pd.check(t, "Phone must be in Android (adb device) or r48 Recovery (adb recovery) to start rollback")

    t, uid = pd.wait_recovery_fresh(timeout_s=180, old_uid=None)
    pd.rec_precheck(t)

    if args.skip_camera:
        print("[rollback_all] camera layer: skipped by --skip-camera (WARNING: leftover camera files in vendor/etc/init or vendor/lib/modules-930 will fail base rollback checks)", flush=True)
    else:
        cam_state = cam.resolve_state(args.camhal_state, default_dir=SCRIPT_DIR)
        explicit_state = args.camhal_state or os.environ.get("DAND_CAMHAL_STATE")
        use_legacy_snapshot = False
        if cam_state.is_file():
            if explicit_state:
                use_legacy_snapshot = True
            elif cam_state.parent.resolve() == SCRIPT_DIR.resolve() and not args.work_dir and not os.environ.get("DAND_WORK_DIR"):
                use_legacy_snapshot = True
        if use_legacy_snapshot:
            print(f"[rollback_all] camera layer: using legacy state snapshot {cam_state}", flush=True)
            cam.rollback(pd, t, cam_state)
        elif cam.rollback_from_p41_manifest(pd, t):
            print("[rollback_all] camera layer: rolled back from on-device install_device.sh manifest on p41", flush=True)
        else:
            pre_lists = None
            if pd.STATE_JSON and pd.STATE_JSON.exists():
                try:
                    pre_lists = json.loads(pd.STATE_JSON.read_text(encoding="utf-8")).get("pre_lists")
                except Exception as e:
                    print(f"[rollback_all] warning reading pre_lists from {pd.STATE_JSON}: {e}", flush=True)
            cam.rollback_known_dropins(pd, t, pre_lists)
            print("[rollback_all] camera layer: applied verified known camera drop-in removal on p41", flush=True)

    sd_fstab_status = cam.remove_managed_sd_fstab(pd, t)
    print(f"[rollback_all] SD fstab cleanup status: {sd_fstab_status}", flush=True)

    hap_status = hap.rollback_hostapd_dropins(pd, t)
    print(f"[rollback_all] SoftAP hostapd drop-in cleanup status: {hap_status}", flush=True)

    fx_status = fxl.rollback_feature_xmls(pd, t)
    print(f"[rollback_all] Hardware feature XML drop-in cleanup status: {fx_status}", flush=True)

    pd.rollback()
    print("ROLLBACK_ALL_COMPLETE: p41 restored to pre-#930 snapshot and boot restored to #219 (11f5f65d...)", flush=True)
    if args.boot_android:
        pd.rec_boot_android()
        ser2, bid = pd.wait_android_boot_completed(timeout_s=300)
        print(f"BOOTED_ORIGINAL_219 ser={ser2} boot_id={bid}", flush=True)


if __name__ == "__main__":
    main()
