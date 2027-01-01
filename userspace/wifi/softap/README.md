# Wi-Fi SoftAP（热点）AOSP hostapd AIDL 包

让 Redroid 13（dandelion / MT6765，Linux 7.3.8 `gen4m` 驱动）通过 **Android 原生 `WifiService` → HIDL `IWifi` → VINTF → AIDL `hostapd` → nl80211** 链路开启和管理 Wi-Fi 热点。

本目录**不包含任何二进制或固件**：`hostapd` 从 AOSP 13（`external/wpa_supplicant_8`，tag `android-13.0.0_r84`）源码按本目录构建脚本交叉编译。

## 1. 为什么原生 Redroid 不能直接开热点

- 框架 `SoftApManager` 的 AP 协议栈由 `HostapdHal` 启动，**优先用 AIDL `HostapdHalAidlImp`**（`ServiceManager.isDeclared("android.hardware.wifi.hostapd.IHostapd/default")`），不回退 `wpa_supplicant`（`wpa_supplicant` 的 AIDL 接口里没有 AP 配置接口）。Redroid 原版 vendor 没有 `hostapd` 服务和 VINTF 声明。
- AOSP `WifiChip::allocateApIfaceName()` 选接口顺序：
  1. 只读属性 `ro.vendor.wifi.sap.interface`（若非空直接返回它）；
  2. `legacy_hal.getSupportedIfaceName(AP)`（R1 开源 `libwifi-hal` 不支持该方法，返回 `WIFI_ERROR_NOT_SUPPORTED`）；
  3. 回退到 `getWlanIfaceName(idx)`，即 **`wlan0`**——而 `wlan0` 正被 STA `wpa_supplicant` 占用，`hostapd` 在其上切 AP 模式会报 `nl80211: Could not configure driver mode` 失败。
- 本机驱动在启动时已注册专用 AP 接口 **`ap0`（`type AP`）**，配合 `ro.vendor.wifi.sap.interface=ap0` 即可让框架直接选 `ap0`。`WifiLegacyHal` 对 `WIFI_ERROR_NOT_SUPPORTED` 且 `if_nametoindex(ifname) != 0` 的已存在接口原生支持。

## 2. 四个已实测定位的关键坑

1. **VINTF AIDL 声明必须带 `<version>1</version>` 且落在运行时可见目录**：本包 `android.hardware.wifi.hostapd.xml` 与已验证的 `supplicant` XML 格式一致（`<hal format="aidl">` + `<version>1</version>` + `<fqname>IHostapd/default</fqname>`），安装到 `/vendor/etc/vintf/manifest/` 后重启生效（日志 `servicemanager: Found android.hardware.wifi.hostapd.IHostapd/default in device VINTF manifest`）。
2. **不能让 `hostapd` 读 `/data/local/tmp` 下的配置文件**：`/data/local/tmp` 权限是 `0771 shell:shell`，而 `hostapd` 以 `user wifi`（uid 1010）运行，进不去目录（报 `Could not open configuration file ... for reading` 秒退）。框架走 AIDL 模式时无需配置文件；调试命令行配置必须放 `/data/vendor/wifi/hostapd/` 下并 `chown wifi:wifi`。
3. **熄屏未连接态 AOSP 默认走 PNO 离线扫描，gen4m nl80211 不支持 PNO**：`WifiConnectivityManager.startConnectivityScan` 在 `mScreenOn=false` 且未连接时调用 `startDisconnectedPnoScan()`，返回 `-3`（`WifiScanner.REASON_INVALID_REQUEST`）每 2 秒重试（伴随 `stopScan` 打印非致命警告 `listener cannot be found`）。**亮屏（`mScreenOn=true`）时框架走普通单次扫描，数秒内自动连回原 Wi-Fi；一旦连上，熄屏后保持联网不断。** 实测未改动任何 `system.img`。
4. **热重启前必须刷盘**：自研热重启模块 `dandelion_normal_reboot` 直接调 `kernel_restart()`，不含系统调用路径里的 `sync`，会把重启前 1 秒刚 `mv` 的文件还原成 `0` 字节或丢失。已在模块 `reboot_notifier` 内加入 `ksys_sync_helper()` 并在包装脚本加 `sync`（见 [`tools/dandelion_normal_reboot/`](../../../tools/dandelion_normal_reboot/)）。

## 3. 构建 `hostapd`

前置：AOSP 13 源码树（含 `external/wpa_supplicant_8`）以及该树已编好的 `android.hardware.wifi.hostapd-V1-ndk.so`（vendor arm64 变体）与 AIDL 生成头文件；一个含 `crtbegin_dynamic.o`/`crtend_android.o` 的 NDK API 33 aarch64 sysroot 目录；一个 `wifi-stage` 库目录（含 `inventory.json` 及 `llndk`/`vndk`/`vendor/lib64` 共享库，格式与 `align-wifi` 交叉编译 stage 一致）。

```bash
python3 build_hostapd.py \
  --aosp-root /path/to/aosp \
  --aosp-out /path/to/aosp-out/aosp \
  --ndk-sysroot /path/to/ndk-sysroot/aarch64-linux-android/33 \
  --wifi-stage /path/to/wifi-stage \
  --work-dir /tmp/hostapd-work \
  --out /tmp/out/hostapd
```

脚本只读源码与 Soong 已生成产物，**不执行 `lunch`/`m`、不改动 Soong 构建配置、绝不触碰 `system.img`**。

实测可复现性：使用相同参数（相对工作目录 `cwd` 为 `aosp_root`，`--clang-dir` 默认 `clang-r450784d`）在全新独立工作目录从零编译 141 个编译单元，产出的二进制 SHA-256 为 **`ce3cd3430c1e21529fc03b0c0d07342d632a211b79ce464db89e7be717e63b09`**（1,664,544 字节），与真机持久部署并验证通过的 `hostapd` **逐字节完全相同**。产物约 1.66 MB，动态依赖仅 10 个共享库（`android.hardware.wifi.hostapd-V1-ndk.so`、`libbinder_ndk`、`libbase`、`libcrypto`、`libssl`、`libnl`、`liblog`、`libc++`、`libc`、`libm`，这些库在 `/system/apex/com.android.vndk.current/lib64` 均已存在）。

## 4. 安装与回滚

安装（在手机上以 root 运行）：

```bash
# 将编出的 hostapd 推入 /data/local/tmp（注意仅用来传给安装脚本复制到 /vendor）
sh install_device.sh install /data/local/tmp/hostapd
# 若手机上有 /vendor/bin/zz930-reboot-android：
/vendor/bin/zz930-reboot-android
```

`install_device.sh` 完成：
- 原子安装 `/vendor/bin/hw/hostapd`（`0755 root:root`）、`/vendor/etc/init/android.hardware.wifi.hostapd-service.rc`（`0644`）、`/vendor/etc/vintf/manifest/android.hardware.wifi.hostapd.xml`（`0644`）；
- 在 `zz930hal-prep.sh` 的 `PREP_START` 后幂等插入 `setprop ro.vendor.wifi.sap.interface ap0`（仅当属性未设置时设置，不覆盖已有值）；
- 首次安装把原始文件与 `manifest.tsv` 备份到持久私有目录 `/data/vendor/wifi_softap_backup`（`0700`），重复安装不覆盖原始备份。

单独回滚热点层（恢复安装前 `zz930hal-prep.sh` 精确字节与已存在文件、删除本次新建文件）：

```bash
sh install_device.sh rollback
```

若要做**回到原版 `#219` 的全机完整回滚**，直接运行 `tools/persist930/rollback_all.py` 即可：`rollback_all.py` 已集成 `tools/persist930/hostapd_layer.py`，会在基础层 `pd.rollback()` 之前自动删除匹配精确 SHA-256 的三个 `hostapd` drop-in 文件，确保 `bin_hw`/`init`/`vintf_manifest` 目录列表与 `pre_lists` 一致。若检测到文件被用户改过或符号链接，会在写盘前直接报错停止，绝不删用户文件或半途退出。

## 5. 使用与实测边界

开启热点（root 或 `shell` 通过 `cmd wifi`）：

```bash
cmd wifi start-softap <SSID> wpa2 <8到63位密码> -b 2
cmd wifi stop-softap
```

真机跨热重启验证过的行为（只测试启停与接口/框架状态，未外接第二台客户端）：
- `cmd wifi start-softap` 回调返回 `state: 13` `SAP is enabled successfully`；
- 日志依次出现 `SoftApManager[ap0]: startSoftAp: band 1 iface ap0` → `hostapd: ap0: AP-ENABLED` → `Soft AP is started` → `SoftAp is ready for use` → `Tethering: adding IpServer for: ap0`；
- `iw dev ap0 info` 从内核 nl80211 读回 `type AP` 和正确测试 SSID，接口 `IFF_UP`、`operstate=up`，自动配置 IPv4 网关与 `ap0` 路由（2.437 GHz 信道）；
- `cmd wifi stop-softap` 输出 `Soft AP stopped successfully`，`hostapd` 进程完全退出，`ap0` 归静；用户已保存 Wi-Fi 网络列表数量与内容不被修改。

已知边界与诚实说明：
- **第二台 Wi-Fi 终端接入未实测**（手头只有这一台手机且 PC 无 Wi-Fi 网卡）；已验证的是框架 + AIDL `hostapd` + nl80211 信标启动/密钥配置 + Tethering 网关配置与关闭全链路。
- 本机 `gen4m` 不支持 `NL80211_CMD_SET_WIPHY` 的 TX queue WMM 参数设置（日志 `res=-95` `EOPNOTSUPP`），`hostapd` 非致命忽略，不影响 `AP-ENABLED`。
- `SupportedChannelListIn24g[]` 在框架 `SoftApCapability` 日志里为空数组但热点照常按指定 `band`/信道启动（2.4GHz 实测正常）。
- 开启 Tethered 热点期间 STA 默认不并发联网（`SoftAp` 非并发互斥切换）；关闭热点后若屏幕熄灭未自动连回，点亮屏幕（`mScreenOn=true`）即可数秒内自动连回原网络（见上文 PNO 说明）。
