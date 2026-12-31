#!/system/bin/sh
# Synchronously load GC5035 front sensor module and set V4L2 node perms before HAL class_start.
export PATH=/system/bin:/vendor/bin
umask 022

case "$(uname -r) $(uname -v)" in
    "7.3.8-userxd+ #930 "*) ;;
    *) exit 0 ;;
esac

if ! grep -q "^gc5035 " /proc/modules; then
    if [ -f /vendor/lib/modules-930/gc5035.ko ]; then
        insmod /vendor/lib/modules-930/gc5035.ko > /dev/kmsg 2>&1 || echo "GC5035LOAD insmod failed" > /dev/kmsg
    fi
fi

i=0
while [ "$i" -lt 40 ]; do
    n=$(ls -d /dev/v4l-subdev* 2>/dev/null | wc -l)
    if [ "$n" -ge 6 ] && [ -e /sys/bus/i2c/devices/4-003f/driver ]; then
        break
    fi
    sleep 0.1
    i=$((i + 1))
done

for d in /dev/v4l-subdev* /dev/video* /dev/media*; do
    [ -e "$d" ] || continue
    chown 0:1047 "$d" 2>/dev/null || true
    chmod 0660 "$d" 2>/dev/null || true
done
echo "GC5035LOAD done loops=$i subdevs=$(ls -d /dev/v4l-subdev* 2>/dev/null | wc -l)" > /dev/kmsg
exit 0
