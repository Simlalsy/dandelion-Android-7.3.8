#!/usr/bin/env python3
"""Hardware feature XML drop-in cleanup for full rollback (runs on Recovery mounted p41).

userspace/hardware-features/install_device.sh adds two drop-ins under vendor/etc/permissions/.
Because vendor/etc/permissions is one of persist_device.py's strict DIR_LISTS directories,
these files must be removed BEFORE base pd.rollback() or pd.rollback() will find extra entries
in DIR_LISTS and abort midway after already modifying p41.

Fail-closed policy (identical safety model to hostapd_layer.py):
- Phase 1 only reads file type and sha256 (zero p41 writes).
- Only exact regular files whose SHA-256 matches the managed XMLs are deleted.
- If any managed path exists with modified bytes, symlink or non-regular type, raise ValueError
  BEFORE any write script is sent (leaving p41 completely untouched by this step and stopping
  rollback_all.py before base pd.rollback() runs).
- Phase 2 re-checks regular non-symlink and sha256 immediately before each rm and verifies removal.
"""

FEATURE_XML_CAMERA_TOUCH_REL = "vendor/etc/permissions/zz930-camera-and-touch.xml"
FEATURE_XML_UNAVAILABLE_REL = "vendor/etc/permissions/zz930-unavailable-sensors.xml"

FEATURE_XML_MANAGED_SHA256 = {
    FEATURE_XML_CAMERA_TOUCH_REL: "b48e6217a9a4163aaccfc099f69cf8b21b2e0a0394cdca440605952fdc1f751b",
    FEATURE_XML_UNAVAILABLE_REL: "4441ab144eb78d0c12bf01e582895599f82bd68b273dfe59a18f8ecd740d85d9",
}


def plan_feature_xml_removal(states):
    """Pure planner. states maps rel -> (kind, sha_or_None), kind in {'absent','nonregular','regular'}."""
    ordered = [FEATURE_XML_CAMERA_TOUCH_REL, FEATURE_XML_UNAVAILABLE_REL]
    remove = []
    bad = []
    for rel in ordered:
        kind, sha = states.get(rel, ("absent", None))
        if kind == "absent":
            continue
        if kind != "regular":
            bad.append(f"{rel} (non-regular/symlink)")
            continue
        if sha != FEATURE_XML_MANAGED_SHA256[rel]:
            bad.append(f"{rel} (sha256 mismatch)")
            continue
        remove.append(rel)
    if bad:
        raise ValueError("Hardware feature XML drop-ins modified or non-regular; refusing base rollback. "
                         "Restore via userspace/hardware-features/install_device.sh rollback or remove manually: "
                         + ", ".join(bad))
    return sorted(remove)


def precheck_feature_xmls(pd, t):
    """Read-only preflight for full rollback: validate modified/symlink state WITHOUT any p41 write."""
    rels = [FEATURE_XML_CAMERA_TOUCH_REL, FEATURE_XML_UNAVAILABLE_REL]
    read_lines = []
    for i, rel in enumerate(rels):
        read_lines += [
            f'f="$R/{rel}"',
            'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
            f'  echo "FX_PRE_ST {i} ABSENT"',
            'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
            f'  echo "FX_PRE_ST {i} NONREG"',
            'else',
            '  s=$(sha256sum "$f"); s=${s%% *}',
            f'  echo "FX_PRE_ST {i} REG $s"',
            'fi',
        ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(read_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "feature XML preflight: p41 mount session not confirmed")
    states = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 3 and parts[0] == "FX_PRE_ST":
            rel = rels[int(parts[1])]
            if parts[2] == "ABSENT":
                states[rel] = ("absent", None)
            elif parts[2] == "NONREG":
                states[rel] = ("nonregular", None)
            elif parts[2] == "REG" and len(parts) >= 4:
                states[rel] = ("regular", parts[3])
    for rel in rels:
        pd.check(rel in states, f"feature XML preflight missing status for {rel}")
    remove_rels = plan_feature_xml_removal(states)
    return remove_rels


def rollback_feature_xmls(pd, t):
    """Remove our managed feature XML drop-ins on Recovery mounted p41 before pd.rollback().

    Returns "absent" (none present) or "removed" (all present matching files removed).
    Raises ValueError (before any write) on modified/non-regular files, or RuntimeError via pd.check
    on unconfirmed removal.
    """
    rels = [FEATURE_XML_CAMERA_TOUCH_REL, FEATURE_XML_UNAVAILABLE_REL]
    read_lines = []
    for i, rel in enumerate(rels):
        read_lines += [
            f'f="$R/{rel}"',
            'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
            f'  echo "FX_ST {i} ABSENT"',
            'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
            f'  echo "FX_ST {i} NONREG"',
            'else',
            '  s=$(sha256sum "$f"); s=${s%% *}',
            f'  echo "FX_ST {i} REG $s"',
            'fi',
        ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(read_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "feature XML precheck: p41 mount session not confirmed")

    states = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 3 and parts[0] == "FX_ST":
            rel = rels[int(parts[1])]
            tag = parts[2]
            if tag == "ABSENT":
                states[rel] = ("absent", None)
            elif tag == "NONREG":
                states[rel] = ("nonregular", None)
            elif tag == "REG" and len(parts) >= 4:
                states[rel] = ("regular", parts[3])
    for rel in rels:
        pd.check(rel in states, f"feature XML precheck missing status for {rel}")

    remove_rels = plan_feature_xml_removal(states)  # raises ValueError before any write if bad
    if not remove_rels:
        print("[rollback_all] Hardware feature XML drop-ins: absent, nothing to remove", flush=True)
        return "absent"

    del_lines = ["set -e"]
    for rel in remove_rels:
        want_sha = FEATURE_XML_MANAGED_SHA256[rel]
        del_lines += [
            f'f="$R/{rel}"',
            '[ -f "$f" ] && [ ! -L "$f" ] || { echo "FX_TYPE_CHANGED"; exit 91; }',
            's=$(sha256sum "$f"); s=${s%% *}',
            f'[ "$s" = "{want_sha}" ] || {{ echo "FX_SHA_CHANGED {rel}"; exit 92; }}',
            'rm -f "$f"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] || {{ echo "FX_STILL_EXISTS {rel}"; exit 93; }}',
            f'echo "FX_RM_OK {rel}"',
        ]
    del_lines += ["sync", "echo FX_ALL_REMOVED"]
    out2 = pd.run_rec_script(t, pd.p41_mount_script("\n".join(del_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out2 and "FX_ALL_REMOVED" in out2, "feature XML drop-in removal not confirmed")
    for rel in remove_rels:
        pd.check(f"FX_RM_OK {rel}" in out2, f"feature XML removal missing marker for {rel}")
    print(f"[rollback_all] Hardware feature XML drop-ins removed: {len(remove_rels)} files", flush=True)
    return "removed"
