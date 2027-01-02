# dandelion (Redmi 9A, MT6765) 自定义 ROM 设备树（Linux 7.3.8-userxd+）

本目录是可直接放到 Android 源码树 `device/xiaomi/dandelion/` 的完整 Android 设备树，面向基于本项目 **7.3.8 内核 + 配套内核设备树（DTS / 嵌入 FDT）+ 开源 OSS 用户态 HAL** 编译类原生 ROM（AOSP 13、LineageOS 20 / crDroid 9 等 Android 13 系）。

与内核仓库的关系：
- 本仓库本身同时是完整 Linux 7.3.8 内核源码树（含 `arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts` 与 `drivers/misc/bringup_fdt_blob.h` 嵌入 FDT）。
- 用户态 HAL 源码维护在 `userspace/hal/` 与 `userspace/hardware-features/`、`userspace/cgroup-cpuset/`；通过 `scripts/sync_device_tree.py` 同步进 `hal/`、`configs/` 的副本，由测试保证同步不漂移。
- 本 README 提供在纯 AOSP 13 和 LineageOS / crDroid 系源码树中构建的方法、产物验证和闭源 GPU DDK 依赖边界。

## 1. 关键硬件/启动参数（已在 7.3.8 真机验证）

| 项目 | 值 | 证据/来源 |
|---|---|---|
| SoC / 架构 | MT6765 (MT6762G 家族 dandelion)，ARM64 + 32 位兼容，PowerVR GE8320 | `/proc/cpuinfo`、GPU DDK `pvrsrvkm` |
| `boot` (`p33`) / `recovery` (`p2`) | 各 64 MiB（`67,108,864` B） | `/sys/class/block/mmcblk0p33/size = 131072` |
| `dtbo` (`p35`) | 8 MiB | `/sys/class/block` |
| `super` (`p38`) | **4,831,838,208 B**（`9,437,184` 扇区，约 4.50 GiB） | `/sys/class/block/mmcblk0p38/size`（注意并非 crDroid blossom 树里的 6.98 GB） |
| boot header | **v2**，page `2048`，`kernel_addr=0x40080000`、`ramdisk_addr=0x51b00000`、`tags_addr=0x47880000`、`dtb_addr=0x47880000` | `#219` 真机 `boot.img` 头字段实测（`pack_boot.py` 亦断言） |
| 内核压缩格式 | `Image` 经确定性 gzip 压缩（`gzip.compress(..., level=9, mtime=0)`） | `scripts/dandelion/pack_boot.py`（内核段开头 `1f 8b`） |
| DTB 加载机制 | `boot.img` 尾部带 canonical `board.dtb`（`50,851 B`），同时内核 `bringup_fdt_override.c` 在启动早期把 FDT 替换为内嵌 `bringup_board_dtb` | 内核源码 + 实机 `/proc/device-tree` |

## 2. 内核构建与预置文件生成（重要：不要直接用 AOSP 13 自带 clang-14 编 7.3.8）

Linux 7.3 需要较新的 Clang（本项目真机验证使用 Ubuntu 24.04 的 `clang-18`；AOSP 13 `prebuilts/clang` 默认 `clang-r450784d` 为 clang 14，不适合直接编 7.3.8）。
同时闭源 PowerVR DDK `pvrsrvkm.ko`/`pvr7_compat.ko` 要求内核严格保留 `LOCKDEP`/`PROVE_LOCKING`/`PREEMPT`/`SMP`/`MODULE_UNLOAD` 且 `MODVERSIONS` 关闭、`LOCALVERSION` 匹配 `7.3.8-userxd+` 的 vermagic ABI。`scripts/dandelion/build.sh` 会执行 `Image modules dtbs` 并在构建后校验这些不变量。
因此设备树默认采用**预置内核**方式：

```bash
# 1) 在内核源码根目录编译（本仓库 scripts/dandelion/build.sh 会自动同步 FDT 并校验全部 GPU ABI 不变量）
#    注意脚本内部已正确传 ARrm64 LLVM=1 与 KERNELRELEASE=7.3.8-userxd+（切勿单独传裸 ARrm64 目标）
KBUILD_BUILD_VERSION=930 scripts/dandelion/build.sh /path/to/kernel/out

# 2) 生成设备树 prebuilt/kernel/Image.gz、prebuilt/dtb/board.dtb 与 configs/kernel/dandelion-7.3.8.config
python3 device/xiaomi/dandelion/scripts/prepare_prebuilt.py \
    --kernel-out /path/to/kernel/out \
    --kernel-src .
```

生成物（`prebuilt/` 已加 `.gitignore`，可随时重现；`configs/kernel/dandelion-7.3.8.config` 随仓库提交以保证全新克隆时 `BOARD_KERNEL_CONFIG_FILE` 即存在）：
- `prebuilt/kernel/Image.gz`：对未压缩 `Image` 做确定性 `gzip` 压缩（`mtime=0`），经 `PRODUCT_COPY_FILES` 复制为 `$(PRODUCT_OUT)/kernel`，由 `mkbootimg` 原样打包进 `boot.img`。
- `prebuilt/dtb/board.dtb`：位于 `BOARD_PREBUILT_DTBIMAGE_DIR` 目录，`build/make` 自动拼成 `dtb.img` 并传给 `mkbootimg --dtb`，同时内核 `bringup_fdt_override.c` 内嵌的正是同一份字节数组。

> **为什么 `boot.img` 还要带 DTB？** `bringup_fdt_override.c` 在启动早期保留 bootloader（LK）传入的 FDT 做内存预留扫描（并用其 `atag,devinfo` 与面板参数），随后将 `initial_boot_params` 切换为内嵌主线 FDT。`board.dtb` 与内嵌 FDT 字节完全一致，确保 mkbootimg header v2 完整性校验、`dtbo` overlay 残留不会破坏启动，并且 `/chosen` 的 `atag,devinfo` 能正常传递给主线设备树。

> **`dtbo` 分区说明**：本设备树不定义 `BOARD_PREBUILT_DTBOIMAGE`/`PRODUCT_DTBO`，刷机时保持原厂 `dtbo`（`p35`）不变即可；AOSP 13 在此配置下没有 `dtboimage` 目标（实测 `m dtboimage` 返回 `ninja: unknown target 'dtboimage'`），`m bootimage`/`m vendorimage` 不受影响。


### 2.1 配套 GPL 内核模块（Wi-Fi / BT / GPS / 前摄）

`.config` 中 `CONFIG_MTK_CONN_{WMT,WLAN_CHRDEV,WLAN_GEN4M,BTIF,BT,GPS}=m` 与 `CONFIG_MEDIATEK_MT6357_AUXADC=m` 均以模块形式编译（`CONFIG_VIDEO_GC5035` 未设，`gc5035.ko` 用外部 `M=` 包装目录从 `drivers/media/i2c/gc5035.c` 单独编译，不改内核 `.config`）。全部为 GPL 开源内核代码，由 `scripts/dandelion/build.sh`（或 `make O=$OUT ARCH=arm64 LLVM=1 KBUILD_BUILD_VERSION=930 modules`）编出后，用 `scripts/prepare_kernel_modules.py` 校验 AArch64 `ET_REL` 与 vermagic `7.3.8-userxd+ SMP preempt mod_unload aarch64`，`--strip` 仅去掉调试段（保留符号表/modinfo，总大小约 5.7 MB），写入 `prebuilt/modules/`，再由 `device.mk` 通配安装到 `/vendor/lib/modules/`，启动时由 `hal-prep.sh`/`load-modules.sh` 按顺序 `insmod`（永不 `rmmod`）：

- `wmt_drv.ko`、`wmt_chrdev_wifi.ko`、`wlan_drv_gen4m.ko`、`mtk_btif_drv.ko`、`btmtk_wmt.ko`、`gps_drv.ko`、`mt6357-auxadc.ko`（内核树内 `=m` 模块）
- `gc5035.ko`（前摄驱动，外部 `M=` 包装构建）

```bash
# 例：构建并安装模块到设备树（在 WSL Ubuntu 24.04 / clang-18）
python3 device/xiaomi/dandelion/scripts/prepare_kernel_modules.py \
    --kernel-out /path/to/kernel/out \
    --gc5035-ko /path/to/gc5035.ko \
    --strip
```

## 3. 编译自定义 ROM

### 方式 A：纯 AOSP 13（`android-13.0.0_r84`，已在 `AOSP13-Build` 实测主机编译验证）

把本目录复制（或链接）到 AOSP 根目录的 `device/xiaomi/dandelion`，生成好 `prebuilt/` 后：

```bash
export OUT_DIR=/path/to/out-dt   # 独立输出目录，避免覆盖已有产物
source build/envsetup.sh
lunch aosp_dandelion-eng

# 1) VINTF 兼容性校验（合并主 manifest + wpa_supplicant/hostapd/health 等 fragment）
m check-vintf-all

# 2) 原生编译开源 HAL（5 个系统 HAL + 2 个 RRO）
m zz930-power-service zz930-lights-service zz930-gnss-service zz930-vibrator-service zz930-thermal-service \
  FrameworksResDandelionOverlay WifiResDandelionOverlay

# 3) 原生编译 Wi-Fi / 蓝牙连通性栈（AOSP 13 wpa_supplicant/hostapd + Wi-Fi HIDL 1.6 + R1 gen4m HAL + btlinux）
m wpa_supplicant hostapd libwifi-hal-dandelion libwifi-hal-dandelion-ctrl \
  android.hardware.wifi@1.0-service-dandelion android.hardware.bluetooth@1.1-service-dandelion

# 4) 编译 boot.img（内核 + DTB + ramdisk，header v2）与 vendor.img
m bootimage
m vendorimage

# 5) 校验产物：ELF 架构、rc service 可执行文件存在性、重名 service、host_init_verifier、VINTF 合并结果
python3 device/xiaomi/dandelion/scripts/verify_vendor_artifacts.py \
  --product-out "$OUT_DIR/target/product/dandelion" --host-out "$OUT_DIR/host/linux-x86"
```

> 以上命令在主机 AOSP 13（`android-13.0.0_r84`、`OUT_DIR=/home/builder/aosp-out-dt`）完成真实构建验证，包括 `boot.img` 67,108,864 B header v2 与 `vendor.img` 全量链接。**仅完成主机编译验证，尚未把编译出的自定义 ROM 刷入真机**；真机启动相关风险见第 4 节诚实清单与第 5 节。

### 方式 B：LineageOS 20 / crDroid 9（Android 13 系）

- `AndroidProducts.mk` 检测到 `vendor/lineage/config/common.mk` 时自动注册 `lineage_dandelion`。
- 电话/短信/移动数据 RIL 按项目约定暂缓，因此 `lineage_dandelion.mk` 使用非电话基类（`common.mk`）而非 `common_full_phone.mk`；后续做完 RIL 再切换。
- 若外部树提供 `device/mediatek/sepolicy_vndr/SEPolicy.mk` 或 `vendor/xiaomi/dandelion/{BoardConfigVendor.mk,dandelion-vendor.mk}`，`BoardConfig.mk` / `device.mk` 会自动 `include`（纯 AOSP 下不存在时自动跳过，不会报错）。

## 4. 开源 HAL 与闭源 blob 边界（诚实清单）

设备树直接编译开源 HAL 源码（源自 `userspace/hal/`）：
- **Power HAL**：`zz930-power-service`（AIDL V3：`LOW_POWER`/`SUSTAINED_PERFORMANCE`、Boost、`IPowerHintSession` uclamp 反馈）。
- **Lights HAL**：`zz930-lights-service`（AIDL v2 `ILights`，映射到 DSI 背光 `14014000.dsi.0`）。
- **Vibrator HAL**：`zz930-vibrator-service`（AIDL v2，`regulator-haptic` `input_ff` FF_RUMBLE + 回调与幅度）。
- **GNSS HAL**：`zz930-gnss-service`（AIDL v2，经 `gps_drv`/`/dev/stpgps` 桥接推送星况/位置）。
- **Thermal HAL**：`zz930-thermal-service`（HIDL `IThermal@2.0`/`@1.0`，读真实 `/sys/class/thermal` 热区）。
- **Health HAL**：AOSP 官方 `android.hardware.health-service.example`（AIDL `IHealth`）。

需要由脚本/vendor 树安装或外部组件提供（不在纯 AOSP 源码内，未在 `PRODUCT_PACKAGES` 硬编码，保证纯 AOSP 主机构建通过）：
1. **PowerVR GE8320 GPU DDK（闭源用户态 + 内核模块）**：必须从用户自己设备/固件提取（闭源版权，不入库）：
   - 内核模块：`pvrsrvkm.ko`、`pvr7_compat.ko`（必须与 `7.3.8-userxd+ SMP preempt mod_unload aarch64`、锁内核 `LOCKDEP=y` ABI 一致；加载参数 `pvr_apm=0 pvr_rate_mhz=390`）。
   - 用户态库：`libIMGegl.so`、`libGLESv1_CM_mtk.so`/`libGLESv2_mtk.so`/`libEGL_mtk.so`、`libPVRMtkutils.so`、`libsrv_um.so`、`libged.so`、`libgpud.so`、`libgralloc_extra.so`、`libgralloc_metadata.so`、`libion_mtk.so`、`libion_ulit.so`、`libmpvr.so` 以及 `gralloc.rogue.so`、`libdrm.so`（64 位 `vendor/lib64` 与真机存在的 32 位兼容库 `vendor/lib`；本机实测 32 位 `libmpvr.so` 不存在，已从清单移除），固件 `rgx.fw`/`rgx.sh`（如有）。
   - 本仓库 `proprietary-files.txt` 给出路径清单，配套 `scripts/make-vendor-tree.py` 可由本地提取目录生成 `vendor/xiaomi/dandelion/` 预置模块树；未生成时 `device.mk` 自动跳过 vendor include。
2. **Wi-Fi / 蓝牙（全部开源，已改为设备树内源码直编，不再依赖 `prebuilt/connectivity` 预编译拷贝）**：
   - **Wi-Fi**：
     - `libwifi-hal-dandelion-ctrl`（`cc_library_shared`，64 位）：由 AOSP `frameworks/opt/net/wifi/libwifi_hal` 的 `driver_tool.cpp`、`hal_tool.cpp`、`wifi_hal_fallback.cpp` + 应用了 `patches/wifi/wmt-power.patch` 的 `wifi_hal_common.cpp` 组成；对 `/dev/wmtWifi` 只写单字节 `'1'`/`'0'`（无 NUL、无 `insmod`/`rmmod`），`is_wifi_driver_loaded` 使用静态缓存。
     - `libwifi-hal-dandelion`（`cc_library_shared`，64 位）：R1 gen4m 开源 HAL（6 个 `.cpp`，Apache-2.0，来自 `haretic/android_device_rabbit_r1`，应用 `patches/wifi/dandelion-gen4m.patch` 只保留 `wlan0`）；由 AOSP `wifi_legacy_hal_factory.cpp` 读取 `/vendor/etc/wifi/vendor_hals/libwifi-hal-dandelion.xml` 后 `dlopen` 加载。
     - `android.hardware.wifi@1.0-service-dandelion`（`cc_binary`，`relative_install_path: "hw"`）：继承 AOSP 13 `android.hardware.wifi@1.0-service_default` 与 `-lib_defaults` 的 17+1 个源文件，链接上述控制库；`.rc` 中仅保留 `NET_ADMIN NET_RAW`（不再需要 `SYS_MODULE`）。
     - `wpa_supplicant` 与 `hostapd`：直接使用 AOSP `external/wpa_supplicant_8` 原生 AIDL 模块（`WPA_SUPPLICANT_VERSION := VER_0_8_X`、`BOARD_*_DRIVER := NL80211`），它们的 `LOCAL_VINTF_FRAGMENTS` 自动提供 `android.hardware.wifi.supplicant` / `android.hardware.wifi.hostapd` AIDL 声明（因此根 `manifest.xml` 不再重复声明这两项）。`configs/wifi/wpa_supplicant.conf` 含 `p2p_disabled=1`（gen4m 不支持 `P2P_DEVICE`，避免 AIDL supplicant 把 `wlan0` 误判为 P2P iface）。
     - 可用 `python3 device/xiaomi/dandelion/scripts/prepare_connectivity_sources.py --aosp-root /path/to/aosp [--r1-wifi-dir ...] --check` 校验/刷新上游源码+补丁副本（默认已随设备树提交 24 个已打补丁源文件，纯 LF、Apache-2.0 头保留）。
   - **蓝牙**：
     - `android.hardware.bluetooth@1.1-service-dandelion`（`cc_binary`）：基于 AOSP `vendor_libs/linux/interface` 的 btlinux，经 `scripts/prepare_connectivity_sources.py` 按精确上游 SHA 校验后替换为加固实现（mgmt socket 四阶段配置 + 用户通道、`configureRpcThreadpool(4,true)`、全局生命周期互斥），源码 `hal/bt-btlinux/` 源自 `userspace/hal/bt-btlinux/`。
     - 蓝牙地址：`/vendor/etc/bluetooth/dandelion.bdaddr` 打包的是 17 字节占位符 `02:00:00:00:00:01`；首次启动在 `post-fs-data`（`hal-prep.sh`，早于 `class_start hal`/`main`）用本机信息 + 首次随机熵生成持久 `02:xx:xx:xx:xx:xx` 本地管理单播 MAC 到 `/data/vendor/bluetooth/dandelion.bdaddr`（root:root 0644），再 `mount -o bind` 覆盖到 `/vendor/etc/bluetooth/dandelion.bdaddr`（满足 `O_NOFOLLOW`/`S_ISREG`/`st_uid==0`/非组写检查）。**不在仓库或镜像里写死任何真机 MAC**。
   - **芯片固件与 GPU 闭源 blob**：MTK CONSYS Wi-Fi/BT 固件（`/vendor/firmware/{BT_FW.cfg,WIFI_RAM_CODE_soc1_0_1_1.bin,WMT_SOC.cfg,soc1_0_*}`）与 PowerVR DDK `.ko`/`.so`/`rgx.fw` 属闭源，列入 `proprietary-files.txt`，由用户从自己设备用 `scripts/make-vendor-tree.py` 提取到 `vendor/xiaomi/dandelion/`（不入库）；原生 AOSP 构建使用源码直编的 `wpa_supplicant`/`hostapd`，不依赖 `libwpa_client.so`。
   - 旧的 `scripts/install-connectivity-hal.py` 保留用于 Redroid/从已编好 ROM 收集产物，**原生设备树构建不需要运行它**。
3. **相机 OSS libcamera HAL + AOSP CameraProvider**：AOSP 13 原生源码已编入 `android.hardware.camera.provider@2.4-service_64`（`/vendor/bin/hw/`）与 `android.hardware.camera.provider@2.4-impl`（`/vendor/lib64/hw/`，依赖的 `camera.device@1.0/3.2/3.3/3.4/3.5/3.6`、`provider@2.4-legacy/external` 等自动安装），由 AOSP 自带 `.rc` 以服务 `vendor.camera-provider-2-4` 注册 `android.hardware.camera.provider@2.4::ICameraProvider/legacy/0`（根 `manifest.xml` 已声明该 HAL，不再合并单独的 `dandelion-camera.xml` 以免重复）。libcamera HAL 模块需使用 `userspace/hal/camera/` 的补丁/构建脚本（`build_libcamera.sh`）在独立 `DAND_WORK` 干净全量构建后，通过 `scripts/install-libcamera-hal.py` 放入 `device/xiaomi/dandelion/prebuilt/libcamera/`（`camera.redroid.so`、`libcamera.so`、`libcamera-base.so`、`ipa_soft_simple.so`）；`device.mk` 将 `camera.redroid.so` 安装为 `/vendor/lib64/hw/camera.libcamera.so`，与 `ro.hardware.camera=libcamera` 对应（CameraProvider 通过 `hw_get_module()` 按该属性加载模块）。`hal-prep.sh`/`load-modules.sh` 额外把 `/dev/media*` 与 `/dev/dma_heap/*` 设为 `0:1047 0660` 供 cameraserver 打开。`libcamera` YAML、`camera_hal.yaml`（后摄 rotation 90、前摄 270）与 `ipa` 参数 YAML 均已随设备树安装。`install-libcamera-hal.py` 会校验所有输入 `.so` 必须为 AArch64 ELF64 `ET_DYN` 共享库（拒绝 x86_64 或目标文件），拒绝误放错误架构库。真机 libcamera 4 库 `DT_NEEDED` 审计（`camera.redroid.so`、`libcamera.so`、`libcamera-base.so`、`ipa_soft_simple.so`）表明：依赖全部落在 `prebuilt/libcamera`（`libcamera.so`/`libcamera-base.so`）、Android linker `[vendor]` 的 `system` 链接（`libEGL.so`、`libGLESv2.so`、`libc.so`、`libm.so`、`libdl.so`）与 VNDK 33 `vndk` 链接（`libcamera_metadata.so`、`libcutils.so`、`libexif.so`、`libjpeg.so`、`libui.so`、`libc++.so`）中，无 Redroid 专有依赖；构建生成的 `vendor/build.prop` `ro.vndk.version=33` 与 `compatibility_matrix.xml` `<vendor-ndk>33</version>` 与之吻合。
4. **音频**：当前 7.3.8 验证版未把音频 Android HAL 持久启用（内核 ALSA 最小通路曾验证，用户睡觉期保持零声音），`audio`/`audio.effect` HIDL 7.0 仅在 VINTF manifest 声明以通过 `check-vintf-all`（框架兼容矩阵要求），但本设备树不包含对应 Audio HAL 可执行服务，刷机后音频功能不可用，需自行接入验证过的音频 HAL/MTK 音频 vendor 配置。
5. **传感器**：加速度/陀螺/光感距离在 4.19 挂在 SCP Nanohub 总线（7.3.8 未移植 SCP 栈；本机无物理指南针/气压计，陀螺仪为虚拟）。因此 `zz930-unavailable-sensors.xml` 诚实声明移除 `accelerometer`/`compass` feature，不虚标。
6. **Wi-Fi P2P / Wi-Fi Direct**：当前 `wpa_supplicant.conf` 带 `p2p_disabled=1`（gen4m 未支持独立 `P2P_DEVICE` 接口类型，开启会使 AIDL supplicant 把 `wlan0` 误判为 P2P），所以设备树**不声明** `android.hardware.wifi.direct` feature（AOSP `frameworks/native/data/etc/android.hardware.wifi.xml` 仅声明 `android.hardware.wifi`，不含 direct）。
7. **SELinux**：`sepolicy/` 默认提供可编译的空基线目录，便于纯 AOSP 构建通过；上真机强制 enforcing 前需补齐 `sepolicy/vendor/` 对 PowerVR DDK、WMT、各 HAL 域的规则（或在 `system.prop`/`vendor.prop` 中按 ROM 安全策略调整）。

## 5. 关于“开机进 Recovery / 热重启”的特别说明

本机当前 Redroid 方案里普通 `reboot()` 受子 PID namespace `reboot_pid_ns` 拦截会落 Recovery，内核仓库另提供 `dandelion_normal_reboot` 模块与包装脚本。对**原生编译的自定义 ROM**（直接由 init 作为 PID1 运行在非嵌套命名空间），普通 `reboot` 走原生 `kernel_restart()`，不依赖该模块；只有 Redroid 的 PID namespace 嵌套场景才需要它。

## 6. 自检脚本

- `python3 scripts/test_device_tree_sanity.py`：检查 LF、XML 合法性、`BoardConfig` 头参数/偏移计算、`.config`/`PRODUCT_COPY_FILES` 引用本地文件存在性。
- `scripts/prepare_prebuilt.py`：从内核 `out` 与源码生成 `prebuilt/` 与 `configs/kernel/dandelion-7.3.8.config`。
- `scripts/sync_device_tree.py --check`：在内核仓库内校验 `hal/` 与 `configs/` 中的源码/配置副本与 `userspace/` 规范源逐字节一致（脱离内核仓库单独使用时自动跳过并提示自包含）。
- `python3 tests/test_device_tree_tools.py`：设备树工具脚本离线单元测试（覆盖同步漂移检测、DTB/Image.gz 生成与 ABI 拒绝、proprietary 列表路径防穿越与 vendor 树生成、libcamera/Wi-Fi/BT 预置脚本安装与校验）。
- `scripts/prepare_connectivity_sources.py --check`：对 AOSP 13 + R1 源码重新应用 `patches/wifi/*.patch` 与 btlinux overlay，校验 24 个提交源文件与上游逐字节一致。
- `scripts/prepare_kernel_modules.py`：校验并安装 8 个 GPL 内核模块到 `prebuilt/modules/`（AArch64 `ET_REL` + vermagic `7.3.8-userxd+ SMP preempt mod_unload aarch64`）。
- `scripts/verify_vendor_artifacts.py`：`m vendorimage` 后校验 `/vendor/bin/*`、`/vendor/lib64/*` 等产物存在且为 64 位 AArch64 ELF（含 CameraProvider 2.4 service_64 与 `-impl.so`），所有 `.rc` service 可执行文件存在、无重名 service，运行 `host_init_verifier` 多分区模式，检查合并 VINTF 清单包含 Wi-Fi 1.6/BT 1.1/相机 provider 2.4/电源/灯/振动/GNSS/热/health 等声明。


### 补充：用脚本收集开源 Wi-Fi / BT / libcamera 用户态产物

```bash
# 1) OSS libcamera（必须由全新 DAND_WORK 干净全量构建，4 个产物不可混用旧调试 .o）
python3 device/xiaomi/dandelion/scripts/install-libcamera-hal.py \
    --lib-dir /path/to/clean/libcamera/out \
    --vintf-xml userspace/hal/camera/dandelion-camera.xml

# 2) OSS Wi-Fi / Bluetooth HAL（仅 Redroid 或从已编译 ROM 收集产物时需要；原生设备树已在 Android.bp 源码直编，无需运行）
python3 device/xiaomi/dandelion/scripts/install-connectivity-hal.py \
    --libwifi-hal /path/to/libwifi-hal.so \
    --libwifi-hal-r1 /path/to/libwifi-hal-dandelion.so \
    --wifi-xml /path/to/libwifi-hal-dandelion.xml \
    --bt-service /path/to/android.hardware.bluetooth@1.1-service

# 3) 闭源 GPU DDK 等专有文件（仅在本地生成 vendor/xiaomi/dandelion，不提交到本公开仓库）
python3 device/xiaomi/dandelion/scripts/make-vendor-tree.py \
    --adb-serial <你的设备序列号> --allow-missing \
    --out-dir /path/to/rom/vendor/xiaomi/dandelion
```

安装或同步完成后，运行一致性测试：

```bash
python3 device/xiaomi/dandelion/scripts/sync_device_tree.py --check
python3 device/xiaomi/dandelion/scripts/test_device_tree_sanity.py
```
