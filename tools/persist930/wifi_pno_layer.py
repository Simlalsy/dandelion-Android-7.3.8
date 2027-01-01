#!/usr/bin/env python3
"""Wi-Fi PNO vendor static RRO layer cleanup for full rollback (Recovery mounted p41).

userspace/wifi-pno-overlay/install_device.sh places one NEW file on p41:
  - vendor/overlay/zz930WifiPnoOverlay/zz930WifiPnoOverlay.apk
    (outside persist_device DIR_LISTS; plus its NEW parent directory)

For clean full rollback to stock #219 the exact-SHA-matching file (and the
now-empty managed directory) is removed before base persist_device.rollback()
runs. Fail-closed: any modified/non-regular/symlink target raises ValueError
before any write script is sent to p41 (global preflight is read-only).
"""

RRO_REL = "vendor/overlay/zz930WifiPnoOverlay/zz930WifiPnoOverlay.apk"
RRO_DIR_REL = "vendor/overlay/zz930WifiPnoOverlay"
MANAGED_RRO_SHA = "e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2"

_TARGETS = ((RRO_REL, MANAGED_RRO_SHA),)


def plan_wifi_pno_rollback(states):
    """Pure planner: return list of rel paths safe to remove. Raises ValueError on dirty state.

    states: dict rel -> (kind, sha_or_None) with kind in 'absent'|'nonregular'|'regular'.
    """
    to_remove = []
    for rel, exp_sha in _TARGETS:
        kind, sha = states.get(rel, ("absent", None))
        if kind == "absent":
            continue
        if kind == "regular" and sha == exp_sha:
            to_remove.append(rel)
        else:
            raise ValueError(
                f"wifi-pno overlay file {rel} state={kind} sha={sha} is modified/non-regular; "
                "refusing automatic rollback (zero writes)"
            )
    return to_remove


def _read_states(pd, t, tag_prefix):
    lines = []
    for idx, (rel, _) in enumerate(_TARGETS):
        lines += [
            f'f="$R/{rel}"',
            'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
            f'  echo "{tag_prefix} {idx} ABSENT"',
            'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
            f'  echo "{tag_prefix} {idx} NONREG"',
            'else',
            '  s=$(sha256sum "$f"); s=${s%% *}',
            f'  echo "{tag_prefix} {idx} REG $s"',
            'fi',
        ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "wifi_pno layer: p41 mount session not confirmed")
    states = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 3 and parts[0] == tag_prefix:
            idx = int(parts[1])
            if 0 <= idx < len(_TARGETS):
                rel = _TARGETS[idx][0]
                tag = parts[2]
                if tag == "ABSENT":
                    states[rel] = ("absent", None)
                elif tag == "NONREG":
                    states[rel] = ("nonregular", None)
                elif tag == "REG" and len(parts) >= 4:
                    states[rel] = ("regular", parts[3])
    for rel, _ in _TARGETS:
        pd.check(rel in states, f"wifi_pno layer missing status for {rel}")
    return states


def precheck_wifi_pno_layer(pd, t):
    """Read-only preflight (zero p41 writes) used in rollback_all.py global preflight."""
    states = _read_states(pd, t, "WP_PRE_ST")
    to_remove = plan_wifi_pno_rollback(states)
    return {"to_remove": to_remove}


def rollback_wifi_pno_layer(pd, t):
    """Remove exact managed Wi-Fi PNO RRO APK (and empty dir) before pd.rollback()."""
    states = _read_states(pd, t, "WP_ST")
    to_remove = plan_wifi_pno_rollback(states)  # raises ValueError BEFORE any write script
    if not to_remove:
        print("[rollback_all] wifi-pno overlay layer: absent, nothing to remove", flush=True)
        return "absent"

    lines = ["set -e"]
    for idx, rel in enumerate(to_remove):
        exp_sha = MANAGED_RRO_SHA
        lines += [
            f'f="$R/{rel}"',
            '[ -f "$f" ] && [ ! -L "$f" ] || { echo "WP_TYPE_CHANGED"; exit 81; }',
            f'[ "$(sha256sum "$f" | cut -d" " -f1)" = "{exp_sha}" ] || {{ echo "WP_SHA_CHANGED"; exit 82; }}',
            f'rm -f "$R/{rel}"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] && echo "WP_RM_{idx}_OK"',
        ]
    lines += [
        f'rmdir "$R/{RRO_DIR_REL}" 2>/dev/null || true',
        'echo "WP_ALL_REMOVED_OK"',
        "sync",
    ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=90)
    pd.check("P41_MOUNT_SESSION_OK" in out and "WP_ALL_REMOVED_OK" in out, "wifi_pno removal not confirmed")
    print(f"[rollback_all] wifi-pno overlay layer removed {len(to_remove)} file(s)", flush=True)
    return "removed"
