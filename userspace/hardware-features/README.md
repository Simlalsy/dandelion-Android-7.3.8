# Android 硬件 Feature 声明对齐包（非音频）

本目录修正 Redroid 13 通用 vendor 模板在 dandelion（Redmi Note 8 Pro 平台，`mt6765` / 7.3.8 内核）上**与实际硬件不符**的三处 `PackageManager` 系统 feature 声明。

**全程零修改任何已有 XML 文件**（不改动 `handheld_core_hardware.xml`、`android.hardware.camera.xml`、`android.hardware.touchscreen.xml` 的原字节），通过 `/vendor/etc/permissions/` 下新增两个独立 XML 完成叠加，并且**不涉及任何音频 / 麦克风 feature 行**。

## 1. 修正了什么

| 修正项 | 修正前（Redroid 通用模板继承） | 修正后 | 依据（真机实测） |
|---|---|---|---|
| 相机闪光灯 | 未声明 `android.hardware.camera.flash`（通用 `android.hardware.camera.xml` 注释写的是 non auto-focus 集） | **声明 `camera.flash`** | 后摄 SY7803 闪光灯/手电筒经 `CameraManager.setTorchMode` 实测可用，`dumpsys media.camera` 后摄 `Has a flash unit: true`、前摄 `false` |
| 前置摄像头 | 未声明 `android.hardware.camera.front`（前摄 GC5035 虽已枚举但 feature 缺失） | **声明 `camera.front`** | `dumpsys media.camera` 双摄，`Facing: Front, Orientation: 270` |
| 自动对焦（后摄） | 未声明 `android.hardware.camera.autofocus` | **声明 `camera.autofocus`**（不声明 `camera.front.autofocus`） | 后摄 CDAF（AF v3）已真机跨重启验证：`afAvailableModes=[0,1,4,3]`、手动对焦与单触/连续自动对焦均收敛锁定；前摄 GC5035 定焦 `afModes=[0]` |
| 多点触控等级 | 仅声明 `touchscreen`（模板 `touchscreen.xml` 写的是不支持多点版） | **声明 `touchscreen.multitouch` / `.distinct` / `.jazzhand`**（jazzhand 全集） | `/dev/input/event2`（`NVTCapacitiveTouchScreen`, `spi-nt36525b`）`getevent -p` ioctl 能力查询返回 `ABS_MT_SLOT` `max=9`（10 个独立槽位）+ `TRACKING_ID`/`POSITION_X`/`POSITION_Y`/`TOUCH_MAJOR`/`PRESSURE` |
| 加速度计/指南针 feature 虚标 | 通用 `handheld_core_hardware.xml` 声明了 `sensor.accelerometer` 和 `sensor.compass` | 用 `<unavailable-feature>` **取消这两项声明** | `dumpsys sensorservice` 实测 `No Sensors on the device`（`devInitCheck: -19` 即 `-ENODEV`）：4.19 传感器走 SCP Nanohub 私有总线，7.3.8 尚未移植该栈 |

**刻意不声明的内容**：
- **`android.hardware.camera.autofocus` 已声明**（2027-01-02，后摄 CDAF 真机验证通过后）；**`android.hardware.camera.front.autofocus` 不声明**（前摄 GC5035 定焦，`afModes=[0]`）。
- **多摄像头并发、RAW、手动 Sensor 参数、相机全手动等 feature**（`camera.concurrent` / `camera.raw` / `camera.manual_sensor` / `camera.full`）不声明，与当前 CPU 软 ISP 限制一致。
- **音频与麦克风 feature 不动**：`handheld_core_hardware.xml` 中自带的音频/麦克风模板行本包既不增也不删。

## 2. 为什么 `<unavailable-feature>` 可靠且与文件名顺序无关

AOSP 13 `frameworks/base/core/java/com/android/server/SystemConfig.java`：
- 第 217–219 行注释明确该机制用途：`These are the features which this device doesn't support; the OEM partition uses these to opt-out of features from the system image.`；
- 解析 XML 遇到 `<unavailable-feature name="...">` 时把名字加入 `mUnavailableFeatures` 集合（968–980 行）；
- 在**所有分区权限 XML 全部读取完毕之后**，统一执行（1532–1534 行）：
  ```java
  for (String featureName : mUnavailableFeatures) {
      removeFeature(featureName);
  }
  ```
所以即使 `zz930-unavailable-sensors.xml` 文件名排在 `handheld_core_hardware.xml` 后面或前面，最终移除结果都一样。第三方 App 调用 `hasSystemFeature(FEATURE_SENSOR_ACCELEROMETER)` 将得到 `false`，与 `SensorManager.getDefaultSensor(TYPE_ACCELEROMETER)` 返回 `null` 保持一致（避免 `getDefaultSensor(...).registerListener` 空指针崩溃）。开源同机型设备树 `android_device_rabbit_r1` 的 `permissions/r1-hardware.xml` 也采用同一 `<unavailable-feature>` 机制处理磁力计 feature 虚标。

## 3. 安装与生效

将本目录推到手机临时位置后以 root 运行（或直接执行编译/整理好的包路径）：

```bash
# 在手机上：
sh <本目录路径>/install_device.sh install
# 同步刷盘后热重启一次（PackageManager 的 feature 列表只在 system_server 启动时由 SystemConfig 读取）：
sync
/vendor/bin/zz930-reboot-android
```

安装器做的事：
- 把 `files/zz930-camera-and-touch.xml` 和 `files/zz930-unavailable-sensors.xml` 原子写入 `/vendor/etc/permissions/`（`0644 root:root`）并校验 SHA-256；
- 首次安装把这两个目标路径安装前是否存在记入持久私有备份目录 `/data/vendor/feature_xml_backup/manifest.tsv`（`0700`）；
- **绝不触碰其它任何 XML**。

## 4. 回滚

单独回滚本包（恢复安装前的 `vendor/etc/permissions/` 文件状态）：

```bash
sh <本目录路径>/install_device.sh rollback
sync
/vendor/bin/zz930-reboot-android
```

> 注意：`rollback` 完成后备份目录会被归档改名为 `/data/vendor/feature_xml_backup.rolledback.<pid>` 以防二次误回滚。若要再次全新安装并重新生成干净备份，可手动删除该 `.rolledback.*` 归档目录（在确认文件已正确回滚后）。

若要做**回滚到原版 `#219` 的全机完整回滚**，直接运行 `tools/persist930/rollback_all.py` 即可：它已集成 `tools/persist930/feature_xml_layer.py`，在基础层 `pd.rollback()` 之前通过两阶段只读预检清理这两个 feature XML（仅当普通文件且 SHA-256 精确匹配受管值时删除；若被用户修改或符号链接则在写盘前直接报错中止，不会污染 `p41` 或导致 `pd.rollback()` 在 `DIR_LISTS` `permissions` 目录检查中途失败）。

## 5. 自检

安装并重启后：
```bash
pm list features | grep -E 'camera.flash|camera.front|camera.autofocus|multitouch|sensor.accelerometer|sensor.compass'
```
预期看到 `camera.flash`、`camera.front`、`camera.autofocus`、`multitouch`、`multitouch.distinct`、`multitouch.jazzhand`，且**不包含** `sensor.accelerometer` 与 `sensor.compass`（也不含 `camera.front.autofocus`）。

也可以使用仓库只读体检工具加 `--require-hardware-features` 选项核验（见 `tools/healthcheck_930.py`）。

测试：
- `python3 -B test_install_features_sandbox.py`（4 个测试：XML 声明已验证的 `camera.autofocus`、无 `camera.front.autofocus`/audio 误标、`<unavailable-feature>` 只含指定两项；真 POSIX `sh` 沙箱下安装/重复安装/回滚后 `vendor/etc/permissions` 逐字节还原、无 manifest 零改动拒绝）。

## 6. 未来移植 SCP 传感器栈后怎么办

当 4.19 的 SCP Nanohub 传感器栈（加速度计/陀螺仪/光感/距离/磁力计）在 7.3.8 上真正移植完成、`dumpsys sensorservice` 能列出真实物理传感器后：
- 删除 `/vendor/etc/permissions/zz930-unavailable-sensors.xml` 并热重启（或由更新版本的 `zz930-unavailable-sensors.xml` 移除对应行）即可恢复 `sensor.accelerometer`（及未来单独的陀螺仪/光感/距离 XML）声明，与 4.19 对齐。
