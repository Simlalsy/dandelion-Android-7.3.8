#
# SPDX-License-Identifier: Apache-2.0
#

PRODUCT_MAKEFILES := \
    $(LOCAL_DIR)/aosp_dandelion.mk

ifneq ($(wildcard vendor/lineage/config/common.mk),)
PRODUCT_MAKEFILES += $(LOCAL_DIR)/lineage_dandelion.mk
endif

COMMON_LUNCH_CHOICES := \
    aosp_dandelion-eng \
    aosp_dandelion-userdebug

ifneq ($(wildcard vendor/lineage/config/common.mk),)
COMMON_LUNCH_CHOICES += \
    lineage_dandelion-userdebug \
    lineage_dandelion-eng
endif
