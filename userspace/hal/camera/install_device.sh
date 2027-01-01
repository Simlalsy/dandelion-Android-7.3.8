#!/system/bin/sh
# Atomic install / rollback of the OSS libcamera camera stack on dandelion (Android 13 + 7.3.8).
# Usage (on device, root, after boot is complete):
#   Push built .so files and configs/etc files into STAGE (see userspace/hal/camera/README.md).
#     sh install_device.sh /data/local/tmp/cam_stage           # install
#     sh install_device.sh /data/local/tmp/cam_stage rollback  # restore exact pre-first-install state
#
# Backups live in /data/vendor/cam930_backup (private 0700, survives reboots and tmp cleanups).
# A manifest.tsv records for every managed file whether it existed BEFORE the first camera install,
# so rollback RESTORES pre-existing files (and never deletes pre-existing gc5035.yaml) and REMOVES
# files introduced by the camera drop-in (so dandelion-camera.rc never points to a deleted loader).
#
# Optional front-camera GC5035 files (staged together to enable front camera):
#   gc5035.ko, zz930-gc5035-load.sh, configs/gc5035.yaml
set -eu

STAGE="${1:-/data/local/tmp/cam_stage}"
MODE="${2:-install}"
R="${DAND_ROOT:-}"
BK="${DAND_CAM_BACKUP_DIR:-$R/data/vendor/cam930_backup}"
LEGACY_BK="$R/data/local/tmp/cam_vendor_backup"

put_atomic() {
    src="$1"
    dst="$2"
    mode="$3"
    owner="${4:-0:0}"
    dir=$(dirname "$dst")
    mkdir -p "$dir"
    chmod 0755 "$dir"
    cp "$src" "${dst}.new.$$"
    chown "$owner" "${dst}.new.$$"
    chmod "$mode" "${dst}.new.$$"
    mv -f "${dst}.new.$$" "$dst"
}

stop_cameras() {
    am force-stop com.dandelion.liveview 2>/dev/null || true
    am force-stop com.android.devcamera 2>/dev/null || true
    sleep 6
    setprop ctl.stop vendor.camera-provider-2-4 2>/dev/null || true
    i=0
    while [ "$i" -lt 50 ]; do
        st=$(getprop init.svc.vendor.camera-provider-2-4 2>/dev/null || true)
        if [ "$st" != "running" ] && [ "$st" != "restarting" ]; then
            break
        fi
        sleep 0.2
        i=$((i + 1))
    done
    sleep 2
}

start_cameras() {
    setprop ctl.start vendor.camera-provider-2-4 2>/dev/null || true
    i=0
    while [ "$i" -lt 50 ]; do
        [ "$(getprop init.svc.vendor.camera-provider-2-4 2>/dev/null || true)" = "running" ] && break
        sleep 0.3
        i=$((i + 1))
    done
}

BACKUP_RELS="
vendor/lib64/libcamera-base.so
vendor/lib64/libcamera.so
vendor/lib64/libcamera/ipa/ipa_soft_simple.so
vendor/lib64/hw/camera.redroid.so
vendor/etc/libcamera/configuration.yaml
vendor/etc/libcamera/camera_hal.yaml
vendor/etc/libcamera/ipa/simple/hi1337.yaml
vendor/etc/libcamera/ipa/simple/gc5035.yaml
vendor/etc/init/dandelion-camera.rc
vendor/bin/zz930hal-prep.sh
vendor/bin/zz930-gc5035-load.sh
vendor/lib/modules-930/gc5035.ko
"

if [ "$MODE" = "rollback" ]; then
    # Prefer new persistent backup dir; fall back to legacy /data/local/tmp backup directory if present
    # and the new dir has not been created yet.
    if [ ! -d "$BK" ] && [ -d "$LEGACY_BK" ]; then
        BK="$LEGACY_BK"
    fi
    [ -d "$BK" ] || { echo "No camera backup directory at $BK; if camera was installed by manual scripts rather than install_device.sh, use tools/persist930/rollback_all.py to remove the camera drop-in layer." >&2; exit 1; }

    # Pre-verify manifest BEFORE stopping services or changing anything (fail closed).
    if [ -f "$BK/manifest.tsv" ]; then
        while IFS="	" read -r existed owner mode sum rel; do
            [ -n "$rel" ] || continue
            case "$rel" in
                vendor/*) : ;;
                *) echo "Unsafe path in manifest.tsv: $rel" >&2; exit 2 ;;
            esac
            if [ "$existed" = "1" ] && [ ! -f "$BK/$rel" ]; then
                echo "Missing backup payload for $rel" >&2
                exit 3
            fi
        done < "$BK/manifest.tsv"
    fi

    stop_cameras
    restored=0
    removed=0
    if [ -f "$BK/manifest.tsv" ]; then
        while IFS="	" read -r existed owner mode sum rel; do
            [ -n "$rel" ] || continue
            if [ "$existed" = "1" ]; then
                if command -v sha256sum >/dev/null 2>&1 && [ -n "$sum" ]; then
                    cur_sum=$(sha256sum "$BK/$rel")
                    cur_sum=${cur_sum%% *}
                    [ "$cur_sum" = "$sum" ] || { echo "Backup SHA mismatch for $rel; aborting" >&2; exit 4; }
                fi
                put_atomic "$BK/$rel" "$R/$rel" "$mode" "$owner"
                restored=$((restored + 1))
            else
                rm -f "$R/$rel"
                removed=$((removed + 1))
            fi
        done < "$BK/manifest.tsv"
    else
        # Legacy backup directory without manifest: restore backed-up files, remove unbacked gc5035
        # files that are specific to our drop-in, and never delete a restored gc5035.yaml.
        for rel in $BACKUP_RELS; do
            if [ -f "$BK/$rel" ]; then
                mode_bits="0644"
                case "$rel" in
                    *.sh) mode_bits="0755" ;;
                esac
                put_atomic "$BK/$rel" "$R/$rel" "$mode_bits" "0:0"
                restored=$((restored + 1))
            else
                case "$rel" in
                    vendor/bin/zz930hal-prep.sh) : ;;  # never delete base-layer prep script blindly
                    *) rm -f "$R/$rel"; removed=$((removed + 1)) ;;
                esac
            fi
        done
    fi

    # Remove directories created by camera install (deepest-first, rmdir only -> never remove non-empty dirs).
    if [ -f "$BK/created_dirs.txt" ]; then
        while IFS= read -r cdir; do
            [ -n "$cdir" ] || continue
            case "$cdir" in
                vendor/*) rmdir "$R/$cdir" 2>/dev/null || true ;;
            esac
        done < "$BK/created_dirs.txt"
    else
        for cdir in vendor/etc/libcamera/ipa/simple vendor/etc/libcamera/ipa vendor/etc/libcamera vendor/lib64/libcamera/ipa vendor/lib64/libcamera; do
            rmdir "$R/$cdir" 2>/dev/null || true
        done
    fi
    sync

    # Archive backup dir so rollback is not accidentally run twice against stale baselines.
    archive="${BK}.rolledback.$$"
    mv "$BK" "$archive" 2>/dev/null || true

    # Only restart the service if a camera rc still exists for it (or init legacy service owns it).
    if [ -f "$R/vendor/etc/init/dandelion-camera.rc" ] || [ -z "$R" ]; then
        start_cameras
    fi
    echo "ROLLBACK_DONE restored=$restored removed=$removed backup_archived=$(basename "$archive") (reboot recommended if gc5035 module or kernel was changed)"
    exit 0
fi

[ "$MODE" = "install" ] || { echo "Unknown mode: $MODE (expected install or rollback)" >&2; exit 2; }

for f in     "$STAGE/libcamera-base.so"     "$STAGE/libcamera.so"     "$STAGE/ipa_soft_simple.so"     "$STAGE/camera.redroid.so"     "$STAGE/configs/configuration.yaml"     "$STAGE/configs/camera_hal.yaml"     "$STAGE/configs/hi1337.yaml"     "$STAGE/dandelion-camera.rc"     "$STAGE/zz930hal-prep.sh"; do
    [ -f "$f" ] || { echo "Missing staged file: $f" >&2; exit 1; }
done

HAS_FRONT=0
if [ -f "$STAGE/gc5035.ko" ] && [ -f "$STAGE/zz930-gc5035-load.sh" ] && [ -f "$STAGE/configs/gc5035.yaml" ]; then
    HAS_FRONT=1
    echo "Front GC5035 staged files detected: will install module to /vendor/lib/modules-930 and load script."
    echo "Reboot after install so post-fs-data loader binds gc5035 before camera provider starts."
fi

if [ -z "$R" ]; then
    if ! grep -q 'android.hardware.camera.provider' /vendor/etc/vintf/manifest.xml /vendor/etc/vintf/manifest/*.xml 2>/dev/null; then
        echo "WARNING: camera.provider HAL not found in /vendor/etc/vintf - check manifest before continuing." >&2
    fi
fi

mkdir -p "$BK"
chmod 0700 "$BK"
chown 0:0 "$BK" 2>/dev/null || true

# Record pre-first-install baseline ONCE. Re-running install for an upgrade must never overwrite it.
if [ ! -f "$BK/manifest.tsv" ]; then
    tmp_manifest="$BK/manifest.tsv.tmp.$$"
    : > "$tmp_manifest"
    for rel in $BACKUP_RELS; do
        target="$R/$rel"
        mode_bits="0644"
        case "$rel" in
            *.sh) mode_bits="0755" ;;
        esac
        if [ -f "$target" ]; then
            mkdir -p "$(dirname "$BK/$rel")"
            chmod 0755 "$(dirname "$BK/$rel")"
            cp -p "$target" "$BK/$rel"
            sum=$(sha256sum "$target" 2>/dev/null || true)
            sum=${sum%% *}
            printf '1	0:0	%s	%s	%s
' "$mode_bits" "$sum" "$rel" >> "$tmp_manifest"
        else
            printf '0	0:0	%s	-	%s
' "$mode_bits" "$rel" >> "$tmp_manifest"
        fi
    done
    chmod 0600 "$tmp_manifest"
    mv -f "$tmp_manifest" "$BK/manifest.tsv"
    # Record candidate directories that did NOT exist before first camera install, deepest-first.
    tmp_cdirs="$BK/created_dirs.txt.tmp.$$"
    : > "$tmp_cdirs"
    for cdir in \
        vendor/etc/libcamera/ipa/simple \
        vendor/lib64/libcamera/ipa \
        vendor/etc/libcamera/ipa \
        vendor/lib64/libcamera \
        vendor/etc/libcamera \
        vendor/lib64/hw \
        vendor/lib/modules-930 \
        vendor/lib64; do
        if [ ! -d "$R/$cdir" ]; then
            printf '%s\n' "$cdir" >> "$tmp_cdirs"
        fi
    done
    chmod 0600 "$tmp_cdirs"
    mv -f "$tmp_cdirs" "$BK/created_dirs.txt"
fi

stop_cameras
put_atomic "$STAGE/libcamera-base.so" "$R/vendor/lib64/libcamera-base.so" 0644
put_atomic "$STAGE/libcamera.so" "$R/vendor/lib64/libcamera.so" 0644
put_atomic "$STAGE/ipa_soft_simple.so" "$R/vendor/lib64/libcamera/ipa/ipa_soft_simple.so" 0644
put_atomic "$STAGE/camera.redroid.so" "$R/vendor/lib64/hw/camera.redroid.so" 0644
put_atomic "$STAGE/configs/configuration.yaml" "$R/vendor/etc/libcamera/configuration.yaml" 0644
put_atomic "$STAGE/configs/camera_hal.yaml" "$R/vendor/etc/libcamera/camera_hal.yaml" 0644
put_atomic "$STAGE/configs/hi1337.yaml" "$R/vendor/etc/libcamera/ipa/simple/hi1337.yaml" 0644
put_atomic "$STAGE/dandelion-camera.rc" "$R/vendor/etc/init/dandelion-camera.rc" 0644
put_atomic "$STAGE/zz930hal-prep.sh" "$R/vendor/bin/zz930hal-prep.sh" 0755

if [ "$HAS_FRONT" -eq 1 ]; then
    mkdir -p "$R/vendor/lib/modules-930"
    chmod 0755 "$R/vendor/lib/modules-930"
    put_atomic "$STAGE/configs/gc5035.yaml" "$R/vendor/etc/libcamera/ipa/simple/gc5035.yaml" 0644
    put_atomic "$STAGE/zz930-gc5035-load.sh" "$R/vendor/bin/zz930-gc5035-load.sh" 0755
    put_atomic "$STAGE/gc5035.ko" "$R/vendor/lib/modules-930/gc5035.ko" 0644
fi

if [ -z "$R" ]; then
    sh /vendor/bin/zz930hal-prep.sh >/dev/null 2>&1 || true
    for d in /dev/v4l-subdev*; do
        [ -e "$d" ] || continue
        chown 0:1047 "$d" 2>/dev/null || true
        chmod 0660 "$d" 2>/dev/null || true
    done
    if [ -e /sys/class/leds/sy7803:torch/brightness ]; then
        chown 0:1047 /sys/class/leds/sy7803:torch/brightness
        chmod 0660 /sys/class/leds/sy7803:torch/brightness
    fi
fi
sync
start_cameras
echo "INSTALL_DONE provider=$(getprop init.svc.vendor.camera-provider-2-4 2>/dev/null || true) front_gc5035=$HAS_FRONT backup_dir=$BK"
