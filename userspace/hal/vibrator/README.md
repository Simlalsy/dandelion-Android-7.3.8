# Dandelion FF-memless Vibrator AIDL HAL（`android.hardware.vibrator`）

红米 9A（dandelion，MT6765）上的振动马达 AIDL HAL：通过 Linux input 子系统的 `FF_RUMBLE`（ff-memless）驱动 `regulator-haptic`。
真机验证结果：服务稳定运行、开关/超时循环 0 tombstone，`onComplete` 回调时刻与请求时长一致。

## 文件

| 文件 | 用途 |
| --- | --- |
| `VibratorFf.cpp` | HAL 源码：`VibratorImpl : BnVibrator`、FF effect 上传/触发、定时停震 worker、`--selftest-ff` 自测模式 |
| `zz930-vibrator.rc` | init 服务定义，运行 `/vendor/bin/zz930-vibrator-service`（root:root，class hal） |
| `zz930-vibrator.xml` | VINTF manifest 片段：`android.hardware.vibrator` AIDL version 2 `IVibrator/default` |
| `build_vib.sh` | 独立交叉编译脚本，产物 `zz930-vibrator-service` |
| `run_selftest.py` | 推送已编译的 HAL 到 adb 设备并以 root 运行 `--selftest-ff`，检查结果 |

本目录不包含 `zz930-vibrator-service`、`VibratorFf.o` 等编译产物，也不包含测试日志。服务二进制需用 `build_vib.sh` 自行生成。

## 实现要点

- 节点发现：扫描 `/sys/class/input/event*` 对应 `device/name`，名字含 `haptic` 或 `vibr` 的 event 节点即马达节点；找不到时回退 `/dev/input/event3`。`/sys/class/regulator/*/name == "vibr"` 的 regulator 仅用于日志与自测时读取 `state`/`microvolts`。
- 触发：在 event 节点上 `ioctl(EVIOCSFF)` 上传 `ff_effect{type = FF_RUMBLE, replay.length = 时长ms, strong_magnitude = weak_magnitude = 幅度}`，再写 `input_event{type = EV_FF, code = effect.id, value = 1}` 启动；停止写 `value = 0`。
- AIDL `IVibrator/default`（V2）：
  - `getCapabilities()` 返回 `CAP_ON_CALLBACK | CAP_PERFORM_CALLBACK | CAP_AMPLITUDE_CONTROL`（位值 7）。
  - `on(timeoutMs, cb)`：时长夹在 1..3000 ms；幅度取 `mAmplitude`（默认 0.85，夹在 0.05..1.0），换算 `mag = amp * 65535` 同时作为 strong/weak magnitude。
  - `perform(effect, strength, cb)`：支持 `TICK(10ms)`、`CLICK(16ms)`、`HEAVY_CLICK(22ms)`、`POP(12ms)`、`THUD(28ms)`；强度倍率 LIGHT 0.4 / 默认 0.7 / STRONG 1.0，再乘当前幅度；返回时长给框架。
  - `setAmplitude()` 设置幅度（0 视为最小 0.05）；`off()` 立即停震并回调 `onComplete()`。未支持的 composite/PWLE/always-on 等接口返回 `EX_UNSUPPORTED_OPERATION`。
  - 重复触发时先停止旧 effect 并回调上一次的 `onComplete`，保证回调语义完整。
- Binder 线程池上限 3，注册服务后 `joinThreadPool()`。

### 三重防长震保护

1. **内核层 `replay.length`**：每个 `FF_RUMBLE` effect 都带有限时长（`on()` 最大 3000 ms，上传函数本身把 `replay.length` 夹在 1..5000 ms）。即使 HAL 用户态线程卡死或被杀，ff-memless 到期也会自动停止 effect，不会无限震动。
2. **用户态 `condition_variable` 超时停止**：`workerLoop()` 用 `mCv.wait_until(lk, mStopAt)` 等到 `now + durMs`；到点后清除状态、写 `EV_FF value=0` 停震，打印 `VIBHAL timerComplete elapsed=...ms cb=...` 并调用框架回调 `onComplete()`。`off()`/新脉冲通过 `notify_all()` 及时唤醒。
3. **进程退出断电**：HAL 退出时进程关闭 event fd，内核释放该 fd 上的 FF effect，ff-memless 随即停止并关闭 `regulator-haptic`。因此即使服务崩溃也不会留下常震。

### `--selftest-ff`

`./zz930-vibrator-service --selftest-ff` 不启动 binder，而是：打开马达 event 节点 → 读取 regulator `state@microvolts`（before）→ 上传并启动 200 ms、约 0.85 幅度的 FF_RUMBLE → 60 ms 后读取 regulator（during）→ 写 `EV_FF 0` 停止 → 120 ms 后再次读取（after）→ 输出 `SELFTEST_VIB ... rc=... reg_before=[...] reg_during=[...] reg_after=[...]`。仅当上传/启动成功且 `during` 中出现 `enabled` 时返回 0，否则返回非 0。真机验证时由此确认 FF 通路确实把 regulator 拉到了 enabled。

## 构建

`build_vib.sh` 环境变量与 lights 的 `build.sh` 一致：`AOSP_ROOT`、`AOSP_OUT`（默认 `$AOSP_ROOT/out`）、`PRODUCT_OUT`（默认 `generic_arm64`）、`CLANG_DIR`、`CLANG_RT`、`ANDROID_NDK_HOME`/`NDK_LIB`、`OUT_DIR`（默认本目录 `build/`）。

```bash
AOSP_ROOT=/path/to/aosp13 AOSP_OUT=/path/to/aosp-out/aosp ./build_vib.sh
# 成功输出 BUILD_VIB_OK，产物默认在 ./build/zz930-vibrator-service
```

依赖 AOSP 13 VNDK 33 的 `android.hardware.vibrator-V2-ndk.so`、生成的 `BnVibrator.h`、`libbinder_ndk.so`、`libc++.so`、`liblog.so`，编译参数 `-std=gnu++17 -O2 -fno-rtti -fexceptions`。服务二进制为 ELF，不随仓库提交；部署时放到 `/vendor/bin/zz930-vibrator-service`，并安装 `zz930-vibrator.rc`、`zz930-vibrator.xml`。

内核需要开启 input FF/ff-memless 并让 haptic 驱动注册 `FF_RUMBLE`；`/sys/class/input/event3` 只是找不到可识别名字时的回退节点，实际设备以 sysfs 探测结果为准。

## 真机自测

```bash
# 先构建；默认推送 ./build/zz930-vibrator-service，也可用 VIB_BIN 指定
DAND_SERIAL=<adb序列号> python3 run_selftest.py
# 未设置 DAND_SERIAL 时，脚本会自动选择 adb devices 中唯一处于 device 状态的设备；没有或多于一个则报错退出
```

脚本把二进制推到 `/data/local/tmp/zz930-vibrator-service`，以 root（当前 shell 已是 uid 0 则直接 `sh -s`，否则 `su 0 sh -s`）执行 `--selftest-ff`，最后删除临时二进制。`VIB_BIN`、`ADB` 也可用环境变量覆盖。该自测只使用 FF_RUMBLE，不涉及也不依赖红外或任何闭源库。

## 许可说明

`VibratorFf.cpp` 为项目自写的 AIDL HAL 实现，依赖 AOSP 的 vibrator AIDL 接口定义（Apache-2.0）；源文件内没有单独的 SPDX 头，按原样收录。
