#!/system/bin/sh
# Install or rollback dandelion (#930) hardware feature XML drop-ins.
# Usage on phone (as root):
#   sh install_device.sh install
#   sh install_device.sh rollback
# XML files are read from <dir-of-this-script>/files/.
# Sandbox testing: set DAND_ROOT=/path/to/fakeroot (no root needed).
set -e

MODE="${1:-install}"
HERE=$(cd "$(dirname "$0")" && pwd)
SRC_DIR="$HERE/files"
DAND_ROOT="${DAND_ROOT:-}"
DEST_DIR="$DAND_ROOT/vendor/etc/permissions"
BK_DIR="$DAND_ROOT/data/vendor/feature_xml_backup"

F1_REL="vendor/etc/permissions/zz930-camera-and-touch.xml"
F2_REL="vendor/etc/permissions/zz930-unavailable-sensors.xml"
F1_NAME="zz930-camera-and-touch.xml"
F2_NAME="zz930-unavailable-sensors.xml"

chown_root_if_root() {
    if [ "$(id -u)" = "0" ]; then
        chown "$1" "$2" 2>/dev/null || true
    fi
}

sha_of() {
    s=$(sha256sum "$1"); s=${s%% *}
    printf '%s' "$s"
}

do_install() {
    for f in "$F1_NAME" "$F2_NAME"; do
        if [ ! -f "$SRC_DIR/$f" ] || [ -L "$SRC_DIR/$f" ]; then
            echo "ERROR: missing source XML $SRC_DIR/$f" >&2
            exit 2
        fi
    done

    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        mkdir -p "$BK_DIR/files"
        chmod 0700 "$BK_DIR"
        chown_root_if_root "0:0" "$BK_DIR"
        chown_root_if_root "0:0" "$BK_DIR/files"
        : > "$BK_DIR/manifest.tsv"
        for rel in "$F1_REL" "$F2_REL"; do
            tgt="$DAND_ROOT/$rel"
            base=$(basename "$rel")
            if [ -f "$tgt" ] && [ ! -L "$tgt" ]; then
                cp "$tgt" "$BK_DIR/files/$base"
                s=$(sha_of "$tgt")
                m=$(stat -c '%a' "$tgt" 2>/dev/null || echo 644)
                printf '1\t%s\t%s\t%s\t%s\n' "$m" "$s" "$rel" "$base" >> "$BK_DIR/manifest.tsv"
            else
                printf '0\t0644\t-\t%s\t-\n' "$rel" >> "$BK_DIR/manifest.tsv"
            fi
        done
    fi

    mkdir -p "$DEST_DIR"
    chown_root_if_root "0:0" "$DEST_DIR"
    chmod 0755 "$DEST_DIR"

    for f in "$F1_NAME" "$F2_NAME"; do
        dst="$DEST_DIR/$f"
        cp "$SRC_DIR/$f" "$dst.new"
        chown_root_if_root "0:0" "$dst.new"
        chmod 0644 "$dst.new"
        mv -f "$dst.new" "$dst"
        want=$(sha_of "$SRC_DIR/$f")
        got=$(sha_of "$dst")
        if [ "$got" != "$want" ]; then
            echo "ERROR: SHA mismatch after writing $dst" >&2
            exit 3
        fi
    done

    sync 2>/dev/null || true
    echo "INSTALL_FEATURE_XML_OK: reboot once for PackageManager/SystemConfig to load new feature flags."
}

do_rollback() {
    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        echo "NO_BACKUP_MANIFEST: $BK_DIR/manifest.tsv missing; refusing rollback with zero changes" >&2
        exit 1
    fi
    while IFS="	" read -r existed mode sha rel bk || [ -n "$existed" ]; do
        [ -z "$existed" ] && continue
        tgt="$DAND_ROOT/$rel"
        if [ "$existed" = "1" ]; then
            if [ ! -f "$BK_DIR/files/$bk" ] || [ -L "$BK_DIR/files/$bk" ]; then
                echo "ERROR: missing backup $BK_DIR/files/$bk; aborting with zero changes" >&2
                exit 4
            fi
        fi
    done < "$BK_DIR/manifest.tsv"

    while IFS="	" read -r existed mode sha rel bk || [ -n "$existed" ]; do
        [ -z "$existed" ] && continue
        tgt="$DAND_ROOT/$rel"
        if [ "$existed" = "1" ]; then
            cp "$BK_DIR/files/$bk" "$tgt.new"
            chmod "$mode" "$tgt.new" 2>/dev/null || chmod 0644 "$tgt.new"
            chown_root_if_root "0:0" "$tgt.new"
            mv -f "$tgt.new" "$tgt"
            got=$(sha_of "$tgt")
            if [ "$got" != "$sha" ]; then
                echo "ERROR: restored SHA mismatch for $tgt" >&2
                exit 5
            fi
        else
            rm -f "$tgt"
            if [ -e "$tgt" ] || [ -L "$tgt" ]; then
                echo "ERROR: failed to remove $tgt" >&2
                exit 6
            fi
        fi
    done < "$BK_DIR/manifest.tsv"

    sync 2>/dev/null || true
    mv "$BK_DIR" "${BK_DIR}.rolledback.$$"
    echo "ROLLBACK_FEATURE_XML_OK: restored pre-install state; reboot once to reload PackageManager features."
}

case "$MODE" in
    install)  do_install ;;
    rollback) do_rollback ;;
    *) echo "Usage: sh install_device.sh install|rollback" >&2; exit 2 ;;
esac
