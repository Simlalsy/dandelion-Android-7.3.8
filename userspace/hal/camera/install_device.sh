#!/system/bin/sh
# Atomic install / rollback of the OSS libcamera camera stack on dandelion (Android 13 + 7.3.8).
# Usage (on device, root, after boot is complete):
#   Push built .so files and configs/etc files into STAGE:
#     /data/local/tmp/cam_stage/libcamera-base.so
#     /data/local/tmp/cam_stage/libcamera.so
#     /data/local/tmp/cam_stage/ipa_soft_simple.so
#     /data/local/tmp/cam_stage/camera.redroid.so        (built camera.libcamera.so)
#     /data/local/tmp/cam_stage/configs/configuration.yaml
#     /data/local/tmp/cam_stage/configs/camera_hal.yaml
#     /data/local/tmp/cam_stage/configs/hi1337.yaml
#     /data/local/tmp/cam_stage/configs/gc5035.yaml      (front GC5035 IPA tuning)
#     /data/local/tmp/cam_stage/dandelion-camera.rc
#     /data/local/tmp/cam_stage/zz930hal-prep.sh         (from tools/persist930/persist_files/)
#   Optional front-camera GC5035 files (staged here if you want front camera enabled):
#     /data/local/tmp/cam_stage/gc5035.ko                (built by build_gc5035_ko.sh)
#     /data/local/tmp/cam_stage/zz930-gc5035-load.sh     (from etc/bin/zz930-gc5035-load.sh)
#   Then:
#     sh install_device.sh /data/local/tmp/cam_stage           # install
#     sh install_device.sh /data/local/tmp/cam_stage rollback  # restore pre-install backups
#
# NOTE: gc5035.ko is installed into persistent /vendor/lib/modules-930/ and loaded on the NEXT
# reboot by dandelion-camera.rc (post-fs-data synchronous exec of zz930-gc5035-load.sh) BEFORE the
# camera provider starts. Never put gc5035.ko at /vendor root (cleaned at boot) or in /data/local/tmp
# across reboots. Do not kill provider processes manually; let init stop them cleanly.
set -eu

STAGE="${1:-/data/local/tmp/cam_stage}"
MODE="${2:-install}"
BK="/data/local/tmp/cam_vendor_backup"

put_atomic() {
    src="$1"
    dst="$2"
    mode="$3"
    dir=$(dirname "$dst")
    mkdir -p "$dir"
    chmod 0755 "$dir"
    cp "$src" "${dst}.new.$$"
    chown 0:0 "${dst}.new.$$"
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
    [ -d "$BK" ] || { echo "No backup directory $BK"; exit 1; }
    stop_cameras
    for rel in $BACKUP_RELS; do
        if [ -f "$BK/$rel" ]; then
            mode_bits="0644"
            case "$rel" in
                *.sh) mode_bits="0755" ;;
            esac
            put_atomic "$BK/$rel" "/$rel" "$mode_bits"
        fi
    done
    rm -f /vendor/etc/libcamera/ipa/simple/gc5035.yaml 2>/dev/null || true
    if [ ! -f "$BK/vendor/bin/zz930-gc5035-load.sh" ]; then
        rm -f /vendor/bin/zz930-gc5035-load.sh 2>/dev/null || true
    fi
    if [ ! -f "$BK/vendor/lib/modules-930/gc5035.ko" ]; then
        rm -f /vendor/lib/modules-930/gc5035.ko 2>/dev/null || true
    fi
    sync
    setprop ctl.start vendor.camera-provider-2-4
    echo "ROLLBACK_DONE (reboot recommended if gc5035 module/kernel was changed)"
    exit 0
fi

for f in \
    "$STAGE/libcamera-base.so" \
    "$STAGE/libcamera.so" \
    "$STAGE/ipa_soft_simple.so" \
    "$STAGE/camera.redroid.so" \
    "$STAGE/configs/configuration.yaml" \
    "$STAGE/configs/camera_hal.yaml" \
    "$STAGE/configs/hi1337.yaml" \
    "$STAGE/dandelion-camera.rc" \
    "$STAGE/zz930hal-prep.sh"; do
    [ -f "$f" ] || { echo "Missing staged file: $f"; exit 1; }
done

HAS_FRONT=0
if [ -f "$STAGE/gc5035.ko" ] && [ -f "$STAGE/zz930-gc5035-load.sh" ] && [ -f "$STAGE/configs/gc5035.yaml" ]; then
    HAS_FRONT=1
    echo "Front GC5035 staged files detected: will install module to /vendor/lib/modules-930 and load script."
    echo "Reboot after install so post-fs-data loader binds gc5035 before camera provider starts."
fi

if ! grep -q 'android.hardware.camera.provider' /vendor/etc/vintf/manifest.xml /vendor/etc/vintf/manifest/*.xml 2>/dev/null; then
    echo "WARNING: camera.provider HAL not found in /vendor/etc/vintf - check manifest before continuing." >&2
fi

mkdir -p "$BK"
chmod 0755 "$BK"
for rel in $BACKUP_RELS; do
    if [ -f "/$rel" ] && [ ! -f "$BK/$rel" ]; then
        mkdir -p "$(dirname "$BK/$rel")"
        cp -p "/$rel" "$BK/$rel"
    fi
done

stop_cameras
put_atomic "$STAGE/libcamera-base.so" /vendor/lib64/libcamera-base.so 0644
put_atomic "$STAGE/libcamera.so" /vendor/lib64/libcamera.so 0644
put_atomic "$STAGE/ipa_soft_simple.so" /vendor/lib64/libcamera/ipa/ipa_soft_simple.so 0644
put_atomic "$STAGE/camera.redroid.so" /vendor/lib64/hw/camera.redroid.so 0644
put_atomic "$STAGE/configs/configuration.yaml" /vendor/etc/libcamera/configuration.yaml 0644
put_atomic "$STAGE/configs/camera_hal.yaml" /vendor/etc/libcamera/camera_hal.yaml 0644
put_atomic "$STAGE/configs/hi1337.yaml" /vendor/etc/libcamera/ipa/simple/hi1337.yaml 0644
put_atomic "$STAGE/dandelion-camera.rc" /vendor/etc/init/dandelion-camera.rc 0644
put_atomic "$STAGE/zz930hal-prep.sh" /vendor/bin/zz930hal-prep.sh 0755

if [ "$HAS_FRONT" -eq 1 ]; then
    mkdir -p /vendor/lib/modules-930
    chmod 0755 /vendor/lib/modules-930
    put_atomic "$STAGE/configs/gc5035.yaml" /vendor/etc/libcamera/ipa/simple/gc5035.yaml 0644
    put_atomic "$STAGE/zz930-gc5035-load.sh" /vendor/bin/zz930-gc5035-load.sh 0755
    put_atomic "$STAGE/gc5035.ko" /vendor/lib/modules-930/gc5035.ko 0644
fi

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
sync
setprop ctl.start vendor.camera-provider-2-4
i=0
while [ "$i" -lt 50 ]; do
    [ "$(getprop init.svc.vendor.camera-provider-2-4)" = "running" ] && break
    sleep 0.3
    i=$((i + 1))
done
echo "INSTALL_DONE provider=$(getprop init.svc.vendor.camera-provider-2-4) front_gc5035=$HAS_FRONT"
