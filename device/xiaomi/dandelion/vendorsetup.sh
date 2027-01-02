#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
add_lunch_combo aosp_dandelion-eng
add_lunch_combo aosp_dandelion-userdebug

if [ -f vendor/lineage/config/common.mk ]; then
    add_lunch_combo lineage_dandelion-eng
    add_lunch_combo lineage_dandelion-userdebug
fi
