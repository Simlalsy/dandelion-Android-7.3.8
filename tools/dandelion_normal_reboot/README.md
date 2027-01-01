# dandelion_normal_reboot（干净优雅热重启模块）

解决 Redroid 13 在 `#219` 外层 `/init` 中以 `CLONE_NEWPID` 启动 Android `init` 时，普通 `reboot` 系统调用被内核 `reboot_pid_ns` 拦截（只杀子命名空间 init 而不重启机器，外层落入 `r48` Recovery）的问题。

模块通过 `/sys/module/dandelion_normal_reboot/parameters/normal_reboot`（写 `1`）直接调用内核导出符号 `kernel_restart(NULL)`，或 `recovery_reboot` 调用 `kernel_restart("recovery")`；并在 `reboot_notifier`（`SYS_RESTART`）里完成两件对齐 4.19 的关键动作：

1. **先调用 `ksys_sync_helper()` 刷盘**（本次修复）：早期版本直接 `kernel_restart(NULL)` 跳过了系统调用路径中的 `sync()`，导致热重启前几十秒写入的文件在重启后**文件内容变成 `0` 字节或目录项丢失**（实测重启前 1 秒 `mv` 入 `/vendor` 的 `.rc` 重启后大小为 `0`、`.xml` 直接消失）。现在每次热重启（不论由哪个入口触发 `kernel_restart`）都会先同步所有文件系统和块设备。
2. **设置正常重启硬件标志**：RGU `WDT_NONRST_REG2`（`0x10007024`）`stage` 设为 `KERNEL` 并清除低 4 位特殊模式（`recovery` 参数重启除外），同时写 MT6357 PMIC RTC `RTC_AL_DOM`（`0x001e`）bit9 与 `WRTGR`（`0x003a`）触发提交，避免 LK 把正常热重启误判成 `lk_crash` 而掉进 `r48` Recovery。

## 构建（外部模块，不改 `.config`）

在 WSL `Ubuntu-24.04` 执行（复用已编好的内核 `out` 目录，脚本在私有子目录运行 `olddefconfig`/`modules_prepare`，绝不改 live `out`）：

```bash
DAND_KERNEL_SRC=/path/to/kernel/src \
DAND_KERNEL_OUT=/path/to/kernel/out \
DAND_KBUILD_VERSION=930 \
DAND_DNR_OUT_KO=/path/to/out/dandelion_normal_reboot.ko \
bash build.sh
```

要求 `.ko` 的 vermagic 为 `7.3.8-userxd+ SMP preempt mod_unload aarch64`（脚本默认强校验 `DAND_EXPECT_VERMAGIC`）。脚本检查二进制含 `ksys_sync_helper` 符号引用后才输出。

## 安装与使用

- 持久放置位置：`/vendor/lib/modules-930/dandelion_normal_reboot.ko`（`0644 root:root`），由 `zz930hal-prep.sh` 在 `post-fs-data` 自动 `insmod`（已在 `/proc/modules` 时跳过）。
- **绝不 `rmmod`**：模块以 `[permanent]` 常驻设计，更新 `.ko` 后通过热重启加载新版。
- 包装脚本 `/vendor/bin/zz930-reboot-android` 与 `/vendor/bin/zz930-reboot-recovery`（也在 `tools/persist930/persist_files/` 中同步维护）：先执行 `sync` 再写对应参数触发重启。

真机实测热重启回 Android 时间约 **97–105 秒**（`boot_completed=1` 且 `boot_id` 已更新），`boot` 与 `recovery` 分区内容完全不变。
