#!/system/bin/sh
# Load dandelion 7.3.8 companion kernel modules from /vendor/lib/modules (or modules-930).
# Never rmmod anything; skip modules already loaded in /proc/modules.
set +e
MODDIR=/vendor/lib/modules
[ -d /vendor/lib/modules-930 ] && MODDIR=/vendor/lib/modules-930

try_load() {
    modname="$1"
    shift
    if grep -q "^${modname} " /proc/modules 2>/dev/null; then
        return 0
    fi
    ko_alt=$(echo "$modname" | tr '_' '-')
    for d in /vendor/lib/modules /vendor/lib/modules-930; do
        for ko in "$d/${modname}.ko" "$d/${ko_alt}.ko"; do
            if [ -f "$ko" ]; then
                insmod "$ko" "$@"
                return 0
            fi
        done
    done
    return 0
}

# WMT connectivity stack (order: WMT core -> chrdev Wi-Fi / BT -> wlan gen4m)
try_load wmt_drv
try_load wmt_chrdev_wifi
try_load mtk_btif_drv
try_load btmtk_wmt
try_load wlan_drv_gen4m

# GPS char device + front camera GC5035 (when module present)
try_load gps_drv
try_load mt6357_auxadc
try_load gc5035

# Normalize V4L2/sensor nodes ownership after late module probe
for n in /dev/seninf /dev/v4l-subdev* /dev/video*; do
    [ -e "$n" ] && { chown 1047 1047 "$n" 2>/dev/null; chmod 0660 "$n" 2>/dev/null; }
done
for n in /dev/media* /dev/dma_heap/*; do
    [ -e "$n" ] && { chown 0 1047 "$n" 2>/dev/null; chmod 0660 "$n" 2>/dev/null; }
done
exit 0
