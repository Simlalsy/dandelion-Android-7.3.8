# 真实热区 Thermal HAL 对齐报告（替换 Redroid AOSP mock）

## 背景与问题

在持久 `#930` 系统上只读审计 `dumpsys thermalservice` 发现：Redroid 打包的是 AOSP
`hardware/interfaces/thermal/2.0/default/` 里的**模拟（mock）服务**（二进制名
`android.hardware.thermal@2.0-service.mock`），固定向 Android 框架上报：

- `"test temperature sensor"`：恒定 **30.8°C**（`SKIN`）；
- `"test cooling device"`：恒定 `100` 的 `FAN` 冷却设备；
- 写死的阈值 `48.0 / 60.0 / 49.0`。

而 7.3.8 内核实际上已有 **5 个正常工作的热区和 2 个 CPU 频率冷却设备**（`mt6357-battery`、
`soc-thermal`、`cpu-big-thermal`、`cpu-little-thermal`、`gpu-thermal` 与 `cpufreq-cpu0`/`cpufreq-cpu4`），
框架完全读不到真实温度，也无法基于真实温度计算热状态与热余量（thermal headroom）。

## 复用轮子与接口兼容

- 框架在 VINTF 中声明并优先连接 HIDL `android.hardware.thermal@2.0::IThermal/default`
  （`ThermalManagerService` 的 `ThermalHal20Wrapper`）。因此本方案直接实现同一 HIDL
  `@2.0`（继承 `@1.0`）接口，**完全不修改 VINTF XML**，也不改 `.rc` 的服务名与 `interface` 行。
- 用 AOSP 自带 `hidl-gen` 从 `hardware/interfaces/thermal/2.0/types.hal` 生成 C++ 头文件，
  用 AOSP 预编译 `clang-r450784d` 交叉编译，链接**从目标手机只读拉取的 9 个真实 `.so`**，
  得到的二进制 `DT_NEEDED` 与 mock 完全相同（无新增运行时库依赖）。
- 交叉编译参数（VNDK 33 sysroot include 路径、`crtbegin_dynamic.o`、链接参数、`-fno-rtti`）
  复用本仓库已真机验证的 `userspace/hal/bt-btlinux/` HIDL 构建方法，不另造构建体系。

## 关键踩坑与定案

1. **`hwservicemanager` 10ms 自动拉起 mock**：`ctl.stop vendor.thermal-hal-2-0-mock` 杀掉 mock 后，
   `hwservicemanager` 立即向 init 发 `ctl.interface_start`（因 `.rc` 声明了 `interface`），
   约 10ms 内把 mock 重新拉起，框架缓存的 binder 仍指向旧 mock。因此非持久验证通过
   **同分区原子 `mv` 替换服务二进制 + 让 init 自己重启服务**完成，持久验证走正常重启让 init 加载新 `.rc`。
2. **Linux thermal sysfs 单位恒为毫摄氏度**：早期写过 `raw > 100000` 判微摄氏度的启发式，
   导致 `critical` trip `110000`（110.0°C）被误除成 `0.11°C`（并触发 `mStatus=4` 的 CRITICAL 状态，
   测试自动回滚恢复 mock）。已严格按 Linux ABI 统一 `/1000.0`，并用前后内核快照区间夹逼验证。
3. **绝不触发用户态强制关机**：`ThermalManagerService.shutdownIfNeeded()` 在收到
   `THROTTLING_SHUTDOWN`（6）且类型为 CPU/GPU/SKIN/BATTERY 时会主动 `powerManager.shutdown()`。
   本 HAL 只把内核真实 `passive`/`critical` trip 映射到 `SEVERE`（85/95°C）与 `CRITICAL`（110°C），
   `EMERGENCY`/`SHUTDOWN` 恒为 `NaN`，因此 HAL **永不产生 `SHUTDOWN` 状态**；硬件过温关机保护仍由
   Linux 内核 thermal core 自己的 critical trip 原生负责，不重复也不冲突。
4. **回调与 IPC 并发**：`ThermalManagerService` 按 `name` 存 `mTemperatureMap`，总状态取所有
   `SKIN` 传感器状态最大值；回调接口方法名为 `notifyThrottling`。HAL 加锁拷贝回调快照后解锁调用，
   `configureRpcThreadpool(4, true)`，2s 轮询只在状态变化（或注册时全量推送一次）时回调，
   避免每 2s 唤醒 `system_server`。未匹配 `filterType` 的查询返回 `SUCCESS` + 空列表，不制造错误日志。

## 持久化与回滚设计

- 新二进制位于 `/vendor/bin/zz930-thermal-service`（不在 `persist_device.py` 的 `DIR_LISTS` 目录内）。
- `vendor/etc/init/android.hardware.thermal@2.0-service.rc` 仅把 `service` 行的可执行文件路径从
  `...mock` 改为 `/vendor/bin/zz930-thermal-service`，文件名、服务名 `vendor.thermal-hal-2-0-mock`、
  `interface` 行、`user system group system` 全部不变。
- 原 mock 二进制与 VINTF XML 一个字节不动。`install_device.sh` 记录 `/data/vendor/thermal_hal_backup`
  首次安装清单（幂等升级、修改/符号链接文件零写入 fail-closed 拒绝），支持独立 `rollback` 或
  纳入 `tools/persist930/rollback_all.py`（新增 `thermal_layer.py`，先进入全局零写入预检，再在
  `pd.rollback()` 前恢复 stock `.rc` 并删除二进制）。

## 验证证据（真机，区分证据层级）

### 主机/沙箱证据
- `tools/persist930/test_thermal_layer.py`：9 tests PASS（Windows 与 WSL Python 均通过），覆盖纯规划器、
  修改文件 fail-closed、预检零写入。
- 既有 `tools/persist930/test_rollback_logic.py`：38 tests PASS（零回归）。
- `userspace/hal/thermal/test_install_thermal_sandbox.py`：6 tests PASS（真实 `/bin/sh` 假根目录仿真：
  安装/重复升级安装/回滚恢复逐字节/修改后零写入拒绝/符号链接拒绝）。
- 可重复构建：同一仓库源文件在两个全新 `--work-dir` 下从零全量编译，`size=68768`、
  `sha256=5eb6bfee404fd55c71c256ccc7811c28dc461b3a7468960dbd047b755c8fe46a` 两次完全相同
  （顶层 `LOG()` 宏含 `__LINE__`，故修改源码行号会改变 SHA，属预期行为；源码固定则与目录无关）。

### 真机证据（持久安装 + 优雅热重启后零手动干预）
- `install_device.sh install` → `/vendor/bin/zz930-reboot-android` **101.4s** 回到 `sys.boot_completed=1`
  且新 `boot_id`；init 以 `user system` 启动，`/proc/<pid>/exe` 精确指向 `/vendor/bin/zz930-thermal-service`。
- `dumpsys thermalservice`：`Thermal Status: 0`、`ThermalHAL 2.0 connected: yes`；`Cached temperatures`
  **恰好只有 5 个真实传感器**（`battery`/`cpu_big`/`cpu_little`/`gpu`/`soc_skin`），无任何 mock 残留；
  5 路 HAL 实时温度均落在前后内核热区读取值 ±1.5°C 区间内（最准的电池差值 0.0°C）。
- 阈值 `85.0/110.0` 与 `95.0/110.0` 精确，`EMERGENCY`/`SHUTDOWN` 全 `NaN`；冷却设备为真实
  `cpufreq-cpu0`/`cpufreq-cpu4`（`cur_state=0`）。
- 非回归检查：仓库自带 `tools/healthcheck_930.py --expect-boot-sha 425950a2... --require-asleep
  --max-tombstone tombstone_49 --require-hardware-features` **rc=0，14 项全部 ok=true**：
  Wi-Fi ping 0% 丢包、蓝牙 ON、双摄注册正常且空闲 `dac=0`/`suspended`、GPU DDK 加载、GNSS 服务正常、
  熄屏 `bright=0` `awake=False`、`record_audio: deny`、MicroSD exFAT 挂载正常、无新墓碑、充电 1.5A 限流策略正常。
