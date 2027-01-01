# Android netfilter 兼容对齐：`xt_quota2` 与 `IDLETIMER --send_nl_msg`

## 1. 背景与问题证据

7.3.8 内核此前 `iptables`/`ip6tables` 存在两类由 `netd` 在开机阶段触发的失败（Redroid Android 13）：

1. **缺少 `quota2` 匹配**：
   `logcat` 报错 `ip6tables-restore ... Couldn't find match 'quota2'`（规则 `-I bw_global_alert -m quota2 ! --quota 2097152 --name globalAlert`）。
   7.3.8 上游内核只有 `xt_quota`，而 4.19 Android 内核带有 Android 补丁 `xt_quota2.c`。
2. **`IDLETIMER --send_nl_msg` 拒绝规则**：
   `logcat` 报错 `iptables-restore: line 71 failed` / `ip6tables-restore: line 71 failed`（规则 `-A idletimer_raw_PREROUTING -i wlan0 -j IDLETIMER --timeout 15 --label 1 --send_nl_msg`）。
   7.3.8 上游 `net/netfilter/xt_IDLETIMER.c` 在 `idletimer_tg_checkentry_v1()` 里显式 `if (info->send_nl_msg) return -EOPNOTSUPP;`，且没有实现 Android 的 netlink 事件与到期 sysfs 格式；手动插入该规则返回 `EOPNOTSUPP`。

而 AOSP 13 `system/netd` 明确依赖两者：
- `system/netd/server/BandwidthController.cpp`：使用 `-m quota2 ! --quota ... --name globalAlert`；
- `system/netd/server/IdletimerController.cpp`：固定带 `--send_nl_msg` 下发规则；
- `system/netd/server/NetlinkHandler.cpp`（`subsys == "xt_idletimer"` 分支）读取 `INTERFACE`（整数 label）、`STATE`（`active`/`inactive`）、`TIME_NS`、`UID` 并调用 `notifyInterfaceClassActivityChanged(...)`。

## 2. 修改内容

- 新增 `net/netfilter/xt_quota2.c` 与 `include/linux/netfilter/xt_quota2.h`（源自 4.19 `dandelion-4.19/net/netfilter/xt_quota2.c`）：
  - 适配 7.3.8 内核 API：`proc_ops`（`.proc_read`/`.proc_write`/`.proc_lseek`）替代 `file_operations`、`pde_data()` 替代 `PDE_DATA()`、`strscpy()` 替代 `strlcpy()`、`kstrtou64()` 替代 `simple_strtoull()`、`kzalloc()`、`<linux/atomic.h>`；关闭 `QUOTA2_LOG`（避免不兼容的旧二进制 netlink 日志格式），保留完整的计数器递减/递增、`/proc/net/xt_quota/<name>` 读写与删除自动回收。
  - 头文件使用独立 include guard `_XT_QUOTA2_KERNEL_H`（避免与内核自带 `xt_quota.h` 的 `_XT_QUOTA_H` 冲突）。
  - ABI 布局与用户态 `external/iptables/extensions/libxt_quota2.c`（`revision = 3`）严格一致，内核用编译期断言锁死：
    `_Static_assert(sizeof(struct xt_quota_mtinfo2) == 32)`、`_Static_assert(offsetof(struct xt_quota_mtinfo2, quota) == 16)`。
    （首轮移植曾因多写 `u8 __pad[7]` 导致内核 `sizeof=40 != user 32`，`dmesg` 明确报 `invalid size`，去掉多余 pad 后通过；教训：头文件结构体改完务必检查 `dmesg` 的 `invalid size` 提示。）
- `net/netfilter/Kconfig` / `Makefile`：新增 `config NETFILTER_XT_MATCH_QUOTA2`（`tristate`，`depends on NETFILTER_ADVANCED`）与 `obj-$(CONFIG_NETFILTER_XT_MATCH_QUOTA2) += xt_quota2.o`。
- `net/netfilter/xt_IDLETIMER.c`（保留上游 `idletimer_tg_info` / `idletimer_tg_info_v1` 布局与 revision 0/1 注册不变，不改变 uapi 头）：
  - 去掉 `idletimer_tg_checkentry_v1` 中对 `send_nl_msg` 的 `-EOPNOTSUPP` 拒绝；内部 `struct idletimer_tg` 增加 `state_lock`/`send_nl_msg`/`active`/`last_modified_ns`/`timeout_ns`/`last_uid`。
  - 新增 `idletimer_tg_notify_nl()`：在工作队列上下文通过 `kobject_uevent_env(idletimer_tg_kobj, KOBJ_CHANGE, envp)` 发送 uevent；设备类名为 `xt_idletimer` 所以内核自动附带 `SUBSYSTEM=xt_idletimer`，同时发送 `INTERFACE=<label>`、`STATE=active|inactive`、`TIME_NS=<boottime_ns>`、`UID=<uid或空>`。
  - 超时回调置 `active=false` 并发 `inactive` 事件；数据包到达将计时器从非活跃重新置为活跃时发 `active` 事件并记录触发 socket 的 UID（`sk_uid(skb->sk)`，`from_kuid_munged`）。
  - `idletimer_tg_show` 在 `send_nl_msg` 到期时输出 Android 兼容的 `"0 <elapsed_sec>\n"` 格式。
  - 完整源码 diff 见同目录 `android-netfilter-idletimer.diff`。
- `.config`：仅新增 `CONFIG_NETFILTER_XT_MATCH_QUOTA2=y`（对比 `81500ceb...` 基线 `.config` 断言无其他任何配置差异），`CONFIG_SMP`/`CONFIG_PREEMPT*`/`CONFIG_MODULE_UNLOAD`/`CONFIG_LOCKDEP`/`LOCALVERSION="-userxd"`/`# CONFIG_MODVERSIONS` 均未改变。

## 3. 构建产物 SHA-256

- `.config`：`a6c307322706ef93119d07600d19373d1786a674e4f0530f71d78b994647d438`
- 内核 `Image`：`9bbdf0753bbb4182973ddc9844f524b7eb29e11334dfa60b83851ef63714e31a`（release `7.3.8-userxd+`，`#930 SMP PREEMPT`，嵌入 DTB 仍为 `a938838c...` 逐字节不变）
- 打包 `boot`（64 MiB，`p33`）：`89f018f85808cbff235012cffd4f7ab5688bfd438e5f54ed180df4b78bfe9209`（ramdisk/tail/cmdline 与 #219 基线逐字节一致）
- `recovery` (`p2`)：恒 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551` 未写
- 写入前 64 MiB 完整备份：`orientation-work/p33_64m_backup_before_netfilter.img`（旧 `2a58190d...`）与 `orientation-work/p33_64m_backup_0044c816.img`（中间 `0044c816...`）

## 4. 真机验证（Android 13，热重启）

1. **写入与重启**：64 MiB `p33` 刷写并回读 SHA 匹配后，`zz930-reboot-android` 热重启 **102.0s** 回 `sys.boot_completed=1`；`pvrsrvkm`/`pvr7_compat` 正常加载，Power HAL/相机 provider/蓝牙/Wi-Fi 正常，墓碑数保持 100 无新增，`dmesg` 无 Oops/panic。
2. **`netd` iptables 规则零报错**：
   - `logcat` 中 `IptablesRestoreController: iptables error` 计数为 **0**（修复前每次启动多条失败）。
   - `iptables -t filter -S bw_global_alert` 含 `-A bw_global_alert -m quota2 ! --name globalAlert --quota 2097152`；`/proc/net/xt_quota/globalAlert` 已创建。
   - `iptables -t raw -S idletimer_raw_PREROUTING`、`iptables -t mangle -S idletimer_mangle_POSTROUTING`、`ip6tables -t raw -S idletimer_raw_PREROUTING` 均含 `--send_nl_msg` 的 `IDLETIMER` 规则。
3. **`quota2` 功能测试**：添加 `--quota 500 --name qtest930` 规则返回 0，`ping` 流量使 `/proc/net/xt_quota/qtest930` 计数扣减（500 → 0），写入 `4321` 后读回 `4321`，删除规则后 `/proc/net/xt_quota/qtest930` 消失（`exists_after_del=NO`），无残留计数器。
4. **`IDLETIMER` sysfs 与 netlink uevent 实测**：
   - 临时规则 `--timeout 3 --label 98765 --send_nl_msg` 添加/删除均 `rc=0`；活跃时 `cat /sys/class/xt_idletimer/timers/98765` 输出 `1`，到期后输出 `0 2`（`0 <elapsed>` 格式），删除规则后 sysfs 节点消失。
   - 使用临时静态 netlink 监听器（`AF_NETLINK` protocol `15` = `NETLINK_KOBJECT_UEVENT`，raw 数据直接从 `change@...` 开始、无 nlmsghdr 前缀）收到完整 uevent：
     - `SUBSYSTEM=xt_idletimer` / `INTERFACE=98765` / `STATE=inactive` / `TIME_NS=315999434863` / `UID=`
     - `SUBSYSTEM=xt_idletimer` / `INTERFACE=98765` / `STATE=active` / `TIME_NS=318147194940` / `UID=0`
     与 AOSP `NetlinkHandler` 的解析键逐一对应。临时监听器与测试规则测后全部清理。
5. **综合健康检查与熄屏约束**：`tools/healthcheck_930.py` 使用新默认 boot SHA `89f018f8...` **14/14 PASS**（`ALL_REQUIRED_CHECKS_PASSED`），手机全程零声音、未开相机、未碰音频；测试结束后 `mWakefulness=Asleep`、背光 `0`。
