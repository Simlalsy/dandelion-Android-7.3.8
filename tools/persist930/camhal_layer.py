#!/usr/bin/env python3
"""Optional camera-drop-in layer for rollback_all.py / verify_persist.py.

The libcamera HAL drop-in is managed separately from the base persistent #930
layer (different author/tooling, binary-only payload). If a local
camhal-state.json snapshot is supplied, this module can remove exactly the
files/directories recorded in that snapshot and verify protected hashes and
pre-install directory lists. Without the snapshot the callers skip this layer
and still roll back / verify the base persist layer.

The state file is machine-local runtime state and is never shipped in git.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REL_RE = re.compile(r"^vendor/[A-Za-z0-9@._+/-]+$")


def resolve_state(explicit=None, default_dir=None):
    """Return the camera state path candidate (existence not required)."""
    import os
    p = explicit or os.environ.get("DAND_CAMHAL_STATE")
    if p:
        return Path(p)
    return Path(default_dir or SCRIPT_DIR) / "camhal-state.json"


def load_state(path):
    path = Path(path)
    st = json.loads(path.read_text(encoding="utf-8"))
    files = []
    for entry in st.get("files", []):
        rel = entry if isinstance(entry, str) else (entry[0] if isinstance(entry, (list, tuple)) else entry["rel"])
        if not isinstance(rel, str) or not REL_RE.fullmatch(rel) or ".." in rel.split("/"):
            raise RuntimeError(f"unsafe camera file path in state: {rel!r}")
        files.append(rel)
    dirs = []
    for d in st.get("new_dirs", []):
        if not isinstance(d, str) or not REL_RE.fullmatch(d) or ".." in d.split("/"):
            raise RuntimeError(f"unsafe camera dir path in state: {d!r}")
        dirs.append(d)
    if not files:
        raise RuntimeError(f"camera state has no files list: {path}")
    for key in ("pre_lists", "prot_shas"):
        if not isinstance(st.get(key), dict):
            raise RuntimeError(f"camera state missing {key}: {path}")
    return st, files, dirs


def camera_files(path):
    st, files, dirs = load_state(path)
    return files, dirs, st


def rollback(pd, t, state_path):
    """Remove camera drop-in described by state_path on mounted p41, verify lists, archive state."""
    st, files, dirs = camera_files(state_path)
    lines = ["set -e", 'sha() { sha256sum "$1" | cut -d" " -f1; }']
    for rel in files:
        lines += [
            f'rm -f "$R/{rel}"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] || {{ echo CAM_STILL_EXISTS {rel}; exit 61; }}',
            f'echo "CAM_REMOVED_OK {rel}"',
        ]
    for d in sorted(dirs, key=lambda s: -s.count("/")):
        lines += [
            f'if [ -d "$R/{d}" ]; then rmdir "$R/{d}" || {{ echo CAM_RMDIR_NOT_EMPTY {d}; exit 62; }}; echo "CAM_RMDIR_OK {d}"; fi',
            f'[ ! -e "$R/{d}" ] || {{ echo CAM_DIR_STILL_EXISTS {d}; exit 63; }}',
        ]
    for rel, want in st["prot_shas"].items():
        if not REL_RE.fullmatch(str(rel)):
            raise RuntimeError(f"unsafe protected path in camera state: {rel!r}")
        lines.append(f'[ "$(sha "$R/{rel}")" = "{want}" ] || {{ echo CAM_PROT_CHANGED {rel}; exit 64; }}')
    lines.append("echo CAM_PROT_ALL_UNCHANGED")
    for key, d in pd.DIR_LISTS:
        k = key.upper()
        lines += [f"echo '===CAMPOST_{k}_BEGIN==='", f'ls -1 "$R/{d}" | sort', f"echo '===CAMPOST_{k}_END==='"]
    lines.append("sync")
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=180)
    for rel in files:
        pd.check(f"CAM_REMOVED_OK {rel}" in out, f"camera file removal not confirmed: {rel}")
    for d in dirs:
        pd.check(f"CAM_RMDIR_OK {d}" in out, f"camera dir removal not confirmed (pre-existing non-empty dir?): {d}")
    pd.check("CAM_PROT_ALL_UNCHANGED" in out and "P41_MOUNT_SESSION_OK" in out, "camera rollback protected/session check failed")
    blocks = pd.extract_blocks(out, "CAMPOST")
    for key, _ in pd.DIR_LISTS:
        k = key.upper()
        want = sorted(st["pre_lists"].get(f"PRE_{k}", []))
        got = sorted(blocks.get(f"CAMPOST_{k}", []))
        pd.check(got == want, f"camera rollback dir list mismatch {key}: diff={set(got) ^ set(want)}")
    src = Path(state_path)
    dst = src.with_suffix(".rolledback.json")
    if dst.exists():
        dst = src.with_name(src.stem + f".rolledback-{int(time.time())}.json")
    src.rename(dst)
    print(f"CAMERA_DROPIN_ROLLBACK_OK files={len(files)} dirs={len(dirs)} archived_state={dst.name}", flush=True)
    return True


# Camera drop-in files that are never part of stock Redroid or base persist930.
CAMERA_ONLY_REMOVE = [
    "vendor/lib64/hw/camera.redroid.so",
    "vendor/lib64/hw/android.hardware.camera.provider@2.4-impl.so",
    "vendor/lib64/libcamera/ipa/ipa_soft_simple.so",
    "vendor/etc/libcamera/configuration.yaml",
    "vendor/etc/libcamera/camera_hal.yaml",
    "vendor/etc/libcamera/ipa/simple/hi1337.yaml",
    "vendor/etc/libcamera/ipa/simple/gc5035.yaml",
    "vendor/etc/libcamera/ipa/simple/uncalibrated.yaml",
    "vendor/etc/init/dandelion-camera.rc",
    "vendor/etc/vintf/manifest/dandelion-camera.xml",
    "vendor/etc/permissions/android.hardware.camera.xml",
    "vendor/bin/hw/android.hardware.camera.provider@2.4-service_64",
    "vendor/bin/zz930-gc5035-load.sh",
    "vendor/lib/modules-930/gc5035.ko",
]

# Top-level vendor/lib64 libraries: stock or base persist may or may not have them; consult pre_lists.
CAMERA_SHARED_LIB64 = [
    "vendor/lib64/libcamera-base.so",
    "vendor/lib64/libcamera.so",
]

# Only directories created by the camera layer (never pre-existing system dirs like vendor/lib64/hw).
# Listed deepest-first so sequential rmdir removes parents cleanly once emptied.
CAMERA_RMDIR_DIRS = [
    "vendor/etc/libcamera/ipa/simple",
    "vendor/lib64/libcamera/ipa",
    "vendor/etc/libcamera/ipa",
    "vendor/lib64/libcamera",
    "vendor/etc/libcamera",
]

# Prefixes for persist_device.DIR_LISTS directories so pre_lists entries map back to full rel paths.
_DIR_PREFIX_BY_KEY = {
    "PRE_INIT": "vendor/etc/init",
    "PRE_VINTF_MANIFEST": "vendor/etc/vintf/manifest",
    "PRE_PERMISSIONS": "vendor/etc/permissions",
    "PRE_BIN_HW": "vendor/bin/hw",
    "PRE_LIB64": "vendor/lib64",
}


def _check_rel(rel):
    if not isinstance(rel, str) or not REL_RE.fullmatch(rel) or ".." in rel.split("/"):
        raise RuntimeError(f"unsafe camera path: {rel!r}")
    return rel


def plan_from_manifest_text(text):
    """Pure planner: parse install_device.sh manifest.tsv -> (restore_entries, remove_rels)."""
    restore_entries = []
    remove_rels = []
    for raw in str(text).splitlines():
        if not raw.strip():
            continue
        parts = raw.split("\t")
        if len(parts) != 5:
            raise RuntimeError(f"malformed manifest line (expected 5 tab-separated fields): {raw!r}")
        existed, owner, mode, sum_sha, rel = parts
        _check_rel(rel)
        if existed == "1":
            if not re.fullmatch(r"[0-9a-fA-F]{0,64}", sum_sha or ""):
                raise RuntimeError(f"invalid sha field for {rel}")
            restore_entries.append({"rel": rel, "owner": owner or "0:0", "mode": mode or "0644", "sum": (sum_sha or "").lower()})
        elif existed == "0":
            remove_rels.append(rel)
        else:
            raise RuntimeError(f"invalid existed flag in manifest: {existed!r}")
    return restore_entries, remove_rels


def plan_known_dropins(pre_lists=None, preserved_rels=None, extra_rels=None):
    """Pure planner for removing camera drop-in files on Recovery mounted p41.

    Protection rules (never delete files that belong to the pre-existing system):
    - Never touches zz930hal-prep.sh (owned by base persist layer, removed by pd.rollback()).
    - Skips any path present in pre_lists (for any of the 5 DIR_LISTS directories), so files that
      genuinely existed before #930 (e.g. a stock/custom camera.xml or libcamera.so) stay intact.
    - Skips any path present in preserved_rels (e.g. files that install_device.sh manifest just
      restored from existed=1 backups).

    extra_rels: optional additional camera-owned rel paths (e.g. files listed in a legacy
    camhal-state.json snapshot) that should be removed alongside known drop-ins (still subject
    to pre_lists/preserved_rels protection).
    """
    pre_rels = set()
    for key, dprefix in _DIR_PREFIX_BY_KEY.items():
        for name in (pre_lists or {}).get(key, []):
            if isinstance(name, str):
                pre_rels.add(name if name.startswith("vendor/") else f"{dprefix}/{name}")
    preserved = set(preserved_rels or ())

    ordered = []
    for rel in list(CAMERA_ONLY_REMOVE) + list(CAMERA_SHARED_LIB64) + list(extra_rels or []):
        _check_rel(rel)
        if rel == "vendor/bin/zz930hal-prep.sh":
            continue
        if rel in pre_rels or rel in preserved:
            continue
        ordered.append(rel)
    removes = list(dict.fromkeys(ordered))
    rmdirs = sorted(CAMERA_RMDIR_DIRS, key=lambda s: -s.count("/"))
    return removes, rmdirs


def rollback_from_p41_manifest(pd, t, backup_rel="data/vendor/cam930_backup", collect_preserved=None):
    """On Recovery mounted p41: apply install_device.sh manifest backup if present.

    Returns True if manifest rollback ran, False if no manifest exists on p41.
    """
    if ".." in backup_rel.split("/") or backup_rel.startswith("/") or not re.fullmatch(r"[A-Za-z0-9_./-]+", backup_rel):
        raise RuntimeError("unsafe backup_rel")
    read_body = "\n".join([
        f'if [ -f "$R/{backup_rel}/manifest.tsv" ]; then',
        '  echo CAM_P41_MANIFEST_FOUND',
        "  echo '===CAM_MANIFEST_BEGIN==='",
        f'  cat "$R/{backup_rel}/manifest.tsv"',
        "  echo '===CAM_MANIFEST_END==='",
        "else",
        '  echo CAM_P41_MANIFEST_ABSENT',
        "fi",
    ])
    out = pd.run_rec_script(t, pd.p41_mount_script(read_body), timeout=60)
    if "CAM_P41_MANIFEST_ABSENT" in out and "CAM_P41_MANIFEST_FOUND" not in out:
        return False
    lines_out = out.splitlines()
    in_blk = False
    manifest_lines = []
    for ln in lines_out:
        if ln.strip() == "===CAM_MANIFEST_BEGIN===":
            in_blk = True
            continue
        if ln.strip() == "===CAM_MANIFEST_END===":
            in_blk = False
            continue
        if in_blk and ln.strip():
            manifest_lines.append(ln)
    restore_entries, remove_rels = plan_from_manifest_text("\n".join(manifest_lines))

    bdir = f"$R/{backup_rel}"
    lines = [
        "set -e",
        'sha() { s=$(sha256sum "$1"); s=${s%% *}; printf "%s" "$s"; }',
    ]
    for e in restore_entries:
        rel = _check_rel(e["rel"])
        lines.append(f'[ -f "{bdir}/{rel}" ] || {{ echo CAM_BK_MISSING {rel}; exit 61; }}')
        if e["sum"]:
            lines.append(f'[ "$(sha "{bdir}/{rel}")" = "{e["sum"]}" ] || {{ echo CAM_BK_SHA_BAD {rel}; exit 62; }}')
        lines += [
            f'cp "{bdir}/{rel}" "$R/{rel}.camrtmp" || {{ echo CAM_CP_FAIL {rel}; exit 63; }}',
            f'chown "{e["owner"]}" "$R/{rel}.camrtmp"',
            f'chmod "{e["mode"]}" "$R/{rel}.camrtmp"',
            f'mv -f "$R/{rel}.camrtmp" "$R/{rel}"',
            f'echo "CAM_RESTORED_OK {rel}"',
        ]
    for rel in remove_rels:
        _check_rel(rel)
        lines += [
            f'rm -f "$R/{rel}"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] && echo "CAM_REMOVED_OK {rel}" || {{ echo CAM_STILL_EXISTS {rel}; exit 64; }}',
        ]
    lines.append(f'if [ -f "{bdir}/created_dirs.txt" ]; then while IFS= read -r cd; do case "$cd" in vendor/*) rmdir "$R/$cd" 2>/dev/null || true ;; esac; done < "{bdir}/created_dirs.txt"; fi')
    for d in CAMERA_RMDIR_DIRS:
        _check_rel(d)
        lines.append(f'if [ -d "$R/{d}" ]; then rmdir "$R/{d}" 2>/dev/null || true; fi')
    lines += [
        "sync",
        f'mv "{bdir}" "{bdir}.rolledback" 2>/dev/null || mv "{bdir}" "{bdir}.rolledback.$$" 2>/dev/null || true',
        "echo CAM_P41_MANIFEST_DONE",
    ]
    out2 = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=120)
    if collect_preserved is not None:
        for e in restore_entries:
            collect_preserved.add(e["rel"])
    pd.check("CAM_P41_MANIFEST_DONE" in out2 and "P41_MOUNT_SESSION_OK" in out2, "p41 manifest rollback not confirmed")
    for e in restore_entries:
        pd.check(f"CAM_RESTORED_OK {e['rel']}" in out2, f"not restored: {e['rel']}")
    for rel in remove_rels:
        pd.check(f"CAM_REMOVED_OK {rel}" in out2, f"not removed: {rel}")
    print(f"[camhal_layer] p41 manifest rollback OK: restored={len(restore_entries)} removed={len(remove_rels)}", flush=True)
    return True


def rollback_known_dropins(pd, t, pre_lists=None, preserved_rels=None, extra_rels=None, extra_dirs=None):
    """Remove camera drop-in files on Recovery mounted p41 before base persist rollback.

    Solves the real failure where gc5035.ko in vendor/lib/modules-930, dandelion-camera.rc/.xml,
    camera HAL binary or uncalibrated.yaml make base persist_device.rollback() abort on
    rmdir/DIR_LISTS checks mid-way. Never deletes files protected by pre_lists or preserved_rels.
    """
    remove_rels, rmdir_dirs = plan_known_dropins(pre_lists, preserved_rels=preserved_rels, extra_rels=extra_rels)
    all_dirs = list(rmdir_dirs) + [d for d in (extra_dirs or []) if d not in rmdir_dirs]
    rmdir_dirs = sorted(set(all_dirs), key=lambda s: -s.count("/"))
    lines = ["set -e"]
    for rel in remove_rels:
        _check_rel(rel)
        lines += [
            f'rm -f "$R/{rel}"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] && echo "CAM_KNOWN_RM_OK {rel}" || {{ echo CAM_KNOWN_STILL_EXISTS {rel}; exit 65; }}',
        ]
    for d in rmdir_dirs:
        _check_rel(d)
        lines.append(f'if [ -d "$R/{d}" ]; then rmdir "$R/{d}" 2>/dev/null || true; fi')
    lines += ["sync", "echo CAM_KNOWN_DONE"]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=120)
    pd.check("CAM_KNOWN_DONE" in out and "P41_MOUNT_SESSION_OK" in out, "known camera drop-in removal failed")
    for rel in remove_rels:
        pd.check(f"CAM_KNOWN_RM_OK {rel}" in out, f"camera file not removed: {rel}")
    print(f"[camhal_layer] known camera drop-ins removed: {len(remove_rels)} files (no install_device manifest on p41)", flush=True)
    return True


def rollback_camera_layer(pd, t, pre_lists=None, legacy_state_path=None):
    """Unified complete camera layer cleanup for full rollback (runs BEFORE pd.rollback()).

    Order:
      1. If manifest exists on p41 (and no explicit legacy snapshot forced): restore pre-existing
         files and remove installer-created files, collecting restored rel paths as protected.
         If an explicit legacy_state_path is given and exists, treat its recorded files/new_dirs as
         extra removal inputs (NOT using its stale camera-time pre_lists as a directory gate).
      2. Always run the protected known-drop-in sweep (plan_known_dropins) so files added after
         any snapshot/manifest (e.g. gc5035.ko, zz930-gc5035-load.sh, gc5035.yaml) are also removed.
    """
    preserved = set()
    did_manifest = False
    extra_rels, extra_dirs = [], []
    legacy_file = Path(legacy_state_path) if legacy_state_path else None

    if legacy_file is not None and legacy_file.is_file():
        _st, s_files, s_dirs = load_state(legacy_file)
        extra_rels = list(s_files)
        extra_dirs = list(s_dirs)
        print(f"[camhal_layer] using legacy snapshot {legacy_file.name} as file/dir list input ({len(extra_rels)} files)", flush=True)
    else:
        did_manifest = bool(rollback_from_p41_manifest(pd, t, collect_preserved=preserved))

    rollback_known_dropins(pd, t, pre_lists=pre_lists, preserved_rels=preserved,
                           extra_rels=extra_rels, extra_dirs=extra_dirs)

    if legacy_file is not None and legacy_file.is_file():
        dst = legacy_file.with_suffix(".rolledback.json")
        if dst.exists():
            dst = legacy_file.with_name(legacy_file.stem + f".rolledback-{int(time.time())}.json")
        try:
            legacy_file.rename(dst)
        except OSError as e:
            print(f"[camhal_layer] warning: could not archive legacy state file: {e}", flush=True)

    return {"manifest": did_manifest, "legacy_input": bool(extra_rels), "protected_preserved": len(preserved)}


SD_FSTAB_REL = "vendor/etc/fstab.redroid"


def sd_fstab_expected_line(host_addr="11240000.mmc"):
    """Exact fstab line written by tools/microsd/install_sd_fstab.sh."""
    if not isinstance(host_addr, str) or not re.fullmatch(r"[0-9a-f]{8}\.mmc", host_addr):
        raise ValueError(f"invalid SD host_addr: {host_addr!r}")
    if host_addr == "11230000.mmc":
        raise ValueError("refusing internal eMMC controller 11230000.mmc as SD host_addr")
    return f"/devices/platform/soc/{host_addr}/mmc_host/mmc1/*/block/mmcblk1 auto vfat defaults voldmanaged=sdcard1:auto,encryptable=userdata"


def _sha256_hex(b):
    import hashlib
    return hashlib.sha256(b).hexdigest()


def remove_managed_sd_fstab(pd, t, host_addr="11240000.mmc"):
    """On Recovery mounted p41, remove /vendor/etc/fstab.redroid only if it is exactly our managed line.

    Returns one of: "absent", "removed", "preserved_modified", "preserved_nonregular".
    Never deletes a symlink, non-regular file or a user-modified fstab.redroid.
    """
    line = sd_fstab_expected_line(host_addr)  # validates host_addr (incl. eMMC guard) before any I/O
    sha_no_lf = _sha256_hex(line.encode("utf-8"))
    sha_with_lf = _sha256_hex((line + "\n").encode("utf-8"))

    read_lines = [
        'target="$R/' + SD_FSTAB_REL + '"',
        'if [ ! -e "$target" ] && [ ! -L "$target" ]; then',
        '  echo "SD_FSTAB_STATE ABSENT"',
        'elif [ -L "$target" ] || [ ! -f "$target" ]; then',
        '  echo "SD_FSTAB_STATE NONREG_PRESERVED"',
        'else',
        '  s=$(sha256sum "$target"); s=${s%% *}',
        f'  if [ "$s" = "{sha_no_lf}" ] || [ "$s" = "{sha_with_lf}" ]; then',
        '    echo "SD_FSTAB_STATE MANAGED_EXACT"',
        '  else',
        '    echo "SD_FSTAB_STATE MODIFIED_PRESERVED"',
        '  fi',
        'fi',
    ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(read_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "SD fstab precheck: p41 mount session not confirmed")

    state = None
    for ln in out.splitlines():
        if ln.strip().startswith("SD_FSTAB_STATE "):
            state = ln.strip().split()[-1]
            break
    pd.check(state is not None, f"SD fstab precheck missing SD_FSTAB_STATE marker (got: {out!r})")

    if state == "ABSENT":
        print("[rollback_all] SD fstab: /vendor/etc/fstab.redroid absent, nothing to remove", flush=True)
        return "absent"
    if state == "MODIFIED_PRESERVED":
        print("[rollback_all] SD fstab: /vendor/etc/fstab.redroid differs from managed line; PRESERVED (not deleted)", flush=True)
        return "preserved_modified"
    if state == "NONREG_PRESERVED":
        print("[rollback_all] SD fstab: /vendor/etc/fstab.redroid is non-regular/symlink; PRESERVED (not deleted)", flush=True)
        return "preserved_nonregular"
    pd.check(state == "MANAGED_EXACT", f"unexpected SD fstab state: {state!r}")

    del_lines = [
        "set -e",
        'target="$R/' + SD_FSTAB_REL + '"',
        '[ -f "$target" ] && [ ! -L "$target" ] || { echo SD_FSTAB_TYPE_CHANGED; exit 71; }',
        's=$(sha256sum "$target"); s=${s%% *}',
        f'if [ "$s" != "{sha_no_lf}" ] && [ "$s" != "{sha_with_lf}" ]; then echo SD_FSTAB_SHA_CHANGED; exit 72; fi',
        f'rm -f "$target"',
        f'[ ! -e "$R/{SD_FSTAB_REL}" ] && [ ! -L "$R/{SD_FSTAB_REL}" ] || {{ echo SD_FSTAB_STILL_EXISTS; exit 73; }}',
        "sync",
        'echo "SD_FSTAB_REMOVED_OK"',
    ]
    out2 = pd.run_rec_script(t, pd.p41_mount_script("\n".join(del_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out2 and "SD_FSTAB_REMOVED_OK" in out2, "SD fstab removal not confirmed")
    print("[rollback_all] SD fstab: removed our exact managed /vendor/etc/fstab.redroid", flush=True)
    return "removed"
