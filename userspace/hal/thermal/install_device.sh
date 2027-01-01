#!/system/bin/sh
# Install / verify / rollback the real dandelion thermal HIDL HAL drop-in.
# Usage on phone (as root):
#   sh install_device.sh install /path/to/zz930-thermal-service [--reboot]
#   sh install_device.sh verify
#   sh install_device.sh rollback [--reboot]
# Sandbox testing (no root needed): set DAND_ROOT=/tmp/fakeroot
set -e

MODE="${1:-verify}"
DO_REBOOT=0
if [ "${2:-}" = "--reboot" ] || [ "${3:-}" = "--reboot" ]; then
    DO_REBOOT=1
fi
DAND_ROOT="${DAND_ROOT:-}"
VENDOR="$DAND_ROOT/vendor"
DATA="$DAND_ROOT/data"
BIN_REL="vendor/bin/zz930-thermal-service"
RC_REL="vendor/etc/init/android.hardware.thermal@2.0-service.rc"
BIN_DEST="$DAND_ROOT/$BIN_REL"
RC_DEST="$DAND_ROOT/$RC_REL"
MOCK_BIN="$VENDOR/bin/hw/android.hardware.thermal@2.0-service.mock"
BK_DIR="$DATA/vendor/thermal_hal_backup"

ORIG_RC_SHA="cec6b703d520f92ba27d16dd50f7010af27071a248c3d418c083916c205f679c"
MANAGED_RC_SHA="7c4976f08aa0804760c84f16af7b9ebba988fc5893dd82e1725e1117b475a64a"
EXPECTED_BIN_SHA="5eb6bfee404fd55c71c256ccc7811c28dc461b3a7468960dbd047b755c8fe46a"

sha_of() {
    s=$(sha256sum "$1") || return 1
    printf '%s\n' "${s%% *}"
}

is_regular_nonsymlink() {
    [ -f "$1" ] && [ ! -L "$1" ]
}

write_managed_rc() {
    out="$1"
    {
        printf '%s\n' 'service vendor.thermal-hal-2-0-mock /vendor/bin/zz930-thermal-service'
        printf '%s\n' '    interface android.hardware.thermal@1.0::IThermal default'
        printf '%s\n' '    interface android.hardware.thermal@2.0::IThermal default'
        printf '%s\n' '    class hal'
        printf '%s\n' '    user system'
        printf '%s\n' '    group system'
    } > "$out"
}

maybe_reboot() {
    if [ "$DO_REBOOT" = "1" ] && [ -z "$DAND_ROOT" ] && [ -x "$VENDOR/bin/zz930-reboot-android" ]; then
        sync
        exec "$VENDOR/bin/zz930-reboot-android"
    fi
    echo "reboot_required=1 (run /vendor/bin/zz930-reboot-android to apply in init)"
}

do_install() {
    SRC_BIN="$1"
    if [ -z "$SRC_BIN" ] || ! is_regular_nonsymlink "$SRC_BIN"; then
        echo "Usage: sh install_device.sh install <built_zz930-thermal-service> [--reboot]" >&2
        exit 2
    fi
    bsha=$(sha_of "$SRC_BIN")
    if [ "$bsha" != "$EXPECTED_BIN_SHA" ] && [ "${DAND_ALLOW_CUSTOM_THERMAL_BIN:-0}" != "1" ]; then
        echo "ERROR: binary sha256 $bsha != expected $EXPECTED_BIN_SHA (set DAND_ALLOW_CUSTOM_THERMAL_BIN=1 to override)" >&2
        exit 3
    fi
    sz=$(wc -c < "$SRC_BIN" | tr -d ' ')
    if [ -z "$sz" ] || [ "$sz" -lt 20000 ]; then
        echo "ERROR: binary too small ($sz bytes)" >&2
        exit 3
    fi
    if ! is_regular_nonsymlink "$RC_DEST"; then
        echo "ERROR: $RC_REL missing or non-regular/symlink; refusing to touch it" >&2
        exit 3
    fi
    rsha=$(sha_of "$RC_DEST")
    if [ "$rsha" != "$ORIG_RC_SHA" ] && [ "$rsha" != "$MANAGED_RC_SHA" ]; then
        echo "ERROR: $RC_REL sha $rsha is neither stock ($ORIG_RC_SHA) nor our managed rc ($MANAGED_RC_SHA); refusing to overwrite user changes" >&2
        exit 3
    fi
    if [ -e "$BIN_DEST" ] || [ -L "$BIN_DEST" ]; then
        if ! is_regular_nonsymlink "$BIN_DEST"; then
            echo "ERROR: $BIN_REL exists and is non-regular/symlink" >&2
            exit 3
        fi
        cur_bsha=$(sha_of "$BIN_DEST")
        if [ "$cur_bsha" != "$EXPECTED_BIN_SHA" ] && [ "${DAND_ALLOW_CUSTOM_THERMAL_BIN:-0}" != "1" ]; then
            if [ ! -f "$BK_DIR/installed.sha" ] || [ "$cur_bsha" != "$(cat "$BK_DIR/installed.sha")" ]; then
                echo "ERROR: $BIN_REL already exists with unknown sha $cur_bsha; refusing to overwrite" >&2
                exit 3
            fi
        fi
    fi

    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        mkdir -p "$BK_DIR/files"
        chmod 0700 "$BK_DIR"
        chmod 0755 "$BK_DIR/files"
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$BK_DIR" "$BK_DIR/files" 2>/dev/null || true
        fi
        : > "$BK_DIR/manifest.tsv.tmp"
        idx=0
        for rel in "$RC_REL" "$BIN_REL"; do
            tgt="$DAND_ROOT/$rel"
            bk="files/f$idx"
            if [ -f "$tgt" ] && [ ! -L "$tgt" ]; then
                cp "$tgt" "$BK_DIR/$bk"
                s=$(sha_of "$BK_DIR/$bk")
                t=$(sha_of "$tgt")
                [ "$s" = "$t" ] || { rm -f "$BK_DIR/manifest.tsv.tmp"; echo "ERROR: backup copy sha mismatch" >&2; exit 4; }
                m=$(stat -c '%a' "$tgt" 2>/dev/null || echo 644)
                o=$(stat -c '%u:%g' "$tgt" 2>/dev/null || echo 0:0)
                printf '1\t%s\t%s\t%s\t%s\t%s\n' "$o" "$m" "$s" "$rel" "$bk" >> "$BK_DIR/manifest.tsv.tmp"
            else
                printf '0\t0:0\t0755\t-\t%s\t-\n' "$rel" >> "$BK_DIR/manifest.tsv.tmp"
            fi
            idx=$((idx + 1))
        done
        mv -f "$BK_DIR/manifest.tsv.tmp" "$BK_DIR/manifest.tsv"
    fi

    cp "$SRC_BIN" "$BIN_DEST.new"
    if [ "$(id -u)" = "0" ]; then chown 0:0 "$BIN_DEST.new"; fi
    chmod 0755 "$BIN_DEST.new"
    mv -f "$BIN_DEST.new" "$BIN_DEST"

    write_managed_rc "$RC_DEST.new"
    if [ "$(id -u)" = "0" ]; then chown 0:0 "$RC_DEST.new"; fi
    chmod 0644 "$RC_DEST.new"
    [ "$(sha_of "$RC_DEST.new")" = "$MANAGED_RC_SHA" ] || { rm -f "$RC_DEST.new"; echo "ERROR: generated managed rc sha mismatch" >&2; exit 5; }
    mv -f "$RC_DEST.new" "$RC_DEST"

    printf '%s\n' "$bsha" > "$BK_DIR/installed.sha"
    sync
    echo "THERMAL_INSTALL_OK bin_sha=$bsha rc_sha=$(sha_of "$RC_DEST")"
    maybe_reboot
}

do_verify() {
    is_regular_nonsymlink "$BIN_DEST" || { echo "VERIFY_FAIL binary missing/non-regular" >&2; exit 1; }
    is_regular_nonsymlink "$RC_DEST" || { echo "VERIFY_FAIL rc missing/non-regular" >&2; exit 1; }
    rsha=$(sha_of "$RC_DEST")
    bsha=$(sha_of "$BIN_DEST")
    [ "$rsha" = "$MANAGED_RC_SHA" ] || { echo "VERIFY_FAIL rc sha=$rsha != managed" >&2; exit 1; }
    want_bsha="$EXPECTED_BIN_SHA"
    if [ -f "$BK_DIR/installed.sha" ]; then want_bsha=$(cat "$BK_DIR/installed.sha"); fi
    [ "$bsha" = "$want_bsha" ] || { echo "VERIFY_FAIL binary sha=$bsha != $want_bsha" >&2; exit 1; }
    echo "THERMAL_VERIFY_OK bin_sha=$bsha rc_sha=$rsha"
}

do_rollback() {
    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        # Idempotent no-op only if already stock and our binary absent
        if [ -f "$RC_DEST" ] && [ ! -L "$RC_DEST" ] && [ "$(sha_of "$RC_DEST")" = "$ORIG_RC_SHA" ] && [ ! -e "$BIN_DEST" ] && [ ! -L "$BIN_DEST" ]; then
            echo "THERMAL_ALREADY_STOCK"
            exit 0
        fi
        echo "ERROR: manifest missing and thermal layer state is not clean stock; refusing blind rollback" >&2
        exit 6
    fi

    # Phase 1: zero-write validation of manifest, backups and current target SHAs
    while IFS="$(printf '\t')" read -r existed owner mode sha rel bk; do
        [ -n "$rel" ] || continue
        tgt="$DAND_ROOT/$rel"
        if [ "$existed" = "1" ]; then
            bkp="$BK_DIR/$bk"
            is_regular_nonsymlink "$bkp" || { echo "ERROR: backup missing $bk" >&2; exit 7; }
            [ "$(sha_of "$bkp")" = "$sha" ] || { echo "ERROR: backup sha mismatch $bk" >&2; exit 7; }
            if [ -e "$tgt" ] || [ -L "$tgt" ]; then
                is_regular_nonsymlink "$tgt" || { echo "ERROR: target non-regular $rel" >&2; exit 7; }
                csha=$(sha_of "$tgt")
                ok=0
                [ "$csha" = "$sha" ] && ok=1
                [ "$rel" = "$RC_REL" ] && [ "$csha" = "$MANAGED_RC_SHA" ] && ok=1
                if [ "$rel" = "$BIN_REL" ] && [ -f "$BK_DIR/installed.sha" ] && [ "$csha" = "$(cat "$BK_DIR/installed.sha")" ]; then ok=1; fi
                [ "$ok" = "1" ] || { echo "ERROR: $rel modified outside layer ($csha); refusing rollback (zero writes done)" >&2; exit 7; }
            else
                echo "ERROR: $rel disappeared; refusing rollback (zero writes done)" >&2
                exit 7
            fi
        else
            if [ -e "$tgt" ] || [ -L "$tgt" ]; then
                is_regular_nonsymlink "$tgt" || { echo "ERROR: non-regular $rel on rollback" >&2; exit 7; }
                csha=$(sha_of "$tgt")
                expected_b="$EXPECTED_BIN_SHA"
                [ -f "$BK_DIR/installed.sha" ] && expected_b=$(cat "$BK_DIR/installed.sha")
                [ "$csha" = "$expected_b" ] || { echo "ERROR: $BIN_REL modified ($csha != $expected_b); refusing rollback (zero writes done)" >&2; exit 7; }
            fi
        fi
    done < "$BK_DIR/manifest.tsv"

    # Phase 2: verified restore/removal
    while IFS="$(printf '\t')" read -r existed owner mode sha rel bk; do
        [ -n "$rel" ] || continue
        tgt="$DAND_ROOT/$rel"
        if [ "$existed" = "1" ]; then
            cp "$BK_DIR/$bk" "$tgt.restore"
            if [ "$(id -u)" = "0" ]; then chown "$owner" "$tgt.restore" 2>/dev/null || true; fi
            chmod "$mode" "$tgt.restore"
            mv -f "$tgt.restore" "$tgt"
        else
            if [ -e "$tgt" ]; then rm -f "$tgt"; fi
        fi
    done < "$BK_DIR/manifest.tsv"
    sync

    [ ! -e "$BIN_DEST" ] || { echo "ERROR: binary still exists after rollback" >&2; exit 8; }
    final_rc_sha=$(sha_of "$RC_DEST")
    echo "THERMAL_ROLLBACK_OK rc_sha=$final_rc_sha"
    arch="$BK_DIR.rolledback.$$"
    mv "$BK_DIR" "$arch"
    sync
    maybe_reboot
}

case "$MODE" in
    install) do_install "${2:-}" ;;
    verify) do_verify ;;
    rollback) do_rollback ;;
    *) echo "Unknown mode: $MODE (expected install|verify|rollback)" >&2; exit 2 ;;
esac
