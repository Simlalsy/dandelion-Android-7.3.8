#!/system/bin/sh
# Install / rollback AOSP hostapd SoftAP drop-ins on Redroid 13 (#930 / #219 stack).
# Usage on phone (as root):
#   sh install_device.sh install /path/to/built/hostapd
#   sh install_device.sh rollback
# Sandbox testing (no root required): set DAND_ROOT=/tmp/fakeroot
set -e

MODE="${1:-install}"
DAND_ROOT="${DAND_ROOT:-}"
VENDOR="${DAND_ROOT}/vendor"
DATA="${DAND_ROOT}/data"
BIN_DEST="$VENDOR/bin/hw/hostapd"
RC_DEST="$VENDOR/etc/init/android.hardware.wifi.hostapd-service.rc"
XML_DEST="$VENDOR/etc/vintf/manifest/android.hardware.wifi.hostapd.xml"
PREP="$VENDOR/bin/zz930hal-prep.sh"
BK_DIR="$DATA/vendor/wifi_softap_backup"
PREP_RC_DEST="$VENDOR/etc/init/android.hardware.wifi.hostapd-service.rc"

chown_root_if_root() {
    if [ "$(id -u)" = "0" ]; then
        chown "$1" "$2" 2>/dev/null || true
    fi
}

ensure_prep_prop_block() {
    p="$1"
    if grep -q 'ro.vendor.wifi.sap.interface' "$p" 2>/dev/null; then
        return 0
    fi
    if ! grep -q 'logp "PREP_START' "$p" 2>/dev/null; then
        echo "ERROR: zz930hal-prep.sh missing PREP_START anchor; refusing to modify it" >&2
        return 1
    fi
    tmp="$p.softap.tmp"
    rm -f "$tmp"
    inserted=0
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line" >> "$tmp"
        case "$line" in
            *'logp "PREP_START'*)
                if [ "$inserted" = "0" ]; then
                    printf '%s\n' '' \
                        '# Force SoftAP interface selection to dedicated AP interface ap0 (not STA wlan0)' \
                        'if [ -z "$(getprop ro.vendor.wifi.sap.interface)" ]; then' \
                        '    setprop ro.vendor.wifi.sap.interface ap0' \
                        'fi' \
                        'logp "PREP_SAP_IFACE prop=$(getprop ro.vendor.wifi.sap.interface)"' >> "$tmp"
                    inserted=1
                fi
                ;;
        esac
    done < "$p"
    if [ "$inserted" != "1" ]; then
        rm -f "$tmp"
        echo "ERROR: failed to insert sap.interface block" >&2
        return 1
    fi
    chmod 0755 "$tmp"
    chown_root_if_root "0:0" "$tmp"
    mv -f "$tmp" "$p"
    return 0
}

do_install() {
    SRC_BIN="${2:-}"
    if [ -z "$SRC_BIN" ] || [ ! -f "$SRC_BIN" ]; then
        echo "Usage: sh install_device.sh install <built_hostapd_binary>" >&2
        exit 2
    fi
    sz=$(wc -c < "$SRC_BIN" | tr -d ' ')
    if [ -z "$sz" ] || [ "$sz" -lt 100000 ]; then
        echo "ERROR: hostapd binary too small or unreadable ($sz bytes)" >&2
        exit 2
    fi
    if [ ! -f "$PREP" ]; then
        echo "ERROR: $PREP missing (requires the #930 base persist layer installed first)" >&2
        exit 3
    fi

    # First-install manifest snapshot (never overwrite on re-install upgrades)
    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        mkdir -p "$BK_DIR/files"
        chmod 0700 "$BK_DIR"
        if [ "$(id -u)" = "0" ]; then
            chown 0:0 "$BK_DIR" "$BK_DIR/files" 2>/dev/null || true
        fi
        : > "$BK_DIR/created_dirs.txt"
        for d in "$VENDOR/bin/hw" "$VENDOR/etc/init" "$VENDOR/etc/vintf/manifest" "$DATA/vendor"; do
            if [ ! -d "$d" ]; then
                printf '%s\n' "${d#$DAND_ROOT/}" >> "$BK_DIR/created_dirs.txt"
            fi
        done
        : > "$BK_DIR/manifest.tsv"
        idx=0
        for rel in "vendor/bin/hw/hostapd" \
                   "vendor/etc/init/android.hardware.wifi.hostapd-service.rc" \
                   "vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml" \
                   "vendor/bin/zz930hal-prep.sh"; do
            tgt="$DAND_ROOT/$rel"
            bk="files/f$idx"
            if [ -f "$tgt" ] && [ ! -L "$tgt" ]; then
                cp "$tgt" "$BK_DIR/$bk"
                s=$(sha256sum "$tgt"); s=${s%% *}
                m=$(stat -c '%a' "$tgt" 2>/dev/null || echo 644)
                o=$(stat -c '%u:%g' "$tgt" 2>/dev/null || echo 0:0)
                printf '1\t%s\t%s\t%s\t%s\t%s\n' "$o" "$m" "$s" "$rel" "$bk" >> "$BK_DIR/manifest.tsv"
            else
                printf '0\t0:0\t0755\t-\t%s\t-\n' "$rel" >> "$BK_DIR/manifest.tsv"
            fi
            idx=$((idx + 1))
        done
    fi

    mkdir -p "$VENDOR/bin/hw" "$VENDOR/etc/init" "$VENDOR/etc/vintf/manifest"
    chmod 0755 "$VENDOR/bin/hw" "$VENDOR/etc/init" "$VENDOR/etc/vintf/manifest"

    cp "$SRC_BIN" "$BIN_DEST.new"
    chown_root_if_root "0:0" "$BIN_DEST.new"
    chmod 0755 "$BIN_DEST.new"
    mv -f "$BIN_DEST.new" "$BIN_DEST"

    cat > "$RC_DEST.new" <<'EOF'
on post-fs-data
    mkdir /data/vendor/wifi 0770 wifi wifi
    mkdir /data/vendor/wifi/hostapd 0770 wifi wifi
    mkdir /data/vendor/wifi/hostapd/sockets 0770 wifi wifi
    mkdir /data/vendor/wifi/hostapd/ctrl 0770 wifi wifi

service hostapd /vendor/bin/hw/hostapd
    interface aidl android.hardware.wifi.hostapd.IHostapd/default
    class main
    capabilities NET_ADMIN NET_RAW
    user wifi
    group wifi net_raw net_admin
    disabled
    oneshot
    stdio_to_kmsg
EOF
    chown_root_if_root "0:0" "$RC_DEST.new"
    chmod 0644 "$RC_DEST.new"
    mv -f "$RC_DEST.new" "$RC_DEST"

    cat > "$XML_DEST.new" <<'EOF'
<manifest version="1.0" type="device">
    <hal format="aidl">
        <name>android.hardware.wifi.hostapd</name>
        <version>1</version>
        <fqname>IHostapd/default</fqname>
    </hal>
</manifest>
EOF
    chown_root_if_root "0:0" "$XML_DEST.new"
    chmod 0644 "$XML_DEST.new"
    mv -f "$XML_DEST.new" "$XML_DEST"

    if ! ensure_prep_prop_block "$PREP"; then
        echo "ERROR: prep update failed; run rollback immediately to restore pre-install state" >&2
        exit 4
    fi

    sync 2>/dev/null || true
    echo "INSTALL_SOFTAP_OK: hostapd binary, .rc, VINTF XML installed and zz930hal-prep.sh configured."
    echo "Reboot once normally (e.g. /vendor/bin/zz930-reboot-android) so init and VINTF reload manifest."
}

do_rollback() {
    if [ ! -f "$BK_DIR/manifest.tsv" ]; then
        echo "NO_BACKUP_MANIFEST: $BK_DIR/manifest.tsv missing; refusing rollback with zero changes" >&2
        exit 1
    fi
    # Restore in exact manifest rows; verify SHA of restored files before finishing
    while IFS="	" read -r existed owner mode sha rel bk || [ -n "$existed" ]; do
        [ -z "$existed" ] && continue
        tgt="$DAND_ROOT/$rel"
        if [ "$existed" = "1" ]; then
            if [ ! -f "$BK_DIR/$bk" ]; then
                echo "ERROR: missing backup file $BK_DIR/$bk; aborting before changes" >&2
                exit 5
            fi
        fi
    done < "$BK_DIR/manifest.tsv"

    while IFS="	" read -r existed owner mode sha rel bk || [ -n "$existed" ]; do
        [ -z "$existed" ] && continue
        tgt="$DAND_ROOT/$rel"
        if [ "$existed" = "1" ]; then
            mkdir -p "$(dirname "$tgt")"
            cp "$BK_DIR/$bk" "$tgt.new"
            chmod "$mode" "$tgt.new" 2>/dev/null || chmod 0644 "$tgt.new"
            chown_root_if_root "$owner" "$tgt.new"
            mv -f "$tgt.new" "$tgt"
            got=$(sha256sum "$tgt"); got=${got%% *}
            if [ "$got" != "$sha" ]; then
                echo "ERROR: SHA mismatch after restore for $rel" >&2
                exit 6
            fi
        else
            rm -f "$tgt"
            if [ -e "$tgt" ]; then
                echo "ERROR: failed to remove $rel" >&2
                exit 7
            fi
        fi
    done < "$BK_DIR/manifest.tsv"

    if [ -f "$BK_DIR/created_dirs.txt" ]; then
        # rmdir deepest paths first (created_dirs.txt only contains dirs we created)
        while IFS= read -r d || [ -n "$d" ]; do
            [ -z "$d" ] && continue
            case "$d" in
                /*|*..*) continue ;;
            esac
            if [ -d "$DAND_ROOT/$d" ]; then
                rmdir "$DAND_ROOT/$d" 2>/dev/null || true
            fi
        done < "$BK_DIR/created_dirs.txt"
    fi

    sync 2>/dev/null || true
    mv "$BK_DIR" "${BK_DIR}.rolledback.$$"
    echo "ROLLBACK_SOFTAP_OK: restored pre-install files and removed created hostapd files."
}

case "$MODE" in
    install)
        do_install "$@"
        ;;
    rollback)
        do_rollback
        ;;
    *)
        echo "Usage: sh install_device.sh install <hostapd_binary> | rollback" >&2
        exit 2
        ;;
esac
