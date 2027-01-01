#!/usr/bin/env python3
"""SoftAP hostapd drop-in cleanup for full rollback (runs on Recovery mounted p41).

rollback_all.py calls rollback_hostapd_dropins(pd, t) BEFORE persist_device.rollback() so
files added by userspace/wifi/softap/install_device.sh (or manual install) do not leave
vendor/bin/hw, vendor/etc/init or vendor/etc/vintf/manifest differing from pre_lists and
making base rollback abort mid-way on DIR_LISTS mismatch.

Safety rules:
- Two-phase on-device probe: phase 1 only reads sha256/type, zero writes.
- Only exact regular files whose SHA-256 matches our built artifacts are removed.
- If any managed path exists with different bytes (user-modified/custom hostapd), symlink or
  non-regular type, raise RuntimeError BEFORE any p41 write script is sent (fail closed before
  base rollback mutates p41). Clean or restore it via install_device.sh rollback first.
- Each removal re-verifies regular non-symlink type and SHA-256 immediately before rm.
"""
import hashlib

HOSTAPD_BIN_REL = "vendor/bin/hw/hostapd"
HOSTAPD_RC_REL = "vendor/etc/init/android.hardware.wifi.hostapd-service.rc"
HOSTAPD_XML_REL = "vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml"

HOSTAPD_MANAGED_SHA256 = {
    HOSTAPD_BIN_REL: "ce3cd3430c1e21529fc03b0c0d07342d632a211b79ce464db89e7be717e63b09",
    HOSTAPD_RC_REL: "0293b96e31e1896827f05a600a42fa3f90360c425723a52a1655da939b0ad3fd",
    HOSTAPD_XML_REL: "e49dd87399a00da3ffb42377203d16734c5b5b462e3593b699e31e3ac6597188",
}


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plan_hostapd_removal(states):
    """Pure planner.

    states: dict mapping rel -> (kind, sha_hex_or_None), kind in {"absent", "nonregular", "regular"}.
    Returns (remove_rels_sorted, non_absent_preserved_sorted) or raises ValueError on modified files.
    """
    ordered = [HOSTAPD_BIN_REL, HOSTAPD_RC_REL, HOSTAPD_XML_REL]
    remove = []
    bad = []
    for rel in ordered:
        kind, sha = states.get(rel, ("absent", None))
        if kind == "absent":
            continue
        if kind != "regular":
            bad.append(f"{rel} (non-regular/symlink)")
            continue
        if sha != HOSTAPD_MANAGED_SHA256[rel]:
            bad.append(f"{rel} (sha256 mismatch)")
            continue
        remove.append(rel)
    if bad:
        raise ValueError("Hostapd drop-ins modified or non-regular; refusing base rollback. "
                         "Run userspace/wifi/softap/install_device.sh rollback first or restore originals: "
                         + ", ".join(bad))
    return sorted(remove)


def precheck_hostapd_dropins(pd, t):
    """Read-only preflight for full rollback: validate modified/symlink state WITHOUT any p41 write."""
    rels = [HOSTAPD_BIN_REL, HOSTAPD_RC_REL, HOSTAPD_XML_REL]
    read_lines = []
    for i, rel in enumerate(rels):
        read_lines += [
            f'f="$R/{rel}"',
            'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
            f'  echo "HAP_PRE_ST {i} ABSENT"',
            'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
            f'  echo "HAP_PRE_ST {i} NONREG"',
            'else',
            '  s=$(sha256sum "$f"); s=${s%% *}',
            f'  echo "HAP_PRE_ST {i} REG $s"',
            'fi',
        ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(read_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "hostapd preflight: p41 mount session not confirmed")
    states = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 3 and parts[0] == "HAP_PRE_ST":
            rel = rels[int(parts[1])]
            if parts[2] == "ABSENT":
                states[rel] = ("absent", None)
            elif parts[2] == "NONREG":
                states[rel] = ("nonregular", None)
            elif parts[2] == "REG" and len(parts) >= 4:
                states[rel] = ("regular", parts[3])
    for rel in rels:
        pd.check(rel in states, f"hostapd preflight missing status for {rel}")
    remove_rels = plan_hostapd_removal(states)  # raises ValueError before any write if bad
    return remove_rels


def rollback_hostapd_dropins(pd, t):
    """Remove our exact managed hostapd drop-ins on Recovery mounted p41 before pd.rollback().

    Returns "absent" (none of the 3 present) or "removed" (all present matching files removed).
    Raises RuntimeError/ValueError without writing if any present file is modified/non-regular or
    removal confirmation is missing.
    """
    rels = [HOSTAPD_BIN_REL, HOSTAPD_RC_REL, HOSTAPD_XML_REL]
    read_lines = []
    for i, rel in enumerate(rels):
        read_lines += [
            f'f="$R/{rel}"',
            'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
            f'  echo "HAP_ST {i} ABSENT"',
            'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
            f'  echo "HAP_ST {i} NONREG"',
            'else',
            '  s=$(sha256sum "$f"); s=${s%% *}',
            f'  echo "HAP_ST {i} REG $s"',
            'fi',
        ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(read_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "hostapd drop-in precheck: p41 mount session not confirmed")

    states = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 3 and parts[0] == "HAP_ST":
            idx = int(parts[1])
            rel = rels[idx]
            tag = parts[2]
            if tag == "ABSENT":
                states[rel] = ("absent", None)
            elif tag == "NONREG":
                states[rel] = ("nonregular", None)
            elif tag == "REG" and len(parts) >= 4:
                states[rel] = ("regular", parts[3])
    for rel in rels:
        pd.check(rel in states, f"hostapd precheck missing status for {rel}")

    remove_rels = plan_hostapd_removal(states)  # raises ValueError before any write if modified/nonreg
    if not remove_rels:
        print("[rollback_all] SoftAP hostapd drop-ins: absent, nothing to remove", flush=True)
        return "absent"

    del_lines = ["set -e"]
    for rel in remove_rels:
        want_sha = HOSTAPD_MANAGED_SHA256[rel]
        del_lines += [
            f'f="$R/{rel}"',
            '[ -f "$f" ] && [ ! -L "$f" ] || { echo "HAP_TYPE_CHANGED"; exit 81; }',
            's=$(sha256sum "$f"); s=${s%% *}',
            f'[ "$s" = "{want_sha}" ] || {{ echo "HAP_SHA_CHANGED {rel}"; exit 82; }}',
            'rm -f "$f"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] || {{ echo "HAP_STILL_EXISTS {rel}"; exit 83; }}',
            f'echo "HAP_RM_OK {rel}"',
        ]
    del_lines += ["sync", "echo HAP_ALL_REMOVED"]
    out2 = pd.run_rec_script(t, pd.p41_mount_script("\n".join(del_lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out2 and "HAP_ALL_REMOVED" in out2, "hostapd drop-in removal not confirmed")
    for rel in remove_rels:
        pd.check(f"HAP_RM_OK {rel}" in out2, f"hostapd drop-in removal missing marker for {rel}")
    print(f"[rollback_all] SoftAP hostapd drop-ins removed: {len(remove_rels)} files", flush=True)
    return "removed"
