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
        rel = entry[0] if isinstance(entry, (list, tuple)) else entry["rel"]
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
