# Wi-Fi SoftAP 热点与优雅热重启刷盘专项报告（脱敏版）

## 1. 目标与范围

在 Redroid 13（dandelion / MT6765，Linux `7.3.8-userxd+ #930`）上打通 **Wi-Fi SoftAP（热点）**，使用纯开源 AOSP 13 `hostapd`（`external/wpa_supplicant_8`，tag `android-13.0.0_r84`）+ AOSP 原生 `SoftApManager`/`HostapdHal`/`Tethering` 框架，不使用 MIUI 闭源 HAL、不修改 `system.img`。

**测试边界声明**：本机是唯一一台手机、测试 PC 无 Wi-Fi 无线网卡，因此**外接第二台 Wi-Fi 客户端连入热点未实测**。本报告记录的真机证据全部来自**跨热重启后的 Android 框架回调、Binder AIDL 服务状态、`hostapd` 日志与内核 `nl80211` 接口状态读回**。

## 2. 根因链与逐项破解

| 阶段现象 | 根因定位（源码与日志证据） | 最终修复 |
|---|---|---|
| `cmd wifi start-softap` 报 `No HIDL or AIDL service available for hostapd` | 框架 `HostapdHalAidlImp` 检查 `ServiceManager.isDeclared("android.hardware.wifi.hostapd.IHostapd/default")` 失败，当时 `/vendor/etc/vintf/manifest/` 未生效 | 持久安装带 `<version>1</version>` 的 AIDL VINTF XML 到 `/vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml` + `.rc` 后**热重启**（VINTF/init 在开机加载） |
| 第一次安装后热重启，发现 `.rc` 变成 **0 字节**、`.xml` **直接消失** | 自研热重启模块 `dandelion_normal_reboot` 直接调用 `kernel_restart(NULL)`，不含系统调用路径的 `sync()`，重启前 1 秒写入的文件只有 inode 进了日志而页缓存数据未落盘（早几分钟前写的 1.66 MB 二进制早已后台回写所以完好） | `dandelion_normal_reboot` 在 `reboot_notifier`（`SYS_RESTART`）加入导出符号 **`ksys_sync_helper()`**（内部调完整 `ksys_sync()`）并给 `/vendor/bin/zz930-reboot-android`、`zz930-reboot-recovery` 加 `sync`。热重启后实测 `.rc` 471B、`.xml` 208B 完整保留 |
| 修好 VINTF 后 `start-softap` 卡在 `AddSingleAccessPoint iface=wlan0` → `nl80211: Could not configure driver mode` | 未设 `ro.vendor.wifi.sap.interface` 时，AOSP `allocateApIfaceName()` 在 R1 `libwifi-hal` 不支持 `getSupportedIfaceName(AP)` 的情况下回退选到 `wlan0`；而 `wlan0` 正被 `wpa_supplicant` 用于 STA 连接，`hostapd` 尝试切模式失败 | 在 `zz930hal-prep.sh` 幂等设置 **`ro.vendor.wifi.sap.interface=ap0`**，框架直接选内核已有的专用 `type AP` 接口 `ap0` |
| 命令行手动在 `ap0` 跑 `hostapd` 报 `Could not open configuration file '/data/local/tmp/...'` | `/data/local/tmp` 目录为 `0771 shell:shell`，`hostapd` 以 `user wifi`（1010）运行无法进入该目录 | 命令行调试配置文件放 `/data/vendor/wifi/hostapd/`（`wifi:wifi` `0770`）；框架 AIDL 模式不读配置文件不受影响 |
| 热点 `stop-softap` 后 STA 迟迟不连回（`Supplicant state: DISCONNECTED`、每 2 秒 `PnoScanListener onFailure: reason: -3 description: not supported`） | AOSP `WifiConnectivityManager.startConnectivityScan` 在 `mScreenOn=false`（熄屏）且未连接时只走 PNO 离线扫描（`startDisconnectedPnoScan`），gen4m nl80211 驱动不支持 PNO 返回 `REASON_INVALID_REQUEST=-3`；日志 `WifiScanner: listener cannot be found` 只是重复 `stopScan` 未注册监听器的无害警告 | 保持 AOSP 原生代码不动：开启热点前 STA 正常自动联网；热点关闭后若未连接，**亮屏（`mScreenOn=true`）即走普通单次扫描在 ~6–21 秒内自动连回原 Wi-Fi、拿到 DHCP IP，随后熄屏仍保持 `COMPLETED` 与 IP 不断线** |

## 3. 持久部署文件与真机实测 SHA-256

| 手机路径 | 大小（字节） | SHA-256 |
|---|---:|---|
| `/vendor/bin/hw/hostapd` | 1,664,544 | `ce3cd3430c1e21529fc03b0c0d07342d632a211b79ce464db89e7be717e63b09` |
| `/vendor/etc/init/android.hardware.wifi.hostapd-service.rc` | 471 | `0293b96e31e1896827f05a600a42fa3f90360c425723a52a1655da939b0ad3fd` |
| `/vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml` | 208 | `e49dd87399a00da3ffb42377203d16734c5b5b462e3593b699e31e3ac6597188` |
| `/vendor/bin/zz930hal-prep.sh`（新增 `sap.interface=ap0` 设置） | 3,613 | `af3735ac401bce82760372ee4700488e22755c5284ec15f985d8bf2274ff7331` |
| `/vendor/lib/modules-930/dandelion_normal_reboot.ko`（含 `ksys_sync_helper`） | 337,880 | `81cf2a541e18c53e9053436121210da3e0e6f5c6d241bff4fdc62b13d0daf8da` |
| `/vendor/bin/zz930-reboot-android`（含 `sync`） | 280 | `6baf4e82230a77718877014f2ded83f2dbc293322ff74c5de42abe178db1bc48` |
| `/vendor/bin/zz930-reboot-recovery`（含 `sync`） | 283 | `8705e22a01eb8734ff531b9a0bf4b9eb4a735b8757705fc4048d525dfd5714c3` |

> `hostapd` 二进制（`hostapd v2.11-devel-Android13`）从纯上游 `external/wpa_supplicant_8` 源码用 `userspace/wifi/softap/build_hostapd.py` 编译，`.ko` 源码见 `tools/dandelion_normal_reboot/`（外部模块 `__FILE__` 内嵌路径不同会产生不同二进制 SHA，但代码与功能一致，vermagic 恒为 `7.3.8-userxd+ SMP preempt mod_unload aarch64`）。仓库内**不提交任何二进制或 `.ko` 文件**。

## 4. 跨热重启终验数据

1. 持久写入上述文件后执行 `/vendor/bin/zz930-reboot-android`（约 97 秒），确认 `/proc/sys/kernel/random/boot_id` 已变化且 `sys.boot_completed=1`（绝不只查旧 `boot_id` 下缓存值）：
   - 零手动 `setprop`：`getprop ro.vendor.wifi.sap.interface` 直接返回 `ap0`（`zz930hal-prep.sh` 在 `post-fs-data` 自动设置）；
   - 表内所有文件 SHA-256 完全一致；
   - 分区安全：`boot`（`mmcblk0p33`）SHA-256 为 `425950a2e71bc34f83178781e141ca1d543d6393d35fdc514cf3e2c856a3dad5`（exFAT 内核版本），`recovery`（`mmcblk0p2`）SHA-256 恒为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`；
   - 相机 provider、GNSS 服务均 `running`；Wi-Fi STA 自动连上原网络（`carrier=1`、`ip -4 addr` 有地址）。
2. 运行 `cmd wifi start-softap <TEST_SSID> wpa2 <随机临时密码> -b 2`：
   - 命令输出状态回调：`11` → `12` → **`13` `SAP is enabled successfully`**；
   - `onConnectedClientsOrInfoChanged, infos: {ap0=SoftApInfo{bandwidth=2, frequency=2437, wifiStandard=4, mApInstanceIdentifier=ap0, ...}}, clients: {ap0=[]}`；
   - `logcat` 关键行：
     - `SoftApManager[ap0]: startSoftAp: band 1 iface ap0`
     - `hostapd : ap0: AP-ENABLED`
     - `SoftApManager[ap0]: Soft AP is started`
     - `SoftApManager[ap0]: SoftAp is ready for use`
     - `Tethering: adding IpServer for: ap0`
   - 接口与内核 `iw` 读回：
     - `init.svc.hostapd=running`，`hostapd` 以 `user wifi` 运行，`pidof hostapd` 非空；
     - `/sys/class/net/ap0/flags` = `0x1003`（含 `IFF_UP`）、`operstate` = `up`；
     - `iw dev ap0 info` 返回 `type AP` 且 `ssid` 字段精确等于我们的临时测试 SSID（布尔比对 `iw_ssid_match=True`，测试 SSID 未落盘文档）；
     - `ip -4 addr show ap0` 检测到网关 IP（计数 = 1），`ip route` 含 `ap0` 路由（计数 = 1）。
3. 运行 `cmd wifi stop-softap`：
   - 输出 `Soft AP stopped successfully`；
   - 8 秒后 `pidof hostapd` 为空，热点完全关闭；
   - `cmd wifi list-networks | wc -l` 仍为 **5**（与测试前完全一致，证明临时热点配置**没有写进用户保存网络**）；
   - 临时调试文件（`iw` 等）全部删除（`/data/local/tmp/zz_*` 残留计数 = 0）。
4. STA 恢复验证：
   - 热点关闭后点亮屏幕（触发框架单次扫描而非 PNO），约 6 秒内即达到 `carrier=1`、`Supplicant state: COMPLETED` 且 `ip -4 addr show wlan0` 有 IPv4 地址；
   - 再 `KEYCODE_SLEEP` 熄屏并等待 8 秒复核：仍为 `CARRIER=1`、`INET=1`，`BRIGHT=0`、`mWakefulness=Asleep`、`stay_on_while_plugged_in=0`、`screen_off_timeout=60000`；
   - 全程 VCM 对焦 DAC = `0`，前后摄传感器均 `suspended`，相机与 GNSS 服务 `running`，最新墓碑保持为历史 `tombstone_41`（**零新增 native 崩溃**）。

## 5. 构建脚本与回滚闭环

- **构建脚本实测**：`userspace/wifi/softap/build_hostapd.py` 采用参数化参数（`--aosp-root`/`--aosp-out`/`--ndk-sysroot`/`--wifi-stage`），不绑定个人 `/mnt/...` 硬编码路径；直接解析上游 `Android.bp` 的 `hostapd_srcs`、`hostapd_cflags_defaults`、`hostapd_headers` 并叠加 `aidl/aidl.cpp`、`aidl/hostapd.cpp` 与 `-DANDROID_LIB_STUB`。脚本不在 Soong 里跑 `lunch`/`m`，不动 `previous_build_config.mk`，不触碰 `system.img`。 已在全新独立构建目录从零编译 141 个单元实测可复现：产物大小 1,664,544 字节，SHA-256 精确等于上表真机持久版的 `ce3cd343...`（逐字节一致）。
- **设备安装脚本**：`userspace/wifi/softap/install_device.sh`（支持 `install <hostapd>` 与 `rollback` 以及 `DAND_ROOT` 沙箱目录参数）配有 4 个 POSIX `sh` 沙箱测试（全新安装→重复幂等安装→回滚后文件集与原始字节完全还原、预存 `.rc` 恢复、无 manifest 拒绝回滚零改动、坏参数不半成品写入）。
- **全机回滚集成**：新增 `tools/persist930/hostapd_layer.py`，在 `rollback_all.py` 中于 `persist_device.rollback()` 之前调用。采用两阶段只读预检：只有 3 个目标文件都是普通文件且 SHA-256 与上表精确一致才删除；若有任何一个文件被用户修改、内容不同或为符号链接，**在写盘前立即抛错中止，绝不修改 `p41`**。防止 `bin_hw`、`init`、`vintf_manifest` 目录列表残留导致基础层 `pd.rollback()` 在半途因 `DIR_LISTS` 不一致报错退出。

## 6. 安全与隐私确认

- 未使用任何音频功能，LiveView 与测试均无 `RECORD_AUDIO` 授权（`RECORD_AUDIO: deny` 保持）；
- 未开启相机预览、未截图、未拍摄或拉取任何人像/环境图像；
- 测试中热点 SSID 和密码均为一次性随机生成，仅在内存与瞬时测试配置中存在并已全部清理，文档中不出现 SSID、BSSID 或 MAC 字面值。
