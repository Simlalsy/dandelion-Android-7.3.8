# MicroSD 外置存储与 exFAT 4.19 对齐报告

> 证据层级说明：本报告中的分区扫描、文件系统挂载、`vold`/`fsck.exfat` 自动挂载与 `/storage/<UUID>` FUSE 可见性均为**真机（Redmi 9A / dandelion，7.3.8 `#930` 内核 + Android 13 Redroid 系统）实测结果**。测试过程严格保护卡上数据与用户隐私：**未执行任何格式化、分区或写卡测试文件操作，未在文档中记录卡卷标、UUID 或任何文件名**。

---

## 1. 最终真机结论

**MicroSD 外置 SDXC 存储现已具备与原厂 4.19 一致的“插卡自动识别 → 文件系统检查 → exFAT 挂载到 `/storage/<UUID>` → 通过 FUSE 对所有 App 可见”完整链路，并已跨正常冷重启持久验证。**

实测硬件与挂载指标：

| 项目 | 实测结果 |
| --- | --- |
| 卡物理识别 | 卡槽实际插有一张 **58.6 GiB** SDXC 卡（标准产品串 `SDABC`，CID `manfid` 已读），内核自动识别分区 `p1` / `p2` / `p3` |
| MMC/SD 链路速率 | `mmc1`（`11240000.mmc`），**UHS-I SDR104**（`timing spec: 6`）、**4-bit 总线**、**1.8V 信号电压**、时钟请求 200MHz（实测 ~192MHz） |
| 卡检测 GPIO | `gpio-1`（`cd`）`in hi` 中断监听正常，卡在位时电平 `hi` 与内核识别一致 |
| 分区表与 `vold` 规则 | GPT：`p1`（300 MiB）类型为 **EFI System Partition（ESP）**、`p2`（16 MiB）为 **Microsoft Reserved**、`p3`（~58.3 GiB）为 **Basic data partition（exFAT）**。`vold` 正确忽略 ESP 与 MSR，只为 `p3` 创建公共卷 |
| 内核文件系统支持 | FAT32（`CONFIG_VFAT_FS=y`）和 exFAT（本次补齐 `CONFIG_EXFAT_FS=y`）均真机挂载验证通过 |
| `vold` 自动挂载 | `sm list-disks` 仅含 `disk:179,96`（外置 SD 卡）；`sm list-volumes public` 返回 `public:179,99 mounted` |
| 框架卷状态 | `dumpsys mount` 显示 `VolumeInfo{public:179,99}`：`type=PUBLIC`、`fsType=exfat`、`mountFlags=VISIBLE_FOR_WRITE`、`state=MOUNTED`、`path=/storage/<UUID>` |
| App 可见性与权限 | `/dev/fuse` 已挂载到 `/storage/<UUID>`、`/mnt/user/0/<UUID>` 等全部标准用户挂载点；`/storage` 目录项数由 2 增至 3（含外置卡卷） |
| 卷稳定性 | `vold` PID 从启动到测后始终不变（PID 28），无崩溃循环、无 `FATAL`；`fsck.exfat` 挂载前检查通过 |

---

## 2. 根因分析（两层缺失，缺一不可）

### 2.1 内核层：缺 4.19 同款的 exFAT 驱动配置

原厂 4.19 `dandelion_defconfig` 明确启用 exFAT：

```text
CONFIG_EXFAT_FS=y
```

而 7.3.8 原 `.config` 为 `# CONFIG_EXFAT_FS is not set`。虽然内核源码自带官方 GPL `fs/exfat/` 驱动，未编入内核导致即使手动 `mount -t exfat` 也无法挂载这张卡的主分区 `p3`（`p3` 为 exFAT）。

补齐时有两个关键细节：

1. **打开 `CONFIG_EXFAT_FS=y` 的同时必须打开 `CONFIG_NLS_UTF8=y` 与 `CONFIG_EXFAT_DEFAULT_IOCHARSET="utf8"`**：7.3.8 主线 `fs/exfat` 默认 `iocharset` 为 `utf8`，若字符集转换模块 `nls_utf8` 未内建（仅 `=m` 且未加载），内建 `exfat` 挂载时会因 `load_nls("utf8")` 失败而返回 `-EINVAL`。
2. **不照搬 4.19 老分支特有 Kconfig 符号**：4.19 使用的旧版三星 exFAT 驱动有 `EXFAT_DISCARD`、`EXFAT_DEFAULT_CODEPAGE` 等配置项，而 7.3.8 主线 `fs/exfat/Kconfig` 没有这些符号（只有 `EXFAT_FS` 和 `EXFAT_DEFAULT_IOCHARSET`），不应硬加不存在的配置项。

### 2.2 Android `vold` 层：Redroid 镜像缺少 `voldmanaged` fstab 声明

补齐内核 exFAT 后首次重启观察发现：

- 内核挂载 exFAT 已经可用（手动 `-o ro` 挂载 `p3` 成功，且块设备写入计数器 `/sys/block/mmcblk1/stat` 第 5 列**写入增量为 0**）；
- 但 `sm list-disks` 为空、`vold` 日志中完全没有外置卡扫描记录。

逐行核对 AOSP 13 源码（`system/vold` 与 `system/core/fs_mgr`）定位到原因：

1. `vold` `process_config()`（`main.cpp:260`）**只给 fstab 中带 `voldmanaged` 标志的条目**添加 `DiskSource`；
2. Redroid 镜像没有 fstab 文件，只有 DT 中 3 条旧的 `first_stage_mount` 条目（均不含 `voldmanaged`，也没有 `logical` 标记，因此 `vold` 不会因为 `logical` 缺失而 `FATAL`），导致 `mDiskSources` 为空；即使 `main.cpp:147` 执行了 `coldboot("/sys/block")` 回放 uevent，也没有 `DiskSource` 匹配；
3. 挂载可写性可见性规则（`StorageManagerService.java:1617-1620`）：没有 `kAdoptable` 标志的公共卷只挂载到 `/mnt/media_rw/<UUID>`（`mountFlags=0`，`path` 不是 `/storage/...`，也不启动 FUSE 给普通 App）；带 `kAdoptable` 标志的公共磁盘才会加上 `MOUNT_FLAG_VISIBLE_FOR_WRITE` 并在 `/storage/<UUID>` 启动 FUSE。在 `vold` 中，`entry.is_encryptable()`（即 fstab 标志 `encryptable=userdata`，此时仅表示 `crypt` 标志，AOSP 注释明确说明该标志今天只剩 adoptable 语义）决定 `Disk::Flags::kAdoptable`，**`kAdoptable` 不代表会格式化**——`Disk::create()` 只在显式收到分区指令设置 `mJustPartitioned` 时才可能格式化。

---

## 3. 已实施的修复（仓库内全部可复现）

### 3.1 内核 `.config`

`configs/dandelion-7.3.8.config` 新增/更新（当时 SHA-256 为 `ef44cc3d13e3c377fee9b6708e06a32dd51ad67d1a97d89c13cf3220e574e9a7`；后续 feat738 在此基础上纯增量开启 BBR/FQ/FQ-CoDel/CAKE/BFQ/ZSTD zram 并更新为 `81500ceb...`，见 `kernel-7.3.8-feature-enhancements.md`）：

```text
CONFIG_EXFAT_FS=y
CONFIG_EXFAT_DEFAULT_IOCHARSET="utf8"
CONFIG_NLS_UTF8=y
```

安全边界核验：

- 编译时 `.config` 前后对比除上述 3 项外仅多出 `# CONFIG_VIDEO_GC5035 is not set` 未启用注释行（前摄模块保持外部 `.ko` 方式，`is not set`）；
- GPU DDK ABI 关键项完全不变：`SMP=y`、`PREEMPT_LAZY=y`、`PREEMPTION=y`、`MODULE_UNLOAD=y`、`LOCKDEP=y`、`MODVERSIONS` 未开启、`LOCALVERSION="-userxd"`，`kernel.release` 保持 `7.3.8-userxd+`；
- 内嵌 FDT 完全不变（`sync_fdt.py --check` 通过，内嵌 DTB SHA-256 `a938838cd89f4565033955b353eee1c219e20a6f5594347b6d5c1080f3b94295`）。

### 3.2 `/vendor/etc/fstab.redroid`（只写 `/vendor`，不动 `/system`）

在 `/vendor` 新建唯一的默认 fstab 文件，内容仅一行：

```text
/devices/platform/soc/11240000.mmc/mmc_host/mmc1/*/block/mmcblk1 auto vfat defaults voldmanaged=sdcard1:auto,encryptable=userdata
```

为什么这样写是安全的：

- 路径匹配使用 `fnmatch(mSysPattern, eventPath, 0)`，模式**精确限定在 SD 卡控制器 `11240000.mmc` 下 `mmc1` 的 `block/mmcblk1`**。eMMC 控制器为 `11230000.mmc`（`mmcblk0`），路径完全不同，**`vold` 永远不会为内置 eMMC 创建 `Disk`**（装机与测试脚本均在写入前用 `fnmatch` 断言了 `mmcblk0` 真实路径不匹配）；
- 不带 `first_stage_mount`、`logical`、`metadata_key_dir` 等挂载标志，`mount_point` 用 AOSP `fs_mgr` 单元测试同款字面量 `auto`，不影响 Android 首阶段挂载和 `/data`；
- `/system/bin/recovery` 在 Redroid 中不存在，因此 `ReadDefaultFstab()` 走 `GetFstabPath()` → `/vendor/etc/fstab.redroid`（在 `/odm/etc/fstab.redroid` 不存在的前提下第一个命中）；
- 不触碰封存 `system.img`，不需要任何自定义 C++ 守护进程。

安装脚本位于仓库 `tools/microsd/install_sd_fstab.sh`（支持 `--check` 和 `--uninstall`，自带“拒绝覆盖已有不同 fstab”和“拒绝配置 eMMC 控制器”保护；配套沙箱测试 `tools/microsd/test_sd_fstab_sandbox.py`）。手动安装步骤：

```bash
# 推送并以 root 在手机上执行（装后重启一次生效）
adb push tools/microsd/install_sd_fstab.sh /data/local/tmp/install_sd_fstab.sh
adb shell su 0 sh /data/local/tmp/install_sd_fstab.sh
adb shell su 0 rm -f /data/local/tmp/install_sd_fstab.sh
```

> 若目标 `/vendor/etc/fstab.redroid` 已存在且内容不同，脚本会拒绝覆盖并返回非零，需要用户先人工确认合并 fstab 内容。

---

## 4. 真机验证记录（含零写卡证明与安全回退）

### 4.1 内核只读挂载阶段（补 exFAT 后首次刷入）

- 刷入镜像：`trial930exfat-ram-boot.img`（打包后 `verify_boot` 确认 ramdisk/tail/cmdline 与基线逐字节一致，内嵌 DTB 字节包含在内核 `Image` 中）。
  - 持久分区 `boot`（`mmcblk0p33`）SHA-256：`425950a2e71bc34f83178781e141ca1d543d6393d35fdc514cf3e2c856a3dad5`
  - 刷机前已用 `exec-out cat` 完整备份原 64MiB `boot`（SHA `c167d891...`）到 PC 并核验哈希；
  - `recovery`（`mmcblk0p2`）SHA-256 始终为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`（未写未动）。
- FAT32 `p1` 以 `-o ro` 挂载成功（`/proc/mounts` 核验 `vfat ro`），读取容量/条目计数后卸载干净；exFAT `p3` 以 `-t exfat -o ro` 挂载成功（`/proc/mounts` 核验 `exfat ro`），读取到总容量约 61,118,336 KiB（使用率约 6%）、顶层 20 项、递归目录遍历 1032 行，随后干净 `umount` 并删除临时挂载目录。
- **块设备写入计数器硬核验**：整个 SD 卡测试前后 `/sys/block/mmcblk1/stat` 写入计数均为 `0`，**增量为 0**。
- 随后加入 fstab `voldmanaged` 后，两张卷均经 `vold` 原生 `exfat::Check()`（调用 `/system/bin/fsck.exfat`）检查后正常挂载到 `/storage/<UUID>`。

### 4.2 系统与功耗回归（最后一次正常冷重启后实测）

- `boot` SHA-256 = `425950a2e71bc34f83178781e141ca1d543d6393d35fdc514cf3e2c856a3dad5`，`recovery` SHA-256 = `4d39e59f...` 均未变；
- 闭源 GPU DDK 模块 `pvrsrvkm` 与 `pvr7_compat` 均 `Live` 加载（PowerVR Rogue GPU 正常绑定）；
- 相机 provider `running`，双摄枚举正常（后摄 `Orientation: 0`、前摄 `Orientation: 270`），6 个 `/dev/v4l-subdev*` 权限自动正确，双摄处于 `suspended`、对焦马达 DAC=`0`；
- GNSS 服务 `vendor.gnss-dandelion` `running`；Wi-Fi `enabled`、蓝牙 `state: ON`；`RECORD_AUDIO` 保持 `deny`；
- 屏幕背光 `0`、唤醒状态 `Asleep`，`stay_on_while_plugged_in=0`、`screen_off_timeout=60000`，在 CDP 快充（`IIN=1500000`）下省电充电；
- `/data/tombstones` 最新墓碑未新增（仍停留在之前的测试期墓碑文件）。

### 4.3 回退方法

若需去掉 `vold` 自动挂载（不影响内核手动挂载能力）：在 root shell 执行 `install_sd_fstab.sh --uninstall`（只在该文件内容与本脚本写入的完全相同时才删除），重启一次即可恢复 `vold` 不管理 SD 卡的原始行为。若需回退 `boot` 到上一持久内核，可用刷机前完整备份的 64MiB 镜像经 Recovery 写回 `mmcblk0p33` 并回读校验 SHA。

### 完整回滚时的自动清理

通过 `tools/persist930/rollback_all.py` 完整回滚到原版 `#219` 时，脚本会在相机层清理之后、基础持久层回滚之前自动清理 `/vendor/etc/fstab.redroid`：**仅当文件内容严格等于本安装器写入的那一行时才删除**；若文件被用户修改过或是符号链接/非普通文件，则保留原文件不删除（避免回滚旧内核后 `vold` 仍尝试扫描 SD 卡）。单独卸载仍可执行 `sh install_sd_fstab.sh --uninstall`。
