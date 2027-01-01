#!/usr/bin/env python3
"""Real AIDL Power HAL layer cleanup for full rollback (runs on Recovery mounted p41).

userspace/hal/power/install_device.sh places the binary at vendor/bin/zz930-power-service
(outside all 5 persist_device.py DIR_LISTS directories) and rewrites vendor/etc/init/power-default.rc
(service name vendor.power-default kept, path -> /vendor/bin/zz930-power-service, user root,
group root, stdio_to_kmsg). The original placeholder binary vendor/bin/hw/android.hardware.power-service.example
and VINTF fragment vendor/etc/vintf/manifest/power-default.xml are never touched.

For clean full rollback back to stock #219 we must restore the stock .rc and remove our binary
BEFORE base persist_device.rollback() runs, so #219 does not point its init service at a
removed/missing power binary.

Fail-closed two-phase policy (zero writes in phase 1 and in global preflight):
- Only exact stock rc SHA, exact managed rc SHA and exact managed binary SHA are accepted.
- Any modified rc, modified binary, symlink or non-regular file raises ValueError BEFORE any
  write script is sent to p41.
"""
import hashlib

POWER_RC_REL = "vendor/etc/init/power-default.rc"
POWER_BIN_REL = "vendor/bin/zz930-power-service"

ORIG_POWER_RC_SHA = "12326790b57d19de204ad26bfd9f12381c1b9d6becf0409686cce6dcdb2d8c70"
ORIG_POWER_RC_TEXT = 'service vendor.power-default /vendor/bin/hw/android.hardware.power-service.example\n    class hal\n    user nobody\n    group system\n'
MANAGED_POWER_RC_SHA = "85a1507377bd73d93e018aebb19f97302142ac697a9036a5dc6249a96cb04954"
MANAGED_POWER_BIN_SHA = "063db8d1ceb69eb76d22298de6b43c793f13036e1b9d534126bf5cb014beebdb"

assert hashlib.sha256(ORIG_POWER_RC_TEXT.encode("utf-8")).hexdigest() == ORIG_POWER_RC_SHA


def plan_power_rollback(states):
    """Pure planner.

    states: dict rel -> (kind, sha_or_None) where kind in 'absent'|'nonregular'|'regular'.
    Returns (restore_rc: bool, remove_bin: bool). Raises ValueError on unknown/modified state
    without producing any write action.
    """
    rc_kind, rc_sha = states.get(POWER_RC_REL, ("absent", None))
    bin_kind, bin_sha = states.get(POWER_BIN_REL, ("absent", None))
    if rc_kind != "regular":
        raise ValueError(f"Power rc {POWER_RC_REL} is not a regular file ({rc_kind}); refusing automatic rollback")
    if rc_sha not in (ORIG_POWER_RC_SHA, MANAGED_POWER_RC_SHA):
        raise ValueError(f"Power rc {POWER_RC_REL} sha {rc_sha} is neither stock nor managed; refusing automatic rollback")
    if bin_kind == "absent":
        remove_bin = False
    elif bin_kind == "regular" and bin_sha == MANAGED_POWER_BIN_SHA:
        remove_bin = True
    else:
        raise ValueError(f"Power binary {POWER_BIN_REL} state={bin_kind} sha={bin_sha} is modified/non-regular; refusing automatic rollback")
    restore_rc = (rc_sha == MANAGED_POWER_RC_SHA)
    return restore_rc, remove_bin


def _read_states(pd, t, tag_prefix):
    lines = [
        f'f="$R/{POWER_RC_REL}"',
        'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
        f'  echo "{tag_prefix} 0 ABSENT"',
        'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
        f'  echo "{tag_prefix} 0 NONREG"',
        'else',
        '  s=$(sha256sum "$f"); s=${s%% *}',
        f'  echo "{tag_prefix} 0 REG $s"',
        'fi',
        f'f="$R/{POWER_BIN_REL}"',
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
    pd.check("P41_MOUNT_SESSION_OK" in out, "power layer precheck: p41 mount session not confirmed")
    rels = [POWER_RC_REL, POWER_BIN_REL]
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
        pd.check(rel in states, f"power layer missing status for {rel}")
    return states


def precheck_power_layer(pd, t):
    """Read-only preflight (zero p41 writes) used in rollback_all.py global preflight."""
    states = _read_states(pd, t, "PW_PRE_ST")
    restore_rc, remove_bin = plan_power_rollback(states)
    return {"restore_rc": restore_rc, "remove_bin": remove_bin}


def rollback_power_layer(pd, t):
    """Restore stock .rc and remove managed power binary before pd.rollback()."""
    states = _read_states(pd, t, "PW_ST")
    restore_rc, remove_bin = plan_power_rollback(states)  # raises ValueError before any write
    if not restore_rc and not remove_bin:
        print("[rollback_all] Power HAL layer: stock/absent, nothing to restore", flush=True)
        return "absent"

    want_rc_sha = MANAGED_POWER_RC_SHA if restore_rc else ORIG_POWER_RC_SHA
    lines = [
        "set -e",
        f'rc="$R/{POWER_RC_REL}"',
        f'bin="$R/{POWER_BIN_REL}"',
        's=$(sha256sum "$rc"); s=${s%% *}',
        f'[ "$s" = "{want_rc_sha}" ] || {{ echo "PW_RC_CHANGED"; exit 81; }}',
        '[ -f "$rc" ] && [ ! -L "$rc" ] || { echo "PW_RC_TYPE_CHANGED"; exit 82; }',
    ]
    if restore_rc:
        rc_lines = ORIG_POWER_RC_TEXT.splitlines()
        printf_lines = ["printf '%s\\n' '" + ln.replace("'", "'\\''") + "'" for ln in rc_lines]
        tmp = f"$R/{POWER_RC_REL}.dandpw.tmp"
        lines += [
            f'rm -f "{tmp}"',
            "(" + "; ".join(printf_lines) + f') > "{tmp}"',
            f'[ "$(sha256sum "{tmp}" | cut -d" " -f1)" = "{ORIG_POWER_RC_SHA}" ] || {{ rm -f "{tmp}"; echo "PW_TMP_SHA_BAD"; exit 83; }}',
            f'chown 0:0 "{tmp}" 2>/dev/null || true',
            f'chmod 0644 "{tmp}"',
            f'mv -f "{tmp}" "$rc"',
            f'[ "$(sha256sum "$rc" | cut -d" " -f1)" = "{ORIG_POWER_RC_SHA}" ] && echo "PW_RC_RESTORED_OK"',
        ]
    if remove_bin:
        lines += [
            'if [ -e "$bin" ]; then',
            '    [ -f "$bin" ] && [ ! -L "$bin" ] || { echo "PW_BIN_TYPE_CHANGED"; exit 84; }',
            f'    [ "$(sha256sum "$bin" | cut -d" " -f1)" = "{MANAGED_POWER_BIN_SHA}" ] || {{ echo "PW_BIN_SHA_CHANGED"; exit 85; }}',
            '    rm -f "$bin"',
            'fi',
            f'[ ! -e "$R/{POWER_BIN_REL}" ] && [ ! -L "$R/{POWER_BIN_REL}" ] && echo "PW_BIN_REMOVED_OK"',
        ]
    lines += ["sync"]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=90)
    pd.check("P41_MOUNT_SESSION_OK" in out, "power layer rollback mount session not confirmed")
    if restore_rc:
        pd.check("PW_RC_RESTORED_OK" in out, "power original rc restore not confirmed")
    if remove_bin:
        pd.check("PW_BIN_REMOVED_OK" in out, "power binary removal not confirmed")
    print(f"[rollback_all] Power HAL layer restored: restore_rc={restore_rc} remove_bin={remove_bin}", flush=True)
    return "restored"
