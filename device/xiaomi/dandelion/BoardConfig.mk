#
# SPDX-License-Identifier: Apache-2.0
# Board configuration for Redmi 9A (dandelion, MT6765) on Linux 7.3.8-userxd+.
#

DEVICE_PATH := device/xiaomi/dandelion
TARGET_OTA_ASSERT_DEVICE := dandelion
AB_OTA_UPDATER := false

# Architecture (64-bit Android with 32-bit compat for legacy apps/blobs)
TARGET_ARCH := arm64
TARGET_ARCH_VARIANT := armv8-a
TARGET_CPU_ABI := arm64-v8a
TARGET_CPU_ABI2 :=
TARGET_CPU_VARIANT := cortex-a53

TARGET_2ND_ARCH := arm
TARGET_2ND_ARCH_VARIANT := armv8-a
TARGET_2ND_CPU_ABI := armeabi-v7a
TARGET_2ND_CPU_ABI2 := armeabi
TARGET_2ND_CPU_VARIANT := cortex-a53

TARGET_BOARD_PLATFORM := mt6765
TARGET_BOARD_PLATFORM_GPU := POWERVR_GE8320
TARGET_BOOTLOADER_BOARD_NAME := dandelion
TARGET_NO_BOOTLOADER := true

# Kernel / boot header v2 geometry matching verified 64 MiB boot partition.
# base=0x40000000 -> kernel_addr=0x40080000, ramdisk_addr=0x51b00000,
# tags_addr/dtb_addr=0x47880000 (verified from live #219 boot.img header).
# Kernel in boot.img is deterministically gzip-compressed (gzip -n -9).
# Canonical board FDT (a938838c..., 50,851 B) is also embedded inside the kernel
# Image via drivers/misc/bringup_fdt_blob.h + bringup_fdt_override.c, so the
# kernel always boots the exact verified device tree.
BOARD_BOOT_HEADER_VERSION := 2
BOARD_KERNEL_BASE := 0x40000000
BOARD_KERNEL_PAGESIZE := 2048
BOARD_KERNEL_OFFSET := 0x00080000
BOARD_RAMDISK_OFFSET := 0x11b00000
BOARD_SECOND_OFFSET := 0x00e88000
BOARD_KERNEL_TAGS_OFFSET := 0x07880000
BOARD_DTB_OFFSET := 0x07880000
BOARD_KERNEL_IMAGE_NAME := Image.gz
BOARD_INCLUDE_DTB_IN_BOOTIMG := true
BOARD_PREBUILT_DTBIMAGE_DIR := $(DEVICE_PATH)/prebuilt/dtb

ifneq ($(wildcard $(DEVICE_PATH)/prebuilt/dtbo.img),)
BOARD_PREBUILT_DTBOIMAGE := $(DEVICE_PATH)/prebuilt/dtbo.img
endif

BOARD_MKBOOTIMG_ARGS += --header_version $(BOARD_BOOT_HEADER_VERSION)
BOARD_MKBOOTIMG_ARGS += --base $(BOARD_KERNEL_BASE)
BOARD_MKBOOTIMG_ARGS += --pagesize $(BOARD_KERNEL_PAGESIZE)
BOARD_MKBOOTIMG_ARGS += --kernel_offset $(BOARD_KERNEL_OFFSET)
BOARD_MKBOOTIMG_ARGS += --ramdisk_offset $(BOARD_RAMDISK_OFFSET)
BOARD_MKBOOTIMG_ARGS += --tags_offset $(BOARD_KERNEL_TAGS_OFFSET)
BOARD_MKBOOTIMG_ARGS += --second_offset $(BOARD_SECOND_OFFSET)
BOARD_MKBOOTIMG_ARGS += --dtb_offset $(BOARD_DTB_OFFSET)

# Non-Redroid custom ROM command line (keep under 512 bytes; required MTK/camera/PMIC flags preserved)
BOARD_KERNEL_CMDLINE := bootopt=64S3,32N2,64N2 console=ttyS0,921600n8 earlycon=mtk8250,mmio32,0x11002000
BOARD_KERNEL_CMDLINE += loglevel=8 androidboot.init_fatal_reboot_target=recovery kpti=off log_buf_len=4M panic=15
BOARD_KERNEL_CMDLINE += clk_ignore_unused pd_ignore_unused regulator_ignore_unused
BOARD_KERNEL_CMDLINE += androidboot.hardware=mt6765 androidboot.boot_devices=soc/11230000.mmc,11230000.mmc
BOARD_KERNEL_CMDLINE += firmware_class.path=/vendor/firmware

# Kernel config used by build/make VINTF kernel config checks (no IKCONFIG extraction needed)
BOARD_KERNEL_CONFIG_FILE := $(DEVICE_PATH)/configs/kernel/dandelion-7.3.8.config
BOARD_KERNEL_VERSION := "7.3.8-userxd+"

# Physical partition geometry (verified from /sys/class/block on dandelion)
BOARD_FLASH_BLOCK_SIZE := 131072
BOARD_BOOTIMAGE_PARTITION_SIZE := 67108864
BOARD_RECOVERYIMAGE_PARTITION_SIZE := 67108864
BOARD_DTBOIMG_PARTITION_SIZE := 8388608
BOARD_CACHEIMAGE_PARTITION_SIZE := 452984832
BOARD_CACHEIMAGE_FILE_SYSTEM_TYPE := ext4

# super = mmcblk0p38 = 9,437,184 sectors * 512 = 4,831,838,208 bytes
BOARD_SUPER_PARTITION_SIZE := 4831838208
BOARD_SUPER_PARTITION_ERROR_LIMIT := 4831838208
BOARD_SUPER_PARTITION_GROUPS := main
# main = super - 2 * 4 MiB metadata/alignment reserve
BOARD_MAIN_SIZE := 4823449600
BOARD_MAIN_PARTITION_LIST := system vendor product system_ext

BOARD_SYSTEMIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_VENDORIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_PRODUCTIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_SYSTEM_EXTIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_USERDATAIMAGE_FILE_SYSTEM_TYPE := f2fs

TARGET_USERIMAGES_USE_EXT4 := true
TARGET_USERIMAGES_USE_F2FS := true
TARGET_COPY_OUT_VENDOR := vendor
TARGET_COPY_OUT_PRODUCT := product
TARGET_COPY_OUT_SYSTEM_EXT := system_ext
TARGET_USERIMAGES_SPARSE_EXT_DISABLED := true

BOARD_USES_METADATA_PARTITION := true
BOARD_ROOT_EXTRA_FOLDERS += metadata
BOARD_CACHEIMAGE_PARTITION_SIZE := 452984832

# VINTF / Treble
BOARD_VNDK_VERSION := current
# Root manifest.xml declares android.hardware.camera.provider@2.4::ICameraProvider/legacy/0
# (do not also merge prebuilt/libcamera/dandelion-camera.xml, which would duplicate the HAL entry).
DEVICE_MANIFEST_FILE := $(DEVICE_PATH)/manifest.xml

# Verified boot (unlocked bootloader custom ROM profile; verification flags disabled)
BOARD_AVB_ENABLE := true
BOARD_AVB_MAKE_VBMETA_IMAGE_ARGS += --flags 3
BOARD_AVB_RECOVERY_KEY_PATH := external/avb/test/data/testkey_rsa2048.pem
BOARD_AVB_RECOVERY_ALGORITHM := SHA256_RSA2048
BOARD_AVB_RECOVERY_ROLLBACK_INDEX := 1
BOARD_AVB_RECOVERY_ROLLBACK_INDEX_LOCATION := 1

# Recovery
TARGET_RECOVERY_PIXEL_FORMAT := RGBX_8888
TARGET_RECOVERY_FSTAB := $(DEVICE_PATH)/rootdir/etc/fstab.mt6765
TARGET_NO_RECOVERY := false
BOARD_USES_RECOVERY_AS_BOOT := false
BOARD_HAS_LARGE_FILESYSTEM := true
VENDOR_SECURITY_PATCH := $(PLATFORM_SECURITY_PATCH)

# Properties
TARGET_SYSTEM_PROP += $(DEVICE_PATH)/configs/props/system.prop
TARGET_VENDOR_PROP += $(DEVICE_PATH)/configs/props/vendor.prop

# SELinux (self-contained minimal policy; optional MTK/Lineage vendor sepolicy auto-included when present)
BOARD_VENDOR_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/vendor
SYSTEM_EXT_PUBLIC_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/public
SYSTEM_EXT_PRIVATE_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/private
SELINUX_IGNORE_NEVERALLOWS := true

ifneq ($(wildcard device/mediatek/sepolicy_vndr/SEPolicy.mk),)
include device/mediatek/sepolicy_vndr/SEPolicy.mk
endif

# Build hygiene for vendor prebuilt trees generated from proprietary-files.txt
BUILD_BROKEN_DUP_RULES := true
BUILD_BROKEN_ELF_PREBUILT_PRODUCT_COPY_FILES := true
BUILD_BROKEN_USES_BUILD_COPY_HEADERS := true

# Wi-Fi (Linux nl80211; /dev/wmtWifi power control handled by libwifi-hal-dandelion)
WPA_SUPPLICANT_VERSION := VER_0_8_X
BOARD_WPA_SUPPLICANT_DRIVER := NL80211
BOARD_HOSTAPD_DRIVER := NL80211
WIFI_DRIVER_FW_PATH_PARAM := "/dev/wmtWifi"
WIFI_DRIVER_FW_PATH_STA := "STA"
WIFI_DRIVER_FW_PATH_AP := "AP"
WIFI_DRIVER_STATE_CTRL_PARAM := "/dev/wmtWifi"
WIFI_DRIVER_STATE_ON := "1"
WIFI_DRIVER_STATE_OFF := "0"

# Optional proprietary vendor tree (generated by extract-files.sh / vendor generator)
ifneq ($(wildcard vendor/xiaomi/dandelion/BoardConfigVendor.mk),)
include vendor/xiaomi/dandelion/BoardConfigVendor.mk
endif
