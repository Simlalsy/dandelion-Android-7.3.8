#!/system/bin/sh
# Atomic install / rollback of the OSS libcamera camera stack on dandelion (Android 13 + 7.3.8).
# Usage (on device, root):
#   Push built .so files, configs/, etc/init/dandelion-camera.rc and zz930hal-prep.sh into STAGE first:
#     /data/local/tmp/cam_stage/libcamera-base.so
#     /data/local/tmp/cam_stage/libcamera.so
#     /data/local/tmp/cam_stage/ipa_soft_simple.so
#     /data/local/tmp/cam_stage/camera.redroid.so        (built camera.libcamera.so)
#     /data/local/tmp/cam_stage/configs/configuration.yaml
#     /data/local/tmp/cam_stage/configs/camera_hal.yaml
#     /data/local/tmp/cam_stage/configs/hi1337.yaml
#     /data/local/tmp/cam_stage/dandelion-camera.rc
#     /data/local/tmp/cam_stage/zz930hal-prep.sh         (from tools/persist930/persist_files/)
#   Then:
#     sh install_device.sh /data/local/tmp/cam_stage           # install
#     sh install_device.sh /data/local/tmp/cam_stage rollback  # restore pre-install backups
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
    setprop ctl.stop vendor.camera-provider-2-4 2>/dev/null || true
    sleep 2
    for d in /proc/[0-9]*; do
        p="${d#/proc/}"
        if tr '\000' ' ' < "$d/cmdline" 2>/dev/null | grep -q camera.provider@2.4-service_64; then
            if awk '/^Uid:/ {print $2}' "$d/status" 2>/dev/null | grep -q '^0$'; then
                kill -TERM "$p" 2>/dev/null || true
            fi
        fi
    done
    sleep 1
}

if [ "$MODE" = "rollback" ]; then
    [ -d "$BK" ] || { echo "No backup directory $BK"; exit 1; }
    stop_cameras
    for rel in \
        vendor/lib64/libcamera-base.so \
        vendor/lib64/libcamera.so \
        vendor/lib64/libcamera/ipa/ipa_soft_simple.so \
        vendor/lib64/hw/camera.redroid.so \
        vendor/etc/libcamera/configuration.yaml \
        vendor/etc/libcamera/camera_hal.yaml \
        vendor/etc/libcamera/ipa/simple/hi1337.yaml \
        vendor/etc/init/dandelion-camera.rc; do
        if [ -f "$BK/$rel" ]; then
            put_atomic "$BK/$rel" "/$rel" "0644"
        fi
    done
    if [ -f "$BK/vendor/bin/zz930hal-prep.sh" ]; then
        put_atomic "$BK/vendor/bin/zz930hal-prep.sh" "/vendor/bin/zz930hal-prep.sh" "0755"
    fi
    sync
    setprop ctl.start vendor.camera-provider-2-4
    echo "ROLLBACK_DONE"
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

if ! grep -q 'android.hardware.camera.provider' /vendor/etc/vintf/manifest.xml /vendor/etc/vintf/manifest/*.xml 2>/dev/null; then
    echo "WARNING: camera.provider HAL not found in /vendor/etc/vintf - check manifest before continuing." >&2
fi

mkdir -p "$BK/vendor/lib64/libcamera/ipa" "$BK/vendor/lib64/hw" \
         "$BK/vendor/etc/libcamera/ipa/simple" "$BK/vendor/etc/init" "$BK/vendor/bin"
chmod 0755 "$BK"
for rel in \
    vendor/lib64/libcamera-base.so \
    vendor/lib64/libcamera.so \
    vendor/lib64/libcamera/ipa/ipa_soft_simple.so \
    vendor/lib64/hw/camera.redroid.so \
    vendor/etc/libcamera/configuration.yaml \
    vendor/etc/libcamera/camera_hal.yaml \
    vendor/etc/libcamera/ipa/simple/hi1337.yaml \
    vendor/etc/init/dandelion-camera.rc \
    vendor/bin/zz930hal-prep.sh; do
    if [ -f "/$rel" ] && [ ! -f "$BK/$rel" ]; then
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
sleep 4
echo "INSTALL_DONE provider=$(getprop init.svc.vendor.camera-provider-2-4)"
