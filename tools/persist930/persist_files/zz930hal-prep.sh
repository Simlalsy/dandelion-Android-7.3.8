#!/system/bin/sh
# Persistent post-fs-data Wi-Fi+BT module loader, device node permission fixer and BT address preset.
export PATH=/system/bin:/vendor/bin
umask 022
LOGDIR=/data/vendor/k930hal
LOG=$LOGDIR/prep.log

case "$(uname -r) $(uname -v)" in
    "7.3.8-userxd+ #930 "*) ;;
    *) echo "Q930HPREP_ABORT_WRONG_KERNEL $(uname -a)" > /dev/kmsg; exit 0 ;;
esac

mkdir -p "$LOGDIR" 2>/dev/null || true
chmod 0755 "$LOGDIR" 2>/dev/null || true
: > "$LOG" 2>/dev/null || true

logp() {
    msg="$*"
    echo "Q930HPREP $msg" > /dev/kmsg 2>/dev/null || true
    echo "$msg" >> "$LOG" 2>/dev/null || true
}

logp "PREP_START uptime=$(cut -d' ' -f1 /proc/uptime)"

# Force SoftAP interface selection to dedicated AP interface ap0 (not STA wlan0)
if [ -z "$(getprop ro.vendor.wifi.sap.interface)" ]; then
    setprop ro.vendor.wifi.sap.interface ap0
fi
logp "PREP_SAP_IFACE prop=$(getprop ro.vendor.wifi.sap.interface)"

if [ -e /sys/class/leds/sy7803:torch/brightness ]; then
    chown 0:1047 /sys/class/leds/sy7803:torch/brightness 2>&1 || true
    chmod 0660 /sys/class/leds/sy7803:torch/brightness 2>&1 || true
    logp "PREP_TORCH_LED_PERM $(stat -c '%u:%g %a' /sys/class/leds/sy7803:torch/brightness 2>/dev/null)"
fi


for d in /dev/v4l-subdev*; do
    [ -e "$d" ] || continue
    chown 0:1047 "$d" 2>/dev/null || true
    chmod 0660 "$d" 2>/dev/null || true
done
logp "PREP_V4L_SUBDEV_PERMS $(ls -ln /dev/v4l-subdev* 2>/dev/null | tr '\n' ';')"

if [ -e /sys/class/backlight/14014000.dsi.0/brightness ]; then
    chown 0:1000 /sys/class/backlight/14014000.dsi.0/brightness 2>&1 || true
    chmod 0664 /sys/class/backlight/14014000.dsi.0/brightness 2>&1 || true
    logp "PREP_BACKLIGHT_PERM $(stat -c '%u:%g %a' /sys/class/backlight/14014000.dsi.0/brightness 2>/dev/null)"
fi

KO=/vendor/lib/modules-930
load_mod() {
    mod="$1"
    ko="$2"
    if grep -q "^${mod} " /proc/modules; then
        logp "PREP_MOD_ALREADY_PRESENT $mod"
        return 0
    fi
    out=$(insmod "$KO/$ko" 2>&1)
    rc=$?
    logp "PREP_INSMOD ${mod} rc=${rc} ${out}"
    return 0
}

load_mod dandelion_normal_reboot dandelion_normal_reboot.ko
load_mod mt6357_auxadc mt6357-auxadc.ko
load_mod mtk_btif_drv mtk_btif_drv.ko
load_mod wmt_drv wmt_drv.ko
load_mod btmtk_wmt btmtk_wmt.ko
load_mod wmt_chrdev_wifi wmt_chrdev_wifi.ko
load_mod wlan_drv_gen4m wlan_drv_gen4m.ko
load_mod gps_drv gps_drv.ko

i=0
while [ "$i" -lt 40 ] && [ ! -e /dev/wmtWifi ]; do
    sleep 0.5
    i=$((i + 1))
done
if [ -e /dev/wmtWifi ]; then
    chown 1010:1010 /dev/wmtWifi 2>&1 || logp "PREP_CHOWN_ERR"
    chmod 0660 /dev/wmtWifi 2>&1 || logp "PREP_CHMOD_ERR"
    own=$(stat -c "%u:%g" /dev/wmtWifi 2>/dev/null || echo unknown)
    logp "PREP_WMTWIFI_LS=$(ls -ln /dev/wmtWifi) stat_own=$own"
else
    logp "PREP_WMTWIFI_NODE_MISSING"
fi

if [ -e /dev/wmtdetect ] || grep -q "^btmtk_wmt " /proc/modules; then
    out=$(timeout -k 2 25 /vendor/bin/zz930-bt-mgmt-set-addr 22:67:65:00:00:43 0 2>&1 | tr '\n' ';')
    rc=$?
    logp "PREP_BT_SET_ADDR_RC=${rc} out=${out}"
    sleep 3
    ok=0
    j=0
    while [ "$j" -lt 25 ]; do
        st=$(timeout -k 2 6 /vendor/bin/zz930-bt-mgmt-ctl-vis --status 2>&1 || true)
        if echo "$st" | grep -q "powered=0"; then
            ok=$((ok + 1))
            if [ "$ok" -ge 3 ]; then
                logp "PREP_BT_UNPOWERED_STABLE after_polls=$j status=$(echo "$st" | tr '\n' ';')"
                break
            fi
        else
            ok=0
        fi
        sleep 1
        j=$((j + 1))
    done
fi

logp "PREP_DONE uptime=$(cut -d' ' -f1 /proc/uptime)"
chmod 0644 "$LOG" 2>/dev/null || true
sync
exit 0
