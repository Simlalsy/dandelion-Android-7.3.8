# Dandelion 真实 AIDL Power HAL（android.hardware.power V3）对齐报告

## 1. 背景与问题

Redroid 13 预装的 `/vendor/bin/hw/android.hardware.power-service.example`（20,672 B，SHA-256 `85e7e5f2c6aa1e2f0d8c5eca8f706d6f0236efc3f97c688c9e1b7ad847c65c1f`）是 AOSP `hardware/interfaces/power/aidl/default/` 的占位示例：

- `isModeSupported` 对 `Mode` 0..16 全部返回 true、`isBoostSupported` 对 `Boost` 0..5 全部返回 true，但 `setMode`/`setBoost` 都是空操作，日志只打印 `Power setMode/Boost`；
- `createHintSession` 返回 `EX_UNSUPPORTED_OPERATION`，`getHintSessionPreferredRate` 返回 -1 + `EX_UNSUPPORTED_OPERATION`；
- 即框架以为设备支持低功耗/持续性能/VR/启动加速/交互 Boost 以及 ADPF，但实际没有任何硬件调节效果。

## 2. 真机框架调用链路事实

- `/vendor/etc/vintf/manifest/power-default.xml` 声明 AIDL `android.hardware.power` version 3，`IPower/default`；`/vendor/etc/init/power-default.rc` 定义 `service vendor.power-default /vendor/bin/hw/android.hardware.power-service.example`（`class hal`，`user nobody`，`group system`）。
- `PowerManagerService` 的 `setPowerBoostInternal`/`setPowerModeInternal` 经 JNI `mNativeWrapper.nativeSetPowerBoost/nativeSetPowerMode` 调 AIDL HAL；`setBoost` 在真机开机/亮屏期间由框架主动调用（实测 `type=0 INTERACTION`、`type=1 DISPLAY_UPDATE_IMMINENT`，每次 80ms）。
- 多个系统进程（如 `tgid=1234 uid=10057`、`tgid=1001 uid=10060`，各 4 线程、`targetNs=16666667`）启动后会通过 `createHintSession` 创建 ADPF 会话——占位 HAL 下全部失败，真实 HAL 下全部成功。
- 注意 `cmd power set-mode 1` 是电池省电开关（`PowerManagerShellCommand` 调 `setPowerSaveModeEnabled` → `setLowPowerModeInternal`），且 `mIsPowered`（充电中）时直接返回 false，**不是** Power HAL `Mode.LOW_POWER` 的测试入口；HAL 模式/Boost/ADPF 需用直接 AIDL 探针验证（本轮已实现 `zz930_power_probe` 并真机通过）。

## 3. 实现（`userspace/hal/power/zz930_power.cpp`，Apache-2.0）

### 3.1 真实模式（诚实支持）

- `isModeSupported` 仅对 `LOW_POWER(1)` 与 `SUSTAINED_PERFORMANCE(2)` 返回 true，其余（`DOUBLE_TAP_TO_WAKE`、`FIXED_PERFORMANCE`、`VR`、`LAUNCH`、`EXPENSIVE_RENDERING`、`INTERACTIVE`、`DEVICE_IDLE`、`DISPLAY_INACTIVE`、音频/相机流、`GAME` 等）全部返回 false；`setMode` 对不支持项只记录日志不写 sysfs。
- `LOW_POWER`：大核 `policy0/scaling_max_freq` 目标 1400000 kHz（OPP 取整后实测 **1218000 kHz**）、小核 `policy4/scaling_max_freq` 目标 1300000 kHz（实测 **1179000 kHz**）。
- `SUSTAINED_PERFORMANCE`：大核目标 1700000 kHz（实测 **1484000 kHz**）、小核目标 1500000 kHz（实测 **1500000 kHz**）。
- 两项可叠加取更严格上限；关闭后恢复初始化时读取的原始值（实测 `2200000` / `1700000` kHz）。

### 3.2 真实 Boost

- 支持 `INTERACTION(0)`、`DISPLAY_UPDATE_IMMINENT(1)`、`CAMERA_LAUNCH(4)`、`CAMERA_SHOT(5)`；不支持 `ML_ACC(2)`、`AUDIO_LAUNCH(3)`。
- 实现：将大核 `policy0/scaling_min_freq` 提升至当前允许的最大频率（不超过当前 `scaling_max_freq` 与原始上限 2200000 kHz），独立工作线程在 `clamp(durationMs, 10, 1000) ms` 后恢复提升前读到的 `scaling_min_freq`（实测 900000 kHz）；重复调用只延长截止时间。
- 真机观测：`ZZPOWER boost_start type=0 targetMin=2200000 savedMin=900000 duration=80` → `ZZPOWER boost_expired restoredMin=900000`；`type=1` 同样按时恢复；探针 `setBoost(INTERACTION,150)` 期间 `policy0 scaling_min_freq=2200000`，300ms 后回 `900000`。

### 3.3 真实 ADPF Hint Session

- `createHintSession(tgid, uid, threadIds, durationNanos)` 返回 `BnPowerHintSession` 子类实例（非法参数返回 `EX_ILLEGAL_ARGUMENT`）。
- `getHintSessionPreferredRate` 返回 `16666666` ns（60 Hz）。
- `updateTargetWorkDuration` 将目标限制在 1–1000 ms；`reportActualWorkDuration` 取 durations 平均实际耗时与目标比值：>1.0 时单次增加 `min(256, (ratio-1)*512+32)` 的 `uclamp.min`（上限 1024），<0.85 时按 0.88 衰减（<16 归 0）；通过 ARM64 `sched_setattr`（syscall 274，flags `SCHED_FLAG_KEEP_POLICY(0x08)|KEEP_PARAMS(0x10)|UTIL_CLAMP_MIN(0x20)`）对每个 TID 写入 `sched_util_min`；内核 `CONFIG_UCLAMP_TASK=y` 支持。
- `pause()` 写 0，`resume()` 恢复，`close()` 清零并清空 TID。
- 真机探针（自身线程 TID）：初始 `sched_util_min=0` → 上报 25ms（目标 10ms）后 **256** → 6 次 4ms 轻负载后 **117** → pause **0** → resume **117** → close **0**；无 `uclamp_set` 错误日志。
- 真机框架启动日志：`ZZPOWER hint_session tgid=1234 uid=10057 tids=4 targetNs=16666667`、`tgid=1001 uid=10060 tids=4` 等（证明 SurfaceFlinger/SystemUI 等 ADPF 已从“不支持”变为真实可用）。

## 4. 构建、部署与验证

- 构建：`userspace/hal/power/build.sh`（AOSP 13 / VNDK 33 / clang-r450784d，静态链接 AIDL NDK 库 `android.hardware.power-V3-ndk.so` 生成头，仅链接 AOSP 系统 libc++/liblog/libbinder_ndk 与 NDK crt/libc/libm/libdl）；产物 `zz930-power-service` **44,832 B**，SHA-256 **`063db8d1ceb69eb76d22298de6b43c793f13036e1b9d534126bf5cb014beebdb`**。
- 受管持久文件（真机已安装并跨热重启验证）：
  - `/vendor/bin/zz930-power-service`（新增，`root:root 0755`，SHA `063db8d1ceb69eb76d22298de6b43c793f13036e1b9d534126bf5cb014beebdb`）
  - `/vendor/etc/init/power-default.rc`（原 SHA `12326790b57d19de204ad26bfd9f12381c1b9d6becf0409686cce6dcdb2d8c70` → 受管 SHA `85a1507377bd73d93e018aebb19f97302142ac697a9036a5dc6249a96cb04954`，内容：`service vendor.power-default /vendor/bin/zz930-power-service` / `class hal` / `user root` / `group root` / `stdio_to_kmsg`）
  - 原 `/vendor/bin/hw/android.hardware.power-service.example`（SHA `85e7e5f2...`）与 VINTF `power-default.xml`（SHA `4f5e5b22...`）保持原样未动。
  - 首次安装备份 `/data/vendor/power_hal_backup/`（`manifest.tsv`、`power-default.rc.orig`、`installed.sha`）。
- 真机验证（优雅热重启 `zz930-reboot-android` **95.2s** 回 `boot_completed=1`，新 `boot_id` `dcdb5e95-beff-463b-baa1-d0df5ff3119e`）：
  - `init.svc.vendor.power-default=running`，进程 `root PID 245 zz930-power-service`，`service list` 有 `android.hardware.power.IPower/default`；`dmesg` 有 `ZZPOWER` 日志（框架 Boost 与 hint session 真实调用）。
  - `p33` = `2a58190dd5db7f8c119a9a6af7759b0d29a20760a237a38ee37f5807b71e2b92`、`p2` = `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551` 不变；墓碑数保持 100（无新增）。
  - 探针验证（`/vendor/bin` 临时运行后删除）：`version=3`；mode 支持仅 1/2；boost 支持 0/1/4/5；`preferredRate=16666666 status=0`；`LOW_POWER` 开/关与 `SUSTAINED_PERFORMANCE` 开/关的 sysfs 值、Boost 生效/恢复、uclamp hint 全链路均符合预期；测试结束 `policy0 max=2200000 min=900000`、`policy4 max=1700000 min=400000`（空闲时）。
  - 测后 `input keyevent 223` 熄屏：`mWakefulness=Asleep`、背光 `0`。
  - `tools/healthcheck_930.py --serial DAND168VNCRAW --expect-boot-sha 2a58190d... --require-asleep --max-tombstone tombstone_41 --require-hardware-features` 14/14 PASS（已实跑记录；后续 `p33` 升级 netfilter 兼容内核后再次 14/14 PASS）。
- 回滚：`userspace/hal/power/install_device.sh rollback` 两阶段校验后恢复原 rc 并删除二进制；`tools/persist930/power_layer.py` 已接入 `rollback_all.py` 全局零写入预检与基础回滚前清理，9 项单测通过。

## 5. 局限与说明

- 频率上限为 OPP 表向下取整（内核 cpufreq 行为）；Boost 提升的是大核 `scaling_min_freq`，受模式上限约束，不会超过当前 `scaling_max_freq`。
- 未实现 `FIXED_PERFORMANCE`/`VR`/`LAUNCH`/游戏等模式，也不支持 `ML_ACC`/`AUDIO_LAUNCH` Boost；`isModeSupported`/`isBoostSupported` 如实返回 false。
- 不修改音频任何路径；Power HAL 日志只走 `stdio_to_kmsg`。
