#!/system/bin/sh
# Install / verify / rollback the zz930 Wi-Fi PNO vendor static RRO.
#   /vendor/overlay/zz930WifiPnoOverlay/zz930WifiPnoOverlay.apk (0644)
# Usage on phone (as root; warm reboot applies static RRO at boot):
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
RRO_DIR_REL="vendor/overlay/zz930WifiPnoOverlay"
RRO_REL="$RRO_DIR_REL/zz930WifiPnoOverlay.apk"
RRO_DEST_DIR="$DAND_ROOT/$RRO_DIR_REL"
RRO_DEST="$DAND_ROOT/$RRO_REL"
BK_DIR="$DATA/vendor/wifi_pno_overlay_backup"
EXPECTED_ENV="$BK_DIR/expected_shas.env"

MANAGED_RRO_SHA="e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2"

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
    echo "reboot_required=1 (run /vendor/bin/zz930-reboot-android to apply the static RRO at boot)"
}

load_expected_shas() {
    EXP_RRO="$MANAGED_RRO_SHA"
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
    src_rro="$FROM_DIR/files/zz930WifiPnoOverlay.apk"
    if ! is_regular_nonsymlink "$src_rro"; then
        echo "ERROR: files/zz930WifiPnoOverlay.apk missing/non-regular in $FROM_DIR" >&2
        exit 3
    fi
    s1=$(sha_of "$src_rro") || exit 3
    if [ "$s1" != "$MANAGED_RRO_SHA" ]; then
        echo "ERROR: source sha mismatch ($s1 != $MANAGED_RRO_SHA); refusing non-canonical APK" >&2
        exit 3
    fi

    # Phase 0: complete zero-write preflight before touching anything.
    if ! check_target_for_install "$RRO_DEST" "$s1"; then
        exit 3
    fi
    if [ -e "$RRO_DEST_DIR" ] || [ -L "$RRO_DEST_DIR" ]; then
        if [ ! -d "$RRO_DEST_DIR" ] || [ -L "$RRO_DEST_DIR" ]; then
            echo "ERROR: $RRO_DEST_DIR exists and is not a real directory; refusing (zero writes)" >&2
            exit 3
        fi
    fi
    if [ ! -d "$VENDOR/overlay" ] || [ -L "$VENDOR/overlay" ]; then
        echo "ERROR: $VENDOR/overlay directory missing or symlink; refusing (zero writes)" >&2
        exit 3
    fi

    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        mkdir -p "$BK_DIR" || exit 4
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$BK_DIR" 2>/dev/null || true
        fi
        chmod 0700 "$BK_DIR" 2>/dev/null || true
        {
            printf '%s\t0\t-\n' "$RRO_REL"
            printf '%s\t0\t-\n' "$RRO_DIR_REL"
        } > "$BK_DIR/manifest.tsv.tmp"
        mv -f "$BK_DIR/manifest.tsv.tmp" "$BK_DIR/manifest.tsv"
    fi

    {
        printf 'EXP_RRO=%s\n' "$s1"
    } > "$EXPECTED_ENV.tmp"
    mv -f "$EXPECTED_ENV.tmp" "$EXPECTED_ENV"

    mkdir -p "$RRO_DEST_DIR" || exit 4
    chmod 0755 "$RRO_DEST_DIR" 2>/dev/null || true
    if [ "$(id -u)" = "0" ]; then
        chown 0:0 "$RRO_DEST_DIR" 2>/dev/null || true
    fi

    tmp="$RRO_DEST_DIR/.zz930WifiPnoOverlay.apk.tmp"
    rm -f "$tmp"
    cp "$src_rro" "$tmp" || { rm -f "$tmp"; exit 4; }
    ts=$(sha_of "$tmp") || { rm -f "$tmp"; exit 4; }
    if [ "$ts" != "$s1" ]; then
        rm -f "$tmp"
        echo "ERROR: staged tmp sha mismatch" >&2
        exit 4
    fi
    chmod 0644 "$tmp"
    if [ "$(id -u)" = "0" ]; then
        chown 0:0 "$tmp" 2>/dev/null || true
    fi
    mv -f "$tmp" "$RRO_DEST" || { rm -f "$tmp"; exit 4; }

    sync
    if [ ! -f "$RRO_DEST" ] || [ -L "$RRO_DEST" ] || [ "$(sha_of "$RRO_DEST")" != "$s1" ]; then
        echo "ERROR: post-install verification sha/mode mismatch" >&2
        exit 4
    fi
    echo "WIFI_PNO_OVERLAY_INSTALL_OK"
    maybe_reboot
}

do_verify() {
    load_expected_shas
    ok=1
    if ! is_regular_nonsymlink "$RRO_DEST"; then
        echo "ERROR: $RRO_DEST missing or non-regular/symlink" >&2
        ok=0
    else
        cur=$(sha_of "$RRO_DEST") || cur="ERR"
        if [ "$cur" != "$EXP_RRO" ]; then
            echo "ERROR: $RRO_DEST sha $cur != expected $EXP_RRO" >&2
            ok=0
        fi
    fi
    if [ "$ok" != "1" ]; then
        echo "WIFI_PNO_OVERLAY_VERIFY_FAILED" >&2
        exit 3
    fi
    echo "WIFI_PNO_OVERLAY_VERIFY_OK"
}

do_rollback() {
    load_expected_shas
    rm_rro=0
    if [ -e "$RRO_DEST" ] || [ -L "$RRO_DEST" ]; then
        if ! is_regular_nonsymlink "$RRO_DEST"; then
            echo "WIFI_PNO_OVERLAY_ROLLBACK_ABORT_ZERO_WRITES: $RRO_DEST is non-regular/symlink; zero p41 writes" >&2
            exit 3
        fi
        cur=$(sha_of "$RRO_DEST") || cur="ERR"
        if [ "$cur" != "$EXP_RRO" ]; then
            echo "WIFI_PNO_OVERLAY_ROLLBACK_ABORT_ZERO_WRITES: $RRO_DEST sha $cur != managed $EXP_RRO; zero p41 writes" >&2
            exit 3
        fi
        rm_rro=1
    fi
    if [ -e "$RRO_DEST_DIR" ] || [ -L "$RRO_DEST_DIR" ]; then
        if [ ! -d "$RRO_DEST_DIR" ] || [ -L "$RRO_DEST_DIR" ]; then
            echo "WIFI_PNO_OVERLAY_ROLLBACK_ABORT_ZERO_WRITES: $RRO_DEST_DIR is not a real directory; zero p41 writes" >&2
            exit 3
        fi
    fi

    if [ "$rm_rro" = "0" ]; then
        echo "WIFI_PNO_OVERLAY_ROLLBACK_NOTHING_TO_DO"
    else
        [ -f "$RRO_DEST" ] && [ ! -L "$RRO_DEST" ] || { echo "ERROR: type changed before rm" >&2; exit 4; }
        [ "$(sha_of "$RRO_DEST")" = "$EXP_RRO" ] || { echo "ERROR: sha changed before rm" >&2; exit 4; }
        rm -f "$RRO_DEST"
    fi
    rmdir "$RRO_DEST_DIR" 2>/dev/null || true
    sync
    echo "WIFI_PNO_OVERLAY_ROLLBACK_OK"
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
