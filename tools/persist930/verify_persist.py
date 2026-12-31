#!/usr/bin/env python3
"""Read-only live health check: persistent files on phone must match PC-recorded SHAs.

Checks every base persist drop-in (and, if a local camhal-state.json snapshot is
available, the optional camera drop-in files) plus boot p33 and recovery p2 SHAs.
Nothing is written to the phone. Target is DAND_SERIAL / --serial or the sole
online Android adb device; local artifacts/state resolve via --work-dir.

Usage:
  python verify_persist.py [--work-dir DIR] [--boot-img PATH] [--camhal-state PATH]
"""
import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import persist_device as pd  # noqa: E402
import adb_session as adb  # noqa: E402
import camhal_layer as cam  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Read-only SHA-256 health verification of persistent #930 files on the phone.")
    ap.add_argument("--work-dir", default=None, help="Local artifacts/state directory (env DAND_WORK_DIR; default: script directory)")
    ap.add_argument("--boot-img", default=None, help="Local persistent #930 boot image used to compute the expected p33 SHA (env DAND_BOOT_IMG)")
    ap.add_argument("--serial", default=None, help="Android adb serial (env DAND_SERIAL; default: sole online device)")
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB)")
    ap.add_argument("--camhal-state", default=None, help="Optional camera drop-in state snapshot (env DAND_CAMHAL_STATE)")
    ap.add_argument("--skip-camera", action="store_true", help="Only verify the base persist layer")
    args = ap.parse_args()
    pd.configure(work_dir=args.work_dir, boot_img=args.boot_img, adb=args.adb, serial=args.serial)

    state = None
    if pd.STATE_JSON.is_file():
        try:
            state = json.loads(pd.STATE_JSON.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"WARN local persist state unreadable ({pd.STATE_JSON}): {e}")
    state_shas = {}
    if state:
        for row in state.get("expected_writes", []):
            if isinstance(row, (list, tuple)) and len(row) >= 5:
                state_shas[row[1]] = row[4]

    expected = {}
    targets = []
    for rel, local, *_ in pd.P_DROPINS + pd.P_SPECIAL_NEW:
        targets.append(rel)
        if local.is_file():
            expected[rel] = pd.sha(local.read_bytes())
        elif rel in state_shas:
            expected[rel] = state_shas[rel]
            print(f"NOTE local artifact missing for {rel}; using expected SHA recorded in persist-state.json")
        else:
            expected[rel] = None

    cam_count = 0
    if args.skip_camera:
        print("Camera layer: skipped by --skip-camera")
    else:
        cam_state = cam.resolve_state(args.camhal_state, default_dir=SCRIPT_DIR)
        if cam_state.is_file():
            try:
                st_cam, cam_files, _cam_dirs = cam.camera_files(cam_state)
            except Exception as e:
                print(f"Camera layer: state {cam_state} invalid ({e}); skipping camera verification")
                cam_files, st_cam = [], {}
            cam_sha = {}
            for entry in st_cam.get("files", []):
                rel = entry[0] if isinstance(entry, (list, tuple)) else entry.get("rel")
                fsha = entry[3] if isinstance(entry, (list, tuple)) and len(entry) > 3 else entry.get("sha")
                if rel and fsha:
                    cam_sha[rel] = fsha
            for rel in cam_files:
                if rel not in expected:
                    targets.append(rel)
                    expected[rel] = cam_sha.get(rel)
                    cam_count += 1
            print(f"Camera layer: verifying {cam_count} extra files from snapshot {cam_state.name}")
        else:
            print(f"Camera layer: no camera state snapshot at {cam_state}; skipping camera verification and checking base persist layer only")

    ser = adb.android_serial(args.serial)
    script_lines = ['echo "BOOT_SHA=$(sha256sum /dev/block/mmcblk0p33 | cut -d\' \' -f1)"',
                    'echo "REC_SHA=$(sha256sum /dev/block/mmcblk0p2 | cut -d\' \' -f1)"']
    for rel in targets:
        script_lines.append(f'echo "FILE_SHA $(sha256sum "/{rel}" 2>/dev/null | cut -d\' \' -f1) /{rel}"')
    rc, out = pd.run_adb_root_stdin(ser, "\n".join(script_lines) + "\n", timeout=40)

    on_dev = {}
    boot_sha = rec_sha = None
    for ln in out.splitlines():
        ln = ln.strip()
        if ln.startswith("BOOT_SHA="):
            boot_sha = ln.split("=", 1)[1]
        elif ln.startswith("REC_SHA="):
            rec_sha = ln.split("=", 1)[1]
        elif ln.startswith("FILE_SHA "):
            p = ln.split()
            if len(p) == 3:
                on_dev[p[2][1:]] = p[1]

    expected_boot = pd.PERSIST_BOOT_SHA
    if not expected_boot and state:
        expected_boot = state.get("persist_boot_sha")
    missing = [r for r in targets if not expected.get(r)]
    mismatches = [r for r in targets if expected.get(r) and on_dev.get(r) != expected[r]]
    boot_ok = bool(expected_boot) and boot_sha == expected_boot
    rec_ok = rec_sha == pd.REC_SHA
    print(f"Boot SHA: {boot_sha} (expected {expected_boot} -> {'OK' if boot_ok else 'UNKNOWN/DIFF'})")
    print(f"Recovery SHA: {rec_sha} (expected {pd.REC_SHA} -> {'OK' if rec_ok else 'DIFF'})")
    print(f"Persistent files checked: {len(targets)} (camera {cam_count}); exact SHA match: {len(targets) - len(mismatches) - len(missing)}; mismatch: {len(mismatches)}; local expected SHA unknown: {len(missing)}")
    for r in mismatches:
        print("  MISMATCH", r, "device=", on_dev.get(r), "local=", expected.get(r))
    for r in missing:
        print("  EXPECTED_SHA_UNKNOWN", r, "device=", on_dev.get(r), "(provide local artifact/work-dir or state snapshot)")
    sys.exit(0 if (not mismatches and not missing and boot_ok and rec_ok) else 1)


if __name__ == "__main__":
    main()
