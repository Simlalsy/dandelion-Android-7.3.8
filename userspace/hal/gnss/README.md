# Dandelion GNSS AIDL HAL（`android.hardware.gnss` V2）

红米 9A（dandelion，MT6765）Linux 7.3.8 + Redroid 13 的开源 GNSS AIDL HAL（`IGnss/default`，V2）。
**状态：真机框架绑定与星况链路已验证通过。**

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `zz930_gnss.cpp` | GNSS AIDL HAL 源码：`DandelionGnss : BnGnss`、扩展接口桩、TCP 回环喂数服务、周期星况发布 |
| `zz930-gnss.rc` | init 服务 `vendor.gnss-dandelion`，运行 `/vendor/bin/zz930-gnss-service`，`root:root`，附加 `inet` 组 |
| `zz930-gnss.xml` | VINTF manifest 片段：`android.hardware.gnss` AIDL version 2，`IGnss/default` |
| `android.hardware.location.gps.xml` | 权限目录特性声明 `<feature name="android.hardware.location.gps" />` |
| `build.sh` | 独立交叉编译脚本，产物 `zz930-gnss-service`（编译产物不随仓库提供） |

## HAL 实现（`zz930_gnss.cpp`）

- 继承 `aidl::android::hardware::gnss::BnGnss`，注册 `android.hardware.gnss.IGnss/default`；`ABinderProcess` 线程池上限 4，主线程 `joinThreadPool()`；忽略 `SIGPIPE`。
- **框架回调**：`setCallback()` 保存 `IGnssCallback`，调用 `gnssSetCapabilitiesCb((1 << 0) | (1 << 3))`（`SCHEDULING | SINGLE_SHOT`），并 `gnssSetSystemInfoCb` 报告硬件年份与型号名称。`start()` 置 `mStarted` 并向框架发 `gnssStatusCb(SESSION_BEGIN)`；`stop()` 清除并发送 `SESSION_END`；`close()` 释放回调。
- **扩展接口非空桩**：为 `IGnssConfiguration`、`IGnssMeasurementInterface`、`IGnssPowerIndication`、`IGnssAntennaInfo`、`IGnssDebug`、`IGnssVisibilityControl`、`IGnssPsds`、`IGnssBatching`、`IGnssGeofence`、`IGnssNavigationMessageInterface`、`IAGnss`、`IAGnssRil`、`IMeasurementCorrectionsInterface` 提供非空扩展实例，避免 Android 13 框架解引用空指针。
- **星况（SV）上报**：
  - `startSvStatus()` / `stopSvStatus()` 控制 `mSvActive`；`startNmea()` / `stopNmea()` 控制 `mNmeaActive`。
  - 后台线程每秒调用 `publishSvPeriodic()`：仅在 `mSvActive` 为真时工作，剔除超过 5000 ms 未更新的卫星后通过 `gnssSvStatusCb` 上报，保证 Android 设置与 `GnssStatus` 星况持续刷新。
- **定位回调**：校验经纬度范围、`hacc` 范围与时间戳有效性后构造 `GnssLocation`（填充经纬度、水平精度、可选高度/速度/方向/垂直精度及单调时钟 `HAS_TIMESTAMP_NS`）调用 `gnssLocationCb`。上报前先上报最新星况列表并标记 `USED_IN_FIX`。

## 数据输入协议

HAL 监听本机回环 TCP 端口 **`127.0.0.1:39421`**，接收外部解算端（如 `userspace/gnss/` 下基于开源 `opengps-mtk` 的 PC 辅助解算脚本）以换行分隔的 ASCII 行：

| 行格式 | 示例与说明 |
| --- | --- |
| `LOC lat lon alt spd brg hacc vacc timeMs satsUsed` | `LOC 30.0 114.0 50.0 0.0 0.0 8.5 12.0 1760000000000 9`（`timeMs` 为 Unix 毫秒时间；`hacc` 必须为有效正精度） |
| `SV svid cn0 usedInFix` | 如 `SV 12 41.5 0`（`usedInFix` 非 0 表示参与解算） |
| `NMEA $GPGGA,...` | 仅当框架调用 `startNmea` 时通过 `gnssNmeaCb` 上报 |

`injectLocation` / `injectTime` / `deleteAidingData` 等接口为无操作返回 OK，HAL 自身不生成、不伪造坐标。

## 构建与部署

构建脚本环境变量（均可选覆盖）：`AOSP_ROOT`（默认 `$HOME/aosp`）、`AOSP_OUT`（默认 `$AOSP_ROOT/out`）、`PRODUCT_OUT`（默认 `generic_arm64`）、`CLANG_DIR`、`CLANG_RT`、`ANDROID_NDK_HOME`（默认 `/opt/android-ndk-r29`）、`OUT_DIR`（默认 `./build`）。

```bash
AOSP_ROOT=/path/to/aosp13 AOSP_OUT=/path/to/aosp-out/aosp ./build.sh
```

依赖 AOSP 13（VNDK 33）的 `android.hardware.gnss-V2-ndk.so`、生成的 `aidl/android/hardware/gnss/BnGnss.h` 头文件、`libbinder_ndk.so`、`libc++.so`、`liblog.so`，使用 AOSP Clang r450784d 编译。

部署位置：
- 二进制：`/vendor/bin/zz930-gnss-service`（`0755`, `root:root`）
- init 脚本：`/vendor/etc/init/zz930-gnss.rc`（`0644`, `root:root`）
- VINTF：`/vendor/etc/vintf/manifest/zz930-gnss.xml`（`0644`, `root:root`）
- Feature：`/vendor/etc/permissions/android.hardware.location.gps.xml`（`0644`, `root:root`）

许可：衍生自 AOSP 接口定义，遵循 **Apache-2.0**。
