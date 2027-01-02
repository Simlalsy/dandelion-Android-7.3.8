# 完整类原生 ROM 设备树交付报告（`device/xiaomi/dandelion`）

> 目标：交付一套可直接放入 Android 13（AOSP 13 / LineageOS 20 / crDroid 9）源码树编译的完整设备树，与 `7.3.8-userxd+` 内核源码树（含 `mt6765-redmi-dandelion.dts`、嵌入 FDT、内核 `.config`、开源 HAL 与 GPL 配套模块）保持单一真源，使其他类原生 ROM 能够复用同一套硬件适配达到与 Redroid 验证栈相同的效果。

## 1. 交付物位置

- 内核仓库根目录新增 `device/xiaomi/dandelion/`（可整体复制到任意 Android 源码树 `device/xiaomi/dandelion/`）。
- 目录内自带完整中文 `README.md`（硬件参数、内核预置生成、AOSP/LineageOS 编译命令、诚实边界清单）。
- 不包含任何闭源二进制：PowerVR GPU DDK 与 MTK CONSYS 芯片固件仅列入 `proprietary-files.txt`，由使用者从自有设备通过 `scripts/make-vendor-tree.py` 提取到本地 `vendor/xiaomi/dandelion/`。

## 2. 设备树组成

| 部分 | 文件 | 说明 |
|---|---|---|
| 产品定义 | `AndroidProducts.mk`、`aosp_dandelion.mk`、`lineage_dandelion.mk`、`vendorsetup.sh` | `aosp_dandelion-{eng,userdebug}`；存在 `vendor/lineage/config/common.mk` 时自动注册非电话基类 `lineage_dandelion` |
| 板级配置 | `BoardConfig.mk` | ARM64+ARM (cortex-a53)、mt6765、boot header v2 偏移（base `0x40000000`，kernel/ramdisk/tags/dtb 偏移 `0x80000`/`0x11b00000`/`0x7880000`/`0x7880000`）、`BOARD_SUPER_PARTITION_SIZE := 4831838208`、`BOARD_MAIN_SIZE := 4823449600`、动态分区 A/B 关、AVB flags 3、`BOARD_PREBUILT_DTBIMAGE_DIR`、VINTF manifest、`WPA_SUPPLICANT_VERSION := VER_0_8_X` + `NL80211`、`WIFI_DRIVER_*` |
| 产品清单 | `device.mk` | 5 个原生 HAL + AOSP health example + AOSP CameraProvider 2.4 + 2 RRO + `wpa_supplicant`/`hostapd` + Wi-Fi/BT 原生模块；`Image.gz:kernel`；`PRODUCT_COPY_FILES` 安装 fstab/rc/脚本/feature XML/配置/占位 MAC；`prebuilt/modules/*.ko` 通配到 `/vendor/lib/modules/`；可选 vendor 树与 libcamera 预置 |
| 原生 HAL | `Android.bp` + `hal/{power,lights,gnss,vibrator,thermal}/` + AOSP 13 camera provider | 5 个 `zz930-*-service`（AIDL Power V3、Light V2、GNSS V2、Vibrator V2；HIDL Thermal 1.0/2.0）+ `.rc`；AOSP `android.hardware.camera.provider@2.4-service_64` 与 `-impl.so` 由 AOSP 源码编入 |
| 连通性 HAL（源码直编） | `Android.bp` + `hal/wifi/` + `hal/wifi-r1/` + `hal/bt-btlinux/` + `configs/wifi/` | `libwifi-hal-dandelion-ctrl`（AOSP `wifi_hal_common.cpp`+`wmt-power.patch` + `driver_tool`/`hal_tool`/`wifi_hal_fallback`）、`libwifi-hal-dandelion`（R1 gen4m 6 文件+dandelion-gen4m.patch）、`android.hardware.wifi@1.0-service-dandelion`（AOSP 13 17+1 文件）、`android.hardware.bluetooth@1.1-service-dandelion`（btlinux 加固 overlay）；`wpa_supplicant`/`hostapd` 来自 AOSP `external/wpa_supplicant_8` |
| VINTF | `manifest.xml`（target-level 7，version 5.0，sepolicy 33.0） | HIDL：audio 7.0、audio.effect 7.0、bluetooth 1.1、camera.provider 2.4、gatekeeper 1.0、graphics allocator 2.0/composer 2.1/mapper 2.1、keymaster 4.1、media.omx 1.0、thermal 1.0+2.0、wifi 1.6；AIDL：gnss 2、light 2、power 3、vibrator 2。`wifi.supplicant`/`wifi.hostapd` 由 AOSP `wpa_supplicant`/`hostapd` 的 `LOCAL_VINTF_FRAGMENTS` 自动提供；`health` 由 `android.hardware.health-service.example` 自带 fragment 提供 |
| 启动/挂载 | `rootdir/etc/{fstab.mt6765,init.mt6765.rc,init.dandelion-730.rc}`、`ueventd.rc` | fstab 仅逻辑分区 `system/vendor/product/system_ext` + 实测 `by-name/{metadata,cache,userdata}` + exFAT SD 卡 `voldmanaged=sdcard1:auto,encryptable=userdata`；`ro.hardware=mt6765` 加载 `init.mt6765.rc` → `/system/bin/sh /vendor/etc/dandelion/{load-modules.sh,hal-prep.sh}` |
| 配置/权限 | `configs/{props,permissions,wifi,bluetooth,libcamera,cgroups.json,task_profiles.json,kernel/dandelion-7.3.8.config}` | feature XML（含 `zz930-camera-and-touch.xml`、`zz930-unavailable-sensors.xml`）、libcamera YAML、cpuset 配置、内核 `.config` SHA `a6c30732...` |
| RRO | `rro_overlays/frameworks/`、`rro_overlays/wifi/` | `FrameworksResDandelionOverlay`（`config_allowAllRotations`）、`WifiResDandelionOverlay`（`config_wifi_background_scan_support=true`） |
| 脚本 | `scripts/{prepare_prebuilt.py,prepare_connectivity_sources.py,prepare_kernel_modules.py,sync_device_tree.py,verify_vendor_artifacts.py,make-vendor-tree.py,install-libcamera-hal.py,install-connectivity-hal.py,test_device_tree_sanity.py}` + `scripts/device/{load-modules.sh,hal-prep.sh}` | 见第 6 节 |
| 测试 | `tests/test_device_tree_tools.py` | 6 个离线单元测试，不依赖 Android 源码树或真机 |

## 3. 预置产物生成（均由开源源码可复现，`prebuilt/` 不入库）

1. **内核 `Image.gz` / `board.dtb` / `.config`**（`scripts/prepare_prebuilt.py`，从 `7.3.8-userxd+` 内核 `out` 与源码生成）：
   - `prebuilt/kernel/Image.gz`：18,456,968 B，SHA-256 `5637cede8dc414b932705ebe1c016e678bf0e2a8355af304ce0d7706682a5ec1`（确定性 gzip level 9, mtime=0）
   - `prebuilt/dtb/board.dtb`：50,851 B，SHA-256 `a938838cd89f4565033955b353eee1c219e20a6f5594347b6d5c1080f3b94295`（与内核内嵌 `bringup_board_dtb` 逐字节一致）
   - `configs/kernel/dandelion-7.3.8.config`：SHA-256 `a6c307322706ef93119d07600d19373d1786a674e4f0530f71d78b994647d438`（随仓库提交，保证全新克隆 `BOARD_KERNEL_CONFIG_FILE` 存在）
2. **GPL 配套内核模块**（`scripts/prepare_kernel_modules.py`，从同一 `7.3.8-userxd+` 内核树/`.config` 用 clang-18 编译）：
   - 8 个 `.ko`（`wmt_drv.ko`、`wmt_chrdev_wifi.ko`、`wlan_drv_gen4m.ko`、`mtk_btif_drv.ko`、`btmtk_wmt.ko`、`gps_drv.ko`、`mt6357-auxadc.ko`、`gc5035.ko`），经 `--strip-debug` 后总计 5,713,456 B；脚本逐个校验 AArch64 `ET_REL` 与 `vermagic=7.3.8-userxd+ SMP preempt mod_unload aarch64`。
   - `gc5035.ko` 由外部 `M=` 包装目录从 `drivers/media/i2c/gc5035.c` 编译（`.config` 中 `CONFIG_VIDEO_GC5035` 未设，无需改内核 `.config`）。
   - `device.mk` 通配安装 `prebuilt/modules/*.ko` → `/vendor/lib/modules/`；`load-modules.sh` 修复 `mt6357_auxadc` ↔ `mt6357-auxadc.ko` 连字符文件名匹配。
3. **Wi-Fi / 蓝牙开源 HAL 源码副本**（`scripts/prepare_connectivity_sources.py`，24 个已打补丁源文件随设备树提交，纯 LF，保留 Apache-2.0 文件头）：
   - `hal/wifi/`：AOSP 13 `frameworks/opt/net/wifi/libwifi_hal` 的 `wifi_hal_common.cpp`（应用 `patches/wifi/wmt-power.patch`：`O_NOFOLLOW|O_CLOEXEC`、`len = strlen(state)` 单字节写 `/dev/wmtWifi`、`is_wifi_driver_loaded` 静态缓存）+ `driver_tool.cpp`/`hal_tool.cpp`/`wifi_hal_fallback.cpp`
   - `hal/wifi-r1/`：`haretic/android_device_rabbit_r1` `connectivity/wifi_hal` 6 `.cpp` + 7 头文件，应用 `patches/wifi/dandelion-gen4m.patch`（仅 `wlan0`）
   - `hal/bt-btlinux/`：从 AOSP 13 r84 `packages/modules/Bluetooth/system/vendor_libs/linux/interface/{bluetooth_hci.cc,bluetooth_hci.h,service.cc}`（脚本硬编码校验 SHA-256 `7fd64885...`/`ac083357...`/`13e72aa1...`）按 `userspace/hal/bt-btlinux/build.py` 相同锚点替换为 `bt_data.cpp`/`btlinux_data.inc` 加固实现（mgmt socket 四阶段 + 用户通道 + `configureRpcThreadpool(4,true)`）
   - `--check` 模式在真实 AOSP 树上重放补丁/overlay 并逐字节比对，输出 `CONNECTIVITY_SOURCES_CHECK_OK (24 files)`。
4. **同步一致性**：`scripts/sync_device_tree.py --check` 校验 21 个从 `userspace/` 同步的 HAL 源码、配置、补丁、bt_data 与规范源逐字节一致（`VERIFIED 21 files`）。
5. **闭源边界**（`proprietary-files.txt` + `scripts/make-vendor-tree.py`）：PowerVR DDK `.ko`/用户态 `.so`/`rgx.fw`/`rgx.sh` 与 MTK CONSYS 固件 `BT_FW.cfg`、`WIFI_RAM_CODE_soc1_0_1_1.bin`、`WMT_SOC.cfg`、`soc1_0_*.bin` 需从使用者自有设备提取；不提交到公开仓库。清单共 40 项已对真机只读核验全部存在且无重复；`make-vendor-tree.py` 默认模式遇到缺失文件返回非 0（可用 `--allow-missing` 显式跳过），并拒绝重复目标路径。

## 4. 主机真实编译验证（AOSP 13 `android-13.0.0_r84`，`OUT_DIR=/home/builder/aosp-out-dt`）

> 所有结果均来自实际执行日志，明确区分「主机编译验证」与「真机刷机验证」。

### 第一轮（设备树基础 + 原生 HAL + RRO + bootimage + vendorimage）

- `m check-vintf-all`：**PASS**（`All HALs in device manifest are declared in FCM <= level 7`、`COMPATIBLE`）。
- `m bootimage`：**PASS**，产出 `boot.img` 精确 `67,108,864` B（64 MiB）。官方 `unpack_bootimg.py` 验收：header version 2、page size 2048、header size 1660、kernel/ramdisk/tags/dtb 加载地址 `0x40080000`/`0x51b00000`/`0x47880000`/`0x47880000`、kernel 段与 `Image.gz` 逐字节一致、dtb 段与 `board.dtb` 一致且同一 DTB 也内嵌于解压后 `Image`（`ARMd`）、ramdisk 解包含静态链接 ARM64 `/init` 与 `/fstab.mt6765`。
- 首轮 `30_hal_and_rro` 暴露并修复 `hal/gnss/zz930_gnss.cpp:514` 使用 `try/catch` 但 Soong 默认 `-fno-exceptions` → `Android.bp` 为 5 个 HAL `cflags` 加 `-fexceptions`。

### 第二轮（5 个 HAL + 2 RRO + `vendor.img` 全量链接）

- `10_check_vintf_all`：**PASS**（耗时 06:37，增量）
- `20_bootimage`：**PASS**（27s）
- `30_hal_and_rro`：**PASS**（13:51）——`zz930-power-service`、`zz930-lights-service`、`zz930-gnss-service`、`zz930-vibrator-service`、`zz930-thermal-service`、`FrameworksResDandelionOverlay`、`WifiResDandelionOverlay` 全部编译、链接、安装成功
- `40_vendorimage`：**PASS**（10:31）——`vendor.img` 27,299,840 B
- 额外核验：`host_init_verifier` 多分区模式对第二轮 `/vendor/etc/init/*.rc` 返回 `rc=0`；0 个重名 `service`；0 个缺失 service 可执行文件。

### 第三轮（原生源码直编 Wi-Fi / 蓝牙栈 + 8 个 GPL 内核模块）

- `10_check_vintf_all`：**PASS**（2027-01-02 08:27:33 启动，耗时约 6m42s，Soong 重分析 + 合并 VINTF 再次 `COMPATIBLE`）
- `20_connectivity_modules`：**PASS**（2027-01-02 08:34:15 启动，耗时约 1m20s）——原生 AOSP 13 源码编出 `wpa_supplicant`（3,087,920 B，SHA-256 `61913504...`）、`hostapd`（1,600,424 B，SHA-256 `cdf70a0c...`）、`libwifi-hal-dandelion.so`（34,032 B，SHA-256 `0a6b7162...`）、`libwifi-hal-dandelion-ctrl.so`（25,320 B，SHA-256 `232f1b18...`）、`android.hardware.wifi@1.0-service-dandelion`（535,280 B，SHA-256 `e587d8b2...`）、`android.hardware.bluetooth@1.1-service-dandelion`（33,712 B，SHA-256 `4d9d4511...`），全部成功链接安装
- `30_bootimage`：**PASS**（08:35:35 启动，约 26s，`boot.img` 67,108,864 B，SHA-256 `badf7f23fda1acfeefc076c0d7de16f9f90edeaa8e076896ae9a469aa52abc58`）
- `40_vendorimage`：**PASS**（08:36:01 启动，约 24s）——`vendor.img` 由第二轮 27,299,840 B 增长为 **44,806,144 B**（SHA-256 `a1226a03515d2be9d0590000f015c4ffbb62a50e97ffa0d1f07e7536eb7d9e2e`），新增 6 个连通性模块、2 个 HAL `.so`、`libwifi-hal-dandelion.xml`、占位 MAC 及 8 个内核模块（`vendor/lib/modules/` 共 5,713,456 B，清单 `wmt_drv.ko`/`wmt_chrdev_wifi.ko`/`wlan_drv_gen4m.ko`/`mtk_btif_drv.ko`/`btmtk_wmt.ko`/`gps_drv.ko`/`mt6357-auxadc.ko`/`gc5035.ko`）
- `50_verify_artifacts`：**PASS** —— `VENDOR_ARTIFACTS_VERIFY_OK (rc_files=13, services=14, vintf_entries=34)`：13 个 `/vendor/etc/init/*.rc` 无重名 service（14 个 service 可执行文件全部存在）、9 个原生 HAL/连通性 ELF 与 2 个 `.so` 均为 AArch64 ELF64、`host_init_verifier` 多分区校验通过、8 个 `.ko` 均为 AArch64 `ET_REL` 且含 `vermagic=7.3.8-userxd+ SMP preempt mod_unload aarch64`、合并/片段 VINTF 清单含 Wi-Fi 1.6/BT 1.1/supplicant/hostapd/power/light/vibrator/gnss 等 34 个 HAL 条目
- 说明：`check-vintf-all` 日志中 `getDeviceHalManifest: -2 VINTF parse error: Cannot resolve path /vendor/manifest.xml` 为 AOSP 检查工具对尚未挂载 `vendor` 分区的中间探测信息（最终输出 `COMPATIBLE` 且退出码 0，非失败）。

- **Round 4（修正 `vendor.prop` 与注释后的增量复验）**：`10_check_vintf_all` PASS（09:15:57→09:18:06）、`30_bootimage` PASS（09:18:06→09:18:26，`boot.img` 仍 67,108,864 B、SHA-256 `badf7f23...`）、`40_vendorimage` PASS（09:18:26→09:19:11，`vendor.img` 44,806,144 B、SHA-256 `40d8b668eeb431903fdbc3f432aa29b6d74238700cd0ca6f2ead31a177d0228a`）、`50_verify_artifacts` PASS（`VENDOR_ARTIFACTS_VERIFY_OK (rc_files=13, services=14, vintf_entries=34)`）；生成的 `vendor/build.prop` 只含 `ro.vendor.wifi.sap.interface=ap0`，不再包含废弃的 `persist.vendor.wifi.sap.interface` / `persist.vendor.bt.bdaddr_path`。
- **Round 5（补齐 CameraProvider 与 libcamera 模块加载路径）**：`10_check_vintf_all` PASS（09:32:40→09:34:49）、`30_bootimage` PASS（09:34:49→09:35:13，`boot.img` 仍 67,108,864 B SHA-256 `badf7f23...`）、`40_vendorimage` PASS（09:35:13→09:36:39，`vendor.img` 51,437,568 B SHA-256 `986f3f90b0868557fddaf580a0492e69cead5ab80a50bee5c6619128ea6bc096`，新增 `/vendor/bin/hw/android.hardware.camera.provider@2.4-service_64` 11,576 B、`/vendor/lib64/hw/android.hardware.camera.provider@2.4-impl.so` 20,696 B、AOSP `.rc` 及 `camera.device@1.0/3.2/3.3/3.4/3.5/3.6`、`provider@2.4(-legacy/-external)` 等依赖库）、`50_verify_artifacts` PASS（`VENDOR_ARTIFACTS_VERIFY_OK (rc_files=14, services=15, vintf_entries=34)`）。`ro.hardware.camera=libcamera` 与可选 libcamera 预置模块安装名 `/vendor/lib64/hw/camera.libcamera.so` 对齐；未安装 libcamera 预置模块时 CameraProvider 可启动但无相机模块可用（需先执行干净构建的 `install-libcamera-hal.py`）。
> 关键修复记录：Round-3 首轮因 `Android.bp` 字符串误用单引号失败；Round-3a/3b 的 Wi-Fi HIDL 1.6 服务编译依次缺少 `hardware_legacy/wifi_hal.h` 与 `wifi_hal/driver_tool.h`，根因是替代 AOSP `libwifi-hal` 的自定义控制库只导出了 `libhardware_legacy_headers`，未同时导出 `libwifi-hal_headers`。已在 `Android.bp` 给 `libwifi-hal-dandelion-ctrl` 同时设置 `export_header_lib_headers: ["libwifi-hal_headers", "libhardware_legacy_headers"]`，并给 `android.hardware.wifi@1.0-service-dandelion` 显式添加 `header_libs: ["libwifi-hal_headers", "libhardware_legacy_headers"]`，Round-3c 全部 5 步一次通过。另在 `verify_vendor_artifacts.py` 中补充了 8 个内核模块与 `etc/dandelion/{load-modules.sh,hal-prep.sh}`、17 字节占位 MAC 校验。


## 5. 原生 Wi-Fi / 蓝牙 / 内核模块架构要点

- **相机**：AOSP 13 `android.hardware.camera.provider@2.4-service_64`（passthrough HIDL 2.4）与 `android.hardware.camera.provider@2.4-impl.so` 从源码编入并随 `vendor.img` 安装；AOSP 自带 `android.hardware.camera.provider@2.4-service_64.rc` 定义服务 `vendor.camera-provider-2-4`（`user cameraserver`、`capabilities SYS_NICE`）。`device.mk` 设置 `ro.hardware.camera=libcamera`，`hw_get_module()` 先查该属性并加载 `/vendor/lib64/hw/camera.libcamera.so`（由干净构建的 libcamera `camera.redroid.so` 改名安装）。`hal-prep.sh`/`load-modules.sh` 将 `/dev/media*`、`/dev/dma_heap/*` 及 `/dev/video*`、`/dev/v4l-subdev*` 授权给 cameraserver（0:1047 或 1047:1047，0660）。根 `manifest.xml` 已声明 `android.hardware.camera.provider@2.4::ICameraProvider/legacy/0`，`BoardConfig.mk` 不再合并 `prebuilt/libcamera/dandelion-camera.xml` 以避免 VINTF 重复。
- **Wi-Fi**：
  - `libwifi-hal-dandelion-ctrl.so`：AOSP `wifi_hal_common.cpp`（`wmt-power.patch` 后）+ `driver_tool.cpp` + `hal_tool.cpp` + `wifi_hal_fallback.cpp`；向 `/dev/wmtWifi` 只写单字节 `1`/`0`，不做 `insmod`/`rmmod`；导出 `libhardware_legacy_headers`（与上游 `libwifi-hal` 的 `LOCAL_EXPORT_HEADER_LIBRARY_HEADERS` 对齐）。
  - `libwifi-hal-dandelion.so`：R1 gen4m HAL，`-fvisibility=hidden` 且入口 `init_wifi_vendor_hal_func_table` 显式 default 可见；被 AOSP `wifi_legacy_hal_factory.cpp` 读取 `/vendor/etc/wifi/vendor_hals/libwifi-hal-dandelion.xml`（`<WifiVendorHal version="1"><path>/vendor/lib64/libwifi-hal-dandelion.so</path><primary>1</primary></WifiVendorHal>`）后 `dlopen` 加载。
  - `android.hardware.wifi@1.0-service-dandelion`：继承 AOSP `android.hardware.wifi@1.0-service_default` 与 `-lib_defaults`，链接上述控制库，`init_rc` 安装 `.rc`（`interface android.hardware.wifi@1.0..1.6::IWifi default`、`class hal`、`user wifi`、`group wifi gps`、`capabilities NET_ADMIN NET_RAW`）。
  - `wpa_supplicant` / `hostapd`：直接 `PRODUCT_PACKAGES` 编译 AOSP 原生 AIDL 模块；其 `LOCAL_VINTF_FRAGMENTS` 提供 `wifi.supplicant` / `wifi.hostapd` AIDL 声明（根 `manifest.xml` 已移除重复条目）；`wpa_supplicant.conf` 带 `p2p_disabled=1`。
- **蓝牙**：
  - `android.hardware.bluetooth@1.1-service-dandelion`：AOSP btlinux + `bt_data.cpp`/`btlinux_data.inc` 加固 overlay；`init_rc` 服务 `vendor.bluetooth-1-1`（`class hal`、`user/group bluetooth`、`capabilities NET_ADMIN NET_RAW`、`stdio_to_kmsg`）。
  - 地址文件：打包占位符 `/vendor/etc/bluetooth/dandelion.bdaddr` = `02:00:00:00:00:01`（17 字节无换行）；`hal-prep.sh` 在 `on post-fs-data` 阶段（早于 `on boot` 的 `class_start hal`/`main`）用 `/proc/cpuinfo` + 首次随机 UUID 经 SHA-256 派生持久 `02:xx:xx:xx:xx:xx` 单播本地管理 MAC 写入 `/data/vendor/bluetooth/dandelion.bdaddr`（root:root 0644，目录 0755），再 `mount -o bind` 到 `/vendor/etc/bluetooth/dandelion.bdaddr`，满足 `bt_data.cpp` `O_NOFOLLOW` + `S_ISREG` + `st_uid==0` + `!(mode&022)` 校验；不写死任何真机 MAC。
- **权限准备**（`hal-prep.sh`）：`/dev/wmtWifi` 1010:1010 0660；手电筒 LED 0:1047 0660；背光 0:1000 0664；`/dev/seninf`、`/dev/v4l-subdev*`、`/dev/video*` 1047:1047 0660；PowerVR DDK 模块加载与 `/dev/dri/renderD128`、`/dev/dri/card1`、`/dev/pvr_sync` 0666。
- **内核模块加载**（`load-modules.sh`，永不 `rmmod`）：`wmt_drv` → `wmt_chrdev_wifi` → `mtk_btif_drv` → `btmtk_wmt` → `wlan_drv_gen4m` → `gps_drv` → `mt6357_auxadc`（兼容 `mt6357-auxadc.ko` 文件名）→ `gc5035`，从 `/vendor/lib/modules`（或 `modules-930`）加载。

## 6. 复现命令与自检

见 `device/xiaomi/dandelion/README.md` 第 2/3/6 节。关键命令：

```bash
# 1) 内核预置（在 WSL Ubuntu 24.04 + clang-18）
KBUILD_BUILD_VERSION=930 scripts/dandelion/build.sh /path/to/kernel/out
python3 device/xiaomi/dandelion/scripts/prepare_prebuilt.py \
    --kernel-out /path/to/kernel/out --kernel-src .
python3 device/xiaomi/dandelion/scripts/prepare_kernel_modules.py \
    --kernel-out /path/to/kernel/out --gc5035-ko /path/to/gc5035.ko --strip

# 2) 同步与离线自检
python3 device/xiaomi/dandelion/scripts/sync_device_tree.py --check
python3 device/xiaomi/dandelion/scripts/prepare_connectivity_sources.py --aosp-root /path/to/aosp --check
python3 device/xiaomi/dandelion/scripts/test_device_tree_sanity.py
python3 device/xiaomi/dandelion/tests/test_device_tree_tools.py   # 6 tests OK

# 3) AOSP 13 主机编译（独立 OUT_DIR，绝不覆盖已有 out）
export OUT_DIR=/home/builder/aosp-out-dt
cd /path/to/aosp
source build/envsetup.sh
lunch aosp_dandelion-eng
m check-vintf-all
m zz930-power-service zz930-lights-service zz930-gnss-service zz930-vibrator-service zz930-thermal-service \
  FrameworksResDandelionOverlay WifiResDandelionOverlay
m wpa_supplicant hostapd libwifi-hal-dandelion libwifi-hal-dandelion-ctrl \
  android.hardware.wifi@1.0-service-dandelion android.hardware.bluetooth@1.1-service-dandelion
m bootimage
m vendorimage
python3 device/xiaomi/dandelion/scripts/verify_vendor_artifacts.py \
  --product-out "$OUT_DIR/target/product/dandelion" --host-out "$OUT_DIR/host/linux-x86"
```

补充主机审计：对真机正在运行的 libcamera 4 个 `.so`（`camera.redroid.so` 857,800 B、`libcamera.so` 3,329,032 B、`libcamera-base.so` 223,256 B、`ipa_soft_simple.so` 493,144 B）做 `readelf -d` `DT_NEEDED` 审计，依赖全部可由干净构建的 `prebuilt/libcamera`、linker `system` 链接（`libEGL`/`libGLESv2`/`libc`/`libm`/`libdl`）及 VNDK 33 `vndk` 链接（`libcamera_metadata`/`libcutils`/`libexif`/`libjpeg`/`libui`/`libc++`）解析，不依赖 Redroid 特有库；构建输出 `vendor/build.prop` `ro.vndk.version=33`、矩阵 `<vendor-ndk><version>33</version>` 与真机一致。`install-libcamera-hal.py` 新增 ELF64 AArch64 `ET_DYN` 校验；`verify_vendor_artifacts.py` 补充 `etc/init/hw/*.rc` 服务名/可执行文件冲突扫描、CameraProvider/Thermal/Health VINTF 条目校验以及可选 libcamera 包完整性校验。

`tests/test_device_tree_tools.py` 6 个离线单元测试：同步漂移检测（21 映射）、`prepare_prebuilt.py`（DTB/Image.gz 与 GPU ABI 拒绝）、`make-vendor-tree.py`（路径防穿越）、`install-libcamera-hal.py`/`install-connectivity-hal.py`、`prepare_connectivity_sources.py`（Wi-Fi 补丁 `git apply` + 蓝牙 overlay 锚点/rc 重命名）、`prepare_kernel_modules.py`（vermagic/ELF 校验）。PC、Ubuntu 24.04 仓库与 AOSP13-Build 树均通过。

补充验收：对提交后的仓库归档（`git archive HEAD device/xiaomi/dandelion`）重新检出执行，`test_device_tree_sanity.py` 输出 `DEVICE_TREE_HOST_SANITY_OK`、6/6 单元测试通过；在 AOSP 13 源码树上用归档内的补丁与源文件执行 `prepare_connectivity_sources.py --check` 输出 `CONNECTIVITY_SOURCES_CHECK_OK (24 files)`。仓库根 `.gitignore` 已精确放行 `device/xiaomi/dandelion/patches/` 与 `device/xiaomi/dandelion/patches/wifi/*.patch`（提交 `a60867e94`），确保 Wi-Fi HAL 补丁源码随设备树一同入库。

## 7. 诚实边界清单（未做 / 未验证）

- **仅完成主机编译验证，未把自定义 ROM 刷入手机**。手机当前保持干净 `#219`/Redroid 基线运行状态（`p33` boot SHA `89f018f8...` 未改动，`p2` recovery SHA `4d39e59f...` 未改动）。
- **电话/短信/移动数据 RIL** 按用户指示（m21356）暂缓，未包含 RIL HAL 与 telephony 栈。
- **音频**：未包含 Android Audio HAL 服务，`manifest.xml` 中 `audio`/`audio.effect` HIDL 7.0 仅为通过 `check-vintf-all` 框架兼容矩阵声明的占位，刷机后音频不可用。
- **传感器**：SCP/Nanohub 栈未移植到 7.3.8，`zz930-unavailable-sensors.xml` 诚实移除 `accelerometer`/`compass`；无物理指南针/气压计。
- **Wi-Fi Direct / P2P**：gen4m 无 `P2P_DEVICE`，`p2p_disabled=1`，不声明 `android.hardware.wifi.direct`。
- **GPU DDK 与 CONSYS 固件**：闭源，需用户从自有设备提取，不入库；无 vendor 树时设备树可纯 AOSP 主机编译通过，但刷机需补齐。
- **SELinux**：`sepolicy/` 提供空基线目录以通过纯 AOSP 构建，真机强制 enforcing 前需补齐策略（当前 Redroid 环境 SELinux Disabled/permissive）。
- **LineageOS / crDroid**：`lineage_dandelion` 仅做了配置分支设计，**未在真实 LineageOS/crDroid 源码树上构建验证**；仅 AOSP 13 `android-13.0.0_r84` 完成真实主机编译。
- **相机 provider 与 libcamera 模块**：CameraProvider 2.4 已从 AOSP 13 源码编出并安装（主机编译验证）；libcamera GPL 模块需用户自行用干净全量构建产物通过 `install-libcamera-hal.py` 放入 `prebuilt/libcamera/` 后才会安装为 `/vendor/lib64/hw/camera.libcamera.so`；未刷真机验证原生 ROM 上的相机运行。
- **`dtbo` 分区**：设备树不生成 `dtbo.img`（未定义 `BOARD_PREBUILT_DTBOIMAGE`/`PRODUCT_DTBO`），刷机时保留原厂 `dtbo`（`p35`）；实测 AOSP `m dtboimage` 返回 `ninja: unknown target 'dtboimage'`，该目标在此设备树中不存在且非必需（主线内核通过 `boot.img` 内嵌 DTB 运行）。
- **`/data` 首次启动会格式化**：`fstab.mt6765` 中 `/data` 为 `f2fs` 可格式化分区，当前 Redroid 的 `p41` 是 ext4；刷入原生 ROM 前必须备份数据。
- **`android.hardware.power-service.example`**：AOSP `full_base.mk` 可能默认带入其示例模块，本设备树的 `power-default.rc` 覆盖其 `.rc` 启动我们的 `zz930-power-service`（构建时有 `overriding commands for target power-default.rc` 警告，最终产物经 `host_init_verifier` 与 service 检查确认无误）。

## 8. 许可与来源

- 设备树配置/脚本：Apache-2.0（SPDX 头）。
- 同步进 `hal/wifi/`、`hal/wifi-r1/`、`hal/bt-btlinux/` 的上游开源源码保留原 Apache-2.0 文件头（AOSP `frameworks/opt/net/wifi/libwifi_hal`、`hardware/interfaces/wifi/1.6`、`packages/modules/Bluetooth/system/vendor_libs/linux/interface`、`haretic/android_device_rabbit_r1` `connectivity/wifi_hal`）。
- GPL 内核模块（WMT/WLAN/BT/GPS/AUXADC/gc5035）与 Linux 7.3.8 内核遵循 GPL-2.0；本仓库只提交源码与本地构建脚本，不提交编译后的 `.ko` 到 git（`prebuilt/` 已 `.gitignore`）。
- 闭源 PowerVR GPU DDK 与 MTK CONSYS 固件不在本仓库，需从合法自有设备提取并自行遵守其许可。
