# dandelion Linux 7.3.8 (Redmi 9A / MT6765)

红米 9A（代号 `dandelion`，SoC MT6765，6GB RAM，GPU PowerVR GE8320）上的 Linux **7.3.8** 内核与设备树源码仓库。
以把原厂 Android 11 内核（Linux 4.19）已有的硬件功能完整对齐到 7.3.8 为第一优先级；不做多余的新功能或未经回归的性能改动。

## 设备树（单一真源）

本板在 Linux 中实际使用的设备树源码位于：

`arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts`

已注册进 `arch/arm64/boot/dts/mediatek/Makefile`（`mt6765-redmi-dandelion.dtb`）。

**为什么改 `.dts` 后还要同步一个头文件？**
该平台的厂商 LK 不认识现代内核 FDT 布局，内核在 `setup_arch()` 阶段通过
`drivers/misc/bringup_fdt_override.c` 中的 `bringup_override_fdt()`：
1. 先用 LK 传入的 FDT 做早期内存扫描（`memblock`）与保留区预留；
2. 再把 `initial_boot_params` 切换到内核 `.rodata` 中内嵌的 `bringup_board_dtb`（定义在 `drivers/misc/bringup_fdt_blob.h`），用于随后的 `unflatten_device_tree()`。

`boot.img` 尾部打包的 DTB 保持与基线 `#212` 完全一致（不动 LK 侧早期显示参数）。LK 传入的 SoC 温度校准数据（`atag,devinfo`）由 `dandelion_publish_devinfo_atag()` 桥接到 `/chosen`，供 DT 中 `thermal-sensor` 的 nvmem cell 读取。

**标准修改流程**：修改 `.dts` 后，运行以下命令更新内嵌 FDT（或直接跑 `build.sh`，它会先自动执行同步）：

```bash
python3 scripts/dandelion/sync_fdt.py          # 从 .dts 生成 bringup_fdt_blob.h
python3 scripts/dandelion/sync_fdt.py --check  # 校验两者一致，不一致返回非零
```

同步脚本使用 `dtc -I dts -O dtb`（不带 `-@`）；已验证同一份 `.dts` 与真机验证过的 `#215` DTB 字节级一致。

## 构建方法（WSL，例如 Ubuntu-24.04）

依赖：`clang`（已验证 `clang-18.1.3` / `ld.lld-18`）、`dtc`、`bc`、`flex`、`bison`、`libssl-dev`、`python3`。

```bash
# 在仓库根目录（在 WSL 中运行；仓库在 /mnt/f/... 也可编译）
KBUILD_BUILD_VERSION=216 bash scripts/dandelion/build.sh /root/src/dandelion-out
```

产物（在指定的 `OUT` 目录中）：
- 内核镜像：`arch/arm64/kernel/Image`（约 49 MB，`kernel.release` 为 `7.3.8-userxd+`）
- 板级 DTB：`arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dtb`
- 同树模块：`drivers/staging/mtk-connectivity/` 下的 Wi-Fi / WMT / BT / GPS 等 `.ko`，以及 `mt6357-auxadc.ko`、`mt6357-accdet.ko` 等

`configs/dandelion-7.3.8.config` 是 `#215` 真机验证过的内核 `.config` 基线（`build.sh` 在输出目录没有 `.config` 时自动复制它）。

### GPU DDK 模块 ABI 红线

GPU 内核模块 `pvrsrvkm.ko` 与 `pvr7_compat.ko` 是针对开启 lockdep 的 `7.3.8-userxd+ SMP preempt mod_unload aarch64` ABI 编译的二进制模块（`CONFIG_MODVERSIONS=n`）：
- **不要**关闭或改变 `LOCKDEP` / `PROVE_LOCKING` / `SMP` / `PREEMPTION` / `MODULE_UNLOAD` 状态；
- **不要**把 `LOCALVERSION` 从 `-userxd` 改成别的字符串；
- `build.sh` 每次构建都会自动检查上述配置不变量和 DTB 内嵌正确性。

## 打包与校验 boot.img（不收录闭源文件）

仓库**不提交**原厂固件、GPU 闭源 `.ko`、基线 `boot.img` 或任何 `super.img` 内容。
打包脚本读取本地已有的 `#212` 基线 `boot.img`（默认 SHA256 `98c7570722dc6d82f28fad80e915b905f4d55b0536576b10e6b276f29bbb73d4`），仅替换内核 `Image`（`gzip -9 mtime=0`），逐字节保留 ramdisk、`/init`、cmdline 和尾部 DTB：

```bash
python3 scripts/dandelion/pack_boot.py --selftest --baseline F:\9a\work\t207-recovery\baseline-212\boot.img
python3 scripts/dandelion/pack_boot.py --baseline <基线boot.img> --kernel <OUT>/arch/arm64/kernel/Image --out <输出boot.img>
python3 scripts/dandelion/verify_boot.py <输出boot.img> --baseline <基线boot.img> --dtb <OUT>/arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dtb
```

`--selftest` 用原基线内核重新打包并断言结果与基线逐字节完全一致（在临时文件上进行，测完即删）。

## userspace 辅助工具

- `userspace/usb-adb/`：加固版 USB FunctionFS ADB 守护脚本 `t208-adb.sh`（替换 `/vendor/etc/init` 下的同名脚本即可持续提供 USB ADB，失败自动回退双 ACM 并退避重试，永不永久退出；配套非特权 bash mock 测试 `test_resilient.bash` 覆盖 9 种异常场景）。
- `userspace/bt/`：蓝牙 HCI user-channel 双向通信与 MAC 写入回读测试器 `bt_hci_user_test.c`（无 libc 纯 syscall 静态编译）。


## 当前对齐进度备注（#216）

- **PMIC 8 秒长按电源键硬件复位**：已开启 `CONFIG_KEYBOARD_MTK_PMIC=y`，并在 PMIC `keys` 节点配置 `power-off-time-sec = <0>`（MT6357 `TOP_RST_MISC` 编码 `0` 对应 8 秒，与原厂 4.19 `KPD_PMIC_LPRST_TD` 默认一致）、`mediatek,long-press-mode = <1>`（仅电源键单键触发）。内核死锁时 PMIC 硬件直接拉复位，不依赖 Linux 软件状态。
- **充电器 BQ25601 输入电压 DPM 修正**：`charger@6b` 的 `input-voltage-limit-microvolt` 从 4.6V（`<0x4630c0>`）改为 4.2V（`<0x401640>`），避免默认 4.6V VINDPM 高于电脑 USB 线 4.58V 工作电压而限制充电功率。
- `userspace/wifi/` 与 `userspace/gps/` 分别存放基于 nl80211 的 Wi-Fi 射频扫描器和 GPS `/dev/stpgps` NMEA 读取测试器（仓库内附编译脚本 `build_*.sh`）。

## 安全注意事项

1. 任何时候**只写 `boot` 分区（`/dev/block/mmcblk0p33`）与 userdata 测试文件**；绝不写 `preloader`、GPT、`LK`（`lk`/`lk2`）、`boot0`/`boot1` 或 `tee`。
2. 内核命令行保留了 `panic=15`。注意内置 T133 返回 REC 驱动 `/dev/t133_return` 的最大超时上限为 **120000 ms**，且每次开机只能 arm 一次。
3. `wmt_drv` 内核模块在开机后一旦加载应保持常驻（用 `/dev/wmtWifi` 写 `1`/`0` 开关 Wi-Fi 射频），**不要 `rmmod wmt_drv`**（会导致 `kthread_stop` 内核态卡死）。
4. 当前开发阶段 `ro.adb.secure=0`、SELinux permissive，请只连接自己可信的电脑，不要接入不可信网络。
