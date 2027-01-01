#!/usr/bin/env python3
"""Complete reversible rollback of the persistent #930 stack back to stock #219.

Run on the PC with working adb. Order:
  1) while still in Android: uninstall com.dandelion.liveview (if present)
  2) graceful reboot to r48 Recovery via /vendor/bin/zz930-reboot-recovery
  3) GLOBAL READ-ONLY PREFLIGHT on Recovery (zero p41 writes): run hap.precheck_hostapd_dropins()
     and fxl.precheck_feature_xmls() — if any managed hostapd or feature XML file is modified,
     non-regular or symlinked, abort BEFORE any layer writes a single byte to p41.
  4) camera drop-in layer (default always cleaned unless --skip-camera): unified
     cam.rollback_camera_layer(pd, t, pre_lists=..., legacy_state_path=...) applies on-device
     install_device.sh manifest first (if present, without an explicit legacy snapshot), then
     runs the protected known-drop-in sweep. The sweep covers all known camera files (including
     dandelion-camera.xml, camera provider binary in vendor/bin/hw, camera permission XML,
     uncalibrated.yaml, gc5035.ko and gc5035-load.sh) and protects any path listed in original
     persist pre_lists or restored by the manifest (existed=1). A local camhal-state.json snapshot
     (--camhal-state / DAND_CAMHAL_STATE / default beside script when no work-dir override) is
     treated as extra file/dir input (its stale camera-time pre_lists is never used as a gate).
  5) microSD fstab: remove /vendor/etc/fstab.redroid on p41 ONLY when its content matches our
     exact managed SD line (preserves user-modified/symlink files; safe with stock #219).
  6) SoftAP hostapd drop-ins: remove exact SHA-256-matching drop-ins on p41 (fail-closed).
  7) hardware feature XML drop-ins: remove exact SHA-256-matching drop-ins on p41 (fail-closed).
  7c) cpuset/cgroup vendor JSON overlay layer: prechecked in the global zero-write preflight
  7d) perf-tuning runtime drop-ins: prechecked in the global zero-write preflight and exact-SHA removed before base rollback
  7e) Wi-Fi PNO overlay layer: prechecked in the global zero-write preflight and exact-SHA removed before base rollback
  7f) real Power HAL layer: prechecked in the global zero-write preflight; restores stock power-default.rc
      (SHA 12326790...) and removes vendor/bin/zz930-power-service before base rollback
  7b) thermal HAL layer: prechecked in the global zero-write preflight and restored before base
      rollback (restores stock thermal mock .rc SHA cec6b703... and removes vendor/bin/zz930-thermal-service).
  8) base persist layer: persist_device.rollback() FIRST runs its own READ-ONLY preflight on p41
     (verifying that after planned restores/removals all 5 DIR_LISTS match pre_lists and protected
     SHAs match). If any foreign/unknown leftover file (including --skip-camera leftovers) would
     remain, it raises ROLLBACK_PREFLIGHT_ABORT_ZERO_P41_WRITES with ZERO p41 writes and ZERO boot
     flash — leaving the phone bootable on #930 instead of half-wiped. Only after preflight passes
     does it restore libwifi-hal.so & sim.rc, remove ALL_NEW_FILES, rmdir NEW_DIRS, verify, and
     flash #219 boot with full 64MiB readback while checking recovery p2 is untouched.
  9) optionally boot into Android on #219 (--boot-android).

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
import thermal_layer as th  # noqa: E402
import cpuset_cgroup_layer as ccl  # noqa: E402
import perf_tuning_layer as pfl  # noqa: E402
import wifi_pno_layer as wpl  # noqa: E402
import power_layer as pwl  # noqa: E402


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

    # Global read-only preflight before ANY p41 write script: if user modified managed hostapd or
    # feature XML files, abort now with ZERO p41 modifications and zero boot flash.
    hap_pre = hap.precheck_hostapd_dropins(pd, t)
    fx_pre = fxl.precheck_feature_xmls(pd, t)
    th_pre = th.precheck_thermal_layer(pd, t)
    cp_pre = ccl.precheck_cpuset_cgroup_layer(pd, t)
    pf_pre = pfl.precheck_perf_tuning_layer(pd, t)
    wp_pre = wpl.precheck_wifi_pno_layer(pd, t)
    pw_pre = pwl.precheck_power_layer(pd, t)
    print(f"[rollback_all] preflight (zero-write) OK: hostapd_to_remove={len(hap_pre)}, feature_xml_to_remove={len(fx_pre)}, thermal_to_restore={th_pre['restore_rc']}, cpuset_cgroup_to_remove={len(cp_pre['to_remove'])}, perf_tuning_to_remove={len(pf_pre['to_remove'])}, wifi_pno_to_remove={len(wp_pre['to_remove'])}, power_to_restore={pw_pre['restore_rc']}", flush=True)

    if args.skip_camera:
        print("[rollback_all] camera layer: skipped by --skip-camera (WARNING: leftover camera files in vendor/etc/init or vendor/lib/modules-930 will fail base rollback checks)", flush=True)
    else:
        cam_state = cam.resolve_state(args.camhal_state, default_dir=SCRIPT_DIR)
        explicit_state = args.camhal_state or os.environ.get("DAND_CAMHAL_STATE")
        legacy_path = None
        if cam_state.is_file():
            if explicit_state:
                legacy_path = cam_state
            elif cam_state.parent.resolve() == SCRIPT_DIR.resolve() and not args.work_dir and not os.environ.get("DAND_WORK_DIR"):
                legacy_path = cam_state
        pre_lists = None
        if pd.STATE_JSON and pd.STATE_JSON.exists():
            try:
                pre_lists = json.loads(pd.STATE_JSON.read_text(encoding="utf-8")).get("pre_lists")
            except Exception as e:
                print(f"[rollback_all] warning reading pre_lists from {pd.STATE_JSON}: {e}", flush=True)
        cam_summary = cam.rollback_camera_layer(pd, t, pre_lists=pre_lists, legacy_state_path=legacy_path)
        print(f"[rollback_all] camera layer complete cleanup summary: {cam_summary}", flush=True)

    sd_fstab_status = cam.remove_managed_sd_fstab(pd, t)
    print(f"[rollback_all] SD fstab cleanup status: {sd_fstab_status}", flush=True)

    hap_status = hap.rollback_hostapd_dropins(pd, t)
    print(f"[rollback_all] SoftAP hostapd drop-in cleanup status: {hap_status}", flush=True)

    fx_status = fxl.rollback_feature_xmls(pd, t)
    print(f"[rollback_all] Hardware feature XML drop-in cleanup status: {fx_status}", flush=True)

    th_status = th.rollback_thermal_layer(pd, t)
    print(f"[rollback_all] Thermal HAL layer cleanup status: {th_status}", flush=True)

    cp_status = ccl.rollback_cpuset_cgroup_layer(pd, t)
    print(f"[rollback_all] cpuset/cgroup overlay layer cleanup status: {cp_status}", flush=True)

    pf_status = pfl.rollback_perf_tuning_layer(pd, t)
    print(f"[rollback_all] perf-tuning layer cleanup status: {pf_status}", flush=True)

    wp_status = wpl.rollback_wifi_pno_layer(pd, t)
    print(f"[rollback_all] wifi-pno overlay layer cleanup status: {wp_status}", flush=True)

    pw_status = pwl.rollback_power_layer(pd, t)
    print(f"[rollback_all] Power HAL layer cleanup status: {pw_status}", flush=True)

    pd.rollback()
    print("ROLLBACK_ALL_COMPLETE: p41 restored to pre-#930 snapshot and boot restored to #219 (11f5f65d...)", flush=True)
    if args.boot_android:
        pd.rec_boot_android()
        ser2, bid = pd.wait_android_boot_completed(timeout_s=300)
        print(f"BOOTED_ORIGINAL_219 ser={ser2} boot_id={bid}", flush=True)


if __name__ == "__main__":
    main()
