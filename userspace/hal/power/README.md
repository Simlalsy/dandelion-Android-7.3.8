# Dandelion AIDL Power HAL（`android.hardware.power` V3）

红米 9A（dandelion，联发科 MT6765）在 Linux 7.3.8 + Redroid 13 上的真实 AIDL Power HAL，替换 Redroid 自带占位空壳 `android.hardware.power-service.example`（该占位对全部 Mode/Boost 虚报支持但 `setMode`/`setBoost` 全为空操作、`createHintSession` 恒返回 `EX_UNSUPPORTED_OPERATION`）。

## 文件

| 文件 | 用途 |
| --- | --- |
| `zz930_power.cpp` | HAL 实现：`BnPower`（AIDL V3）与 `BnPowerHintSession`；注册 `android.hardware.power.IPower/default` |
| `build.sh` | 独立交叉编译脚本（AOSP 13 / VNDK 33 / clang-r450784d，不依赖整树 `mm`），产出 `zz930-power-service` |
| `power-default.rc` | 受管 init 服务定义（替换原 `vendor/etc/init/power-default.rc`，服务名保持 `vendor.power-default`，运行 `/vendor/bin/zz930-power-service`，`user root`、`stdio_to_kmsg`） |
| `install_device.sh` | 手机端 `install` / `verify` / `rollback`（零写入预检、首次备份 manifest、`DAND_ROOT` 沙箱支持） |
| `test_install_power_sandbox.py` | 主机 `/bin/sh` 假根目录 6 项沙箱测试 |
| `README.md` | 本文件 |

## 实现要点（全部真机验证）

- **真实支持的模式**（`isModeSupported` 仅对下列两项返回 true，其余返回 false，不再虚报）：
  - `LOW_POWER(1)`：通过 cpufreq sysfs 限制大核 `policy0/scaling_max_freq`（目标 1.4 GHz，内核按 OPP 向下取整实测 **1218000 kHz**）与小核 `policy4/scaling_max_freq`（目标 1.3 GHz，实测 **1179000 kHz**）。
  - `SUSTAINED_PERFORMANCE(2)`：大核目标 1.7 GHz（实测 **1484000 kHz**）、小核目标 1.5 GHz（实测 **1500000 kHz**）。
  - 两项可叠加取更严格上限；关闭时恢复开机读取到的原始上限（2200000 / 1700000 kHz）。
- **真实 Boost**（`isBoostSupported` 支持 `INTERACTION(0)`、`DISPLAY_UPDATE_IMMINENT(1)`、`CAMERA_LAUNCH(4)`、`CAMERA_SHOT(5)`，不支持 `ML_ACC(2)`、`AUDIO_LAUNCH(3)`）：
  - `setBoost(type, durationMs)` 将大核 `policy0/scaling_min_freq` 临时拉高到当前允许的最大频率（无模式限制时 2200000 kHz，受模式上限时不超过该上限），由独立工作线程在 `clamp(durationMs, 10, 1000) ms` 到期后恢复为提升前读到的 `scaling_min_freq`（实测 900000 kHz）；重复 Boost 仅顺延截止时间。
  - 真机开机/亮屏期间已观测到框架调用：`boost_start type=0`、`boost_start type=1`、80ms 后 `boost_expired restoredMin=900000`。
- **真实 ADPF Hint Session**（`createHintSession` 返回 `IPowerHintSession` 实现；`getHintSessionPreferredRate` 返回 `16666666` ns 即 60 Hz）：
  - `updateTargetWorkDuration` 保存目标周期（限制在 1–1000 ms）。
  - `reportActualWorkDuration` 按平均实际耗时 / 目标周期调节 `uclamp.min`：超目标时按比例提升（单次 +32..+256，上限 1024），低于目标 85% 时按 0.88 衰减；通过 ARM64 `sched_setattr`（syscall 274，`SCHED_FLAG_KEEP_POLICY|KEEP_PARAMS|UTIL_CLAMP_MIN`）对 session 内每个 TID 设置 `sched_util_min`（内核 `CONFIG_UCLAMP_TASK=y`）。
  - `pause()` 将 uclamp.min 置 0，`resume()` 恢复，`close()` 清零并释放 TID 列表。
  - 真机框架（SurfaceFlinger/SystemUI 等）启动后已自动创建 session：`ZZPOWER hint_session tgid=1234 uid=10057 tids=4 targetNs=16666667` 等；独立探针实测 uclamp.min 变化：初始 0 → 重负载后 256 → 轻负载衰减 117 → pause 0 → resume 117 → close 0。
- **诚实能力声明**：`isModeSupported` 对 `FIXED_PERFORMANCE`、`VR`、`LAUNCH`、`EXPENSIVE_RENDERING`、`INTERACTIVE`、`DEVICE_IDLE`、`DISPLAY_INACTIVE`、音频/相机流模式、`GAME` 等返回 false；不支持的 `setMode`/`setBoost` 仅记录日志不执行任何 sysfs 写入。
- 以 `user root` 运行（写 cpufreq sysfs 与对其他进程线程调用 `sched_setattr` 需要权限）；日志走 `stdio_to_kmsg`，dmesg 标签 `ZZPOWER`。

## 构建

```bash
AOSP_ROOT=/home/builder/aosp AOSP_OUT=/home/builder/aosp-out/aosp \
PRODUCT_OUT=/home/builder/aosp-out/aosp/target/product/generic_arm64 \
NDK_LIB=/mnt/f/9a/work/ndk/android-ndk-r29/toolchains/llvm/prebuilt/windows-x86_64/sysroot/usr/lib/aarch64-linux-android/33 \
./build.sh
```

产物 `build/zz930-power-service`：**44,832 B**，SHA-256 `063db8d1ceb69eb76d22298de6b43c793f13036e1b9d534126bf5cb014beebdb`（可重复构建）。`DT_NEEDED`：`android.hardware.power-V3-ndk.so`、`libbinder_ndk.so`、`libc++.so`、`liblog.so`、`libc.so`、`libm.so`、`libdl.so`（运行时 VNDK 33 的 `android.hardware.power-V3-ndk.so` 位于 `/apex/com.android.vndk.v33/lib64/`，`libbinder_ndk.so` 位于 `/system/lib64/`，无需向 `/vendor/lib64` 复制库）。

## 部署

```sh
sh install_device.sh install /path/to/zz930-power-service --reboot
sh install_device.sh verify
sh install_device.sh rollback --reboot
```

- 受管文件：`/vendor/bin/zz930-power-service`（新增，0755 root:root）与 `/vendor/etc/init/power-default.rc`（原 SHA `12326790b57d19de204ad26bfd9f12381c1b9d6becf0409686cce6dcdb2d8c70` → 受管 SHA `85a1507377bd73d93e018aebb19f97302142ac697a9036a5dc6249a96cb04954`）。原 `/vendor/bin/hw/android.hardware.power-service.example` 与 VINTF 片段 `/vendor/etc/vintf/manifest/power-default.xml`（AIDL V3 `IPower/default`）保持不变。
- 首次安装备份在 `/data/vendor/power_hal_backup/manifest.tsv`；回滚分两阶段（阶段 1 零写入校验 SHA/类型/备份完整性，阶段 2 恢复原始 rc 并删除新增二进制），任何外来修改 fail-closed。
- 修改 `.rc` 后需优雅热重启 `/vendor/bin/zz930-reboot-android`（约 95–102 s）让 init 重新解析服务定义。

## 许可

`zz930_power.cpp` 是基于 AOSP `android.hardware.power` AIDL 接口（`BnPower`/`BnPowerHintSession`）编写的衍生实现，按 AOSP 接口定义的 **Apache-2.0** 许可发布/衍生。源码不包含、不复制任何 AOSP 头文件或二进制。
