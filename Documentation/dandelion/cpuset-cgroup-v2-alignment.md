# Redroid Android 13（内核 7.3.8）CPU `cpuset` 前后台大小核调度隔离对齐报告

## 1. 背景与目标

本报告记录将 dandelion（MT6765 / Helio G25，8×Cortex-A53 非对称双簇）上的 Android 线程/进程 `cpuset` 调度隔离，从“完全未生效（所有进程在全部 8 核裸跑）”修复为“前台应用与 `system_server` 可用全核、后台与缓存应用限制在小核簇 `4-7`”的完整过程。

- 目标：让 AOSP `ActivityManagerService`（`OomAdjuster`）和 `libprocessgroup` 的前后台 `cpuset` 策略真实生效，同时不破坏进程生命周期管理、不触发 `system_server` 异常、不改 `/system`。
- 约束：不修改内核 `boot` 分区；只使用 AOSP 原生配置机制与标准 Linux cgroup v2 接口；所有回滚支持零写入预检；不碰音频、不碰相机取流。
- 证据层级：除特别注明的源码静态分析外，全部结论均在真机（dandelion / Redroid 13 跑在 `#930` 内核上）实测验证，并跨两次优雅热重启复验。

## 2. 根因定位（三层证据闭环）

### 2.1 硬件拓扑（非对称双簇，`policy0` 是高簇而非小簇）

实测 `/sys/devices/system/cpu/cpufreq/` 与 `cpu_capacity`：

| cpufreq policy | 关联 CPU | 硬件 `cpuinfo_max_freq` | `cpu_capacity` | 角色 |
| :--- | :--- | :--- | :--- | :--- |
| `policy0` | `cpu0–cpu3` | `2200000` kHz（2.2 GHz） | `1024` | **高容量簇（大簇）** |
| `policy4` | `cpu4–cpu7` | `1700000` kHz（1.7 GHz） | `571` | **低容量簇（小簇）** |

内核已开 `CONFIG_CPUSETS=y`、`CONFIG_CPUSETS_V1=y`、`CONFIG_UCLAMP_TASK=y`、`CONFIG_CGROUP_SCHED=y`、`CONFIG_CGROUP_FREEZER=y`，`cmdline` 无 `cgroup_no_v1`。

### 2.2 表面假象：`/dev/cpuset` 与 `/dev/cpuctl` 目录存在，但全是 tmpfs 空目录

- `/proc/mounts` 只有 `none /sys/fs/cgroup cgroup2 ...` 一行，**没有任何 cgroup v1 挂载**。
- `/dev/cpuset/top-app`、`/dev/cpuctl/foreground` 等目录都存在（`0775 system:system`），但里面 `total 0`——没有任何 `cpus`、`cpuset.cpus` 或 `cgroup.procs` 控制文件。
- `/proc/<pid>/cpuset` 对所有进程返回 `/`；`system_server`、`surfaceflinger`、launcher 的 `Cpus_allowed_list` 全为 `0-7`。
- 原因：Android 13 `init` 在自己的子 **cgroup namespace** 中运行；Linux 内核禁止在非初始 cgroup namespace 挂载 cgroup v1 文件系统。在手机上新建空目录做非破坏性 `mount` 探测（挂载后立即 `umount`/`rmdir`，已验证零残留），三种写法全部返回：
  ```
  PROBE cpuset rc=1 msg=mount: 'none'->'/dev/.cgtest_...': Operation not permitted
  PROBE cgroup:cpu rc=1 msg=mount: 'none'->'/dev/.cgtest_...': Operation not permitted
  PROBE cgroup:cpuset rc=1 msg=mount: 'none'->'/dev/.cgtest_...': Operation not permitted
  ```
  init 按 `cgroups.json` 在 `/dev` tmpfs 上 `mkdir` 后挂载失败，只剩空壳目录。

### 2.3 `cgroup.rc` 二进制铁证与 7.3.8 的 `cgroup.tasks` 缺失

`libprocessgroup` 的 `CgroupMap` / `IsUsable()` 读取 `/dev/cgroup_info/cgroup.rc`（`init` 开机 `CgroupSetup()` 写出的二进制文件：`8B` 头 + 每条 `56B` `<II16s32s>`）。`MOUNTED` 标志位是 `0x1`（`0x2` 为 `NEEDS_ACTIVATION`，`0x4` 为 `OPTIONAL`）。

修复前解析手机 `/dev/cgroup_info/cgroup.rc`（344B，6 个条目）：

| 控制器 | version | flags | 实际状态（`MOUNTED=0x1`） |
| :--- | :---: | :---: | :--- |
| `blkio` | 1 | `0x0` | 未挂载 |
| `cgroup2` | 2 | `0x1` | 已挂载（`/sys/fs/cgroup`） |
| `cpu` | 1 | `0x0` | 未挂载 → `IsUsable() == false` |
| `cpuset` | 1 | `0x0` | 未挂载 → `IsUsable() == false` |
| `freezer` | 2 | `0x1` | 已挂载（`cgroup.freeze` 可用） |
| `memory` | 1 | `0x4`（仅 `OPTIONAL`） | 未挂载 |

后果：所有 `SetCgroupAction`（`JoinCgroup`）在写 `cpu`/`cpuset` 控制文件时失败，`libprocessgroup` 的前后台 CPU 分组形同虚设。

另外还发现 **7.3.8 内核 cgroup2 中不存在 `cgroup.tasks` 文件**：内核 `kernel/cgroup/cgroup.c` 的 `cgroup_base_files[]` 只定义了 `cgroup.procs`（`cgroup_procs_write`）和 `cgroup.threads`（`cgroup_threads_write`），源码注释明确写着 `"tasks" is removed. Everything should be at process granularity. Use "cgroup.procs" instead.`。而 Android 13 的 `CgroupController::GetTasksFilePath` 对 `version()==2` 硬编码拼接 `/cgroup.tasks`（Google 到 Android 14 才改为 `cgroup.threads`）。

因此，如果简单启用 cgroup v2 `cpuset` 但继续沿用系统默认的 `JoinCgroup` profile，会导致 `ExecuteForTask` 去打开不存在的 `cgroup.tasks` 报错。

## 3. 解决方案：纯 `/vendor` AOSP 原生覆盖，零 `/system` 修改

源码确认 `system/core/libprocessgroup/setup/cgroup_map_write.cpp` 的 `ReadDescriptors()` 原生按顺序合并读取 `/vendor/etc/cgroups.json`，`task_profiles.cpp` 的 `TaskProfiles::TaskProfiles()` 原生合并读取 `/vendor/etc/task_profiles.json`（同名 `Profiles` 原地 `MoveTo` 替换内容、同名 `AggregateProfiles` 直接覆盖 map 键、新 `Attributes` 按 `File`/`FileV2` 新建）。

本方案只新增两个 `/vendor/etc/` 下的文件（原先都不存在，`/system` 零改动，`boot` 分区不动）：

### 3.1 `/vendor/etc/cgroups.json`

- SHA-256：`3d48a6252520d2b89cc1a46906c6928757b6cc4e22f032e5cc255f086c1e4aaa`（318 B）
- 内容要点：只在 `Cgroups2.Controllers` 里声明 `cpuset`（`Path: "."`（合并后路径恰为 `/sys/fs/cgroup`）、`Mode: "0775"`、`UID/GID: "system"`、`NeedsActivation: true`），`cgroup2` 根描述符保持与系统完全相同的 `Path/Mode/UID/GID`，`freezer` 不被覆盖，`cpu` 继续保留系统 v1 描述符（`MOUNTED=0`）。
- `CgroupSetup()` 效果：
  1. 在 `/sys/fs/cgroup/cgroup.subtree_control` 写入 `+cpuset`（根 cgroup 豁免无内部进程约束，实测 `rc=0`）；
  2. `cgroup.rc` 中 `cpuset` 变为 **`ver=2 flags=0x3`（`MOUNTED|NEEDS_ACTIVATION`）`path='/sys/fs/cgroup'`**，其余 5 个控制器的 version/flags/path 逐字节不变。
- `createProcessGroup`（`processgroup.cpp`）在创建每个 `uid_*` 后自动执行 `ActivateControllers(uid_path)` 写入 `+cpuset` 到 `uid_*/cgroup.subtree_control`（`uid_*` 自身 `cgroup.procs` 为空，实测 `0` 行，不违反 cgroup v2 内部进程约束），随后创建 `pid_*` 并由 `MkdirAndChown` 将 `pid_*/cpuset.cpus` 设为 **`system:system` 模式 `0775`**——因此 `system_server`（`uid 1000`）可直接写所有应用叶组的 `cpuset.cpus`。

### 3.2 `/vendor/etc/task_profiles.json`

- SHA-256：`f39bd4d6a52a70f7015213d0ac6d295c8296b81db6a97ec25f63c6abdcf21854`（4,583 B）
- 设计原则：
  1. **不移动进程目录（不破坏 `killProcessGroup` / `RemoveProcessGroup`）**：AOSP `JoinCgroup` 会把进程从 `uid_XXX/pid_YYY` 写入 `/sys/fs/cgroup/top-app/cgroup.procs` 或 `background/cgroup.procs` 而拽出生命周期目录（且 `JoinCgroup` 走不存在的 `cgroup.tasks`）。本方案用 **`SetAttribute` 写 `CpuSetCpus` 属性（`Controller: "cpuset"`, `File: "cpuset.cpus"`）**：`GetPathForTask` 读 `/proc/<pid>/cgroup` 取进程当前所在的 `uid_XXX/pid_YYY`，直接写该叶组内的 `cpuset.cpus`——一次写入原子生效到该 cgroup 内所有线程，进程目录完全不变。
  2. **绝不误限 `system_server` 共享叶组**：`CPUSET_SP_*` 既被进程级 `setProcessGroup`（`OomAdjuster`）调用，也被 `system_server` 内部线程级 `setThreadGroupAndCpuset` 调用（`BackgroundThread` 与 `CachedAppOptimizerThread` 传 `THREAD_GROUP_SYSTEM`，`DisplayThread`/`UiThread` 传 `THREAD_GROUP_TOP_APP`）。因为 `system_server` 所有线程共用一个 `pid_*` 叶组，把 `CPUSET_SP_SYSTEM` 和 `CPUSET_SP_DEFAULT` 只设为 `TimerSlackNormal`（只写单线程 `/proc/<tid>/timerslack_ns`），确保 `BackgroundThread` 的调用不会把整个 `system_server` 限制到小核。
  3. **避开 7.3.8 缺失的 `cgroup.tasks` 与未挂载的 `blkio`/`memory`/`schedtune`**：
     - `SCHED_SP_*` 聚合（`setThreadGroup` / `set_sched_policy`）只引用 `TimerSlackNormal`/`TimerSlackHigh`（单线程 timer slack，永远返回成功）。
     - 原含 `JoinCgroup cpu/blkio/memory` 或 `SetClamps` 桩的 Profile（`HighEnergySaving`、`NormalPerformance`、`ServicePerformance`、`HighPerformance`、`MaxPerformance`、`RealtimePerformance`、`CameraServicePerformance`、`NNApiHALPerformance`、`Dex2oatPerformance`、`PerfBoost`、`PerfClamp`、四个 `*IoPriority`、`SystemMemoryProcess`）覆盖为 `"Actions": []`（`TaskProfile` 循环 0 次返回 `true`）。
     - `SFMainPolicy`、`SFRenderEnginePolicy`（`SurfaceFlinger` 直接按名调用的非聚合 Profile）覆盖为 `TimerSlackNormal`，避免其原本 `JoinCgroup cpuset system-background` 触发不存在的 `cgroup.tasks` 打开失败警告；同时原生 `SurfaceFlinger` 启动时的 `if (cpusets_enabled()) set_cpuset_policy(0, SP_SYSTEM)` 映射到 `CPUSET_SP_SYSTEM`（仅 `TimerSlackNormal`），返回 0 成功。
  4. **映射与 `OomAdjuster` 对齐**：`OomAdjuster.java:2654` 发送四种 `processGroup`：
     - `THREAD_GROUP_BACKGROUND`（`0` → `CPUSET_SP_BACKGROUND`）→ 我们的 `ProcessCapacityLow`（`cpuset.cpus = "4-7"` 小核簇）+ `TimerSlackNormal`；
     - `THREAD_GROUP_TOP_APP`（`5` → `CPUSET_SP_TOP_APP`）→ 我们的 `ProcessCapacityMax`（`cpuset.cpus = "0-7"`，EAS 根据负载优先用大核）+ `TimerSlackNormal`；
     - `THREAD_GROUP_RESTRICTED`（`7` → `CPUSET_SP_RESTRICTED`）→ 我们的 `ServiceCapacityRestricted`（`cpuset.cpus = "4-7"`）+ `TimerSlackNormal`；
     - `THREAD_GROUP_DEFAULT`（`-1`，JNI `setProcessGroup` 将 `<0` 映射为 `SP_FOREGROUND` → `CPUSET_SP_FOREGROUND`）→ 我们的 `ProcessCapacityHigh`（`cpuset.cpus = "0-7"`）+ `TimerSlackNormal`。

## 4. 真机验证结果

### 4.1 第一轮跨优雅热重启（`/vendor/bin/zz930-reboot-android`，106.5s 回到 `sys.boot_completed=1`）

- `/dev/cgroup_info/cgroup.rc`：`cpuset ver=2 flags=0x3 path='/sys/fs/cgroup'`；`blkio(1,0x0)`、`cpu(1,0x0)`、`cgroup2(2,0x1)`、`freezer(2,0x1)`、`memory(1,0x4)` 与之前完全一致。
- `/sys/fs/cgroup/cgroup.subtree_control` 内容为 `cpuset`；所有 `uid_*/pid_*` 下 `cpuset.cpus` 权限实测为 `-rwxrwxr-x system system`（`0775 system:system`）。
- 开机静置态自动生效的实测样本（未做任何手动写入）：
  - 后台/缓存应用 `com.android.keychain (adj=995)`、`android.process.media (adj=700)`、`com.android.contacts (adj=985)` 等：`cpus=4-7 allow=4-7`；
  - `com.android.systemui (adj=-800)`：`cpus=0-7 allow=0-7`；
  - `system_server`、`surfaceflinger`、`zygote64`：`allow=0-7`（未被误锁到小核）；
  - 所有应用进程 `cgroup` 仍为 `0::/uid_<uid>/pid_<pid>`（生命周期层级完整）。
- `am force-stop com.android.settings` 后：进程退出，对应 `/sys/fs/cgroup/uid_1000/pid_2972` 目录被系统 `RemoveProcessGroup` 正常 `rmdir` 删除（证明生命周期管理完全正常）。

### 4.2 真实前台 ↔ 后台 ↔ 前台切换（亮屏解锁、无截图、不开相机，同一进程 PID）

对 `com.android.settings` 进程（同一 PID `3943`）连续执行 `am start` → `KEYCODE_HOME` → `am start`：

| 步骤 | `oom_score_adj` | `cpuset.cpus` | `Cpus_allowed_list` | 耗时与结论 |
| :--- | :---: | :---: | :---: | :--- |
| 亮屏解锁后 `am start`（`topResumedActivity` 为 Settings） | `0` | `0-7` | `0-7` | 1s 内收敛，`AWAKE_FG_PASS` |
| 按 `KEYCODE_HOME` 退到后台 | `700` | `4-7` | `4-7` | 1–2s 内收敛，`AWAKE_BG_PASS` |
| 再次 `am start` 回前台 | `0` | `0-7` | `0-7` | 1s 内收敛，`RE_FG_PASS` |

聚合分支直测（`settaskprofile`）：`CPUSET_SP_TOP_APP` → `cs=0-7`；`CPUSET_SP_BACKGROUND` → `cs=4-7`；`CPUSET_SP_SYSTEM` 与 `CPUSET_SP_DEFAULT` 不改动 `cs`（按设计保留当前值）。

### 4.3 第二次优雅热重启持久化 + 全套健康检查

- 第二次热重启 **101.5s** 回到 `sys.boot_completed=1`（新 `boot_id`）。
- 两个 JSON 文件 SHA-256 跨重启完全一致；重启后再次执行前台 `0-7` / HOME 后台 `4-7` 测试：`REBOOT2_FG_PASS=1 REBOOT2_BG_PASS=1`。
- `tools/healthcheck_930.py --require-hardware-features` 返回 `rc=0`、`ALL_REQUIRED_CHECKS_PASSED`，**14 项全部 `[PASS]`**（含 `boot` SHA `425950a2...`、`recovery` SHA `4d39e59f...`、GPU DDK 加载、Wi-Fi ping `0%` 丢包、BT `ON`、双摄 `provider=running` 且 `dac=0`/双 `suspended`、熄屏 `bright=0`/`Asleep`、`record_audio: deny`、MicroSD exFAT 挂载、`newest=tombstone_41` 即 0 新增墓碑）。
- `logcat` 中 `Failed to set main task profile`、`libprocessgroup` 错误、`No such cgroup attribute`、`Failed to apply ... profile` 计数均为 **0**。

## 5. 安装、验证与回滚

### 5.1 单独安装 / 验证 / 回滚

文件位于仓库 `userspace/cgroup-cpuset/`（`cgroups.json`、`task_profiles.json`、`install_device.sh`）：

```sh
# 推送整个目录到手机 /data/local/tmp/cpuset_pkg 后（root）：
sh /data/local/tmp/cpuset_pkg/install_device.sh install --from-dir /data/local/tmp/cpuset_pkg
sh /data/local/tmp/cpuset_pkg/install_device.sh verify
/vendor/bin/zz930-reboot-android

# 回滚（同样需回滚后热重启一次让 init / TaskProfiles 恢复读默认配置）：
sh /data/local/tmp/cpuset_pkg/install_device.sh rollback
/vendor/bin/zz930-reboot-android
```

安全保证：
- `install` 在写任何文件前做全量零写入预检：只接受目标“不存在”或“已是我们管理的精确 SHA 文件”；若目标已有外来内容或是符号链接，整个安装**零字节写入**中止（不写备份清单、不动另一个目标文件）。
- `rollback` 同样先对两个目标做完整预检：只要其中一个被用户修改、非普通文件或是符号链接，就打印 `CPSET_CGROUP_ROLLBACK_ABORT_ZERO_WRITES` 并以非零码退出，**另一个干净的受管文件也不会被删**。
- 首次安装元数据存放在 `/data/vendor/cpuset_cgroup_backup/`（`0700`）。

### 5.2 一键全量回滚集成

`tools/persist930/cpuset_cgroup_layer.py` 已接入 `tools/persist930/rollback_all.py`：
- 全局零写入预检阶段调用 `ccl.precheck_cpuset_cgroup_layer(pd, t)`（只发只读脚本核对文件类型与 SHA）；
- 在 `pd.rollback()` 之前调用 `ccl.rollback_cpuset_cgroup_layer(pd, t)`：只要两文件中有一个 SHA 不符或为符号链接/非普通文件，在发出任何 `rm` 写脚本前直接抛 `ValueError`，保证全量回滚“先全局只读校验、再统一落笔”的原子性。两个文件均位于 `vendor/etc/` 根目录（不在基础层 5 个 `DIR_LISTS` 目录内），也不会影响基础层目录列表快照比对。

## 6. 离线测试结果（非真机删改）

在 WSL `Ubuntu-24.04` 上运行：
- `userspace/cgroup-cpuset/test_install_cpuset_sandbox.py`：**6 tests, OK**（真 `/bin/sh` 沙箱：完整安装/校验/回滚、外来文件零写入拒绝、单文件被改时回滚零写入原子中止、符号链接全路径拒绝、重复安装幂等、JSON SHA 精确性）；
- `tools/persist930/test_cpuset_cgroup_layer.py`：**7 tests, OK**（纯 planner 边界、mock 预检只读与脏数据零写脚本、真 `/bin/sh` 执行回滚脚本删除与脏数据零删除、源码顺序断言）；
- 回归测试：原 `test_rollback_logic.py`（**38 tests**）与 `test_thermal_layer.py`（**9 tests**）全部通过、零回归。
