# dandelion cgroup v2 cpuset 前后台调度隔离覆盖包

本目录提供经真机跨热重启与前后台切换实测验证的两个 AOSP `libprocessgroup` 原生 vendor 覆盖文件与安装/回滚脚本：

- `cgroups.json`（SHA-256 `3d48a6252520d2b89cc1a46906c6928757b6cc4e22f032e5cc255f086c1e4aaa`）：在 `Cgroups2.Controllers` 中声明 `cpuset`（`Path: "."`、`NeedsActivation: true`），由 init PID 1 的 `CgroupSetup()` 原生合并写入 `cgroup.subtree_control`（根 `/sys/fs/cgroup` 和每个新建的 `uid_*` 组），并在 `cgroup.rc` 中标记 `cpuset` 为 `version=2, flags=MOUNTED|NEEDS_ACTIVATION`。不覆盖系统 `cgroup2` 根参数或 `freezer` 配置。
- `task_profiles.json`（SHA-256 `f39bd4d6a52a70f7015213d0ac6d295c8296b81db6a97ec25f63c6abdcf21854`）：用 `SetAttribute` 写应用**当前所在 `uid_* / pid_*` 叶组**的 `cpuset.cpus`（后台/受限 `4-7` 小核簇、前台/顶层 `0-7`），绝不把进程从 `pid_*` 生命周期目录移到顶层目录；同时让 `CPUSET_SP_SYSTEM`/`CPUSET_SP_DEFAULT`/`SCHED_SP_*` 只执行安全的单线程 `TimerSlack`，覆盖依赖不存在 `cgroup.tasks` 或未挂载 `blkio`/`memory`/`schedtune` 的非聚合 Profile 为安全的空操作或 `TimerSlack`，避免任何失败日志。

完整背景、调用链、兼容性与实测数据见 [CPU cgroup v2 cpuset 对齐专项报告](../../Documentation/dandelion/cpuset-cgroup-v2-alignment.md)。

## 安装 / 验证 / 回滚（手机端，root 执行）

```sh
# 1. 推本目录到 /data/local/tmp/cpuset_pkg 后，以 root 执行：
sh /data/local/tmp/cpuset_pkg/install_device.sh install --from-dir /data/local/tmp/cpuset_pkg --reboot
# 2. 重启回 Android 后验证：
sh /data/local/tmp/cpuset_pkg/install_device.sh verify
# 3. 回滚（在写任何字节前完整预检两个文件，发现被修改或非普通文件时零写入中止；成功则删两文件并提示/执行热重启）：
sh /data/local/tmp/cpuset_pkg/install_device.sh rollback --reboot
```

注意：`cpuset` 在 `CgroupSetup()`（init 早期）和 `TaskProfiles` 单例构造时读取，修改 JSON 后必须执行一次正常热重启（`/vendor/bin/zz930-reboot-android`）才会生效。完整卸载也可通过 `tools/persist930/rollback_all.py` 自动包含清理。

## 离线测试（WSL/Linux，无需手机）

```sh
python3 userspace/cgroup-cpuset/test_install_cpuset_sandbox.py
python3 tools/persist930/test_cpuset_cgroup_layer.py
```
