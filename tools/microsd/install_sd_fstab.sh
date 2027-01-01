#!/system/bin/sh
# Install / remove the AOSP voldmanaged fstab entry for the external microSD host (mmc1) only.
#
# Never touches /system and never matches the internal eMMC host (11230000.mmc).
# Idempotent: refuses to overwrite a pre-existing, different fstab file.
# Requires kernel CONFIG_EXFAT_FS=y and CONFIG_NLS_UTF8=y (already in configs/dandelion-7.3.8.config).
#
# Usage (on device as root):
#   sh install_sd_fstab.sh             # install (if not present) and verify
#   sh install_sd_fstab.sh --check     # verify exact content is present
#   sh install_sd_fstab.sh --uninstall # remove only if content is exactly our managed entry
#
# Optional sandbox env: DAND_ROOT=/tmp/fake_root (paths resolve under $DAND_ROOT/vendor/etc/fstab.redroid)
set -eu

MODE="install"
case "${1:-}" in
    "") MODE="install" ;;
    --check) MODE="check" ;;
    --uninstall) MODE="uninstall" ;;
    *) echo "usage: $0 [--check|--uninstall]" >&2; exit 2 ;;
esac

DAND_ROOT="${DAND_ROOT:-}"
case "$DAND_ROOT" in
    */) DAND_ROOT="${DAND_ROOT%/}" ;;
esac
TARGET="${DAND_ROOT}/vendor/etc/fstab.redroid"

SD_HOST_SYSFS_ADDR="${SD_HOST_SYSFS_ADDR:-11240000.mmc}"
case "$SD_HOST_SYSFS_ADDR" in
    [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f].mmc) ;;
    *) echo "SD_FSTAB_BAD_HOST_ADDR" >&2; exit 12 ;;
esac
# Hard guard: internal eMMC controller on dandelion is 11230000.mmc and must never be matched by vold.
if [ "$SD_HOST_SYSFS_ADDR" = "11230000.mmc" ]; then
    echo "SD_FSTAB_REFUSE_EMMC_CONTROLLER" >&2
    exit 12
fi

SYS_PATTERN="/devices/platform/soc/${SD_HOST_SYSFS_ADDR}/mmc_host/mmc1/*/block/mmcblk1"
FSTAB_LINE="${SYS_PATTERN} auto vfat defaults voldmanaged=sdcard1:auto,encryptable=userdata"

if [ "$MODE" = "check" ]; then
    if [ -f "$TARGET" ] && [ "$(cat "$TARGET")" = "$FSTAB_LINE" ]; then
        echo "SD_FSTAB_CHECK_OK"
        exit 0
    fi
    echo "SD_FSTAB_CHECK_FAIL"
    exit 1
fi

if [ "$MODE" = "uninstall" ]; then
    if [ ! -e "$TARGET" ]; then
        echo "SD_FSTAB_NOT_PRESENT"
        exit 0
    fi
    if [ -f "$TARGET" ] && [ "$(cat "$TARGET")" = "$FSTAB_LINE" ]; then
        rm -f "$TARGET"
        echo "SD_FSTAB_UNINSTALLED (reboot to apply vold rescan)"
        exit 0
    fi
    echo "SD_FSTAB_REFUSE_REMOVE_MODIFIED_FILE" >&2
    exit 21
fi

if [ -e "$TARGET" ]; then
    if [ -f "$TARGET" ] && [ "$(cat "$TARGET")" = "$FSTAB_LINE" ]; then
        echo "SD_FSTAB_ALREADY_INSTALLED"
        exit 0
    fi
    echo "SD_FSTAB_CONFLICT_REFUSING_TO_OVERWRITE_EXISTING_FILE" >&2
    exit 20
fi

TMP="${TARGET}.new.$$"
printf '%s\n' "$FSTAB_LINE" > "$TMP"
chmod 0644 "$TMP"
if [ -z "$DAND_ROOT" ]; then
    chown 0:0 "$TMP"
fi
mv -f "$TMP" "$TARGET"
if [ -z "$DAND_ROOT" ]; then
    sync
fi
echo "SD_FSTAB_INSTALLED (reboot for vold coldplug auto-mount)"
