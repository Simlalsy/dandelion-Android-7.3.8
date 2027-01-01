# Wi-Fi 熄屏 PNO 扫描与自动重连对齐报告

## 1. 问题现象

Redroid Android 13 + 7.3.8 内核下，Wi-Fi STA 在亮屏时连接正常；但熄屏后一旦链路断开（例如路由器踢线或驱动上报 `NETWORK_DISCONNECTION_EVENT local_gen=false reason=-1:UNSPECIFIED screenOn=false`），系统不会在后台重新扫描并自动回连，必须亮屏后才会重连。此前版本通过 `p2p_disabled=1` 绕过 wpa_supplicant AIDL P2P 接口分类问题，与 PNO 无关。

## 2. 根因定位（AOSP 13 Wi-Fi 主线段 + 实机 dumpsys）

1. `packages/modules/Wifi` `WifiConnectivityManager.startConnectivityScan()` 逻辑：
   - `mScreenOn == true` 时走 `startPeriodicScan()`；
   - `mScreenOn == false` 时仅在 `mWifiState == WIFI_STATE_DISCONNECTED && !mPnoScanStarted` 时调用 `startDisconnectedPnoScan()`；**不会回退普通单次扫描**。
2. `WificondScannerImpl.isHwPnoScanRequired(isConnectedPno)` 返回 `!isConnectedPno && mContext.getResources().getBoolean(R.bool.config_wifi_background_scan_support)`；资源位于 Wi-Fi APEX 资源包 `com.android.wifi.resources`（`/apex/com.android.wifi/priv-app/ServiceWifiResources@.../ServiceWifiResources.apk`）。
3. 该资源默认值为 `false`（`ServiceWifiResources/res/values/config.xml`），实机 `aapt2 dump resources` 确认 `bool/config_wifi_background_scan_support () false`。
4. 因而 `WifiScanningServiceImpl` 在 `CMD_START_PNO_SCAN` 时判定 `isHwPnoSupported()` 为假，直接返回 `reason: -3 description: not supported`。实机 `dumpsys wifi` 的 `WifiConnectivityManager` 本地日志复现了完整失败循环：
   - `20:00:31.354 startConnectivityScan: screenOn=false wifiState=disconnected scanImmediately=true`
   - `20:00:31.359 PnoScanListener onFailure: reason: -3 description: not supported`
   - `scheduleDelayedConnectivityScan` 每 2 秒重试一次，共 5 次，`20:00:41.403 Failed to successfully start PNO scan for 5 times` 后彻底停止，直到亮屏才恢复。
5. 内核与驱动本身并无缺失：
   - 7.3.8 `drivers/staging/mtk-connectivity/gen4m/include/config.h` 中 `CFG_SUPPORT_SCHED_SCAN = 1`，`os/linux/gl_init.c` 注册 `.sched_scan_start = mtk_cfg80211_sched_scan_start` / `.sched_scan_stop = mtk_cfg80211_sched_scan_stop`；
   - 实机 `iw phy0 info` 显示 `start_sched_scan`、`max # sched scan SSIDs: 10`、`max # match sets: 16`、`Device supports randomizing MAC-addr in sched scans`、`max # scan plans: 1`；
   - wificond `ScannerImpl::StartPnoScanDefault()` 通过 nl80211 `NL80211_CMD_START_SCHED_SCAN` 启动 PNO，并由 `OnSchedScanResultsReady` 上报结果。

## 3. 修复方案：官方 Vendor 静态 RRO

`ServiceWifiResources/res/values/overlayable.xml` 中 `WifiCustomization` 的 `<policy type="product|system|vendor">` 明确允许 `vendor` 分区 RRO 覆盖 `config_wifi_background_scan_support`。因此不修改任何系统 APK、框架或 supplicant 二进制，只新增一个极小的静态 RRO：

- 包名：`com.dandelion.wifi.pno.overlay`
- `<overlay android:targetPackage="com.android.wifi.resources" android:targetName="WifiCustomization" android:isStatic="true" />`
- 唯一资源：`<bool name="config_wifi_background_scan_support">true</bool>`
- 产物：`userspace/wifi-pno-overlay/files/zz930WifiPnoOverlay.apk`（8,538 字节，SHA-256 `e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2`，AOSP platform 证书 v3 签名，签名证书 SHA-256 `c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8`）
- 可复现构建：`userspace/wifi-pno-overlay/build_overlay.py`，使用 host `aapt2`（以实机拉取的 `framework-res.apk` 与 `ServiceWifiResources.apk` 作为 `-I` 资源表）+ AOSP `apksigner.jar` + `build/target/product/security/platform.pk8`/`platform.x509.pem`。
- 安装路径：`/vendor/overlay/zz930WifiPnoOverlay/zz930WifiPnoOverlay.apk`（`root:root 0644`，目录 `0755`）。

## 4. 真机持久与前后对比验证

### 4.1 静态 RRO 加载与开机联网

`userspace/wifi-pno-overlay/install_device.sh install` 后执行 `/vendor/bin/zz930-reboot-android` 优雅热重启（101.3 秒回到 `sys.boot_completed=1`，新 `boot_id=9516740f-f6a7-4518-b191-55aa217c8e94`）：

- `dumpsys overlay`：`com.dandelion.wifi.pno.overlay` `mState: STATE_ENABLED`，`isStatic=true`，`policy=vendor`；
- IDMAP 映射：`0x7f02004e -> 0x7f010000 (bool/config_wifi_background_scan_support -> bool/config_wifi_background_scan_support)`；
- 开机后 STA 自动连上 `TeraWrt`（`192.168.10.118`，`COMPLETED`）；
- 熄屏 `input keyevent 223` 后保持 `mWakefulness=Asleep` 连续 105 秒采样 7 次，`wlan0` 始终保持 `inet 192.168.10.118/24`、`Wifi is connected to "TeraWrt"`，`wificond` PID 352 不变，无 PNO 报错。

### 4.2 熄屏已断开 → PNO 找回 → 自动重连（端到端）

在熄屏 `mWakefulness=Asleep` 状态下，通过 wpa_supplicant 控制 socket 发送 `DISCONNECT`（`supp_ctrl`，`wpa_state=COMPLETED` 确认后发送，回包 `OK`），全程不亮屏：

| 时间 | 事件 |
| --- | --- |
| `20:27:27.166` | `handleScreenStateChanged: screenOn=false` |
| `20:27:30.612` | 断开后 `startConnectivityScan: screenOn=false wifiState=disconnected scanImmediately=true` |
| `20:27:31.488` | `PnoScanListener onResults: start network selection`（wificond 通过 gen4m nl80211 `START_SCHED_SCAN` 返回结果） |
| `20:27:31.505` | `PnoScanListener: WNS candidate-"TeraWrt"` |
| `20:27:31.800` | `startConnectivityScan: screenOn=false wifiState=connected`（**断开后 1.19 秒自动重连**） |
| `t+6s` | `mWakefulness=Asleep`、`inet 192.168.10.118/24`、`Wifi is connected to "TeraWrt"`；ConnectivityService 切换默认网络至 Wi-Fi `network{101}` |

对比修复前：熄屏断开后连续 5 次 `PnoScanListener onFailure: reason: -3 description: not supported`，直到亮屏才重连。

### 4.3 回归与安全

- `wificond` PID 全程不变（未崩溃），墓碑数量保持 100（无新增）；
- `p33` SHA `e8f3653a30202ef0498461512bc6d8ff6616849133803bbd1141bdd6f64f3cd5`、`p2` SHA `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551` 未变化（仅 `/vendor/overlay` 新文件；本记录为 feat738 内核时期，随后已升级 nl80211 noflag 兼容内核，当前 boot SHA `2a58190dd5db7f8c119a9a6af7759b0d29a20760a237a38ee37f5807b71e2b92`）；
- 测试结束已清理临时二进制 `supp_ctrl` 与 `/data/local/tmp/wpa_c_*`，手机保持 `Asleep`。

## 5. 持久化、回滚与已知非阻塞日志

- 安装/校验/回滚：`userspace/wifi-pno-overlay/install_device.sh` 支持 `install` / `verify` / `rollback`（零写入预检、精确 SHA 拒绝被修改/符号链接目标；`DAND_ROOT` 沙箱测试见 `test_install_wifi_pno_sandbox.py`）。
- 全局回滚：`tools/persist930/wifi_pno_layer.py` 已接入 `rollback_all.py` 的只读全局预检与 `pd.rollback()` 前清理，仅删除精确 SHA 匹配的 APK 并 `rmdir` 空目录，保留任何外来文件；单元测试见 `test_wifi_pno_layer.py`。
- 日志中仍有两条与本修复无关的既有非致命告警，不影响连接与 PNO：`wificond: Failed to get NL80211_ATTR_STA_INFO`（信号轮询）与 `SupplicantStaIfaceHalAidlImpl: ISupplicantStaIface.setBtCoexistenceMode failed with service specific exception (code 1)`（BT/Wi-Fi 共存模式设置）。
