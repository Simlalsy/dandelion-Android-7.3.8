#
# SPDX-License-Identifier: Apache-2.0
# LineageOS / crDroid custom ROM target (requires vendor/lineage or vendor/lineage-derived tree).
# Telephony/RIL is intentionally omitted per project scope until RIL bring-up is requested.
#

$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit.mk)
$(call inherit-product, vendor/lineage/config/common.mk)
$(call inherit-product, $(LOCAL_PATH)/device.mk)

TARGET_OTA_ASSERT_DEVICE := dandelion

PRODUCT_NAME := lineage_dandelion
PRODUCT_DEVICE := dandelion
PRODUCT_BRAND := Redmi
PRODUCT_MODEL := Redmi 9A (dandelion 7.3.8)
PRODUCT_MANUFACTURER := Xiaomi
TARGET_VENDOR := xiaomi
