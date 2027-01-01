#!/usr/bin/env python3
"""cgroup v2 cpuset vendor overlay cleanup for full rollback (Recovery mounted p41).

userspace/cgroup-cpuset/install_device.sh places two NEW AOSP libprocessgroup vendor overlay
files directly in vendor/etc root (outside persist_device.py's 5 DIR_LISTS directories and
outside every other layer's managed paths):
  - vendor/etc/cgroups.json
  - vendor/etc/task_profiles.json

Neither file existed on stock #219 or stock Redroid /vendor. To keep full rollback to #219
100% clean and zero-write-atomic on foreign modifications, rollback_all.py prechecks both
files in its global read-only preflight and removes only exact SHA-matching managed files
before base persist_device.rollback() runs.
"""

CG_REL = "vendor/etc/cgroups.json"
TP_REL = "vendor/etc/task_profiles.json"
MANAGED_CG_SHA = "3d48a6252520d2b89cc1a46906c6928757b6cc4e22f032e5cc255f086c1e4aaa"
MANAGED_TP_SHA = "f39bd4d6a52a70f7015213d0ac6d295c8296b81db6a97ec25f63c6abdcf21854"

_TARGETS = ((CG_REL, MANAGED_CG_SHA), (TP_REL, MANAGED_TP_SHA))


def plan_cpuset_cgroup_rollback(states):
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
                f"cpuset/cgroup overlay {rel} state={kind} sha={sha} is modified/non-regular; "
                "refusing automatic rollback (zero writes)"
            )
    return to_remove


def _read_states(pd, t, tag_prefix):
    lines = []
    for idx, (rel, _) in enumerate(_TARGETS):
        lines += [
            f'f="$R/{rel}"',
            f'if [ ! -e "$f" ] && [ ! -L "$f" ]; then',
            f'  echo "{tag_prefix} {idx} ABSENT"',
            'elif [ -L "$f" ] || [ ! -f "$f" ]; then',
            f'  echo "{tag_prefix} {idx} NONREG"',
            'else',
            '  s=$(sha256sum "$f"); s=${s%% *}',
            f'  echo "{tag_prefix} {idx} REG $s"',
            'fi',
        ]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=60)
    pd.check("P41_MOUNT_SESSION_OK" in out, "cpuset_cgroup layer: p41 mount session not confirmed")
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
        pd.check(rel in states, f"cpuset_cgroup layer missing status for {rel}")
    return states


def precheck_cpuset_cgroup_layer(pd, t):
    """Read-only preflight (zero p41 writes) used in rollback_all.py global preflight."""
    states = _read_states(pd, t, "CP_PRE_ST")
    to_remove = plan_cpuset_cgroup_rollback(states)
    return {"to_remove": to_remove}


def rollback_cpuset_cgroup_layer(pd, t):
    """Remove exact managed vendor cgroup/task_profile JSONs before pd.rollback()."""
    states = _read_states(pd, t, "CP_ST")
    to_remove = plan_cpuset_cgroup_rollback(states)  # raises ValueError BEFORE any write script
    if not to_remove:
        print("[rollback_all] cpuset/cgroup overlay layer: absent, nothing to remove", flush=True)
        return "absent"

    lines = ["set -e"]
    for idx, rel in enumerate(to_remove):
        exp_sha = MANAGED_CG_SHA if rel == CG_REL else MANAGED_TP_SHA
        lines += [
            f'f="$R/{rel}"',
            '[ -f "$f" ] && [ ! -L "$f" ] || { echo "CP_TYPE_CHANGED"; exit 81; }',
            f'[ "$(sha256sum "$f" | cut -d" " -f1)" = "{exp_sha}" ] || {{ echo "CP_SHA_CHANGED"; exit 82; }}',
            f'rm -f "$R/{rel}"',
            f'[ ! -e "$R/{rel}" ] && [ ! -L "$R/{rel}" ] && echo "CP_RM_{idx}_OK"',
        ]
    lines += ['echo "CP_ALL_REMOVED_OK"', "sync"]
    out = pd.run_rec_script(t, pd.p41_mount_script("\n".join(lines)), timeout=90)
    pd.check("P41_MOUNT_SESSION_OK" in out and "CP_ALL_REMOVED_OK" in out, "cpuset_cgroup removal not confirmed")
    print(f"[rollback_all] cpuset/cgroup overlay layer removed {len(to_remove)} file(s)", flush=True)
    return "removed"
