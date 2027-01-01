#!/usr/bin/env python3
"""Runtime performance tuning layer cleanup for full rollback (Recovery mounted p41).

userspace/perf-tuning/install_device.sh places two NEW files on p41:
  - vendor/bin/zz930-perf-tuning.sh     (outside persist_device DIR_LISTS)
  - vendor/etc/init/zz930-perf-tuning.rc (inside vendor/etc/init, a managed DIR_LISTS dir)

For clean full rollback to stock #219 both exact-SHA-matching files are removed before
base persist_device.rollback() runs. Fail-closed: any modified/non-regular/symlink target
raises ValueError before any write script is sent to p41 (global preflight is read-only).
"""

SH_REL = "vendor/bin/zz930-perf-tuning.sh"
RC_REL = "vendor/etc/init/zz930-perf-tuning.rc"
MANAGED_SH_SHA = "067e03be91a04bb6ba3ae25636fb1f3dfa8bfb1241841e39b490ba0827bd4ffa"
MANAGED_RC_SHA = "20fd27ca9805f35b6542c1cf139314806f6b80aa0b984586bc6e34aacce7deff"

_TARGETS = ((SH_REL, MANAGED_SH_SHA), (RC_REL, MANAGED_RC_SHA))


def plan_perf_tuning_rollback(states):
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
                f"perf-tuning file {rel} state={kind} sha={sha} is modified/non-regular; "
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
    pd.check("P41_MOUNT_SESSION_OK" in out, "perf_tuning layer: p41 mount session not confirmed")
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
        pd.check(rel in states, f"perf_tuning layer missing status for {rel}")
    return states


def precheck_perf_tuning_layer(pd, t):
    """Read-only preflight (zero p41 writes) used in rollback_all.py global preflight."""
    states = _read_states(pd, t, "PF_PRE_ST")
    to_remove = plan_perf_tuning_rollback(states)
    return {"to_remove": to_remove}


def rollback_perf_tuning_layer(pd, t):
    """Remove exact managed perf-tuning drop-ins before pd.rollback()."""
    states = _read_states(pd, t, "PF_ST")
    to_remove = plan_perf_tuning_rollback(states)  # raises ValueError BEFORE any write script
    if not to_remove:
        print("[rollback_all] perf-tuning layer: absent, nothing to remove", flush=True)
        return "absent"

    lines = ["set -e"]
    for idx, rel in enumerate(to_remove):
        exp_sha = MANAGED_SH_SHA if rel == SH_REL else MANAGED_RC_SHA
        lines += [
            f'f="$R/{rel}"',
            '[ -f "$f" ] && [ ! -L "$f" ] || { echo "PF_TYPE_CHANGED"; exit 81; }',
            f'[ "$(sha256sum "$f" | cut -d" " -f1)" = "{exp_sha}" ] || {{ echo "PF_SHA_CHANGED"; exit 82; }}',
            f'rm -f "$R/{rel}"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] && echo "PF_RM_{idx}_OK"',
        ]
    lines += ['echo "PF_ALL_REMOVED_OK"', "sync"]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=90)
    pd.check("P41_MOUNT_SESSION_OK" in out and "PF_ALL_REMOVED_OK" in out, "perf_tuning removal not confirmed")
    print(f"[rollback_all] perf-tuning layer removed {len(to_remove)} file(s)", flush=True)
    return "removed"
