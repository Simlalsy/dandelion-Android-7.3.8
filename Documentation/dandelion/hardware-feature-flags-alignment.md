# Android 硬件 Feature 声明对齐专项报告（脱敏版）

## 1. 背景与问题

Redroid 13 的 vendor 基础镜像继承自通用 Android 手持设备模板，包含：
- `/vendor/etc/permissions/handheld_core_hardware.xml`（标准 AOSP 模板原样拷贝，未针对具体硬件裁剪）；
- `/vendor/etc/permissions/android.hardware.touchscreen.xml`（AOSP 中注释为 `standard set of features for a touchscreen that does not support multitouch`）；
- `/vendor/etc/permissions/android.hardware.camera.xml`（AOSP 中注释为 `standard set of features for a non auto-focus camera`）。

我们在真机上只读检查 `pm list features`（49 项）与硬件实际状态，发现以下与 4.19 实机能力不符的声明错位（不涉及音频功能操作，音频/麦克风模板行未改动）：

1. **闪光灯 feature 缺失**：`pm list features` 无 `android.hardware.camera.flash`，而后摄 SY7803 闪光灯与 `setTorchMode` 手电筒早已真机验证可用，`dumpsys media.camera` 显示后摄 `Has a flash unit: true`。第三方相机或手电筒 App 若先检查 `PackageManager.FEATURE_CAMERA_FLASH` 会直接隐藏闪光灯功能。
2. **前置摄像头 feature 缺失**：`pm list features` 无 `android.hardware.camera.front`，尽管前摄 GC5035 已持久加载、`dumpsys media.camera` 报告 `Number of camera devices: 2`、`Facing: Front, Orientation: 270`。
3. **多点触控 feature 降级**：`touchscreen.xml` 只声明 `touchscreen` 与 `faketouch`，未声明 `touchscreen.multitouch`/`distinct`/`jazzhand`。而设备 `input2`（`NVTCapacitiveTouchScreen`，驱动 `drivers/input/touchscreen/novatek-nt36525-spi.c`）`getevent -p /dev/input/event2`（仅 ioctl 查询能力描述，不读取事件、不注入触控）实测：
   ```
   name: "NVTCapacitiveTouchScreen"
   INPUT_PROP_DIRECT
   ABS 0000 : min 0, max 720
   ABS 0001 : min 0, max 1600
   ABS 0018 (ABS_PRESSURE)     : min 0, max 1000
   ABS 002f (ABS_MT_SLOT)      : min 0, max 9      -> 10 个独立触点槽位（Type-B 多点协议）
   ABS 0030 (ABS_MT_TOUCH_MAJOR): min 0, max 255
   ABS 0035 (ABS_MT_POSITION_X): min 0, max 720
   ABS 0036 (ABS_MT_POSITION_Y): min 0, max 1600
   ABS 0039 (ABS_MT_TRACKING_ID): min 0, max 65535
   ABS 003a (ABS_MT_PRESSURE)  : min 0, max 1000
   ```
   支持 10 个独立跟踪指针，符合 AOSP `handheld_core_hardware.xml` 注释定义的 **Jazzhand（5 个及以上独立指针）** 标准（`android.hardware.touchscreen.multitouch.jazzhand.xml`）。
4. **加速度计与指南针 feature 虚标**：`handheld_core_hardware.xml` 带了 `android.hardware.sensor.accelerometer` 和 `android.hardware.sensor.compass`，但 `dumpsys sensorservice` 实测输出：
   ```
   No Sensors on the device
   devInitCheck : -19
   ```
   （`-19` = `-ENODEV`）。原因已在平台对齐中查明：原厂 4.19 的加速度/陀螺仪/光感/距离传感器经 SCP 协处理器私有总线 + Nanohub 固件采样（`ACCELHUB`/`ALSPSHUB`/`NANOHUB_MTK_IPI`），不在 AP I2C 上，而 7.3.8 尚未移植该 SCP Nanohub 栈。当 `hasSystemFeature(FEATURE_SENSOR_ACCELEROMETER)` 为 `true` 而 `SensorManager.getDefaultSensor()` 返回 `null` 时，第三方 App 常出现空指针崩溃。

## 2. 复用的官方 AOSP 机制与精确边界取舍

### 2.1 `<unavailable-feature>`（不修改模板原文件、不碰音频行）

AOSP 13 `frameworks/base/core/java/com/android/server/SystemConfig.java` 原生支持 `<unavailable-feature name="..."/>`（该机制在同机型开源设备树 `ref-r1-device/permissions/r1-hardware.xml` 中也用于按实际传感器列表取消磁力计 feature）：

- 第 217–219 行设计注释：`These are the features which this device doesn't support; the OEM partition uses these to opt-out of features from the system image.`
- 第 968–980 行解析 `<unavailable-feature>` 加入 `mUnavailableFeatures`；
- **第 1532–1534 行**（所有权限 XML 解析完毕、`readAllPermissions` 收尾阶段）统一执行 `for (String featureName : mUnavailableFeatures) removeFeature(featureName);`。

因此：
- 我们**完全不修改** `handheld_core_hardware.xml` 或其它已有 XML 的任何字节（真机前后核验 `handheld_core_hardware.xml` SHA-256 恒为 `c376510e1d8822ac730351c20d07a7873d7456a0db9a4bdf4b56cfc453eeb21b`），自然**一行也不会触碰音频/麦克风 feature**；
- 独立文件放在 `/vendor/etc/permissions/zz930-unavailable-sensors.xml`，无论按文件名排在 `handheld_core_hardware.xml` 前面还是后面都能正确移除。

### 2.2 为什么只加 `camera.flash` 而不加 `camera.autofocus`

本机后摄虽有 CN3927AF VCM 马达，但 libcamera 当前 `simple` 管线只上报 `LENS_INFO_AVAILABLE_AF_MODES = {OFF}`（手动对焦通过 `CONTROL_AF_MODE_OFF` + `LENS_FOCUS_DISTANCE` 实现），并无自动对焦状态机。AOSP 现成的 `android.hardware.camera.flash-autofocus.xml` 会同时声明 `autofocus` 与 `flash`，直接套用会虚标自动对焦能力。故本包只声明 `android.hardware.camera.flash` 与 `android.hardware.camera.front`，`camera.autofocus` 保持 `false`，留待自动对焦算法真正可用后再加。

> **2027-01-01 更新**：主摄对比度自动对焦算法（IPA `Af` 模块）现已实现并通过跨热重启真机验证（后摄 `CONTROL_AF_AVAILABLE_MODES` 已为 `[0, 1, 4, 3]`，详见[自动对焦专项报告](autofocus-cdaf-alignment.md)）。对应 libcamera 代码与 `hi1337.yaml` 已先行提交；`camera.autofocus` feature XML **仍未声明**（保持 `false`），因为 `tools/healthcheck_930.py` 与特性 XML 回滚测试当前将该特性期望写为 `False`，特性声明开关与测试预期更新将作为一个独立变更完整验证后落地。

## 3. 交付文件与精确哈希

| 手机持久路径 | 大小（字节） | 权限 | SHA-256 |
|---|---:|---|---|
| `/vendor/etc/permissions/zz930-camera-and-touch.xml` | 1,399 | `0644 root:root` | `b48e6217a9a4163aaccfc099f69cf8b21b2e0a0394cdca440605952fdc1f751b` |
| `/vendor/etc/permissions/zz930-unavailable-sensors.xml` | 1,107 | `0644 root:root` | `4441ab144eb78d0c12bf01e582895599f82bd68b273dfe59a18f8ecd740d85d9` |

源码与安装器位于仓库 `userspace/hardware-features/`（含 `install_device.sh install|rollback` 安装/回滚脚本、沙箱测试和 README）。备份记录在 `/data/vendor/feature_xml_backup/manifest.tsv`，回滚后归档改名为 `feature_xml_backup.rolledback.<pid>` 防二次误回滚。

## 4. 真机跨热重启验证数据（完整安装 ↔ 回滚 ↔ 重装双向闭环）

测试全程不打开相机预览、不拍摄图像、不触碰音频接口，所有重启均用前台 `/vendor/bin/zz930-reboot-android`（模块已含 `ksys_sync_helper` 刷盘）并核对 `boot_id` 变化与 `sys.boot_completed=1`。

1. **安装前基线**：`pm list features` 共 **49** 项，含 `sensor.accelerometer`/`sensor.compass`，不含 `camera.flash`/`camera.front`/`multitouch`。持久 `boot` SHA-256 = `425950a2e71bc34f83178781e141ca1d543d6393d35fdc514cf3e2c856a3dad5`，`recovery` SHA-256 = `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`。
2. **首次安装并热重启（101.4s）**：
   - 使用推送在手机上的脚本本体 `sh install_device.sh install` 运行成功（`INSTALL_FEATURE_XML_OK`），`manifest.tsv` 正确记录两个文件原先 `existed=0`。
   - 热重启后新 `boot_id` 生效，`pm list features` 变为 **52** 项（`49 + 5 新增 - 2 移除 = 52`）：
     - 新增 5 项全部存在：`android.hardware.camera.flash`、`android.hardware.camera.front`、`android.hardware.touchscreen.multitouch`、`android.hardware.touchscreen.multitouch.distinct`、`android.hardware.touchscreen.multitouch.jazzhand`；
     - 移除 2 项全部消失：`android.hardware.sensor.accelerometer`、`android.hardware.sensor.compass`；
     - `android.hardware.camera.autofocus` 仍为 `False`（符合预期）；
     - 原有 `bluetooth`、`bluetooth_le`、`camera`、`camera.any`、`location.gps`、`touchscreen`、`wifi` 等全部保留。
   - 交叉一致性确认：`dumpsys media.camera` 前摄 `Has a flash unit: false` / 后摄 `true`，`dumpsys sensorservice` 仍为 `No Sensors on the device (devInitCheck: -19)`——feature 声明与实际硬件列表现在**完全一致**。
3. **真机回滚验证**：运行独立的 `install_device.sh rollback`（脚本单独拷到 `/data/local/tmp` 测试不依赖包目录），两个 XML 被正确删除、备份目录归档为 `.rolledback.<pid>`；热重启 **101.4s** 后 `pm list features` **精确等于原始 49 项集合（Python 集合差集 `diff = 0`）**。
4. **再次安装恢复并持久验证**：重新运行 `install_device.sh install` 后热重启 **101.4s**，`pm list features` 再次精确等于 **52** 项验证集（集合完全相等断言通过），临时目录已清理干净（`/data/local/tmp/zz_feat*` 计数 = 0）。
5. **最终设备与充电状态**：
   - `boot`=`425950a2...`、`recovery`=`4d39e59f...` 保持不变；`handheld_core_hardware.xml` 哈希未变；
   - 相机 provider 与 GNSS 服务均 `running`，VCM DAC=`0`，前后摄均 `suspended`；
   - `stay_on_while_plugged_in=0`、`screen_off_timeout=60000`、`BRIGHT=0`、`mWakefulness=Asleep`；
   - Wi-Fi 在每次热重启后均**零干预自动连接**（`carrier=1` 且 IPv4 地址存在），熄屏后仍保持联网；
   - 最新墓碑保持历史 `tombstone_41`（零新增 native 崩溃），`LiveView` 的 `RECORD_AUDIO` appops 仍为 `deny`。

## 5. 仓库集成

- **全机完整回滚集成**：新增 `tools/persist930/feature_xml_layer.py`，并在 `tools/persist930/rollback_all.py` 中于 SoftAP `hostapd` 清理之后、基础层 `pd.rollback()` 之前调用。由于 `vendor/etc/permissions` 属于 `persist_device.py` `DIR_LISTS` 严格比对的 5 个目录之一，本清理采用**写盘前 fail-closed**策略：若两个文件已被用户修改、哈希不符或为符号链接/非普通文件，会在发出任何写盘脚本前抛出 `ValueError` 中止整个 `rollback_all.py`，避免基础层 `pd.rollback()` 在半途因目录列表不符中断。
- **体检工具可选检查**：`tools/healthcheck_930.py` 新增可选参数 `--require-hardware-features`（默认关闭，不影响尚未安装本 feature 包的其它设备）：开启后强制核验上述 5 个新增 feature 存在且 2 个未移植传感器 feature 已取消声明。已在真机上只读实测 `rc=0` 全部通过。

## 6. 诚实边界说明

- **传感器硬件本身仍未工作**：本包只是把 `PackageManager` feature 声明改成与“当前传感器尚未移植”的真实状态一致，**不代表 4.19 的加速度/光距传感器已在 7.3.8 上可用**。SCP Nanohub 栈移植仍是独立的平台级待办。
- **自动对焦 feature 待 AF 算法后补**：`camera.autofocus` 保持未声明，等 libcamera AF 算法（CDAF）或成熟开源 AF 状态机补齐并在真机验证后再声明。
