# persist930 — 红米 9A（dandelion）Linux 7.3.8 + Redroid 13 持久化部署、回滚与健康核验

本目录是公开仓库中的**纯脚本/文本**部分，配合你本地合法持有的构建产物使用。仓库不收录任何 `.ko`、`.so`、`.img`、`.apk`、ELF 可执行文件、固件、`persist-state.json`、结果日志或截图。

> 硬件事实：本项目这台 dandelion **没有红外发射器，也没有指纹**。因此新版持久化清单 `P_DROPINS` / `P_SPECIAL_NEW` / `ALL_NEW_FILES` 中**不包含任何红外/consumerir drop-in**（旧版曾安装的 4 个 IR 文件见下方“从旧版含 IR 的持久设备升级”）。

## 1. 文件说明

| 文件 | 作用 |
|---|---|
| `persist_device.py` | 主控：`--status` 只读状态；`--apply` 把 drop-in 写入 p41 并把持久化 #930 boot 刷入 p33；`--rollback` 恢复 stock #219；`--boot-android` / `--normal-reboot` / `--to-recovery` 由 recovery 或 Android 内热重启；`--verify LABEL [--cycle] [--open-ap SSID]` Android 启动后的自检。 |
| `adb_session.py` | 无个人路径/序列号的 adb 会话辅助：恢复模式 transport 选择、stock r48 recovery 身份守卫、root shell via stdin。`persist_device.py` 不再导入 `run930`。 |
| `rollback_all.py` | 一键完整回滚：还在 Android 时先卸载 LiveView，热重启到 recovery；**先自动处理相机层**（优先按 `p41` 上 `/data/vendor/cam930_backup/manifest.tsv` 精准恢复/删除，无 manifest 时按已知相机 drop-in 清单 + `pre_lists` 移除 `dandelion-camera.rc`、`gc5035.ko` 等相机文件，绝不碰基础层自有的 `zz930hal-prep.sh`）；随后依次清理受管 SD `fstab.redroid`、`hostapd` drop-in 与硬件 feature XML（均在写盘前做 SHA 保护），最后执行基础 `persist_device.rollback()`；可 `--boot-android` 回到 stock #219。 |
| `verify_persist.py` | 只读健康核验：对手机上的持久文件逐个 `sha256sum`，与本地 PC 工件/状态中的记录比较，同时核对 p33 boot SHA 与 p2 recovery SHA；不写手机。 |
| `robust_adb_reboot.py` | Android 内通过 `/vendor/bin/zz930-reboot-android` 热重启后，自动修复 Windows 上 UDC rebind 导致的 adb 掉线并等待 `sys.boot_completed=1`。 |
| `camhal_layer.py` | **可选的相机 drop-in 层**：仅依据本地 `camhal-state.json` 快照删除 LISTED 文件/目录并核对保护哈希与目录列表；不随仓库分发相机二进制。 |
| `persist_files/` | 纯文本参考副本（LF）。`persist_device.py` 直接引用这些文件；`persist_files/` 缺失时也可从 `<work-dir>/persist/` 或 `<work-dir>/` 读取你的本地同名副本。 |
| `test_rollback_logic.py` | 离线 mock 测试：假 `vendor/` 树 + `pre_lists`，验证回滚删除集合能完全还原目录列表、无 IR 条目、旧版 IR 残留会破坏列表一致性。 |

`persist_files/` 包含：`zz930hal.rc`、`zz930hal-prep.sh`（含 torch LED `0:1047 0660` 与背光 `0:1000 0664` 权限块，无 `rmmod`）、`zz930-liveview.rc`、`zz930-liveview-start.sh`（启动时授予 CAMERA、ACCESS_FINE_LOCATION、ACCESS_COARSE_LOCATION，保留 `appops ... RECORD_AUDIO deny`，设置 `stay_on_while_plugged_in=0` 与 60s 正常息屏超时；**不强制亮屏、不自动拉起 LiveView 预览**，避免后台空转耗电）、`zz930-gnss.rc`、`zz930-gnss.xml`、`android.hardware.location.gps.xml`、`zz930-light.xml`、`zz930-lights.rc`、`zz930-vibrator.rc`、`zz930-vibrator.xml`、`zz930-reboot-android`、`zz930-reboot-recovery`、WPA supplicant 配置 `wpa_supplicant.rc`、`wpa_supplicant_930hal.conf`、`libwifi-hal-dandelion.xml`、`android.hardware.bluetooth_le.xml`、`android.hardware.wifi.supplicant.xml`。振动 `.rc/.xml` 的权威副本由 HAL 子目录维护，这里是同内容的引用副本以保持自洽。

## 2. 安全红线（代码中保留的守卫）

- 只写 p41（通过 recovery 挂载 `/dev/block/mmcblk0p41` 到 `/tmp/p41mpersist`）和 p33 boot；**`recovery`（`/dev/block/mmcblk0p2`）绝不写入**，每次 precheck/flash/rollback 后都核对 `REC_SHA` 仍为 `4d39e59f…bd551`。
- `apply` 前必须处于 r48 recovery ADB、身份/挂载干净、USB 在线、电量 ≥40%；p33 必须是 stock #219；并对受保护的既有文件、`libwifi-hal.so`、`sim.rc` 做基线 SHA 核对；任何目标路径预先存在即拒绝。
- 本地源码若为 `.rc`/`.sh` 必须是 LF；写入用临时文件 `chown`/`chmod`/`mv` 并逐个核对 SHA；写入完成后 `sync`、卸载、确认挂载点已卸载。
- **刷 `boot`（p33）后做 64MiB 回读校验**：恢复 stock #219 时 `read_boot()` 用 `exec-out cat` 拉回整个 64MiB，要求 SHA 等于 `ORIG219_SHA` 且字节等于本地 stock 镜像；刷持久 #930 boot 时 `flash_boot()` 查本地镜像尺寸/SHA、recovery 内 `dd … conv=fsync`、`cmp` 与 SHA、以及会话身份不变。
- **不 `rmmod wmt_drv`**：`zz930hal-prep.sh` 只 `insmod` 已在 `/proc/modules` 中则跳过，不卸载 WMT；Wi‑Fi/BT/GPS 依赖 WMT。
- `--verify` 的 `--open-ap` 是可选参数；不传时只做扫描数、模块、服务、截图等断言，并把 `wifi_connected`/`ping_gateway` 记为 skipped；不会写死任何热点名。网关地址从手机路由表自动获取。

## 3. 本地工件布局（不入库）

所有路径由 `--work-dir` 或 `DAND_WORK_DIR` 推导，默认是脚本所在目录。仓库 clone 后 `persist_files/` 可直接提供文本 drop-in；二进制/镜像/个人化 seed 需你从自己的设备提取或自行构建后放到 work-dir。

| 环境变量 / 参数 | 默认（相对 `<work-dir>`） | 内容 |
|---|---|---|
| `DAND_WORK_DIR` / `--work-dir` | 脚本目录 | 根；`persist/`、`persist-backup/`、`modules-930/`、`payload930/`、`bt-hal-build/`、`wifi-overlay/`、`kreboot/` 位于其下。运行时状态 `persist/persist-state.json` 与备份 `persist-backup/libwifi-hal.so.orig` 也写在这里。 |
| `DAND_BOOT_IMG` / `--boot-img` | `persist-boot.img` | 本地持久化 #930 boot 镜像（64MiB）；其 SHA‑256 动态计算为 `PERSIST_BOOT_SHA`，不存在时为 `None`（回滚仍可从状态文件读到旧值）。 |
| `DAND_ORIG219_IMG` / `--orig219-img` | `pre930-original-219.img` | 本地 stock #219 boot 镜像（64MiB，SHA‑256 `11f5f65d…acfa62d`），`rollback`/`--boot-android` 回读校验用。 |
| `DAND_TEXT_DIR` / `--text-dir` | 优先 `<work-dir>/persist/`、`<work-dir>/`，其次内置 `persist_files/` | 覆盖文本 drop-in 来源目录。 |
| `DAND_WIFI_OVERLAY_DIR` | `wifi-overlay/` | 需要 `vendor/lib64/libwifi-hal-dandelion.so`、`vendor/bin/hw/wpa_supplicant`、`vendor/lib64/libwifi-hal.so`（覆盖后的新 Wi‑Fi HAL）。 |
| `DAND_MODULES_DIR` | `modules-930/` | 7 个 `.ko`：`mt6357-auxadc.ko`、`mtk_btif_drv.ko`、`wmt_drv.ko`、`btmtk_wmt.ko`、`wmt_chrdev_wifi.ko`、`wlan_drv_gen4m.ko`、`gps_drv.ko`。 |
| `DAND_KREBOOT` | `kreboot/kreboot` | recovery 内 `--boot-android` 使用的本地 kreboot ELF（SHA 需等于 `KREBOOT_SHA=e24e3b3e…6eed7df`）。 |
| `DAND_ADB` / `--adb` | `adb`（PATH） | Android platform-tools adb；Windows 可设为 `…/platform-tools/adb.exe`。 |
| `DAND_SERIAL` / `--serial` | 自动 | 仅当在线设备不唯一时用于选择 Android 序列号；recovery 多行时也用它匹配。未设置时选唯一在线设备。不要把个人序列号写回仓库。 |
| `DAND_CAMHAL_STATE` / `--camhal-state` | 脚本目录下 `camhal-state.json` | 可选相机快照；不存在则回滚/核验跳过相机层。 |

`<work-dir>/persist/` 还需放本地二进制：`zz930-vibrator-service`、`zz930-lights-service`、`zz930-gnss-service`、`zz930-gps-bridge`（由 `out/userspace/gnss/gps_bridge.c` 构建的 ELF 改名放入，见 GNSS README）、`dandelion_normal_reboot.ko`（也可放 `modules-930/`）；`payload930/bin/` 需 `bt_mgmt_set_addr`、`bt_mgmt_ctl_vis`；`bt-hal-build/vendor/…` 需 btlinux 的 rc 与 ELF；work-dir 根需 `dandelion.bdaddr`（蓝牙地址种子，18 字节文本/MAC，属机器本地数据，**不入库**，可用 `DAND_BDADDR` 指定）。

快速示例（Windows PowerShell / bash 等价）：

```bash
export DAND_WORK_DIR=/path/to/local-artifacts
export DAND_ADB=/path/to/platform-tools/adb
export DAND_OPENGPS_DIR=/path/to/opengps-mtk/opengps   # 仅 GNSS 工具需要
# 或者每条命令传参：--work-dir ... --boot-img ... --orig219-img ... --adb ...
python persist_device.py --status
```

## 4. 典型流程

1. **初始 stock #219**：设备进入 r48 Recovery，确认 `python persist_device.py --status` 显示 recovery 且 boot SHA 为 `11f5f65d…`。
2. **安装持久层**：`python persist_device.py --apply --work-dir <本地工件>`。成功后 state 写到 `<work-dir>/persist/persist-state.json`，含 `pre_lists`、受保护文件 SHA、`lw_mode/lw_owner`、`expected_writes`（每个目标路径的预期 SHA）、`persist_boot_sha`。该状态文件是机器本地运行数据，**不要提交**。
3. **启动/重启**：recovery 下 `--boot-android` 可用本地 kreboot 回到正常 Android；Android 起来后：
   - `python robust_adb_reboot.py --reboot-android`（或 `persist_device.py --normal-reboot`）优雅热重启并等待新 `boot_id`；
   - `persist_device.py --to-recovery` 从 Android 优雅重启回 Recovery；
   - 安卓内直接执行已安装的 `/vendor/bin/zz930-reboot-android` / `/vendor/bin/zz930-reboot-recovery`。
4. **核验**：`python verify_persist.py --work-dir <本地工件> [--boot-img ...]` 为只读 SHA 健康检查；`python persist_device.py --verify <label> [--cycle] [--open-ap "<你的测试SSID>"]` 做启动后的功能自检，结果/截图写在 `<work-dir>/persist/results-<label>/`（本地运行产物，不入库）。

### 为什么 `zz930-reboot-*` 能真机优雅热重启

Redroid 的 Android 跑在子 PID 命名空间里，普通 `reboot` 二进制/`sys_reboot()` 会被命名空间陷阱拦截或只重启容器。随持久内核模块 `dandelion_normal_reboot.ko` 导出的两个模块参数绕开了它：

- `/vendor/bin/zz930-reboot-android`（纯 `/system/bin/sh` 文本，安装为 0755）执行 `echo 1 > /sys/module/dandelion_normal_reboot/parameters/normal_reboot`，内核模块在参数写入时直接调用内核 `kernel_restart(NULL)`，从 Android 热重启回 p33 的持久 Android；
- `/vendor/bin/zz930-reboot-recovery` 写入 `.../parameters/recovery_reboot`，触发内核重启进 r48 Recovery。

两者不依赖子命名空间里的 `reboot` 服务。`robust_adb_reboot.py` 在 Windows 上还会在 `sys.boot_completed=1` 后处理 `t208-adb.sh` 重新绑定 USB UDC 造成的 adb 掉线（重启 host adb server 并等待设备重新上线）。

## 5. 一键回滚

```bash
python rollback_all.py --work-dir <本地工件> [--orig219-img <stock-219.img>] [--boot-img <persist-boot.img>]
python rollback_all.py --work-dir <本地工件> --boot-android        # 回滚后回到 stock #219 Android
python rollback_all.py --work-dir <本地工件> --camhal-state <本地>/camhal-state.json
python rollback_all.py --work-dir <本地工件> --skip-camera         # 强制只回滚基础层
```

流程：在 Android 时先 `pm uninstall com.dandelion.liveview`（未安装也无妨）并 `zz930-reboot-recovery`；进入新鲜 recovery 后先做基础分区 precheck；**相机层默认先回滚再回滚基础层**（顺序：`camhal_layer` 相机层回滚 → `persist_device.rollback()`）：显式给 `--camhal-state` 时用快照回滚；否则优先读取 `p41` 上的 `/data/vendor/cam930_backup/manifest.tsv` 恢复/删除；若手机是手工部署相机导致该 manifest 不存在，则调用 `camhal_layer.rollback_known_dropins()` 精确删除 `dandelion-camera.rc`、`camera.redroid.so`、`gc5035.yaml`、`gc5035.ko`、`zz930-gc5035-load.sh` 等已知相机文件（`vendor/lib64` 顶层 `libcamera*.so` 仅在不在 `pre_lists.PRE_LIB64` 时才删），保证随后基础层 `pd.rollback()` 的 `rmdir vendor/lib/modules-930` 与 `vendor/etc/init` 的 `PRE_INIT` 目录列表断言一次通过。

基础 `persist_device.rollback()` 做：校验本地 `libwifi-hal.so.orig` 备份 → 恢复 `libwifi-hal.so` 与 `sim.rc`（含 `.bak` 校验）→ 删除 `ALL_NEW_FILES` → 按 `RMDIR_ORDER` 逐级 `rmdir` `NEW_DIRS`（非空即报错）→ 清理 `/data` 下的运行期 wpa/k930hal 临时产物 → 确认所有新路径/temp 均不存在、受保护文件 SHA 与安装时一致 → 提取回滚后 5 个目录列表与 state 的 `pre_lists` 逐项比较（完全一致才继续）→ 若当前 boot 非 #219，则刷回 stock #219 并做 64MiB 回读；再次核对 recovery p2 SHA 未变。

回滚前置：需在 Recovery（或由 `rollback_all.py` 自动从 Android 切入）；本地需有 `<work-dir>/persist/persist-state.json`、`persist-backup/libwifi-hal.so.orig`（本地备份，仓库不含）与 stock #219 镜像。

## 6. 从旧版含 IR 的持久设备升级（重要）

旧版持久层曾额外安装以下 4 个红外文件（分布于 5 个受检目录中的 3 个）：

```
/vendor/bin/zz930-ir-service
/vendor/etc/init/zz930-ir.rc
/vendor/etc/vintf/manifest/zz930-ir.xml
/vendor/etc/permissions/android.hardware.consumerir.xml
```

这台机器没有红外硬件，新版清单已移除它们。`pd.rollback()` 删除的是**新版** `ALL_NEW_FILES`，并按 5 个 `DIR_LISTS` 目录核对 `pre_lists`。如果旧设备上这 4 个文件仍在：(a) 它们的 `/vendor/bin` 服务不在检查列表里，会被静默遗留；(b) `zz930-ir.rc`、`zz930-ir.xml`、`android.hardware.consumerir.xml` 会让回滚后的 init/manifest/permissions 列表与 `pre_lists` 不一致，回滚校验失败。

因此，对**已装旧版含 IR 的持久设备**，升级/迁移前必须先三选一：

1. 在旧持久系统仍可 root shell 时删除这 4 个旧 IR 文件并 `sync`，然后回到 recovery 运行**旧版熟悉 IR 清单的干净回滚**回到 stock #219；之后再用新版运行 `--apply` 重新安装。或者删完 4 文件并 `sync` 后，用新版 `rollback_all.py` 回滚（新版 `ALL_NEW_FILES` 不再删除它们，所以必须预先删除），回到 #219 后再 `--apply`。
2. 若旧工具仍在手，直接用旧工具完成完整回滚（含 IR 删除）到干净 #219，再使用新版 `--apply`。
3. 最稳妥的“干净回滚再重装”：不回滚旧层，先手动删除上述 4 个文件并 `sync`，确认回滚校验可通过后回到 #219，再重装新版。

> 注意：`persist_device.py --apply` 的安全前置条件始终是 **p33 当前为 stock #219**。如果设备还在旧持久化 boot 上，直接跑新版 `--apply` 会在 precheck 被拒绝；请先按上面步骤回滚/恢复 #219。绝不要试图跳过 precheck 强刷。

`test_rollback_logic.py` 的 `test_legacy_ir_leftovers_require_cleanup_before_new_rollback` 在假目录树里演示了这一点：残留旧 IR 时 `PRE_INIT`/`PRE_VINTF_MANIFEST`/`PRE_PERMISSIONS` 均不匹配（`zz930-ir-service` 还会被静默留下）；删除 4 文件后再回滚，5 个目录列表与 `pre_lists` 完全恢复。新装设备不存在此问题。

## 7. 离线自测

```bash
python -m py_compile adb_session.py camhal_layer.py feature_xml_layer.py hostapd_layer.py persist_device.py rollback_all.py verify_persist.py robust_adb_reboot.py test_rollback_logic.py
python test_rollback_logic.py -v
```

当前测试结果（真机整理环境最新实测）：**32 tests, OK**（含 `hostapd_layer` 与 `feature_xml_layer` 离线测试）（Windows 与 WSL 均通过）。覆盖：基础清单共 38 个目标文件（25 个基础 drop-in + 6 个固定特殊文件 + 7 个 `.ko`），无重复、无任何 IR/consumerir 条目；模拟安装并回滚后 5 个目录列表与持久化的 `pre_lists` 完全一致，受保护文件与 `libwifi-hal.so`/`sim.rc` 恢复；旧版 IR 残留场景按预期失败、清理 4 文件后通过；相机层回滚顺序测试（证明不先回滚相机层时因 `gc5035.ko` 残留导致 `vendor/lib/modules-930` `rmdir` 非空失败；验证新顺序 manifest 回滚与已知 drop-in 回滚先于基础层回滚时 100% 还原列表；manifest 路径穿越拒绝）；以及 Recovery `p41` 执行函数（`rollback_from_p41_manifest` / `rollback_known_dropins`）的 mock `pd` 执行测试 5 项：无 manifest 单次读取后回退 `False`、有 manifest 时按挂载包装恢复/删除/归档、路径穿越在发出第二条写脚本前即抛错拦截、缺失 `P41_MOUNT_SESSION_OK` 挂载会话确认或 `CAM_KNOWN_DONE` 标记时 fail-closed 抛 `RuntimeError`、已知 drop-in 回滚尊重 `PRE_LIB64` 且不触碰基础层 `zz930hal-prep.sh`）。相机安装/回滚脚本本体另有真 `sh` 沙箱测试 `userspace/hal/camera/test_install_device_sandbox.py`（4 tests，Linux/WSL 下执行）。测试临时目录建在工具目录内并自动清除；未连接手机、未写设备。

SD 卡 `fstab.redroid` 回滚清理测试：

- `test_rollback_logic.py` 中的 `SdFstabRollbackTest`（模拟传输层，验证 eMMC 地址保护、用户修改/符号链接零写脚本保护、TOCTOU 复核、fail-closed 与在 `pd.rollback()` 前执行顺序）；
- `python3 test_sd_fstab_rollback_sandbox.py`（Linux/WSL 真 `/bin/sh` 沙箱对临时 `$R` 目录实际执行生成的 shell，覆盖 7 种真实文件场景；无 `sh` 的系统自动跳过）。
