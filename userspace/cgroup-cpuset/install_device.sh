#!/system/bin/sh
# Install / verify / rollback dandelion cgroup v2 cpuset vendor overlay files.
# Uses AOSP libprocessgroup's native vendor override files:
#   /vendor/etc/cgroups.json        (merged by CgroupSetup in init PID 1)
#   /vendor/etc/task_profiles.json  (merged by TaskProfiles::TaskProfiles)
# Neither /system nor /system/etc/cgroups.json|task_profiles.json is ever modified.
#
# Usage on phone (as root, warm reboot needed to re-run CgroupSetup & reload TaskProfiles):
#   sh install_device.sh install [--from-dir <dir>] [--reboot]
#   sh install_device.sh verify
#   sh install_device.sh rollback [--reboot]
# Sandbox testing (no root needed): set DAND_ROOT=/tmp/fakeroot
set -u

MODE="${1:-verify}"
if [ $# -gt 0 ]; then shift; fi
DO_REBOOT=0
FROM_DIR=""
while [ $# -gt 0 ]; do
    case "$1" in
        --reboot)
            DO_REBOOT=1
            shift
            ;;
        --from-dir)
            if [ $# -lt 2 ]; then
                echo "ERROR: --from-dir needs a directory argument" >&2
                exit 2
            fi
            FROM_DIR="$2"
            shift 2
            ;;
        *)
            echo "ERROR: unknown argument: $1" >&2
            exit 2
            ;;
    esac
done

DAND_ROOT="${DAND_ROOT:-}"
VENDOR="$DAND_ROOT/vendor"
DATA="$DAND_ROOT/data"
CG_REL="vendor/etc/cgroups.json"
TP_REL="vendor/etc/task_profiles.json"
CG_DEST="$DAND_ROOT/$CG_REL"
TP_DEST="$DAND_ROOT/$TP_REL"
BK_DIR="$DATA/vendor/cpuset_cgroup_backup"
EXPECTED_ENV="$BK_DIR/expected_shas.env"

MANAGED_CG_SHA="3d48a6252520d2b89cc1a46906c6928757b6cc4e22f032e5cc255f086c1e4aaa"
MANAGED_TP_SHA="f39bd4d6a52a70f7015213d0ac6d295c8296b81db6a97ec25f63c6abdcf21854"

if [ -z "$FROM_DIR" ]; then
    FROM_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
fi

sha_of() {
    s=$(sha256sum "$1") || return 1
    printf '%s\n' "${s%% *}"
}

is_regular_nonsymlink() {
    [ -f "$1" ] && [ ! -L "$1" ]
}

maybe_reboot() {
    sync
    if [ "$DO_REBOOT" = "1" ] && [ -z "$DAND_ROOT" ] && [ -x "$VENDOR/bin/zz930-reboot-android" ]; then
        exec "$VENDOR/bin/zz930-reboot-android"
    fi
    echo "reboot_required=1 (run /vendor/bin/zz930-reboot-android to apply in init PID 1 and reload TaskProfiles)"
}

load_expected_shas() {
    EXP_CG="$MANAGED_CG_SHA"
    EXP_TP="$MANAGED_TP_SHA"
    if [ -z "$DAND_ROOT" ] || [ "${DAND_USE_SANDBOX_MANIFEST:-1}" = "1" ]; then
        if is_regular_nonsymlink "$EXPECTED_ENV"; then
            . "$EXPECTED_ENV"
        fi
    fi
}

check_target_for_install() {
    tgt="$1"
    exp="$2"
    if [ ! -e "$tgt" ] && [ ! -L "$tgt" ]; then
        return 0
    fi
    if ! is_regular_nonsymlink "$tgt"; then
        echo "ERROR: target $tgt exists and is not a regular non-symlink file; refusing (zero writes)" >&2
        return 1
    fi
    cur=$(sha_of "$tgt") || return 1
    if [ "$cur" != "$exp" ]; then
        echo "ERROR: target $tgt has foreign sha $cur (expected absent or managed $exp); refusing (zero writes)" >&2
        return 1
    fi
    return 0
}

do_install() {
    src_cg="$FROM_DIR/cgroups.json"
    src_tp="$FROM_DIR/task_profiles.json"
    if ! is_regular_nonsymlink "$src_cg" || ! is_regular_nonsymlink "$src_tp"; then
        echo "ERROR: cgroups.json or task_profiles.json missing/non-regular in $FROM_DIR" >&2
        exit 3
    fi
    scg=$(sha_of "$src_cg") || exit 3
    stp=$(sha_of "$src_tp") || exit 3
    if [ "${DAND_ALLOW_CUSTOM_CPUSET_JSON:-0}" != "1" ]; then
        if [ "$scg" != "$MANAGED_CG_SHA" ] || [ "$stp" != "$MANAGED_TP_SHA" ]; then
            echo "ERROR: source JSON sha mismatch (cg=$scg tp=$stp); refusing non-canonical JSON" >&2
            exit 3
        fi
    fi

    # Phase 0: complete zero-write preflight on BOTH targets before touching anything.
    if ! check_target_for_install "$CG_DEST" "$scg"; then
        exit 3
    fi
    if ! check_target_for_install "$TP_DEST" "$stp"; then
        exit 3
    fi
    mkdir -p "$VENDOR/etc" || exit 4

    # All checks passed: safe to write backup metadata and atomically replace targets.
    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        mkdir -p "$BK_DIR" || exit 4
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$BK_DIR" 2>/dev/null || true
        fi
        chmod 0700 "$BK_DIR" 2>/dev/null || true
        {
            if is_regular_nonsymlink "$CG_DEST"; then
                printf '%s\t1\t%s\n' "$CG_REL" "$(sha_of "$CG_DEST")"
            else
                printf '%s\t0\t-\n' "$CG_REL"
            fi
            if is_regular_nonsymlink "$TP_DEST"; then
                printf '%s\t1\t%s\n' "$TP_REL" "$(sha_of "$TP_DEST")"
            else
                printf '%s\t0\t-\n' "$TP_REL"
            fi
        } > "$BK_DIR/manifest.tsv.tmp"
        mv -f "$BK_DIR/manifest.tsv.tmp" "$BK_DIR/manifest.tsv"
    fi

    {
        printf 'EXP_CG=%s\n' "$scg"
        printf 'EXP_TP=%s\n' "$stp"
    } > "$EXPECTED_ENV.tmp"
    mv -f "$EXPECTED_ENV.tmp" "$EXPECTED_ENV"

    for pair in "cgroups.json:$CG_DEST:$scg" "task_profiles.json:$TP_DEST:$stp"; do
        fn=${pair%%:*}
        rest=${pair#*:}
        tgt=${rest%%:*}
        exp=${rest##*:}
        tmp="$tgt.cpuset.tmp"
        rm -f "$tmp"
        cp "$FROM_DIR/$fn" "$tmp" || { rm -f "$tmp"; exit 4; }
        ts=$(sha_of "$tmp") || { rm -f "$tmp"; exit 4; }
        if [ "$ts" != "$exp" ]; then
            rm -f "$tmp"
            echo "ERROR: staged tmp sha mismatch for $fn" >&2
            exit 4
        fi
        chmod 0644 "$tmp"
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$tmp" 2>/dev/null || true
        fi
        mv -f "$tmp" "$tgt" || { rm -f "$tmp"; exit 4; }
    done

    sync
    if [ "$(sha_of "$CG_DEST")" != "$scg" ] || [ "$(sha_of "$TP_DEST")" != "$stp" ]; then
        echo "ERROR: post-install verification sha mismatch" >&2
        exit 4
    fi
    echo "CPSET_CGROUP_INSTALL_OK"
    maybe_reboot
}

do_verify() {
    load_expected_shas
    ok=1
    for pair in "$CG_DEST:$EXP_CG" "$TP_DEST:$EXP_TP"; do
        tgt=${pair%%:*}
        exp=${pair##*:}
        if ! is_regular_nonsymlink "$tgt"; then
            echo "ERROR: $tgt missing or non-regular/symlink" >&2
            ok=0
            continue
        fi
        cur=$(sha_of "$tgt") || cur="ERR"
        if [ "$cur" != "$exp" ]; then
            echo "ERROR: $tgt sha $cur != expected $exp" >&2
            ok=0
        fi
    done
    if [ "$ok" != "1" ]; then
        echo "CPSET_CGROUP_VERIFY_FAILED" >&2
        exit 3
    fi
    echo "CPSET_CGROUP_VERIFY_OK"
}

do_rollback() {
    load_expected_shas

    # Phase 0: complete zero-write preflight on BOTH files. Nothing is removed until both pass.
    rm_cg=0
    rm_tp=0
    for pair in "$CG_DEST:$EXP_CG:cg" "$TP_DEST:$EXP_TP:tp"; do
        tgt=$(printf '%s' "$pair" | cut -d: -f1)
        exp=$(printf '%s' "$pair" | cut -d: -f2)
        tag=$(printf '%s' "$pair" | cut -d: -f3)
        if [ ! -e "$tgt" ] && [ ! -L "$tgt" ]; then
            continue
        fi
        if ! is_regular_nonsymlink "$tgt"; then
            echo "CPSET_CGROUP_ROLLBACK_ABORT_ZERO_WRITES: $tgt is non-regular/symlink; zero p41 writes" >&2
            exit 3
        fi
        cur=$(sha_of "$tgt") || cur="ERR"
        if [ "$cur" != "$exp" ]; then
            echo "CPSET_CGROUP_ROLLBACK_ABORT_ZERO_WRITES: $tgt sha $cur != managed $exp; zero p41 writes" >&2
            exit 3
        fi
        if [ "$tag" = "cg" ]; then rm_cg=1; else rm_tp=1; fi
    done

    if [ "$rm_cg" = "0" ] && [ "$rm_tp" = "0" ]; then
        echo "CPSET_CGROUP_ROLLBACK_NOTHING_TO_DO"
        echo "CPSET_CGROUP_ROLLBACK_OK"
        maybe_reboot
        return 0
    fi

    if [ "$rm_cg" = "1" ]; then
        [ -f "$CG_DEST" ] && [ ! -L "$CG_DEST" ] || { echo "ERROR: type changed before rm cg" >&2; exit 4; }
        [ "$(sha_of "$CG_DEST")" = "$EXP_CG" ] || { echo "ERROR: sha changed before rm cg" >&2; exit 4; }
        rm -f "$CG_DEST"
    fi
    if [ "$rm_tp" = "1" ]; then
        [ -f "$TP_DEST" ] && [ ! -L "$TP_DEST" ] || { echo "ERROR: type changed before rm tp" >&2; exit 4; }
        [ "$(sha_of "$TP_DEST")" = "$EXP_TP" ] || { echo "ERROR: sha changed before rm tp" >&2; exit 4; }
        rm -f "$TP_DEST"
    fi
    sync
    echo "CPSET_CGROUP_ROLLBACK_OK"
    maybe_reboot
}

case "$MODE" in
    install) do_install ;;
    verify) do_verify ;;
    rollback) do_rollback ;;
    *)
        echo "Usage: sh install_device.sh {install|verify|rollback} [--from-dir <dir>] [--reboot]" >&2
        exit 2
        ;;
esac
