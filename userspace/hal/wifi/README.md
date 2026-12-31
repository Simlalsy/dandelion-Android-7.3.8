# Dandelion Wi-Fi OSS HAL 补丁与配置

红米 9A（dandelion，MT6765 gen4m）在 Linux 7.3.8 + Redroid 13 上的 Wi-Fi 开源用户态适配：复用开源 `libwifi-hal-dandelion`（上游 `android_device_rabbit_r1` 的 `connectivity/wifi_hal`）并加最小 dandelion 补丁；复用 AOSP 13 `libwifi_hal` 电源适配补丁；配置 AOSP 13 AIDL `wpa_supplicant`。本目录只含**文本补丁、干净配置和说明**，不含任何 `.so`/可执行文件/固件 blob/密钥/网络凭据。

## 文件

| 文件 | 作用对象 | 内容 |
| --- | --- | --- |
| `wmt-power.patch` | AOSP 13 `frameworks/opt/net/wifi/libwifi_hal/wifi_hal_common.cpp` | 只通过 `/dev/wmtWifi` 写单字节 `'1'`/`'0'` 控制 WMT 供电，不 `insmod`/`rmmod`；`is_wifi_driver_loaded()` 走缓存状态 |
| `dandelion-gen4m.patch` | 上游开源 R1 `connectivity/wifi_hal/info.cpp` | 接口表只保留 `wlan0`（去掉不存在的 `wlan1`）；`Info::init()` 增加 `mInterfaces.empty()` 检查 |
| `d9a-219-fw.patch` | 本地 vendor 加载脚本 `d9a-219-load.sh`（非本仓库提供） | 纯文本补丁：对用户本地已有的 `/vendor/firmware` WMT 固件校验 SHA-256 并设置 `firmware_class` path。**不含固件字节/blob/hex**；固件本身非开源、不随仓库提供 |
| `wpa_supplicant.rc` | `/vendor/etc/init/` | 生产版 init 服务（无 `-d` 调试参数），AOSP 13 AIDL `interface aidl android.hardware.wifi.supplicant.ISupplicant/default` |
| `wpa_supplicant.conf` | `/vendor/etc/wifi/wpa_supplicant.conf` | 真机验证的 9 行全局配置：8 行原配置 + `p2p_disabled=1`。无任何网络凭据块（无具体 SSID/密码/PSK） |
| `libwifi-hal-dandelion.xml` | `/vendor/etc/wifi/vendor_hals/` | HIDL Wi-Fi vendor HAL 选择文件：`/vendor/lib64/libwifi-hal-dandelion.so`，`primary=1` |
| `android.hardware.wifi.supplicant.xml` | `/vendor/etc/vintf/manifest/` | VINTF 声明 `android.hardware.wifi.supplicant` AIDL version 1，`ISupplicant/default` |

编译出的 `libwifi-hal-dandelion.so`、`libwifi-hal.so`、`wpa_supplicant` 二进制均不收录；它们由下面的开源上游 + AOSP 13 在本机构建。

## 1. `libwifi-hal-dandelion`：复用上游 `android_device_rabbit_r1`

Wi-Fi HAL 主体不是重造的轮子，而是上游开源设备树 **<https://github.com/haretic/android_device_rabbit_r1>** 中 `connectivity/wifi_hal` 的 gen4m 适配实现（6 个源文件：`eventloop.cpp`、`halstate.cpp`、`info.cpp`、`interface.cpp`、`nl80211.cpp`、`wifi_hal.cpp`，以及对应头文件和 `gen4m_vendor.h`、`log.h`）。它为 MT6765 gen4m 提供 `libhardware` 旧式 Wi-Fi HAL（`wifi_hal` 的 `init_wifi_vendor_hal_func_table` 入口），上层由 AOSP 13 的 `hardware/interfaces/wifi/1.6/default` HIDL legacy HAL 包装成 Android Wi-Fi 服务。

### 拉取上游并应用补丁

```bash
git clone https://github.com/haretic/android_device_rabbit_r1.git rabbit_r1
UP=rabbit_r1/connectivity/wifi_hal

mkdir -p work/wifi_hal_r1
cp "$UP"/{eventloop,halstate,info,interface,nl80211,wifi_hal}.cpp work/wifi_hal_r1/
cp "$UP"/{eventloop,halstate,info,interface,nl80211}.h "$UP"/{gen4m_vendor.h,log.h} work/wifi_hal_r1/

cd work/wifi_hal_r1
git apply --check /path/to/dandelion-gen4m.patch   # 先检查上下文，失败说明上游版本行号/内容已变化，需取对应提交
git apply /path/to/dandelion-gen4m.patch
cd -
```

`dandelion-gen4m.patch` 的两个 hunk（针对 `info.cpp`）：

1. `kInterfaceNames[] = {"wlan0", "wlan1"}` → `{"wlan0"}`。gen4m 只注册 `wlan0` 一个 STA 接口；每次 `wifi_initialize` 都会从 `/sys/class/net` 重建接口表，多列一个不存在的 `wlan1` 会污染接口列表。
2. `Info::init()` 的 `if (!mEventLoop.init())` → `if (mInterfaces.empty() || !mEventLoop.init())`。若 `wlan0` 尚未出现导致 `mInterfaces` 为空，HAL 初始化直接失败而不是以空接口集合继续启动，便于上层重试/诊断。

补丁只改这两处，不引入任何二进制、固件或凭据；上游其余逻辑与许可证保持原设备树仓库。补丁上下文来自项目使用的 R1 快照，若上游 HEAD 已改动 `info.cpp`，请用 `git log` 找对应提交或手工按上述语义合并。

### 构建 `libwifi-hal-dandelion.so`（供复现的要点）

在 AOSP 13 构建环境（Clang r450784d、VNDK 33 sysroot、AOSP `external/libnl/include`、`liblog`/`libbase`/`libcutils` 头）中，用 AOSP Clang 以 `--target=aarch64-linux-android33 -std=gnu++17 -fno-exceptions -fno-rtti -fPIC -O2 -fvisibility=hidden -D__ANDROID_VNDK__ -D__ANDROID_VENDOR__ -DANDROID_STRICT` 等编译上述 6 个 `.cpp`；共享链接时带版本脚本仅导出 `init_wifi_vendor_hal_func_table`（其余符号本地化），并链接 `libnl`、`liblog`、`libc++`、`libc`、`libm`、`libdl`，产物命名 `libwifi-hal-dandelion.so`，安装到 `/vendor/lib64/`。`libwifi-hal-dandelion.xml` 将其声明为 primary vendor HAL（路径 `/vendor/lib64/libwifi-hal-dandelion.so`）。该库是开源 R1 代码 + 一个文本补丁构建的结果，二进制不进仓库。

## 2. `wmt-power.patch`：WMT 供电只写 `/dev/wmtWifi` 单字节

作用对象是 AOSP 13 `frameworks/opt/net/wifi/libwifi_hal/wifi_hal_common.cpp`（不是 R1 仓库）。把该文件拷到临时目录后 `git apply --check wmt-power.patch && git apply wmt-power.patch`。补丁内容：

- `wifi_load_driver()`/`wifi_unload_driver()` 打开 `WIFI_DRIVER_STATE_CTRL_PARAM` 时由 `O_WRONLY` 改为 `O_WRONLY | O_NOFOLLOW | O_CLOEXEC`（拒绝符号链接、避免 fd 泄漏给子进程）。
- 写入长度由 `strlen(state) + 1` 改为 `strlen(state)`：不再附带结尾 NUL，向 `/dev/wmtWifi` **只写单字节** `"1"`（上电）或 `"0"`（下电）。WMT 的 `wmt_chrdev_wifi` 字符设备按单字节命令解析，多出的 NUL 会被判为非法命令。
- `is_wifi_driver_loaded()`：当仅定义了 `WIFI_DRIVER_STATE_CTRL_PARAM` 而未定义 `WIFI_DRIVER_MODULE_PATH` 时直接返回缓存的 `is_driver_loaded`，不再读取 `/proc/modules`，也就不会走模块加载路径。

项目构建该 vendor 控制库时的关键宏（来自当时的编译配置，供复现）：

```
-DWIFI_DRIVER_STATE_CTRL_PARAM="/dev/wmtWifi"
-DWIFI_DRIVER_STATE_ON="1"
-DWIFI_DRIVER_STATE_OFF="0"
-DWIFI_DRIVER_FW_PATH_PARAM="/sys/module/wlan/parameters/fwpath"
```

编译 AOSP 的 `wifi_hal_common.cpp`（应用补丁后）与同目录 `driver_tool.cpp`、`hal_tool.cpp`、`wifi_hal_fallback.cpp`，链接 `libbase`、`libcutils`（及常规 liblog/libc++/libc/libm/libdl），生成 `/vendor/lib64/libwifi-hal.so`。**整条供电控制路径只对 `/dev/wmtWifi` 写 `'1'`/`'0'`，绝不执行 `insmod`/`rmmod`**；WMT 驱动/固件由厂商内核侧负责加载，相关 `.ko` 与固件不属于开源仓库。

### `/dev/wmtWifi` 权限：必须是 `1010:1010`、`0660`

`wmt_chrdev_wifi` 创建的 `/dev/wmtWifi` 必须对 Wi-Fi 用户组可写：属主/属组 `1010:1010`（AID_WIFI），权限 `0660`（例如 ueventd 规则 `chown 1010 1010 /dev/wmtWifi`、`chmod 0660 /dev/wmtWifi`，或等价 vendor ueventd 条目）。Wi-Fi HAL 以 `wifi` 用户/组运行；若节点仍是 root 独占或模式不对，`libwifi-hal` 写供电命令失败，会重试约 **1.0 s** 后放弃并向上报 **`CMD_STA_START_FAILURE`**，表现为 Wi-Fi 无法打开。真机确认正确设置权限后即可正常上电并扫描/关联。

## 3. AOSP 13 `wpa_supplicant` + AIDL（gen4m）

`wpa_supplicant` 使用 **AOSP 13** `external/wpa_supplicant_8/wpa_supplicant` 的 AIDL 后端编译（不是旧 HIDL 版），链接 `android.hardware.wifi.supplicant-V1-ndk`、`libbinder_ndk`、`libbase`、`libutils`、`libcutils`、`libcrypto`、`libssl`、`libnl` 及 Wi-Fi keystore HIDL 辅助库（`libkeystore-engine-wifi-hidl`、`libkeystore-wifi-hidl`）。MTK 私有驱动命令通过上游设备树的 `wpa_supplicant_8_lib/driver_cmd_gen4m.c` 提供（`android_device_rabbit_r1` 的 `wpa_supplicant_8_lib/` 或其引用快照），一起编入 supplicant，使 `DRIVER` 类厂商命令能到达 gen4m 驱动。产物 `/vendor/bin/hw/wpa_supplicant` 为 ELF，不随仓库分发。

配置与清单：

- `wpa_supplicant.rc` 是生产版本：`/vendor/bin/hw/wpa_supplicant -O/data/vendor/wifi/wpa/sockets -g@android:wpa_wlan0`，带 `interface aidl android.hardware.wifi.supplicant.ISupplicant/default`、`disabled`、`oneshot`，**没有 `-d`**（调试时才有 `-d`，生产不启用以免刷日志和拖慢启动）。`android.hardware.wifi.supplicant.xml` 对应声明 AIDL V1 `ISupplicant/default`。
- `wpa_supplicant.rc` 的 `on post-fs-data` 会创建 `/data/vendor/wifi`、`/data/vendor/wifi/wpa`、`/data/vendor/wifi/wpa/sockets`（0770 wifi wifi），并给 `wpa_wlan0` 建 `dgram 660 wifi wifi` socket，`user wifi`、`group wifi inet keystore`、`capabilities NET_ADMIN NET_RAW`。

### `wpa_supplicant.conf`：9 行全局配置与 `p2p_disabled=1` 的原因

真机验证文件由 8 行通用配置 `update_config=1`、`eapol_version=1`、`ap_scan=1`、`fast_reauth=1`、`pmf=1`、`p2p_add_cli_chan=1`、`oce=1`、`sae_pwe=2`，再加 `p2p_disabled=1` 共 9 个参数组成（本仓库副本只额外加了 `#` 注释，没有其它设置；不含具体 `network={...}`、SSID、密码或 PSK，网络凭据由 Android Wi-Fi 框架在设备上运行时配置）。

**`p2p_disabled=1` 是修复 AIDL `addStaInterface` 返回 `code 1` 的关键，必须保留。** 原因：gen4m 只有 STA 接口，但 AOSP wpa_supplicant 初始化时若未禁用 P2P，会把第一个接口 `wlan0` 也登记成 P2P 管理接口（`wpa_s->global->p2p_init_wpa_s == wpa_s`）。AIDL supplicant 的 `isP2pIface()` 通过比较该指针判断接口是否属于 P2P，于是 `wlan0` 被误判为 P2P 接口并从 STA 列表中排除；框架调用 `addStaInterface("wlan0")` 时找不到可用 STA 接口，返回 `FAILURE_UNKNOWN`（错误码 1），上层 Wi-Fi 启动失败。禁用 P2P 后 `wlan0` 只作为纯 STA 接口注册，`addStaInterface` 成功返回。

### 安装位置（参考）

1. `/vendor/bin/hw/wpa_supplicant`（自编译，不在仓库）、`/vendor/etc/init/wpa_supplicant.rc`；
2. `/vendor/etc/wifi/wpa_supplicant.conf` 使用本目录带注释的 9 行配置；
3. `/vendor/etc/vintf/manifest/android.hardware.wifi.supplicant.xml`；
4. `/vendor/lib64/libwifi-hal-dandelion.so`、`/vendor/etc/wifi/vendor_hals/libwifi-hal-dandelion.xml`；`/vendor/lib64/libwifi-hal.so`（AOSP 13 `libwifi_hal` + `wmt-power.patch`）；
5. 确保 `/dev/wmtWifi` 为 `1010:1010` `0660`，并已加载厂商 `wmt_chrdev_wifi`、`wlan_drv_gen4m` 等驱动与固件（本地准备）。

## 4. `d9a-219-fw.patch`：本地固件校验脚本补丁（非固件本体）

已逐行审阅：该文件是一个 diff，只修改文本 shell 脚本 `d9a-219-load.sh`，新增 `check_fw()`/`prepare_wmt_fw()`：在加载 `wmt_drv` 模块前，对 `/vendor/firmware` 下已有的 `WMT_SOC.cfg`、`soc1_0_patch_mcu_1_1_hdr.bin`、`soc1_0_ram_mcu_1_1_hdr.bin`、`soc1_0_ram_bt_1_1_hdr.bin`、`soc1_0_ram_wifi_1_1_hdr.bin`、`WIFI_RAM_CODE_soc1_0_1_1.bin` 逐个做常规文件/非符号链接检查和 SHA-256 校验，并在 `/sys/module/firmware_class/parameters/path` 为空时设置为 `/vendor/firmware`（或确认已是该值）。它**不包含**任何固件镜像字节、十六进制 blob、密钥或凭据，只是校验和与路径配置，因此作为文本补丁收录。实际固件文件（MTK WMT/Wi-Fi 二进制）以及 `wlan_drv_gen4m.ko`、`wmt_chrdev_wifi.ko`、`wmt_drv.ko` 等厂商内核模块属于闭源/原厂材料，**本仓库不提供**，需使用者从自己合法持有的设备固件本地准备；本补丁不改变其所有权与许可。
