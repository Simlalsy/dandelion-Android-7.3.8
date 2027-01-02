#
# SPDX-License-Identifier: Apache-2.0
# dandelion 7.3.8 custom ROM device makefile (OSS HAL stack + kernel repo integration).
#

DEVICE_PATH := device/xiaomi/dandelion

$(call inherit-product, $(SRC_TARGET_DIR)/product/updatable_apex.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/developer_gsi_keys.mk)

PRODUCT_SHIPPING_API_LEVEL := 33
PRODUCT_FULL_TREBLE_OVERRIDE := true
PRODUCT_USE_DYNAMIC_PARTITIONS := true
PRODUCT_BUILD_SUPER_PARTITION := false
PRODUCT_ENFORCE_VINTF_MANIFEST := true
PRODUCT_OTA_ENFORCE_VINTF_MANIFEST := true
PRODUCT_OTA_ENFORCE_VINTF_KERNEL_REQUIREMENTS := false

PRODUCT_SOONG_NAMESPACES += $(DEVICE_PATH)

TARGET_SCREEN_WIDTH := 720
TARGET_SCREEN_HEIGHT := 1600
PRODUCT_AAPT_CONFIG := xhdpi
PRODUCT_AAPT_PREF_CONFIG := xhdpi
PRODUCT_AAPT_PREBUILT_DPI := xhdpi hdpi

# Build from source: verified dandelion 7.3.8 OSS HALs
PRODUCT_PACKAGES += \
    zz930-power-service \
    zz930-lights-service \
    zz930-gnss-service \
    zz930-vibrator-service \
    zz930-thermal-service \
    android.hardware.health-service.example \
    android.hardware.camera.provider@2.4-service_64 \
    android.hardware.camera.provider@2.4-impl \
    wpa_supplicant \
    hostapd \
    libwifi-hal-dandelion \
    libwifi-hal-dandelion-ctrl \
    android.hardware.wifi@1.0-service-dandelion \
    android.hardware.bluetooth@1.1-service-dandelion

# RRO overlays for framework resource and Wi-Fi resources
PRODUCT_PACKAGES += \
    FrameworksResDandelionOverlay \
    WifiResDandelionOverlay

# Prebuilt kernel Image.gz into $(PRODUCT_OUT)/kernel (used by mkbootimg for boot.img)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/prebuilt/kernel/Image.gz:kernel

# Fstab (ramdisk first-stage + vendor)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/rootdir/etc/fstab.mt6765:$(TARGET_COPY_OUT_RAMDISK)/fstab.mt6765 \
    $(DEVICE_PATH)/rootdir/etc/fstab.mt6765:$(TARGET_COPY_OUT_VENDOR)/etc/fstab.mt6765

# Init / ueventd rc
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/rootdir/etc/init.mt6765.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/hw/init.mt6765.rc \
    $(DEVICE_PATH)/rootdir/etc/init.dandelion-730.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/dandelion-730.rc \
    $(DEVICE_PATH)/rootdir/ueventd.rc:$(TARGET_COPY_OUT_VENDOR)/ueventd.rc

# HAL init rc
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/hal/power/power-default.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/power-default.rc \
    $(DEVICE_PATH)/hal/lights/zz930-lights.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/zz930-lights.rc \
    $(DEVICE_PATH)/hal/gnss/zz930-gnss.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/zz930-gnss.rc \
    $(DEVICE_PATH)/hal/vibrator/zz930-vibrator.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/zz930-vibrator.rc \
    $(DEVICE_PATH)/hal/thermal/zz930-thermal.rc:$(TARGET_COPY_OUT_VENDOR)/etc/init/zz930-thermal.rc

# Device helper scripts (invoked by init via /system/bin/sh)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/scripts/device/load-modules.sh:$(TARGET_COPY_OUT_VENDOR)/etc/dandelion/load-modules.sh \
    $(DEVICE_PATH)/scripts/device/hal-prep.sh:$(TARGET_COPY_OUT_VENDOR)/etc/dandelion/hal-prep.sh

# Hardware feature declarations (verified on 7.3.8; unavailable sensors honestly opted out)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/configs/permissions/zz930-camera-and-touch.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/zz930-camera-and-touch.xml \
    $(DEVICE_PATH)/configs/permissions/zz930-unavailable-sensors.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/zz930-unavailable-sensors.xml \
    $(DEVICE_PATH)/configs/permissions/android.hardware.location.gps.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.location.gps.xml \
    frameworks/native/data/etc/android.hardware.bluetooth.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.bluetooth.xml \
    frameworks/native/data/etc/android.hardware.bluetooth_le.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.bluetooth_le.xml \
    frameworks/native/data/etc/android.hardware.wifi.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.wifi.xml \
    frameworks/native/data/etc/android.hardware.usb.host.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.usb.host.xml \
    frameworks/native/data/etc/handheld_core_hardware.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/handheld_core_hardware.xml

# Wi-Fi / Bluetooth connectivity HALs are compiled from source via PRODUCT_PACKAGES above.
# Vendor plugin XML for AOSP wifi_legacy_hal_factory and placeholder BT address bind-mount target:
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/configs/wifi/libwifi-hal-dandelion.xml:$(TARGET_COPY_OUT_VENDOR)/etc/wifi/vendor_hals/libwifi-hal-dandelion.xml \
    $(DEVICE_PATH)/configs/bluetooth/dandelion.bdaddr:$(TARGET_COPY_OUT_VENDOR)/etc/bluetooth/dandelion.bdaddr

# Wi-Fi config
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/configs/wifi/wpa_supplicant.conf:$(TARGET_COPY_OUT_VENDOR)/etc/wifi/wpa_supplicant.conf

# libcamera HAL / IPA tuning configs (used by open-source libcamera simple pipeline)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/configs/libcamera/camera_hal.yaml:$(TARGET_COPY_OUT_VENDOR)/etc/libcamera/camera_hal.yaml \
    $(DEVICE_PATH)/configs/libcamera/configuration.yaml:$(TARGET_COPY_OUT_VENDOR)/etc/libcamera/configuration.yaml \
    $(DEVICE_PATH)/configs/libcamera/ipa/simple/hi1337.yaml:$(TARGET_COPY_OUT_VENDOR)/etc/libcamera/ipa/simple/hi1337.yaml \
    $(DEVICE_PATH)/configs/libcamera/ipa/simple/gc5035.yaml:$(TARGET_COPY_OUT_VENDOR)/etc/libcamera/ipa/simple/gc5035.yaml

# cgroup v2 cpuset / task profiles (verified on 7.3.8)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/configs/cgroups.json:$(TARGET_COPY_OUT_VENDOR)/etc/cgroups.json \
    $(DEVICE_PATH)/configs/task_profiles.json:$(TARGET_COPY_OUT_VENDOR)/etc/task_profiles.json

# GPL companion kernel modules built from the same 7.3.8-userxd+ tree (populated by scripts/prepare_kernel_modules.py)
ifneq ($(wildcard $(DEVICE_PATH)/prebuilt/modules/*.ko),)
PRODUCT_COPY_FILES += \
    $(foreach f,$(wildcard $(DEVICE_PATH)/prebuilt/modules/*.ko),$(f):$(TARGET_COPY_OUT_VENDOR)/lib/modules/$(notdir $(f)))
endif

# Optional proprietary vendor tree (PowerVR GPU DDK blobs and MTK CONSYS firmware; see proprietary-files.txt)
ifneq ($(wildcard vendor/xiaomi/dandelion/dandelion-vendor.mk),)
$(call inherit-product, vendor/xiaomi/dandelion/dandelion-vendor.mk)
endif

# Optional OSS libcamera prebuilt install (populated by scripts/install-libcamera-hal.py).
# AOSP camera provider service (built above) loads the module via hw_get_module() using
# ro.hardware.camera=libcamera -> /vendor/lib64/hw/camera.libcamera.so.
ifneq ($(wildcard $(DEVICE_PATH)/prebuilt/libcamera/camera.redroid.so),)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/prebuilt/libcamera/camera.redroid.so:$(TARGET_COPY_OUT_VENDOR)/lib64/hw/camera.libcamera.so \
    $(DEVICE_PATH)/prebuilt/libcamera/libcamera.so:$(TARGET_COPY_OUT_VENDOR)/lib64/libcamera.so \
    $(DEVICE_PATH)/prebuilt/libcamera/libcamera-base.so:$(TARGET_COPY_OUT_VENDOR)/lib64/libcamera-base.so \
    $(DEVICE_PATH)/prebuilt/libcamera/ipa/ipa_soft_simple.so:$(TARGET_COPY_OUT_VENDOR)/lib64/libcamera/ipa/ipa_soft_simple.so
endif

# libcamera VINTF prebuilt (placed in /vendor/etc/vintf/manifest via Soong prebuilt_etc sub_dir)

PRODUCT_VENDOR_PROPERTIES += \
    ro.hardware.camera=libcamera \
    ro.vendor.camera.provider=hidl \
    ro.vendor.wifi.sap.interface=ap0

PRODUCT_CHARACTERISTICS := phone
