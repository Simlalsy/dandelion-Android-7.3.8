#
# SPDX-License-Identifier: Apache-2.0
# Pure AOSP Android 13 (android-13.0.0_r84) build target for host validation and GSI/custom builds.
#

$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base.mk)

$(call inherit-product, $(LOCAL_PATH)/device.mk)

PRODUCT_NAME := aosp_dandelion
PRODUCT_DEVICE := dandelion
PRODUCT_BRAND := Redmi
PRODUCT_MODEL := Redmi 9A (dandelion 7.3.8)
PRODUCT_MANUFACTURER := Xiaomi
TARGET_VENDOR := xiaomi
