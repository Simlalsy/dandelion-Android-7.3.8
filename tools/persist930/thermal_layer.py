#!/usr/bin/env python3
"""Thermal real-HAL layer cleanup for full rollback (runs on Recovery mounted p41).

userspace/hal/thermal/install_device.sh places the binary at vendor/bin/zz930-thermal-service
(outside all 5 persist_device.py DIR_LISTS directories) and rewrites ONLY the service line's
executable path inside vendor/etc/init/android.hardware.thermal@2.0-service.rc (same filename,
service name and interface lines unchanged; mock binary and VINTF XML never touched).

For clean full rollback back to stock #219 we must restore the stock mock .rc and remove our
binary BEFORE base persist_device.rollback() runs, so #219 does not point its init service at
a removed/missing thermal binary.

Fail-closed two-phase policy (zero writes in phase 1 and in global preflight):
- Only exact stock rc SHA, exact managed rc SHA and exact managed binary SHA are accepted.
- Any modified rc, modified binary, symlink or non-regular file raises ValueError BEFORE any
  write script is sent to p41.
"""
import hashlib

THERMAL_RC_REL = "vendor/etc/init/android.hardware.thermal@2.0-service.rc"
THERMAL_BIN_REL = "vendor/bin/zz930-thermal-service"

ORIG_THERMAL_RC_SHA = "cec6b703d520f92ba27d16dd50f7010af27071a248c3d418c083916c205f679c"
ORIG_THERMAL_RC_TEXT = 'service vendor.thermal-hal-2-0-mock /vendor/bin/hw/android.hardware.thermal@2.0-service.mock\n    interface android.hardware.thermal@1.0::IThermal default\n    interface android.hardware.thermal@2.0::IThermal default\n    class hal\n    user system\n    group system\n'
MANAGED_THERMAL_RC_SHA = "7c4976f08aa0804760c84f16af7b9ebba988fc5893dd82e1725e1117b475a64a"
MANAGED_THERMAL_BIN_SHA = "5eb6bfee404fd55c71c256ccc7811c28dc461b3a7468960dbd047b755c8fe46a"

assert hashlib.sha256(ORIG_THERMAL_RC_TEXT.encode("utf-8")).hexdigest() == ORIG_THERMAL_RC_SHA


def plan_thermal_rollback(states):
    """Pure planner.

    states: dict rel -> (kind, sha_or_None) where kind in 'absent'|'nonregular'|'regular'.
    Returns (restore_rc: bool, remove_bin: bool). Raises ValueError on unknown/modified state
    without producing any write action.
    """
    rc_kind, rc_sha = states.get(THERMAL_RC_REL, ("absent", None))
    bin_kind, bin_sha = states.get(THERMAL_BIN_REL, ("absent", None))
    if rc_kind != "regular":
        raise ValueError(f"Thermal rc {THERMAL_RC_REL} is not a regular file ({rc_kind}); refusing automatic rollback")
    if rc_sha not in (ORIG_THERMAL_RC_SHA, MANAGED_THERMAL_RC_SHA):
        raise ValueError(f"Thermal rc {THERMAL_RC_REL} sha {rc_sha} is neither stock nor managed; refusing automatic rollback")
    if bin_kind == "absent":
        remove_bin = False
    elif bin_kind == "regular" and bin_sha == MANAGED_THERMAL_BIN_SHA:
        remove_bin = True
    else:
        raise ValueError(f"Thermal binary {THERMAL_BIN_REL} state={bin_kind} sha={bin_sha} is modified/non-regular; refusing automatic rollback")
    restore_rc = (rc_sha == MANAGED_THERMAL_RC_SHA)
    return restore_rc, remove_bin


def _read_states(pd, t, tag_prefix):
    lines = [
        f'f="$R/{THERMAL_RC_REL}"',
        'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
        f'  echo "{tag_prefix} 0 ABSENT"',
        'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
        f'  echo "{tag_prefix} 0 NONREG"',
        'else',
        '  s=$(sha256sum "$f"); s=${s%% *}',
        f'  echo "{tag_prefix} 0 REG $s"',
        'fi',
        f'f="$R/{THERMAL_BIN_REL}"',
        'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
        f'  echo "{tag_prefix} 1 ABSENT"',
        'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
        f'  echo "{tag_prefix} 1 NONREG"',
        'else',
        '  s=$(sha256sum "$f"); s=${s%% *}',
        f'  echo "{tag_prefix} 1 REG $s"',
        'fi',
    ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "thermal layer precheck: p41 mount session not confirmed")
    rels = [THERMAL_RC_REL, THERMAL_BIN_REL]
    states = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 3 and parts[0] == tag_prefix:
            idx = int(parts[1])
            if 0 <= idx < len(rels):
                rel = rels[idx]
                tag = parts[2]
                if tag == "ABSENT":
                    states[rel] = ("absent", None)
                elif tag == "NONREG":
                    states[rel] = ("nonregular", None)
                elif tag == "REG" and len(parts) >= 4:
                    states[rel] = ("regular", parts[3])
    for rel in rels:
        pd.check(rel in states, f"thermal layer missing status for {rel}")
    return states


def precheck_thermal_layer(pd, t):
    """Read-only preflight (zero p41 writes) used in rollback_all.py global preflight."""
    states = _read_states(pd, t, "TH_PRE_ST")
    restore_rc, remove_bin = plan_thermal_rollback(states)
    return {"restore_rc": restore_rc, "remove_bin": remove_bin}


def rollback_thermal_layer(pd, t):
    """Restore stock mock .rc and remove managed thermal binary before pd.rollback()."""
    states = _read_states(pd, t, "TH_ST")
    restore_rc, remove_bin = plan_thermal_rollback(states)  # raises ValueError before any write
    if not restore_rc and not remove_bin:
        print("[rollback_all] Thermal HAL layer: stock/absent, nothing to restore", flush=True)
        return "absent"

    want_rc_sha = MANAGED_THERMAL_RC_SHA if restore_rc else ORIG_THERMAL_RC_SHA
    lines = [
        "set -e",
        f'rc="$R/{THERMAL_RC_REL}"',
        f'bin="$R/{THERMAL_BIN_REL}"',
        's=$(sha256sum "$rc"); s=${s%% *}',
        f'[ "$s" = "{want_rc_sha}" ] || {{ echo "TH_RC_CHANGED"; exit 81; }}',
        '[ -f "$rc" ] && [ ! -L "$rc" ] || { echo "TH_RC_TYPE_CHANGED"; exit 82; }',
    ]
    if restore_rc:
        rc_lines = ORIG_THERMAL_RC_TEXT.splitlines()
        printf_lines = ["printf '%s\\n' '" + ln.replace("'", "'\\''") + "'" for ln in rc_lines]
        tmp = f"$R/{THERMAL_RC_REL}.dandth.tmp"
        lines += [
            f'rm -f "{tmp}"',
            "(" + "; ".join(printf_lines) + f') > "{tmp}"',
            f'[ "$(sha256sum "{tmp}" | cut -d" " -f1)" = "{ORIG_THERMAL_RC_SHA}" ] || {{ rm -f "{tmp}"; echo "TH_TMP_SHA_BAD"; exit 83; }}',
            f'chown 0:0 "{tmp}" 2>/dev/null || true',
            f'chmod 0644 "{tmp}"',
            f'mv -f "{tmp}" "$rc"',
            f'[ "$(sha256sum "$rc" | cut -d" " -f1)" = "{ORIG_THERMAL_RC_SHA}" ] && echo "TH_RC_RESTORED_OK"',
        ]
    if remove_bin:
        lines += [
            'if [ -e "$bin" ]; then',
            '    [ -f "$bin" ] && [ ! -L "$bin" ] || { echo "TH_BIN_TYPE_CHANGED"; exit 84; }',
            f'    [ "$(sha256sum "$bin" | cut -d" " -f1)" = "{MANAGED_THERMAL_BIN_SHA}" ] || {{ echo "TH_BIN_SHA_CHANGED"; exit 85; }}',
            '    rm -f "$bin"',
            'fi',
            f'[ ! -e "$R/{THERMAL_BIN_REL}" ] && [ ! -L "$R/{THERMAL_BIN_REL}" ] && echo "TH_BIN_REMOVED_OK"',
        ]
    lines += ["sync"]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=90)
    pd.check("P41_MOUNT_SESSION_OK" in out, "thermal layer rollback mount session not confirmed")
    if restore_rc:
        pd.check("TH_RC_RESTORED_OK" in out, "thermal original rc restore not confirmed")
    if remove_bin:
        pd.check("TH_BIN_REMOVED_OK" in out, "thermal binary removal not confirmed")
    print(f"[rollback_all] Thermal HAL layer restored: restore_rc={restore_rc} remove_bin={remove_bin}", flush=True)
    return "restored"
