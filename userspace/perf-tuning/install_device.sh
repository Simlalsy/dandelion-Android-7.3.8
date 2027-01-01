#!/system/bin/sh
# Install / verify / rollback zz930 runtime performance tuning drop-ins.
#   /vendor/bin/zz930-perf-tuning.sh   (0755)
#   /vendor/etc/init/zz930-perf-tuning.rc (0644)
# Usage on phone (as root; warm reboot applies the init service):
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
SH_REL="vendor/bin/zz930-perf-tuning.sh"
RC_REL="vendor/etc/init/zz930-perf-tuning.rc"
SH_DEST="$DAND_ROOT/$SH_REL"
RC_DEST="$DAND_ROOT/$RC_REL"
BK_DIR="$DATA/vendor/perf_tuning_backup"
EXPECTED_ENV="$BK_DIR/expected_shas.env"

MANAGED_SH_SHA="067e03be91a04bb6ba3ae25636fb1f3dfa8bfb1241841e39b490ba0827bd4ffa"
MANAGED_RC_SHA="20fd27ca9805f35b6542c1cf139314806f6b80aa0b984586bc6e34aacce7deff"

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
    echo "reboot_required=1 (run /vendor/bin/zz930-reboot-android to apply in init)"
}

load_expected_shas() {
    EXP_SH="$MANAGED_SH_SHA"
    EXP_RC="$MANAGED_RC_SHA"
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
    src_sh="$FROM_DIR/zz930-perf-tuning.sh"
    src_rc="$FROM_DIR/zz930-perf-tuning.rc"
    if ! is_regular_nonsymlink "$src_sh" || ! is_regular_nonsymlink "$src_rc"; then
        echo "ERROR: zz930-perf-tuning.sh/.rc missing/non-regular in $FROM_DIR" >&2
        exit 3
    fi
    s1=$(sha_of "$src_sh") || exit 3
    s2=$(sha_of "$src_rc") || exit 3
    if [ "${DAND_ALLOW_CUSTOM_PERF:-0}" != "1" ]; then
        if [ "$s1" != "$MANAGED_SH_SHA" ] || [ "$s2" != "$MANAGED_RC_SHA" ]; then
            echo "ERROR: source sha mismatch (sh=$s1 rc=$s2); refusing non-canonical files" >&2
            exit 3
        fi
    fi

    # Phase 0: complete zero-write preflight on BOTH targets before touching anything.
    if ! check_target_for_install "$SH_DEST" "$s1"; then
        exit 3
    fi
    if ! check_target_for_install "$RC_DEST" "$s2"; then
        exit 3
    fi
    mkdir -p "$VENDOR/bin" "$VENDOR/etc/init" || exit 4

    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        mkdir -p "$BK_DIR" || exit 4
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$BK_DIR" 2>/dev/null || true
        fi
        chmod 0700 "$BK_DIR" 2>/dev/null || true
        {
            if is_regular_nonsymlink "$SH_DEST"; then
                printf '%s\t1\t%s\n' "$SH_REL" "$(sha_of "$SH_DEST")"
            else
                printf '%s\t0\t-\n' "$SH_REL"
            fi
            if is_regular_nonsymlink "$RC_DEST"; then
                printf '%s\t1\t%s\n' "$RC_REL" "$(sha_of "$RC_DEST")"
            else
                printf '%s\t0\t-\n' "$RC_REL"
            fi
        } > "$BK_DIR/manifest.tsv.tmp"
        mv -f "$BK_DIR/manifest.tsv.tmp" "$BK_DIR/manifest.tsv"
    fi

    {
        printf 'EXP_SH=%s\n' "$s1"
        printf 'EXP_RC=%s\n' "$s2"
    } > "$EXPECTED_ENV.tmp"
    mv -f "$EXPECTED_ENV.tmp" "$EXPECTED_ENV"

    for pair in "zz930-perf-tuning.sh:$SH_DEST:$s1:0755" "zz930-perf-tuning.rc:$RC_DEST:$s2:0644"; do
        fn=$(printf '%s' "$pair" | cut -d: -f1)
        tgt=$(printf '%s' "$pair" | cut -d: -f2)
        exp=$(printf '%s' "$pair" | cut -d: -f3)
        mode=$(printf '%s' "$pair" | cut -d: -f4)
        tmp="$tgt.perf.tmp"
        rm -f "$tmp"
        cp "$FROM_DIR/$fn" "$tmp" || { rm -f "$tmp"; exit 4; }
        ts=$(sha_of "$tmp") || { rm -f "$tmp"; exit 4; }
        if [ "$ts" != "$exp" ]; then
            rm -f "$tmp"
            echo "ERROR: staged tmp sha mismatch for $fn" >&2
            exit 4
        fi
        chmod "$mode" "$tmp"
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$tmp" 2>/dev/null || true
        fi
        mv -f "$tmp" "$tgt" || { rm -f "$tmp"; exit 4; }
    done

    sync
    if [ "$(sha_of "$SH_DEST")" != "$s1" ] || [ "$(sha_of "$RC_DEST")" != "$s2" ] || [ ! -x "$SH_DEST" ]; then
        echo "ERROR: post-install verification sha/mode mismatch" >&2
        exit 4
    fi
    echo "PERF_TUNING_INSTALL_OK"
    maybe_reboot
}

do_verify() {
    load_expected_shas
    ok=1
    if ! is_regular_nonsymlink "$SH_DEST"; then
        echo "ERROR: $SH_DEST missing or non-regular/symlink" >&2
        ok=0
    else
        cur=$(sha_of "$SH_DEST") || cur="ERR"
        if [ "$cur" != "$EXP_SH" ]; then
            echo "ERROR: $SH_DEST sha $cur != expected $EXP_SH" >&2
            ok=0
        fi
        [ -x "$SH_DEST" ] || { echo "ERROR: $SH_DEST not executable" >&2; ok=0; }
    fi
    if ! is_regular_nonsymlink "$RC_DEST"; then
        echo "ERROR: $RC_DEST missing or non-regular/symlink" >&2
        ok=0
    else
        cur=$(sha_of "$RC_DEST") || cur="ERR"
        if [ "$cur" != "$EXP_RC" ]; then
            echo "ERROR: $RC_DEST sha $cur != expected $EXP_RC" >&2
            ok=0
        fi
    fi
    if [ "$ok" != "1" ]; then
        echo "PERF_TUNING_VERIFY_FAILED" >&2
        exit 3
    fi
    echo "PERF_TUNING_VERIFY_OK"
}

do_rollback() {
    load_expected_shas
    rm_sh=0
    rm_rc=0
    for pair in "$SH_DEST:$EXP_SH:sh" "$RC_DEST:$EXP_RC:rc"; do
        tgt=$(printf '%s' "$pair" | cut -d: -f1)
        exp=$(printf '%s' "$pair" | cut -d: -f2)
        tag=$(printf '%s' "$pair" | cut -d: -f3)
        if [ ! -e "$tgt" ] && [ ! -L "$tgt" ]; then
            continue
        fi
        if ! is_regular_nonsymlink "$tgt"; then
            echo "PERF_TUNING_ROLLBACK_ABORT_ZERO_WRITES: $tgt is non-regular/symlink; zero p41 writes" >&2
            exit 3
        fi
        cur=$(sha_of "$tgt") || cur="ERR"
        if [ "$cur" != "$exp" ]; then
            echo "PERF_TUNING_ROLLBACK_ABORT_ZERO_WRITES: $tgt sha $cur != managed $exp; zero p41 writes" >&2
            exit 3
        fi
        if [ "$tag" = "sh" ]; then rm_sh=1; else rm_rc=1; fi
    done

    if [ "$rm_sh" = "0" ] && [ "$rm_rc" = "0" ]; then
        echo "PERF_TUNING_ROLLBACK_NOTHING_TO_DO"
        echo "PERF_TUNING_ROLLBACK_OK"
        maybe_reboot
        return 0
    fi

    if [ "$rm_sh" = "1" ]; then
        [ -f "$SH_DEST" ] && [ ! -L "$SH_DEST" ] || { echo "ERROR: type changed before rm sh" >&2; exit 4; }
        [ "$(sha_of "$SH_DEST")" = "$EXP_SH" ] || { echo "ERROR: sha changed before rm sh" >&2; exit 4; }
        rm -f "$SH_DEST"
    fi
    if [ "$rm_rc" = "1" ]; then
        [ -f "$RC_DEST" ] && [ ! -L "$RC_DEST" ] || { echo "ERROR: type changed before rm rc" >&2; exit 4; }
        [ "$(sha_of "$RC_DEST")" = "$EXP_RC" ] || { echo "ERROR: sha changed before rm rc" >&2; exit 4; }
        rm -f "$RC_DEST"
    fi
    sync
    echo "PERF_TUNING_ROLLBACK_OK"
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
