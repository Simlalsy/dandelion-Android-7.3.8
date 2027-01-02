#!/system/bin/sh
# Prepare permissions/addresses for verified dandelion 7.3.8 OSS HALs (idempotent, safe to rerun).
set +e

# WMT power node writable by wifi (uid/gid 1010)
if [ -e /dev/wmtWifi ]; then
    chown 1010 1010 /dev/wmtWifi
    chmod 0660 /dev/wmtWifi
fi

# Torch LED writable by cameraserver (uid/gid 1047)
if [ -e "/sys/class/leds/sy7803:torch/brightness" ]; then
    chown 0 1047 "/sys/class/leds/sy7803:torch/brightness"
    chmod 0660 "/sys/class/leds/sy7803:torch/brightness"
fi

# Backlight writable by system (uid 1000)
if [ -e /sys/class/backlight/14014000.dsi.0/brightness ]; then
    chown 0 1000 /sys/class/backlight/14014000.dsi.0/brightness
    chmod 0664 /sys/class/backlight/14014000.dsi.0/brightness
fi

# Camera V4L2 subdevices + video nodes -> cameraserver
for n in /dev/seninf /dev/v4l-subdev* /dev/video*; do
    [ -e "$n" ] && { chown 1047 1047 "$n" 2>/dev/null; chmod 0660 "$n" 2>/dev/null; }
done

# Media controller + dma-heap nodes -> cameraserver (libcamera opens /dev/media0 and /dev/dma_heap/system)
for n in /dev/media* /dev/dma_heap/*; do
    [ -e "$n" ] && { chown 0 1047 "$n" 2>/dev/null; chmod 0660 "$n" 2>/dev/null; }
done

# Bluetooth address file: persistent per-device locally administered unicast MAC (root 0644)
# Bind-mounted over placeholder so read-only vendor is untouched and O_NOFOLLOW/S_ISREG checks pass.
BT_VENDOR_FILE=/vendor/etc/bluetooth/dandelion.bdaddr
BT_DIR=/data/vendor/bluetooth
BT_DATA_FILE=$BT_DIR/dandelion.bdaddr
if [ -f "$BT_VENDOR_FILE" ]; then
    mkdir -p "$BT_DIR" 2>/dev/null
    chown 0:0 "$BT_DIR" 2>/dev/null
    chmod 0755 "$BT_DIR" 2>/dev/null
    if [ ! -s "$BT_DATA_FILE" ]; then
        tmpf="$BT_DATA_FILE.tmp.$$"
        raw=$( (cat /proc/cpuinfo 2>/dev/null; cat /proc/sys/kernel/random/uuid 2>/dev/null) | sha256sum 2>/dev/null | cut -c1-10 )
        if [ "${#raw}" = "10" ]; then
            printf '02:%s:%s:%s:%s:%s' \
                "$(echo "$raw" | cut -c1-2)" "$(echo "$raw" | cut -c3-4)" \
                "$(echo "$raw" | cut -c5-6)" "$(echo "$raw" | cut -c7-8)" \
                "$(echo "$raw" | cut -c9-10)" > "$tmpf" 2>/dev/null
            chown 0:0 "$tmpf" 2>/dev/null
            chmod 0644 "$tmpf" 2>/dev/null
            mv "$tmpf" "$BT_DATA_FILE" 2>/dev/null
        fi
        rm -f "$tmpf" 2>/dev/null
    fi
    if [ -s "$BT_DATA_FILE" ]; then
        chown 0:0 "$BT_DATA_FILE" 2>/dev/null
        chmod 0644 "$BT_DATA_FILE" 2>/dev/null
        if ! grep -q " $BT_VENDOR_FILE " /proc/mounts 2>/dev/null; then
            /system/bin/mount -o bind "$BT_DATA_FILE" "$BT_VENDOR_FILE" 2>/dev/null || \
                mount --bind "$BT_DATA_FILE" "$BT_VENDOR_FILE" 2>/dev/null || true
        fi
    fi
    chown 0:0 "$BT_VENDOR_FILE" 2>/dev/null
    chmod 0644 "$BT_VENDOR_FILE" 2>/dev/null
fi

# PowerVR GPU DDK nodes and modules (proprietary; loaded when vendor tree extracted)
if [ -f /vendor/lib/modules/pvrsrvkm.ko ] && ! grep -q "^pvrsrvkm " /proc/modules; then
    [ -f /vendor/lib/modules/pvr7_compat.ko ] && insmod /vendor/lib/modules/pvr7_compat.ko
    insmod /vendor/lib/modules/pvrsrvkm.ko pvr_apm=0 pvr_rate_mhz=390
fi
for n in /dev/dri/renderD128 /dev/dri/card1 /dev/pvr_sync; do
    [ -e "$n" ] && chmod 0666 "$n"
done

exit 0
