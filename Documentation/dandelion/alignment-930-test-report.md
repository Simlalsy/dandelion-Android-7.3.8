# 红米 9A（Dandelion / MT6765）内核 7.3.8 全功能对齐与 OSS 持久化测试报告

**报告日期**：2026-12-31（原稿 13:00 收尾；§9–§10 为当日 13:08–15:38 的续修与终验记录）
**目标设备**：Xiaomi Redmi 9A（codename `dandelion`，SoC MediaTek MT6765，Redroid 13 `redroid_arm64`）
**测试内核**：`7.3.8-userxd+` `#930`（最终持久版编译标识 `#930 SMP PREEMPT Thu Dec 31 04:55:02 CST 2026`）
**对齐基准**：原厂 4.19（`4.19.127` MIUI 固件配置）非音频功能 + 用户指定的 100% 开源（OSS）可复用方案

## 文档说明（随仓库 `candidate/dandelion-930` 分支整理的修订版）

本报告是 2026-12-31 红米 9A（`dandelion` / MT6765）真机测试的完整记录，随公开仓库 `Simlalsy/dandelion-Android-7.3.8` 的 `candidate/dandelion-930` 分支整理发布。原章节体系（§1–§10）、真机日志、寄存器读数、SHA-256 与性能数据保持原样；§10 末尾原有重复表述亦保留。本次只做隐私脱敏、硬件事实修订与本说明，修订点如下：

- **隐私脱敏**：周边设备名 → `<NEIGHBOR_DEVICE>`；Wi-Fi SSID → `<OPEN_AP>` / `<SAVED_AP>`（真实射频 BSSID 若出现统一记作 `<BSSID>` / `<BSSID_X>`，本报告正文未含真实 BSSID 字面值）；USB/ADB 与 Recovery 序列号 → `<DEVICE_SERIAL>`；Windows 用户目录 → `<USER_HOME>`。自设蓝牙本地地址 `22:67:65:00:00:43`、公开开源项目名与链接、内核版本、SHA-256 哈希与真实性能数据保留。报告中的 `F:\...` 等 PC 本地路径是当时测试机的证据溯源记录；公开仓库的源码/工具对应位置见 [分支总览](alignment-930-overview.md)。
- **红外（IR）结论修正——本机硬件不存在，相关实现已从发布分支移除**：早期测试曾在 PWM GPIO90（PWM0）上通过 `pwm-ir-tx` / LIRC 生成 `/dev/lirc0`，并临时部署 `IConsumerIr` HAL，`lirc` 写入返回正确字节数（`w=68`）。但那只是 SoC 引脚的电波形，**本机物理上没有红外发射器（没有 IR LED）**，不存在红外光输出。用户已明确确认：“这台设备没有红外，也没有指纹”。发布分支不包含红外 HAL 服务及其 `.rc` / VINTF、`android.hardware.consumerir.xml` feature 声明或 `pwm-ir-tx` 设备树节点，`LiveView` 已移除红外按钮与 `TRANSMIT_IR` 权限。因此 §1 原功能表与“红外发射已持久可用”的旧结论全部撤回：**红外不计入可用/已持久功能**，只在 §5.2 保留一段历史说明。
- **持久清单与历史快照**：发布分支 `tools/persist930/persist_device.py` 的清单已去掉 4 个旧 IR 实验文件（`zz930-ir.rc`、`zz930-ir-service`、`zz930-ir.xml`、`android.hardware.consumerir.xml`），发布分支清单为 51 个持久文件。报告保留的 48/48（12:19）、55/55（13:57、15:38）持久文件哈希实测是原测试现场快照的历史记录（55 个中包含上述 4 个文件）；§7.2 已按发布分支清单列出，§8.3、§9.4、§10.4D 中当时“在线/存在”的 IR 记录均明确标注为已移除的实验性历史，不代表发布分支现状。旧机器升级前的清理步骤见总览。
- **指纹（Goodix）结论补充——本机物理不存在，正式关闭**：SPI0 真机按 4.19 原厂 `gf_spi_tee.c` 协议复位并读芯片 ID 时 MISO 全部为 `0xFF`，无从机应答；4.19 DT 的 `goodix-fp` 是多 SKU 共用模板节点。用户亦明确确认本机没有指纹。因此指纹不属于待恢复项，发布分支不启用指纹 HAL/驱动，也不移植私有 TEE 指纹栈。
- **GNSS 状态边界**：框架层 `IGnss/default` AIDL HAL、原生 `LocationManager` 绑定与 `GnssStatus` 星况上报已持久打通；最佳会话 6 颗卫星同时 `state=0x40` 锁定、11 颗跟踪、`used=3` 回调，系统 KPI 772 条 CN0 报告。但室内 C/N0 20–28 dB-Hz 下未解出坐标（`last location=null`，坚持零假定位注入），不能宣称已实现可用的定位坐标 fix。PC 工具 `userspace/gnss/gnss_live_agps_feed.py` 预载 BKG 公开星历并做强星聚焦，坐标不打印不落盘；C++ 本地解算数学库 `zz930_gnss_local.hpp` 当时曾离线整理（后因离线真值测试未通过、为保持 `main` 只含已验证代码而未收录进发布仓库），**手机端独立接入尚未完成验证，不是已上线的独立定位**。§5.4、§8.4 是较早阶段的记录，最终状态以 §9.2、§10.3、§10.4 为准。
- **其他未变项**：Android Audio HAL / AudioService 仍未持久启用（仅做过已 100% 恢复原状的内核 ALSA 最小验证）；SCP 协处理器传感器栈等限制仍按 §6 如实保留（MicroSD 挂载与 exFAT 后续已补齐并真机验证，见下文标注与 [MicroSD/exFAT 专项报告](microsd-exfat-alignment.md)）。GPU DDK ABI、`boot` `p33` / `recovery` `p2` 哈希与红线声明不因本次文档整理而改变；本报告是测试证据，不是一键刷机教程，安全须知以仓库根 README 与本总览为准。
- **证据补录（不改动报告正文）**：正文 §5.1、§8.3 保留了 50ms→51ms、45ms→45ms 的振动回调实测；本地归档原始结果 `vib_v3_final_result.txt`（2026-12-31）另有 500ms 请求实测 `VIBHAL startPulse dur=500 mag=55704 ok=1` → `VIBHAL timerComplete elapsed=503ms cb=1`（3ms 误差），随后稳压器恢复 `disabled`；`dur=120` 请求为 `elapsed=120ms`。该记录与正文 §5.1 的三重防长震机制一致，特此补录供核对。

---

## 1. 执行摘要

围绕用户“复用上游/GitHub/本地 4.19 现有轮子，不重复造轮子，尽快对齐 4.19 功能并做持久化实机测试”的要求，本轮完成了以下核心工作并全部在手机真机上验证：

| 功能域 | 方案来源与实现路线 | 真机实测结果（持久 Android 下） | 持久化状态 |
| --- | --- | --- | --- |
| **Wi-Fi** | 64 位开源 `libwifi-hal`（`align-wifi` 补丁版）+ 本地 R1 `libwifi-hal-r1` 移植（`libwifi-hal-dandelion.so`）+ AOSP 13 `wpa_supplicant`（AIDL `ISupplicant/default`） | 设置 App 与 `cmd wifi` 可用，自动连接 `<SAVED_AP>` / `<OPEN_AP>`，扫描 8+ BSS，`ping` 网关 0% 丢包 | **已持久**（开机自启、自动连接） |
| **蓝牙（经典 + BLE 双模）** | AOSP `vendor_libs/linux` HIDL `bluetooth@1.1`（加固版 `btlinux`）替换模拟器 `.sim`；内核开启 `BT_LE`/`BT_RFCOMM`/`BT_BNEP` | 开机自动 `state: ON`（MAC `22:67:65:00:00:43`）；设置页搜到周边手机 `<NEIGHBOR_DEVICE>`；开关循环 0 崩溃 | **已持久**（开机自动 ON） |
| **相机（后摄 hi1337）** | 内核 `hi1337` + `seninf`（CSI1 端口修正）+ `camsv`（`XSIZE` 根因修复）+ **纯开源 `libcamera` simple pipeline + CPU `ipa_soft_simple` 软 ISP 3A** | 30 fps 连续预览；1280×960 / 2096×1560 JPEG 拍照成功；20 分钟 soak 3.58 万帧 `errors=0 recover=0`；**0 图像落盘** | **已持久**（`LiveView` 自启前台预览） |
| **手电筒 / 闪光灯** | libcamera HAL `set_torch_mode` 接 `/sys/class/leds/sy7803:torch/brightness`（GPIO150） | 系统 `CameraService` 报告 `Has a flash unit: true`，手电开关状态回调正常，亮灭实测精确 | **已持久** |
| **振动马达** | 自研精简 AIDL `IVibrator/default`（复用 AOSP 接口骨架）驱动内核 `regulator-haptic` `FF_RUMBLE` | 脉冲精度实测 50ms → 51ms 回调完成，自动断电，0 崩溃 | **已持久** |
| **充电与电量显示** | 内核 `bq256xx_charger`（`bq25601`）+ MT6357 电量计 `CHARGE_COUNTER` 补丁 | 系统电池服务显示 `Charging`（`status:2`）、`health:2`、非负库仑计数、电压与温度正常 | **已内建持久** |
| **GPS / GNSS** | `#930` 自带 `gps_drv.ko` + 精确提取的原厂固件 DSP 记录 + TCP 桥 + GPL 开源主机解算引擎 `opengps` | **GPS 芯片核首次启动成功**，固件 49 片全部 ACK；开源引擎驱动下输出 630+ 个 `FE29` 测量帧（0 CRC 错误） | 驱动**已持久**；定位受室内信号限制未出 fix（见 §6） |
| **正常重启不掉 Recovery** | 自研 `dandelion_normal_reboot.ko` 绕过子 PID 命名空间拦截，调 `kernel_restart()` 并写 PMIC RTC 正常重启标志 | `getprop ro.boot.bootreason = reboot`，优雅热重启约 95–98 秒直接回 Android | **已持久** |
| **GPU DDK（闭源 PowerVR）** | 严格保持内核 ABI 配置（`.config` 哈希与原基线完全一致） | `pvrsrvkm` + `pvr7_compat` 在 `#930` 上 `rc=0` 加载，图形显示正常 | **正常共存** |

**硬件不存在 / 已移除（不计入本分支可用功能清单）**：
- **红外发射（IR）——本机物理没有红外发射器（无 IR LED），已移除**：早期测试仅验证了 SoC PWM GPIO90 的 LIRC 引脚波形与临时 `IConsumerIr` HAL 写入（`w=68`），并不代表存在红外发射硬件；用户已明确确认本机没有红外。发布分支不包含红外 HAL、其 `.rc`/VINTF、`android.hardware.consumerir.xml` feature 声明或 `pwm-ir-tx` 设备树节点，`LiveView` 也已移除红外按钮与 `TRANSMIT_IR` 权限。详见 §5.2。
- **汇顶（Goodix）指纹——本机物理未贴装指纹模组，正式关闭**：SPI0 真机按 4.19 原厂 `gf_spi_tee.c` 协议复位并读芯片 ID 时 MISO 全为 `0xFF`（无从机应答），4.19 DT 的 `goodix-fp` 是多 SKU 共用模板节点；用户已明确确认本机没有指纹。详见 §6、§10.1、§10.4A。

**整机原始分区保护**：
- `recovery` 分区（`mmcblk0p2`）从始至终将 64 MiB SHA-256 保持在 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`，**从未写入过任何字节**。
- `boot` 分区（`mmcblk0p33`）当前写入持久 `#930` 相机修复版 `boot` 镜像（`trial930camxsz-ram-boot.img`），64 MiB 完整 SHA-256 为 `df53d8d9d1d78cd6036a6e7d44ec2efc9f80d0df23e71b48571c8c23703a70d1`（ramdisk、tail、cmdline 与原版 `#219` 逐字节一致）。原版 `#219` 镜像备份在电脑 `<WORK>/t211-swarm\day930\live930\pre930-original-219.img`（SHA `11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d`）。

---

## 2. 复用轮子原则与“零 MIUI 运行时二进制”红线

- 用户明确要求（m01194）：**尽量不要使用 MIUI 原厂 32 位包，使用 OSS 的包**。本机原厂 MIUI Android 11 vendor 是 **32 位**，与 Redroid 13 64 位系统无法混用闭源库。
- 因此最终方案**没有运行任何 MIUI 32 位用户态二进制**，只复用了以下三类合规轮子：
  1. **芯片固件非代码映像文件**（`.bin`/`.cfg` 固件）：Wi-Fi/BT CONSYS 固件 7 个文件沿用 `/vendor/firmware/`，GPS 固件记录从原厂 `libmnl.so` 静态提取 63,890B（含标签 `MT6765_DSP_0015_0148`）。
  2. **64 位原生开源用户态代码（GPL / Apache-2.0）**：
     - Wi-Fi：`align-wifi` 的 `libwifi-hal.so`（`wmt-power.patch` 只往 `/dev/wmtWifi` 写单字节 `'1'`/`'0'`，绝不 `insmod`/`rmmod`）、`haretic` R1 `wifi_hal` 适配 gen4m 的 `libwifi-hal-dandelion.so`、AOSP 13 官方 `wpa_supplicant`（带 `libwpa_aidl`）。
     - 蓝牙：AOSP `packages/modules/Bluetooth` `vendor_libs/linux` 的 HIDL `1.1` `btlinux` 服务（源码编译加固，见 §3.2）。
     - 相机：`libcamera`（LGPL/GPL 开源相机框架）的 `simple` pipeline、`ipa_soft_simple` 软件 ISP 3A（agc/awb/blc/ccm/lsc）以及开源 V4L2 Bayer MTISP 像素格式支持。
     - 振动：AOSP `hardware/interfaces` 标准接口定义 + 内核标准输入子系统 `FF_RUMBLE` ABI。
     - GNSS 主机解算：`opengps`（GPL-2.0+ 开源 Python 主机 PVT/星历解算引擎）+ `gps_drv.ko`（`#930` 内核源码树内驱动）。
  3. **4.19 原厂代码的离线静态研究（仅用于阅读寄存器常数和拓扑，绝不在手机运行）**：
     - 为定位相机物理 CSI 端口与 CAMSV 寄存器含义，在电脑/WSL 上把 4.19 官方包的 `vendor.img` 用纯离线 ext4/LP 工具解开，仅通过 `llvm-objdump` 反汇编和 `unicorn` CPU 指令模拟器在 PC 上执行 4.19 HAL 纯配置函数，提取它写寄存器的数值公式与物理端口映射。**没有任何 `.so` 被推入手机或被手机加载。**

---

## 3. Wi-Fi 与蓝牙持久化（全部根因与修复细节）

### 3.1 Wi-Fi：内核与开源 HAL 打通链路上的 3 个关键根因

1. **内核协议栈先行验证**：在更早一轮（第 7 轮纯命令行测试 `TAG=930android7`）中，6 个 WMT/Wi-Fi/BT `.ko` 全部加载成功，`iw dev wlan0 scan` 与关联开放 AP `<OPEN_AP>`（`wpa_state=COMPLETED`）、DHCP 获取 `172.21.x.x` 地址、ping 网关 0% 丢包、DNS 查询验证均已 25/25 段 `rc=0` 全绿，确认问题只在 Android 框架/HAL 接口层。
2. **`/dev/wmtWifi` 权限与 `wmt-power.patch` 重试规律**：`wmt-power.patch` 的射频开关函数打开 `/dev/wmtWifi` 写 `'1'`/`'0'`，遇到 `EACCES` 会重试 5 次 × 200ms = **精确 1.025 秒**。早期失败日志里 `CMD_WIFI_TOGGLED` 到 `STA_START_FAILURE` 正好相差 1.025s——根因是节点权限为 `crw------- root root`，`wifi` 用户（uid 1010）无法写入。修复：在 `zz930hal-prep.sh` 中 `chown 1010:1010 /dev/wmtWifi` + `chmod 0660`，并给 `zz930halprep` 保留完整 root capabilities。
3. **`wpa_supplicant` `addStaInterface` 返回 `(code 1)` 的隐蔽根因**：
   - 现象：框架 `IWifi` 启动成功、`nl80211` 初始化成功、日志打印 `wlan0: Added interface wlan0`，但 AIDL `ISupplicantStaIface.addIface` 返回 `SupplicantStatusCode.FAILURE_UNKNOWN (1)`。
   - 源码追踪：AOSP `wpa_supplicant` AIDL 管理器（`aidl_manager.cpp`）用 `isP2pIface(wpa_s)` 判断接口放入 STA 表还是 P2P 表；`isP2pIface` 检查 `wpa_s->global->p2p_init_wpa_s == wpa_s`。而 `wpas_p2p_init`（`p2p_supplicant.c:4979`）会把**第一个初始化 P2P 的接口**赋给 `p2p_init_wpa_s`——`wlan0` 被当成了 P2P 控制接口塞进 P2P 表，导致按 STA 查询返回 `FAILURE_UNKNOWN`！
   - 修复：在 `wpa_supplicant.conf` 模板中加入 `p2p_disabled=1`（`wpas_p2p_init` 遇到 `p2p_disabled` 立即返回，`p2p_init_wpa_s` 保持 `NULL`），下一行立刻 `addStaInterface` 成功并连上 AP。
   - 另：Wi-Fi HAL 目录 `/vendor/etc/wifi/vendor_hals` 曾因 Recovery 挂载脚本 `umask 077` 变成 `0700` 权限导致 `user wifi` 无法读取 XML；已强制统一 `chmod 0755` 并在脚本内做 `stat` 等于 `755` 硬断言。

### 3.2 蓝牙：模拟器替换为真硬件 `btlinux` 的 3 个关键根因

内核侧在 `#930` 开启了 `CONFIG_BT_LE`、`CONFIG_BT_RFCOMM`、`CONFIG_BT_BNEP`（当前配置 `BT_HIDP`/`BT_BREDR` 也已开启），蓝牙固件/地址预设通过 `zz930hal-prep.sh` 执行 `/vendor/bin/zz930-bt-mgmt-set-addr 22:67:65:00:00:43 0` 并轮询 `zz930-bt-mgmt-ctl-vis --status` 直到控制器地址写入完成且处于稳定未上电（`powered=0`）状态，供上层 `btlinux` 接管。

1. **重启后蓝牙读不到地址文件（`errno = -13` EACCES）**：与 Wi-Fi 同源——Recovery 下 `umask 077` 让新建的 `/vendor/etc/bluetooth` 目录权限变成 `0700`，而 `btlinux` 以 `user bluetooth` 运行。将新建目录统一 `0755` 后，`openController` 打开用户通道仅耗时 **75ms–1.3s**，立即成功。
2. **第二次开关蓝牙 4.58 秒假上电周期导致 Fluoride 3 秒超时崩溃**：
   - 现象：第一次 `enable` 正常（1.29s 就绪），关闭后再开时在 ~3s 触发 `Can't start stack, last instance: starting Btaa Module` SIGABRT，或在 `TURNING_OFF` 触发 HIDL `return_status` 断言失败。
   - 根因：第一次关闭蓝牙后内核 `hdev->bdaddr` 恢复为芯片 ROM 默认地址，而 `public_addr` 仍保存在内核中（`missing_options` bit1 已清零）。我们的 `bt_data.cpp` 判定 `needSet` 为真而发 `SET_PUBLIC_ADDRESS`，但内核发现地址未变化（`changed == false`）**不会排队 power_on**；原 Phase 3 傻等 4.58s 等自动上电超时，超过 Fluoride 启动预算约 3s。
   - 修复：当 `!(missing & kAddressMissing)` 时只调一次 `readInfoRetry` 后直接进用户通道打开（日志 `open fast phase3 done`），重开耗时从 **4.58s 降到 1.27s**。
3. **关闭/重启竞态与日志 fd 泄漏加固**：
   - `bt-hal-build` 原 `service.cc` 是单线程 RPC 池（`configureRpcThreadpool(1, true)`），关闭阻塞时其他命令排队导致状态竞争；改为 `configureRpcThreadpool(4, true)`，并在 `btlinux_data.inc` 增加全局互斥锁 `btIoMutex()` 保护文件描述符读写与关闭，保证关闭后 fd 归零（`-fd_delta=0`）。
   - 不使用会打开常驻 logd socket 的 `ALOGE`，改为 `snprintf` + `write(2, ...)`（直接写 stderr，零新增 fd），配合 `.rc` 的 `stdio_to_kmsg` 输出诊断到 `dmesg`。
   - 最终验证：开关循环通过、`Bluetooth crashed 0 times`、tombstone 增量 0、PC 端 ASan/UBSan 33 场景和 QEMU 真 Redroid linker 测试全过。

---

## 4. 相机 hi1337：从“只能探到地址、完全无帧”到 30fps 预览与 JPEG 拍照

相机是本轮攻克链条最长的一项，先后解决了**物理端口错位 → DMA/IOMMU 安全 → 帧几何参数写错 → 用户态库三个独立崩溃 → 3A 增益模型 → 手电筒接入**六个层面。

### 4.1 物理链路定案：主摄在 CSI1 → SENINF3，不在 CSI0

- 起初 `#930` DT 把 `hi1337` 挂在 `seninf` `port@0`（对应 `csi0` PHY `0x11c10000` 和 `seninf1` `0x1a040000`）。开流时 `SENINF` 实时 `CSI2_LNRC_FSM=0x1`、`CSI2_LNRD_FSM=0x01010101`——**时钟和数据 lane 全部停在 LP11 空闲电平**，物理上没有一根线翻转。
- 在 PC 上用 `unicorn` 模拟执行 4.19 `libcameracustom.so` 的 `getMipiSensorPort(0)` 得到返回值 **`1`**，再代入 `getCSIpara` 的 `tbb` 跳转表得到 `out1=2, out2=2`：即模拟 PHY 为 **`csi1`（`0x11c12000`）**、数字 SENINF 为 **`seninf3`（`0x1a042000`）**——7.3.8 驱动拓扑中对应 **`CSI_PORT_1` / `port@1`**！
- 修改扁平数值 DT `mt6765-redmi-dandelion.dts`：新增 `mipi-csi1@11c12000`（`compatible = "mediatek,mt6765-csi-rx"`、`num-lanes=<4>`、`#phy-cells=<1>`、参考时钟 `clock-lanes=<2>`、`data-lanes=<1 3 0 4>` 由原厂 pinctrl 和 4.19 `mipi_lane_num=4` 交叉核对），把 `i3cam_seninf_ep` 移到 `port@1` 并更新 `phys`/`phy-names`。因 `port@1` 成为唯一带 endpoint 的输入口，`seninf_init_state` 自动产生 `{sink_pad=1 → source_pad=4 (mux0)}` 路由。
- 执行 `python3 -IB scripts/dandelion/sync_fdt.py` 更新内嵌 FDT 头文件 `drivers/misc/bringup_fdt_blob.h` 后重新编译 `Image`（`.config` SHA 始终为 `b982a03b...` 未变）。
- 结果：`mux0` 的 `MUX_DEBUG_2` 寄存器直接测出 `0x08380618`（宽 **2104** × 高 **1560** 像素），`CSI2_LNRD_FSM=0x10101010`（4 条数据线全部高速接收），CAMSV `TG_FRMSIZE_ST=0x08380619`——传感器数据已完整到达 CAMSV！

### 4.2 DMA 安全性（M4U IOMMU）证明

- `#930` 驱动 `mtk_camsv_mt6765.c` 内建安全检查 `mt6765_camsv_dma_check`：只有在设备已启用 DMA IOMMU 时才允许开流，否则返回 `-ENODEV`。
- 加入并验证了 DT 白名单 `mediatek,mt6765-iommu-ports = <0x6c>`（`M4U_PORT_CAM_SOC0`），配合 LARB3 端口 `F_MMU_EN=1` 和有效 `TTBR=0x44004000`。
- 内核零像素测试工具（`cam_stream_count`，机器码反汇编证明不含 `SYS_read(63)` 与 video `SYS_mmap(222)` 系统调用）做了 `poll`/`DQBUF` 元数据计数与 IOMMU fault 计数测试：证明 CAMSV DMA 通过 M4U 写物理内存时地址翻译正常、不会写飞内存。

### 4.3 CAMSV 帧完成根因：`IMGO_XSIZE` 写成了“字节数”而非“像素数”

- 打通上游数据后，CAMSV 每帧报 `IMGO_ERR`（`INT_STATUS=0x00010000`），`FBC_IMGO_CUR_ADDR` 不前进，驱动 `recover` 重启 3 次后停流。一度拿到偶发单帧 `dq=1` 但每秒帧数极慢，且 I2C 波形与电源电压全部核对正常。
- 决定性突破来自对 4.19 `libimageio_plat_drv.so` `DMAO_CAMSV_B::config` 的 `unicorn` 精确模拟（其中 `vptr+0xc` 分支强制为 2 进入主寄存器段，模拟 `SW_CTL` 复位完成位，避免死循环）：
  - 4.19 写 `0x230`（`IMGO_XSIZE`）的值是 **`[this+0x34] - 1`**，扰动实验填 `[this+0x34] = 2104` 得到写入值 **`2103`**——即 **`像素宽 - 1`**！
  - 而 7.3.8 `mtk_camsv_mt6765.c` 原代码写的是 **`l_xsize = bpl - 1U`**，对 `MBgA`（10bit 打包，每像素 1.25 字节）宽度 2104 像素算出 `bytesperline = 2630` 字节，于是把 **`2629`** 写进了 `IMGO_XSIZE`——行尺寸大了 25%，DMA 计数器与行同步完全错乱！
- 正式修复：`mtk_camsv_mt6765.c` 将 `l_xsize` 改为 `(w * fmtinfo->w_factor) - 1U`（`2104 - 1 = 2103`），移除全部临时实验参数（`lab0..lab11` 已清出源码，驱动恢复纯原生中断与 recover 逻辑）。
- **纯驱动生产模式实测（无任何旁路补丁）**：5 秒开流窗口 `TRY_RES ... rw=2104 rh=1560 dq=151 good=151`，`stats` 显示 `irqs=302 sof=151 hw_done=151 done=151 errors=0 recover=0`——精确 **30.2 fps** 满帧连续输出！

### 4.4 用户态 libcamera HAL 的 4 处关键修复与 3A 适配

相机库全部来自本地 `<WORK>/t211-swarm\camera-align\libcamera-src` 增量编译（命令 `wsl -d AOSP13-Build -u root -e bash .../libcamera-work/build_libcamera.sh core|ipa|hal`），不改 `system.img`、不换 VNDK：

1. **`camera_device.cpp` fd 双重关闭**：`buf.fd(i)` 返回原始 fd 时用 `SharedFD fd{ rawFd }` 包装会误触发直接关闭未 dup 的原 fd（内核 buffer fd 被提前关掉导致后续 mapping 失效），改为正确的 dup 持有语义。
2. **`debayer_cpu.cpp` 错误路径卡死防护**：CPU 解拜耳 `mmap` 失败分支原代码不通知 pipeline，导致 buffer 状态机断言；补齐 `outputBufferReady`/`inputBufferReady` 通知。
3. **拍照 `PostProcessorJpeg` 断言 SIGABRT（`numPlanes()==1`）**：
   - 现象：预览一切正常，一点拍 JPEG 相机 provider 立即崩溃，栈为 `default post_processor_jpeg.cpp:116 assertion "destination->numPlanes() == 1" failed`。
   - 根因：`camera_stream.cpp` 构造目标 `CameraBuffer` 时用了 `configuration().pixelFormat`（对后处理流这是源流 NV12，2 个 plane），而不是客户端流实际格式 `camera3Stream_->format`（JPEG 在 libcamera 映射为单平面 `MJPEG`）。
   - 修复：`Type::Internal` / `Type::Mapped` 使用 `toPixelFormat(camera3Stream_->format)` 生成 `dstFormat`（文件 `libcamera-src/src/android/camera_stream.cpp:185-190`）。修后 JPEG 编码稳定成功。
4. **增益换算匹配 hi1337 寄存器**：
   - 4.19 `hynix_hi1337_i` `set_gain` 是线性刻度：`reg_gain = gain / 4 - 16`（BASEGAIN=64），即寄存器值 `64` 代表 1x、`1024` 代表 16x，步长 `4`（不是注释误抄的 `M + N/16` 指数模型）。
   - 在 `libcamera-src/src/ipa/libipa/camera_sensor_helper.cpp` 注册 `CameraSensorHelperHi1337`（工厂名 `"hi1337"`），线性映射并限制在 `[64, 1024]`。部署后 logcat 确认 `IPASoft: Exposure 7-3315, gain 1-16`。
5. **CPU 软 ISP 线程数省电调优**：`configuration.yaml` 中 `software_isp` 使用 `mode: cpu`（绕开 Redroid 容器内闭源 vendor EGL 依赖），`threads` 从 `8` 调为 `4`：1280×960 仍满 `30 fps`，provider CPU 占用降到 `169%`，SoC 温区温度从 ~61–63°C 降到 **57.7°C**，电池温度稳定在 **30.9–31.7°C**。
6. **手电筒接入 CameraService**：`camera3_hal.cpp` 实现 `hal_set_torch_mode`（写 `sy7803:torch/brightness` 并通过 `torch_mode_status_change` 回调通知 `AVAILABLE_ON/OFF`），`camera_capabilities.cpp` 报告 `flash.info.available = TRUE`。验证 `CameraService` 显示 `Has a flash unit: true` 且开/关状态同步正确。
7. **当前部署的相机库精确 SHA（与手机现场一致）**：
   - `/vendor/lib64/libcamera.so`：`53f700e604645f93a9503858770754e2fd546a64f6bab0fd3edb01a6359c9117`
   - `/vendor/lib64/hw/camera.redroid.so`：`2a34be949654930b6419b7f9b9966c656b26be69da87ba93de7b72770e9d10cc`
   - `/vendor/lib64/libcamera/ipa/ipa_soft_simple.so`：`3276375aab8159fdd244ee8889c229bf9cfdf13363835e1690b88945d7188805`

### 4.5 `LiveView` 应用、长稳 soak 与隐私保护

- 手机自带 `com.android.camera2` 硬编码把 `RECORD_AUDIO`（麦克风）作为必需权限，拒绝授权就弹窗退出。为严守用户授权边界，自写了 **`LiveView`（`com.dandelion.liveview`）**：
  - **绝不声明 `RECORD_AUDIO`**：实测 `pm dump` 无 `RECORD_AUDIO` 授权记录，`appops get ... RECORD_AUDIO` 为 `deny`（自启脚本还会主动加固 `appops set RECORD_AUDIO deny`）。发布分支的 `LiveView` 只保留 `CAMERA`、`VIBRATE` 以及后续 GNSS 实测所需的定位权限（`ACCESS_FINE_LOCATION`/`ACCESS_COARSE_LOCATION`）；早期实验版本里的红外按钮与 `TRANSMIT_IR` 权限已随 IR 硬件不存在结论一并移除（见 §5.2）。
  - 界面底部 4 个功能按钮全部通过真实 `input tap` 坐标点击验证：**拍照、手电筒、振动、切分辨率**（1280×960 ↔ 2096×1560 原生分辨率）。早期实验版本曾有第 5 个“红外发射”按钮，确认本机无红外硬件后已在发布分支移除。开手电筒时自动暂停预览避免互斥冲突，关闭手电自动恢复预览。
  - 快门处理 `handleJpegImage()` 只在内存数组中检查 `FFD8`/`FFD9` JPEG 起止魔数并用 `BitmapFactory` `inJustDecodeBounds=true` 读取宽高，**从不写文件、从不截屏**。实测 logcat：`SHUTTER_JPEG_OK n=1 bytes=232577 valid=true dims=1280x960 savedToDisk=0`，且 `/sdcard/DCIM` 始终为空（0 个文件）。
  - 开机权限准备（2026-12-31 功耗治理后现行行为）：`/vendor/etc/init/zz930-liveview.rc` 在 `sys.boot_completed=1` 运行 `/vendor/bin/zz930-liveview-start.sh`，仅授予 `CAMERA`/定位权限、设置 `RECORD_AUDIO` 为 `deny` 并设正常息屏策略（`stay_on_while_plugged_in=0`、60 秒超时），**不再点亮屏幕或自动拉起 `LiveView` 预览**。手动打开 `LiveView` 后约 2 秒内进入 30fps 预览。
  - > 历史记录说明：下文早期章节提到的“`LiveView` 开机自启前台预览、插电屏幕常亮”是 2026-12-31 功耗治理前的历史测试现场行为（当时脚本把 `stay_on_while_plugged_in` 设为 `7`、`screen_off_timeout` 设为 30 分钟并自动 `am start` 相机预览，导致开机即空跑相机软 ISP 与背光耗电）；现行持久脚本已取消该行为，详见 [功耗与充电对齐报告](power-charging-4p19-alignment.md)。
- **分辨率切换与原生全分辨率 JPEG 实测**：`LiveView` 支持 `1280×960` 与原生裁剪 `2096×1560` 双向切换。在最终恢复的持久系统上实测：切到 `2096×1560` 后连拍两张 JPEG 均有效（`bytes=573997` 和 `bytes=572460`，`valid=true dims=2096x1560 savedToDisk=0`），此时预览约 **24fps**（`hi1337` 在 7.3.8 驱动中固定一个时序模式 `2104×1560`、VTS=3322 ≈ 30.1fps，全分辨率下预览帧率略降来自 CPU 软 ISP 4 线程解拜耳吞吐开销）；切回 `1280×960` 立即恢复 **`30fps`** 预览。当时累计硬件统计 `sof=18329, hw_done=18326, done=18179, errors=0, recover=0`。
- **最终恢复持久态 10 分钟 soak（12:28:10–12:38:17，闭环重装完成后立即验证）**：10.11 分钟内 `SOF` 净增 **18,014 帧**（平均 **29.69 fps**），11 个采样点 `LiveView` 前台状态全部是 `live_fps_30_shots_0_w_1280_h_960`；`errors=0`、`recover=0`；相机 provider PID 始终为 `187` 不变；墓碑数始终为 `100`（0 新增）；SoC 温度 **55.6–60.3°C**、电池温度 **30.5–31.0°C**；每分钟 Wi-Fi 网关 ping 均 0% 丢包，蓝牙始终 `state: ON`。（脚本 `camera-align/run_final_10min_soak.py`，结果 `final_10min_soak_result.json`。）
- **20 分钟全绿 soak**（11:00:16–11:20:24，脚本 `camera-align/run_soak_20min.py`，日志 `soak_20min_log.txt` / `soak_20min_result.json`）：
  - 连续 **20.12 分钟**，20/20 个采样分钟相机 provider PID 始终为 `191`（从未重启），墓碑计数始终未增。
  - `sof` 累计增加 **35,808** 帧（平均 **~29.7 fps** 持续不断流），`errors=0`、`recover=0` 全程为 0；期间完成 4 轮 `1280×960 ↔ 2096×1560` 分辨率切换往返全部成功。
  - 内存快门验证 **38/38 次全部成功**（logcat 环形缓冲滚动覆盖旧日志一度只显示最近 18 条，UI `content-desc` 内存计数证实累计 38 次无失败）。
  - 温度：SoC 57.5–61.3°C，电池 31.0–31.7°C；Wi-Fi 网关每分钟 ping 全部 0% 丢包。

---

## 5. 振动、充电、传感器与其他外设详情（附：已移除的红外历史说明）

### 5.1 振动马达（`regulator-haptic` → AIDL `IVibrator/default`）

- 内核驱动 `regulator-haptic` 在 `event3` 提供 `FF_RUMBLE` 力反馈接口（不是老式 `/sys/class/timed_output/vibrator`）。AOSP 自带的 AIDL default 和旧 `vibrator.c` 都不认这个驱动，所以写了一个精简开源 AIDL 服务 `zz930-vibrator-service`（接口 `android.hardware.vibrator` v2，能力声明 `ON_CALLBACK | PERFORM_CALLBACK | AMPLITUDE_CONTROL`），直接通过 `EVIOCSFF` + `EV_FF` 下发 `FF_RUMBLE` 波形到 `/dev/input/event*`（按名字含 `haptic`/`vibr` 自动定位）。
- **防长震三重保险**：内核 `replay.length` 到时自停 + 服务内部定时器 `condition_variable` 超时强制 `stopLocked()` + 进程退出时内核自动关闭 fd 断电。
- 实测 `dur=50ms` 脉冲 kmsg 输出 `VIBHAL startPulse dur=50 mag=55704 ok=1` → `VIBHAL timerComplete elapsed=51ms cb=1`，测试后振动电源 regulator 为 `disabled`，进程 PID 不变、0 崩溃。

### 5.2 红外发射（硬件不存在，已移除；仅保留 PWM GPIO 波形历史记录）

- **最终事实**：用户于 2026-12-31 明确确认——**“这台设备没有红外，也没有指纹”**。本机物理上没有红外发射器（没有 IR LED），红外不属于本机已恢复或可用的功能，发布分支已将其移除。
- **为什么早期会看到 `/dev/lirc0` 和“发射成功”日志**：早期测试轮次曾在设备树中启用 `pwm0` 并添加 `/pwm-ir-tx` 节点（GPIO90，PWM0 ch0，pinmux `<0x5a02>`），启用 `IR_PWM_TX`/`RC_CORE`/`LIRC` 后生成 `/dev/lirc0`，并部署过临时 `zz930-ir-service`（AIDL `IConsumerIr/default`，适配 LIRC 原生 `LIRC_MODE_PULSE` 微秒脉冲/间隔序列）、VINTF `zz930-ir.xml` 与 feature XML `android.hardware.consumerir.xml`。框架 `ConsumerIrManager` 调用时，`pm list features` 确曾包含 `android.hardware.consumerir`，`dmesg` 也确实出现过 `IRHAL lirc write freq=38000 ... bytes=68 w=68 errno=0`（38kHz/56kHz，`w=68` 全量写入，0 错误）。但 `pwm-ir-tx`/LIRC 只证明 **SoC 的 PWM 引脚能按载波时序翻转电信号，Linux LIRC 与临时 HAL 的写入计数/协议正确**；GPIO 引脚波形本身不会产生红外光，没有 IR LED 就没有可发射的红外信号。因此这些记录只能作为“PWM GPIO90 波形与 HAL 协议验证”的历史证据，**不能作为红外发射功能可用的证据**。
- **发布分支已移除的内容**：`candidate/dandelion-930` 不包含 `zz930-ir-service`、`zz930-ir.rc`、`zz930-ir.xml`、`android.hardware.consumerir.xml` 四个实验文件，不声明 `android.hardware.consumerir` feature，设备树不保留 `pwm-ir-tx` 节点；`LiveView` 已移除红外按钮与 `TRANSMIT_IR` 权限；`tools/persist930/persist_device.py` 的持久清单也已去掉上述 4 个文件。由此原测试现场的 55 个持久文件快照（含 4 个旧 IR 文件）对应发布分支的 51 个文件清单；旧机器升级前需先清理这 4 个旧 IR 文件再 apply，或干净回滚后重装，详见 [分支总览](alignment-930-overview.md)。


### 5.3 充电、电量与背光（如实区分硬件与框架现状）

- **充电**：`bq256xx_charger`（`bq25601`）驱动在 `i2c-5` `0x6b` 正常在线，`dumpsys battery` 显示 `USB powered: true`、`status: 2 (Charging)`、`health: 2`、电压 4.1–4.35V、库仑计数非负（随电量约 4.3M–4.95M µAh）、温度约 24–32°C。
- **背光**：内核背光节点 `/sys/class/backlight/14014000.dsi.0`（`max_brightness=2047`，当前 `brightness=1474`）存在且读写正常；但实测把 Android 系统设置 `screen_brightness` 从 `255` 改为 `60`、`200` 再改回 `255` 时，`settings` 值正常变化，而内核背光节点恒为 `1474`。原因是 **Redroid 13 的 DisplayPowerController 默认走 SurfaceFlinger/HWC 软件色彩矩阵调暗路径，没有 Lights HAL 绑定到 `14014000.dsi.0`**。物理背光硬件驱动已就绪，如需物理背光联动可再补一个简单开源 Lights HAL 写该节点（本次未改动背光行为，所有设置值均已恢复原值 `255`、手动模式 `0`）。

### 5.4 GNSS（GPS 核启动与开源 `ogps` 引擎实测）

- 过去前人上机 7 次失败的原因：v1/v2 固件只发了截断的 61,440B（缺尾部固件指令段），v3 发 63,861B 仍差 21B 未达完整 DSP 记录边界。
- 本轮采用从未上过机的 `align-gnss` v4 精确记录方案：从原厂 `libmnl.so` 静态提取偏移 `0x1d7b34` 起总长 `0xf992`（63,890B）的完整记录（8B 头 + **63,882B** 有效固件 + 尾部标签 `MT6765_DSP_0015_0148\0`），并严格按 `libmnl` 规则把转义后超过 1413B 的 1400B 块拆成 700+700B（最终精确 **49 片**，长度序列 `[1400]*4 + [700]*4 + [1400]*28 + [700]*2 + [1400]*10 + [882]`，上机前硬断言一致）。
- **首次上机即成功**：通过 `/dev/stpgps` 打开自动由 WMT 给 GPS 上电（LNA GPIO91 拉高），`FE08` 106B 配置收到 `FE31` ACK，49 片全部收到 `FE32` ACK，发送启动命令后 **11ms 内收到 `FE42`（GPS 核心已运行）**。
- **Windows `adb.exe` 管道陷阱与 TCP 桥复用**：
  - 排查发现 Windows 版 `adb.exe`（37.0.1）从本地管道读 stdin 时把 **`0x1A`（Windows 文本模式 Ctrl-Z）当成 EOF**，`FE08` 二进制帧第 7 字节恰好是 `0x1A`，导致传输第 6 字节后就被截断并关闭远端 stdin（用 `cat` 对照实验证实）。
  - 解决：编写零 libc 纯系统调用的 TCP 桥（`/vendor/bin/zz930-gps-bridge`），在手机 `127.0.0.1:39420`（仅回环，外部网络不可达）监听，PC 用 `adb forward tcp:39420 tcp:39420` 后通过普通 TCP socket 收发——绕开 stdin，字节级 100% 无损。客户端断开 TCP 或满 240s 自动 `close(/dev/stpgps)` 触发 WMT 下电退出。
- **开源 `opengps` 冷启动 120 秒 + 90 秒实测结果**（如实报告）：
  - 120s 完整周期内芯片按精确 **1 Hz** 输出 `FE42`/`FE2C` 周期帧各 **120** 个、`FE28`/`FE30`/`FE4E` 各 119 个，产生 **359 个 `FE29` 测量帧**；第二轮 90 秒测试再产生 **272 个 `FE29`** 测量帧——两轮共 **631 个测量帧，CRC 错误数均为 `0`**，开源引擎完整驱动了每周期 `FE00`/`FE10`/`FE01`/`FE03` 卫星搜索列表。
  - **不同时间段信号差异与最终真星锁定实测（12:40 更新）**：中午早些时候的 90 秒观测中，室内候选相关峰最高 C/N0 仅 **15–16 dB-Hz**，未出现 `state == 0x40` 锁定；但在 12:40 使用正式交付工具 `gnss_tcp_client.py` 做 **45 秒**观测时，信号明显增强（峰值 C/N0 达 **26–28 dB-Hz**），拿到了 **`state = 0x40`（码/载波完全锁定状态）共 12 个 `FE29` 记录**，实现了**最多同时锁定 2 颗 GPS 卫星**（`max_locked = 2`，结束时仍有 1 颗保持锁定 `locked_now = 1`），45 秒内收到 **246 个 `FE29` 测量帧且 CRC 错误为 0**。
  - **仍未出位置坐标的客观原因**：三维定位至少需要**同时锁定 ≥4 颗卫星**并解调出完整星历子帧。当前室内遮挡环境下同时只能维持 1–2 颗卫星锁定（处于 26–28 dB-Hz 边缘），未凑够 ≥4 颗同时锁定（`fixes_count = 0`），也没有下载到预置星历（公共星历站点 `igs.bkg.bund.de` HTTP/HTTPS 连接被对端关闭，武汉大学 IGS 域名解析失败、IGN FTP 超时）。全程工具屏蔽坐标打印且不落盘（`coordinates_saved: false`）。
  - **GNSS 射频供电与外置 LNA 使能脚硬件级核验（确认弱信号不是软件没开 LNA/电源）**：
    - 开 GPS 窗口内 `vcn28` 稳压器从 `disabled` 变为 **`enabled`（2.8V）**，关 GPS 后自动恢复 `disabled`，射频供电完全受控。
    - DT 中 `consys` 节点的三个 `gps_lna_state_init/oh/ol` pinctrl 状态与 4.19 `gpslna_pins_*` **完全相同**（`pinmux=<0x5b00>` 即 GPIO91 功能 0，`gps_lna_state_oh` 为 `output-high`）。
    - 实测开 GPS 时 `pinconf-pins` 读数为 `pin 91 (GPIO91): input bias disabled, ..., pin output (1 level)`——GPIO91 确实被驱动为输出高电平使能外置 LNA（debugfs 里的 `GPIO UNCLAIMED` 是正常的，因为 `pinctrl_select_state` 不占 `gpio_request` 名额）。
  - 结论定性：**GPS 芯片固件烧录、核启动、射频电源开关、LNA 使能脚电平、主机通信协议与原始测量帧输出已在 7.3.8 上完全打通**；未在室内环境下实现卫星锁定与位置解算的直接原因是**接收到的射频信号 C/N0 太弱（峰值仅 15–16 dB-Hz，低于 ~28 dB-Hz 锁定门限，属室内遮挡环境或天线位置衰减）**，且当前网络连不上外部公共星历服务器（BKG HTTP/HTTPS 被对端断开、武汉大学 IGS 域名解析失败、IGN FTP 超时）无法预置星历加速。同时未接入 Android `android.hardware.gnss` HAL。每次测试结束均实测内核日志 `GPS_close: WMT turn off GPS OK!`、桥进程数为 0、端口转发已移除，与 Wi-Fi/BT 共存互不干扰。

---

## 6. 尚未对齐的功能、硬件不存在/已移除项与客观原因（诚实清单）

以下功能发布分支均**不宣称恢复或可用**，均有明确源码、真机实测或用户确认的硬件事实支撑：

1. **红外发射（IR）——本机物理没有红外发射器，发布分支已移除（硬件不存在，不计入可用功能）**：
   - 用户明确确认本机没有红外；没有 IR LED 就没有红外光输出，`/dev/lirc0` 与 LIRC 写入成功只反映 PWM GPIO90 的引脚电波形和驱动协议，不代表存在红外发射硬件。发布分支不含红外 HAL 服务/`.rc`/VINTF/`android.hardware.consumerir.xml` feature 声明/设备树 `pwm-ir-tx` 节点，`LiveView` 已移除红外按钮与 `TRANSMIT_IR` 权限，详见 §5.2。

2. **加速度计 / 陀螺仪 / 光线与距离传感器（ALS/PS）——依赖 SCP Nanohub 协处理器栈**：
   - 查阅 4.19 `dandelion_defconfig` 确认：`CONFIG_NANOHUB=y`、`CONFIG_NANOHUB_MTK_IPI=y`、`CONFIG_MTK_ACCELHUB=y`、`CONFIG_MTK_ALSPSHUB=y`、`CONFIG_CUSTOM_KERNEL_SENSORHUB=y`。
   - 这些 MTK 驱动全是 **hub 代理驱动**，真实物理传感器挂在 **SCP 协处理器（`scp@10500000`）专用 I2C 总线**上，由 SCP 上运行的 Google Nanohub 固件通过 IPI 邮箱与 AP 通信——不在 AP 直接控制的 I2C 总线上！我们对 6 条 AP I2C 总线常见传感器地址做只读探测（只发读寄存器指针，不写配置）也证实：**AP I2C 上没有任何加速度/光感芯片应答**（仅充电器 `0x6b` 应答）。
   - 7.3.8 主线内核没有 MTK Nanohub / SCP IPI 驱动栈，重新移植需要 SCP 固件接口和 Nanohub 协议整套适配，工作量较大，因此本轮未做（避免用错误的总线写坏外设）。7.3.8 下 `sensorservice` 如实报告 `No Sensors on the device`。
3. **汇顶（Goodix）指纹——本机物理未贴装指纹芯片，正式关闭**（用户已明确确认本机没有指纹；SPI0 真机波形级实测见 §10.1、§10.4A）：
   - 4.19 DT 中 `goodix-fp` 在 `spi0`（GPIO172 reset），是红米 9A 多 SKU 共用模板配置（国行低配版无指纹开孔与模组）。
   - 14:41 真机临时开启 `spi@1100a000` 后，标准上游 `spi-mt65xx` 正常绑定并生成 `/dev/spidev0.0`，按原厂 `gf_spi_tee.c` 精确复位（GPIO172 低 5ms→高 80ms）和两段式读芯片 ID 协议（`0x0142` 期望 `0x12A4`/`0x12A1`，另测 `0x0000`/`0x4220`）发送 SPI 数据全部成功，**MISO 回读 100% 为 `0xFF`（无任何从机应答）**，从硬件层证实**指纹芯片物理上不存在于本机主板**，而非软件缺驱动问题。测试后内核与引脚已 100% 恢复。
4. **MicroSD 卡——早期空槽快照已被后续真机插卡验证取代（最新结论：已支持并自动挂载 exFAT）**：
   - 早期历史快照（当时未插卡）：`mmc@11240000` 已 `okay`，卡检测 GPIO1、`vmch`/`vmc` 稳压器配置齐全，空槽下电源 `off`/`disabled`。
   - **后续插卡复核实测（取代上述空槽判断）**：卡槽实际插有一张 58.6 GiB SDXC 卡，内核以 UHS-I SDR104 / 4-bit / 1.8V 正常枚举；补齐 4.19 同款 `CONFIG_EXFAT_FS=y`/`CONFIG_NLS_UTF8=y` 和 `/vendor/etc/fstab.redroid` `voldmanaged`（只匹配卡槽 `11240000.mmc`，不匹配 eMMC `11230000.mmc`）后，Android 原生 `vold` 已完成 `fsck.exfat` 检查并将 exFAT 主分区挂载到 `/storage/<UUID>`（`MOUNTED`、`VISIBLE_FOR_WRITE`、FUSE 对 App 可见），跨正常冷重启持久验证通过。完整证据与零写卡核验见 [MicroSD/exFAT 专项报告](microsd-exfat-alignment.md)。
5. **音频（用户 m08163 授权下仅做最小内核通路验证，Android 音频服务未持久启用）**：
   - 在用户明确授权（`允许测试允许测试音频，但我不在线`）和承诺的安全边界内，做了一次最小侵入的 ALSA 混音器 + PCM 通路验证：
     - 播放：mixer 路由切到听筒/线路输出衰减档（`Lineout Volume` 保持原值 `0` 即 -10dB 衰减，未调高音量），播放 40ms、幅度 ±100/32767（-50dBFS）带淡入淡出的 1kHz 正弦波，总发声窗口 ≤50ms。
     - 采集：麦克风 PGA 开到最低有效档位采集 150ms 到**静态内存数组**（不经过任何文件），实测 `peak=12, mean_abs=1.35, nonzero_pct=73.90%`，证明 ADC 模拟采集链真实工作；随后 `pcm_stop`/`pcm_close` 并立即 `memset` 清零内存缓冲。
     - 恢复核验：测试前后对全部 **50 个 ALSA mixer 控件**的原值做了逐项比对恢复（`restored_exact=1`），外放功放 GPIO153 保持 `out lo`，PCM 节点全部 `closed`，测试二进制当场从手机删除。
     - **未做项**：未把 Audio HAL 或音频服务持久接入 Android（`RECORD_AUDIO` 依然未授予任何 App），也未做扬声器响度/通话等测试。
6. **相机画质精调（3A 精细参数与旋转角度确认）**：
   - 当前使用 `libcamera` 开源 `ipa_soft_simple` 默认/通用 3A 调谐文件（`hi1337.yaml` 只有默认 `BlackLevel/Awb/Adjust/Agc`），没有提取 MIUI 闭源 3A 库的精细色温/对比度/降噪调谐参数，画质属于“可用出图”级别，未做专业 ISP 标定。
   - `camera_hal.yaml` 中 `rotation: 90` 是按 Redmi 9A 常规后摄安装方向填入的默认值（文件中已注明未在设备上做视觉确认），画面方向以用户肉眼最终确认为准。
7. **GPS 定位坐标 fix（系统框架与星况已打通并持久化，坐标解算受室内信号强度限制）**：
   - 自 §9.2 起，`gps_drv.ko`、`zz930-gps-service`（AIDL `IGnss/default`）、feature XML、`zz930-gps-bridge` 均已持久化并接入原生 `LocationManager`（详见 §9.2 与 §10.3）。
   - 实测已做到最多 **6 颗卫星同时 `state=0x40` 锁定、11 颗同时跟踪**、`GnssStatus` 星况实时回调 `used=3` 及 Android 系统 CN0 KPI 累计数百条；但室内深处信号 C/N0 仅 **20–28 dB-Hz**（户外通常 40+），50bps 导航电文帧同步在弱信号下误码率高，≥3–4 颗同时持续帧同步的窗口在室内未能稳定满足，故坚持零假定位注入、`last location` 保持 `null` 而未伪造坐标。PC 工具 `userspace/gnss/gnss_live_agps_feed.py --seconds 360` 预载 BKG 公开广播星历并启用强星聚焦/仰角辅助，坐标不打印、不落盘，设计用途是把真实解算出的定位经 HAL 送入 `LocationManager`；但本次仅有室内实测（`real_fixes=0`、`last location=null`），窗边/户外定位效果与手机端独立接入均尚未完成验证。C++ 本地解算数学库 `zz930_gnss_local.hpp` 当时曾离线整理（后因离线真值测试未通过、为保持 `main` 只含已验证代码而未收录进发布仓库），手机端独立接入尚未验证，不能写成已上线的独立定位。
8. **NFC、陀螺罗盘等其他项目**：本机 4.19 配置与 DT 中未见独立 NFC 控制器配置，未列为差异项。

---

## 7. 持久化清单、回滚与复现方法

### 7.1 持久层双内核共存机制（设计亮点）

- 手机 `p41`（`/data` + `/vendor` 持久分区）上同时存在两套互不冲突的加载入口：
  - 原 `/vendor/etc/d9a-219/load.sh`（开机完成后执行）**严格检查** `uname -r = 7.3.8-userxd+` 且 `uname -v = #219 SMP PREEMPT Sun Dec 27 08:31:18 CST 2026` 才加载它为 `#219` 内核准备的连接模块；在 `#930` 内核下直接 `exit 77` 退出，互不干扰。
  - 我们的 `/vendor/bin/zz930hal-prep.sh`（`zz930hal.rc` 在 `post-fs-data` 启动）**严格检查** `uname -r = 7.3.8-userxd+` 且 `uname -v` 以 `#930 ` 开头，否则打印 `Q930HPREP_ABORT_WRONG_KERNEL` 安全退出（不加载任何模块）。因此在 `#930` 下加载我们的 8 个模块（含 `gps_drv` 和 `dandelion_normal_reboot`），切回 `#219` 时自动交还给 `d9a-219` 的原模块体系。

### 7.2 `/vendor` 与 `/data` 持久化文件清单

**替换/改名处理的原有文件（均留有精确字节备份与哈希校验）**：
- `/vendor/lib64/libwifi-hal.so`：替换为 `align-wifi` 修复版（SHA `41e48775e11c5e5b6ef10033fc090907d1c5139667ad434f9a59356f485c7328`）。原版备份在 PC `live930/persist-backup/libwifi-hal.so.orig`（SHA `004de50e8d648d924d318ba9e675aff51d01672915b91885cf81a0eca3e5729d`，17032B，回滚时按原 mode/owner 恢复）。
- `/vendor/etc/init/android.hardware.bluetooth@1.1-service.sim.rc`：改名为同目录 `android.hardware.bluetooth@1.1-service.sim.rc.bak`（SHA `e47de624e3f80adc7f5cea69c24a8f6c66a6f923512e851d4f78b42eb8516829`），原位安装开源 `btlinux` 的 `.rc`。回滚时从 `.bak` 原样改名回来。

**Wi-Fi / 蓝牙 / 系统组件新增文件（发布分支 `tools/persist930/persist_device.py` 统一管理，清单已去除 IR 实验项）**：
- 初始化与服务 `.rc`：`zz930hal.rc`、`android.hardware.wifi.supplicant-service.rc`、`android.hardware.bluetooth@1.1-service.btlinux.rc`、`zz930-vibrator.rc`、`zz930-liveview.rc`。
- 脚本与工具（`/vendor/bin/`）：`zz930hal-prep.sh`、`zz930-kreboot`、`zz930-bt-mgmt-set-addr`、`zz930-bt-mgmt-ctl-vis`、`zz930-vibrator-service`、`zz930-liveview-start.sh`、`zz930-reboot-android`、`zz930-reboot-recovery`、`zz930-gps-bridge`。
- HAL 二进制与库：`/vendor/bin/hw/wpa_supplicant`、`/vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux`、`/vendor/lib64/libwifi-hal-dandelion.so`。
- VINTF manifest 与权限 XML：`android.hardware.wifi.supplicant.xml`、`zz930-vibrator.xml`、`android.hardware.bluetooth_le.xml`。
- 配置与模块：`/vendor/etc/wifi/wpa_supplicant.conf`（含 `p2p_disabled=1`）、`/vendor/etc/wifi/vendor_hals/libwifi-hal-dandelion.xml`、`/vendor/etc/bluetooth/dandelion.bdaddr`（17B MAC 文本），以及 `/vendor/lib/modules-930/` 下 **8 个 `.ko`**（`dandelion_normal_reboot.ko` 加上 7 个连接/ADC 模块 `mt6357-auxadc.ko`、`mtk_btif_drv.ko`、`wmt_drv.ko`、`btmtk_wmt.ko`、`wmt_chrdev_wifi.ko`、`wlan_drv_gen4m.ko`、`gps_drv.ko`）——所有 `.ko` 的 `vermagic` 均严格为 `7.3.8-userxd+ SMP preempt mod_unload aarch64`。

> **发布分支清单与历史快照的差异**：原始 12:19 实测现场（48 个文件）以及后续 13:57、15:38 终验快照（55/55）中曾包含 4 个早期实验性 IR 文件：`/vendor/etc/init/zz930-ir.rc`、`/vendor/bin/zz930-ir-service`、`/vendor/etc/vintf/manifest/zz930-ir.xml`、`/vendor/etc/permissions/android.hardware.consumerir.xml`。确认本机无红外硬件后，发布分支的 `tools/persist930/persist_device.py` 已将这 4 个文件从清单移除，发布分支生效清单为 **51 个持久文件**（`persist_device.py` 管理的 38 个新增文件 + 13 个 libcamera 相机 drop-in）。报告中的 48/48、55/55 是当时测试现场的实测记录，作为历史证据原样保留；旧机器升级前须先清理这 4 个旧 IR 文件再 apply，或干净回滚后重装，详见 [分支总览](alignment-930-overview.md)。

**libcamera 相机 drop-in（`camhal_install.py` 纯新增管理，13 个文件）**：
- provider 可执行文件与实现库：`/vendor/bin/hw/android.hardware.camera.provider@2.4-service_64`、`/vendor/lib64/hw/android.hardware.camera.provider@2.4-impl.so`。
- 相机 HAL 与核心库：`/vendor/lib64/hw/camera.redroid.so`、`/vendor/lib64/libcamera-base.so`、`/vendor/lib64/libcamera.so`、`/vendor/lib64/libcamera/ipa/ipa_soft_simple.so`。
- 配置：`/vendor/etc/libcamera/camera_hal.yaml`、`configuration.yaml`（`threads: 4`）、`ipa/simple/uncalibrated.yaml`、`ipa/simple/hi1337.yaml`。
- `.rc` / VINTF / feature：`/vendor/etc/init/dandelion-camera.rc`、`/vendor/etc/vintf/manifest/dandelion-camera.xml`、`/vendor/etc/permissions/android.hardware.camera.xml`。
- 自启应用：`com.dandelion.liveview`（通过标准 `pm install` 安装在 `/data/app`，由 `zz930-liveview-start.sh` 在开机时授权并拉起）。

### 7.3 一键回滚与一致性核验工具（已同步最新快照，实测闭环通过）

> **历史快照说明（2026-12-31 现场记录，请勿直接照本小节旧本地路径或旧快照步骤执行）**：本节记录的是测试当时桌面工作目录中旧版脚本（依赖本地 `camhal-state.json` 快照）的实测情况。当前仓库正式工具位于 `tools/persist930/` 与 `userspace/hal/camera/`：`rollback_all.py` 已升级为**默认先回滚相机层再回滚基础层**（优先读 `p41` 上的 `/data/vendor/cam930_backup/manifest.tsv`，无 manifest 时按已知相机 drop-in 清单与 `pre_lists` 移除相机文件），无需 `camhal-state.json` 即可完整回到 `#219`。下文中的个人本地目录前缀已统一脱敏为 `<WORK>/`。

为方便操作并避免命令行引号问题，已在电脑上提供三个干净脚本（全部位于 `<WORK>/t211-swarm\day930\live930\tools\`）：

1. **`rollback_all.py`（一键完整回滚到原版 `#219`）**
   - 运行命令：`python <WORK>/t211-swarm\day930\live930\tools\rollback_all.py`（加 `--boot-android` 参数可在回滚后自动开机进原版 `#219` Android）。
   - 内部严格按正确嵌套顺序自动执行：
     1) 在 Android 内执行 `pm uninstall com.dandelion.liveview` 干净卸载自启应用（让 PackageManager 自动清理 `packages.xml` 与 app 数据）；
     2) 通过持久 `zz930-reboot-recovery` 优雅进入 `r48` Recovery（不在 Android 里用 `reboot recovery`）；
     3) 调用原版 `camhal_install.rollback()`（删除 13 个相机纯新增文件与 5 个新建空目录，核对 Wi-Fi/BT 等文件 SHA 未变、目录列表与 `camhal-state.json` 完全一致）；
     4) 调用原版 `persist_device.rollback()`（恢复原 `libwifi-hal.so` 和 `.sim.rc`，删除全部 `zz930*` 脚本、`btlinux`、WPA/VINTF 配置、模块目录等，核对 `DIR_LISTS` 与最初快照逐项相等后刷回 `#219` 原版 `boot` 并 64 MiB 回读比对，核对 `recovery` `p2` SHA 不变）。
   - 注意：如果只想回滚部分组件，不要单独混序调用两个 rollback——两套快照是按 `persist_device` 先、`camhal` 后的顺序嵌套的，直接跑 `rollback_all.py` 最稳妥。

2. **`verify_persist.py`（只读核对现场持久文件与电脑记录是否一致）**
   - 运行命令：`python <WORK>/t211-swarm\day930\live930\tools\verify_persist.py`（只读 `sha256sum`，不修改任何文件）。
   - 12:19 刚实测结果：`boot` SHA `df53d8d9...` OK，`recovery` SHA `4d39e59f...` OK，**48 个持久化文件全部 SHA 精确匹配、0 差异**。

3. **日常重启命令（在持久 `#930` Android 内）**
   - 优雅热重启回 Android：`/vendor/bin/zz930-reboot-android`（写 `dandelion_normal_reboot` 模块参数触发内核态 `kernel_restart(NULL)`）。
   - 优雅重启进 Recovery：`/vendor/bin/zz930-reboot-recovery`（写 `recovery_reboot` 参数触发 `kernel_restart("recovery")`）。

---

## 8. 红线遵守、证据层级与闭环验证记录

### 8.1 红线与承诺遵守清单

- **分区安全**：全程未写 `recovery`（`mmcblk0p2`）、`preloader`、`lk`、`tee`；`recovery` 分区 SHA-256 多次抽样始终为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`。`boot`（`mmcblk0p33`）每次写入均做 64 MiB 完整回读 SHA-256 校验。
- **不卸载 WMT**：全程从未对 `wmt_drv` 执行 `rmmod`；Wi-Fi/蓝牙关闭只写 `/dev/wmtWifi` 或通过标准 mgmt 接口关闭射频电源。
- **GPU ABI 不动**：`#930` 内核保持 `LOCKDEP`/`SMP`/`PREEMPT`/`MODULE_UNLOAD` 和 `LOCALVERSION=-userxd`，`.config` 文件 SHA-256 始终为 `b982a03b1b61c85c2d51ca4f9f0d8a5eef8059a5572c6eda5db69467b0068282`（与基线完全一致），所有外部 `.ko` 的 `vermagic` 均为 `7.3.8-userxd+ SMP preempt mod_unload aarch64`。
- **仓库与归档纪律**：未执行任何 `git commit`/`git push`；未改动冻结归档 `DELIVERY_SHA256SUMS.txt`；未触碰 `<WORK>/github-publish\dandelion-219` 脏树；未修改任何 WSL 发行版配置文件（只用 `wsl -d Ubuntu-24.04` 和 `wsl -d AOSP13-Build` 执行构建命令）；AOSP 侧只做增量模块编译，从未执行 `systemimage` 或改动已封存 `system.img`。
- **隐私与红线边界**：
  - 相机测试全程**未保存或外传任何一张图像**：内核调试工具在机器码层面验证不含像素 `read`/`mmap` 系统调用；用户态 `LiveView` 只在内存里校验 JPEG 魔数与宽高即释放，`/sdcard/DCIM` 为空。没有任何 `screencap` 相机取景截图用于外传图像数据。
  - **录音权限零授予**：`LiveView` 源码不声明 `RECORD_AUDIO` 权限，系统 `appops` 为 `deny`。
  - 音频除用户明确授权（m08163）下进行的那一次 ≤50ms 极低电平 + 150ms 内存采集验证并已 100% 恢复原状外，其余全部时间保持关闭（GPIO153 功放脚恒为 `out lo`）。
- **系统卫生**：手机 `/data/local/tmp` 下本次测试产生的 70 余个临时二进制、日志、试验 `.ko` 和 `gnss_930/` 目录已全部清理；保留的全部是 2024 年或 2026-12-26 就存在的历史文件（`.t210-kreboot`、`alsa_tool`、`fwprobe.ko`、`initroot_sync.ko`、`t164/`、`t201-*` 至 `t210-*`）。

### 8.2 证据层级声明

本报告所有标注“真机实测通过”的结论均来自手机实机运行结果（`dmesg`/`logcat`/框架 `dumpsys`/寄存器读取/UI 状态计数等可复查证据）；离线 `unicorn` 模拟和 PC 编译检查只用于推导寄存器常数与验证语法/内存安全，**从未把 PC 模拟或编译通过冒充为真机功能恢复**。

### 8.3 端到端“全量回滚 → 原版 `#219` 启动验证 → 恢复持久层”闭环实测（12:09–12:18）

为证明持久化系统不是“只能在当前状态跑、一旦回滚就坏”，于 12:09:52–12:18:20 执行了完整的拆除与重装闭环（脚本 `camera-align/roundtrip_rollback_restore.py`，完整日志 `camera-align/roundtrip_log.txt`、结果 `roundtrip_state.json`），所有 8 个阶段 100% 通过（进程退出码 `0`）：

1. **回滚前备份同步与原版卸载**：
   - 把手机当前现场真正在跑的 13 个 libcamera 文件（含最新修复版 `.so` 和 `threads: 4` 配置）拉回 PC 覆盖 `camhal-dropin/`，并逐一与设备 `sha256sum` 核对一致（保证重装的就是已验证的最新版，不是旧构建）。
   - 拉回正在运行的 `LiveView` APK（24979B，SHA `0055ce1c...`），记录初始墓碑计数 `100`。
   - 在 Android 中执行 `pm uninstall com.dandelion.liveview` 返回 `Success`，通过 `/vendor/bin/zz930-reboot-recovery` 17 秒内进入全新 `r48` Recovery（`boot_id` 更新）。
2. **在 Recovery 内统一回滚 `p41` 并恢复 `#219` `boot`**：
   - 恢复原 `libwifi-hal.so`（SHA `004de50e...`）并从 `.bak` 恢复原 `.sim.rc`（SHA `e47de624...`），删除两组全部并集文件（`ABSENT_OK` 全部命中）、`rmdir` 全部新建空目录（`DIR_ABSENT_OK` 全部命中），`data/app` 中 `liveview` 残留数为 `0`、`/vendor/bin` 下 `zz*` 文件残留数为 `0`。
   - **在写 `boot` 分区之前**，Python 端严格核对：`init`、`vintf_manifest`、`permissions`、`bin_hw`、`lib64` 5 个目录的完整列表与 `persist-state.json` 最初快照逐项相等，6 个受保护原文件 SHA 全部相等——通过后才执行刷机。
   - 刷回原版 `#219` `boot` 镜像：输出 `BOOT_CMP_IDENTICAL`（64 MiB 逐字节一致，SHA `11f5f65d...`），`recovery`（`p2`）SHA `4d39e59f...` 不变。
3. **原版 `#219` 正常启动验证**：
   - 从 Recovery 启动进原版 `#219` Android：`uname -v = #219 SMP PREEMPT Sun Dec 27 08:31:18 CST 2026`，`sys.boot_completed=1`。
   - `p33` SHA `11f5f65d...`、`p2` SHA `4d39e59f...`、`libwifi-hal.so` 原版 SHA `004de50e...`、`.sim.rc` 原版 SHA `e47de624...` 全部实测一致。
   - 相机 HAL、相机 `.rc`、我们的 prep 脚本、GPS 桥、`modules-930` 目录全部 `CLEAN_ABSENT`，`LiveView` 包查询为空。
   - GPU `pvrsrvkm,pvr7_compat` 正常加载；原有 `/vendor/etc/d9a-219/load.sh` 正常识别到 `#219` UTS 并按它自己的 SHA 清单加载了 7 个连接模块（dmesg 末尾 `D9A219 done status=0`），**0 新增墓碑**。
4. **返回 Recovery 并原样重装持久层**：
   - 使用已有的 `/data/local/tmp/.t210-kreboot rec` 从 `#219` 干净回到 `r48` Recovery（18 秒内完成）。
   - 在同一个 Recovery 会话里按顺序原样调用未修改的 `persist_device.apply_persist()` 与 `camhal_install.install()`：
     - `PERSIST_P41_WRITE_ALL_OK files= 37`（含最新 `zz930hal-prep.sh`、`gps_drv.ko` 和 `zz930-gps-bridge`），`boot` 刷回持久 `#930`（`df53d8d9...`）并 `BOOT_CMP_IDENTICAL`；
     - `CAMHAL_P41_WRITE_ALL_OK files= 13`，两个安装脚本均写出**最新、正确先后嵌套**的状态 JSON（`persist-state.json` 与 `camhal-state.json`），使以后按顺序回滚时原版脚本可以直接依次通过所有目录快照核对。
5. **重装后开机、装回 `LiveView` 并做一次优雅热重启全量回归**：
   - 首次启动到 Android 后重新 `pm install` `LiveView` 并授予 `CAMERA`（`granted=true`）、设置 `RECORD_AUDIO` 为 `deny`，随后调用 `/vendor/bin/zz930-reboot-android` 优雅热重启——**92.1 秒**重新完成 `boot_completed=1`，`bootreason=reboot`，`LiveView` 由开机自启脚本自动拉到前台并进入 30fps 预览。
   - 实测全量指标：
     - 模块：`pvrsrvkm, pvr7_compat, gps_drv, wlan_drv_gen4m, wmt_chrdev_wifi, btmtk_wmt, wmt_drv, mtk_btif_drv, mt6357_auxadc, dandelion_normal_reboot` 全部在内核中；`/dev/stpgps`（`0600 root:root`）已就绪；`PREP_INSMOD gps_drv rc=0`。
     - 网络与蓝牙：Wi-Fi 自动连上 `<SAVED_AP>`，`ping 172.21.1.1` **3/3 0% 丢包**（平均 35.5ms）；蓝牙 `state: ON`、地址 `22:67:65:00:00:43`；电池 `status: 2`（充电中）、`health: 2`、`level: 85%`。
     - 振动/手电：振动 45ms 脉冲实测 **`elapsed=45ms cb=1`**（1ms 误差都没有），手电筒 `TORCH_ON=1` / `TORCH_OFF=0`。该轮闭环现场还装有早期实验性 IR HAL，并记录到 `freq=38000 ... w=68 errno=0` 的 LIRC 写入；但本机物理没有红外发射器，该记录只证明 PWM GPIO 波形与 HAL 写入协议，IR 已从发布分支移除（见 §5.2）。
     - 相机：框架识别 `Number of camera devices: 1`（历史测试快照说明：记录当时单后摄配置，后续前摄 GC5035 已移植并验证双摄）；连续两次点击“拍照”得到 logcat：
       `SHUTTER_JPEG_OK n=1 bytes=234429 valid=true dims=1280x960 savedToDisk=0`
       `SHUTTER_JPEG_OK n=2 bytes=245952 valid=true dims=1280x960 savedToDisk=0`
       CAMSV 计数 `sof: 1947, hw_done: 1947, done: 1940, errors: 0, recover: 0`。
     - 安全与清洁：`RECORD_AUDIO: deny`、`DCIM_COUNT=0`（相册零写入）、GPIO153 音频功放脚 `out lo`；**整轮闭环与重启后总新增墓碑数为 `0`**。

### 8.4 交付工具集与 GNSS 45 秒真星锁定实测

在 `<WORK>/t211-swarm\day930\live930\tools\` 目录下交付三个经过实测的 PC 端工具脚本（全部纯 Python 标准库，在 Windows Python 下直接运行）：

1. `verify_persist.py`：只读核对手机 `/vendor` 上 48 个持久文件与电脑源文件 SHA-256 及 `boot`/`recovery` 分区 SHA（12:19 实测 **48/48 全匹配、0 差异**，退出码 0）。
2. `rollback_all.py`：一键完整回滚到原版 `#219`（自动卸载 `LiveView` → 优雅进 Recovery → 按 `camhal` 再 `persist_device` 的嵌套顺序回滚 → 恢复 `#219` `boot` 并 64 MiB 逐字节验证；加 `--boot-android` 可在回滚后自动开机进原版 Android）。已通过 Python 语法编译检查，内部调用的两个官方回滚函数均已在前述闭环中真机验证通过。
3. `gnss_tcp_client.py`：一键 GNSS 开源测试客户端（直接驱动已持久安装在手机上的 `/vendor/bin/zz930-gps-bridge`，**不需要往 `/data/local/tmp` 推任何文件**）：
   - 运行命令示例：`python <WORK>/t211-swarm\day930\live930\tools\gnss_tcp_client.py --seconds 60`（建议到户外开阔处运行）。
   - 隐私与安全设计：全程隐藏并丢弃 `ogps` 打印的坐标输出，只在电脑写入帧统计、C/N0、锁定数（`coordinates_saved: false`）；测后自动关闭 TCP socket 触发驱动 `close` → WMT 给 GPS 射频下电，自动移除 `adb forward`，并核验桥进程已退出。
   - **12:40–12:42 真机验收结果**：
     - 8 秒试跑：固件 49 片 63,882B 秒级烧录核启动成功，8 个周期测量帧 `FE29` 31 个、`bad_crc=0`，测得峰值 C/N0 **28 dB-Hz**，工具自动清理干净（`BRIDGE_EXITED_CLEAN` + `WMT turn off GPS OK!`）。
     - 紧接着 **45 秒正式验收**：49 片固件全部 ACK，`FE42`/`FE2C` 周期帧精确 1Hz，`FE29` 测量帧 **246 个（0 CRC 错）**，出现 **`state = 0x40` 锁定记录 12 次**，**`max_locked = 2`**（结束时 `locked_now = 1`），`fixes_count = 0`（因同时锁定数未达 4），结果保存于 `tools/gnss_last_run_result.json`（无任何坐标字段），测后 GPS 下电与进程清理再次 100% 核验通过，且与后台持续运行的 `LiveView` 30fps 预览互不影响。

### 8.5 源码改动补丁归档（便于审查与重放，均未执行 git commit）

以下补丁均保存在 `<WORK>/t211-swarm\day930\live930\persist\` 目录下（纯 LF、标准 unified diff）：
1. `libcamera-local-changes.patch`（13,342 字节）：`libcamera-src` 中全部 12 个源文件的修改（排除了仅符号链接元数据不同的 `LICENSES/GPL-2.0+.txt`），含 `camera_device.cpp`（`SharedFD` fd `dup` 双关闭修复）、`camera_stream.cpp`（JPEG 输出缓冲像素格式判定）、`camera3_hal.cpp` 与 `camera_capabilities.cpp`（手电筒 `sy7803:torch` 和回调）、`camera_sensor_helper.cpp`（`hi1337` 线性增益 1–16x 公式）、`simple.cpp` / `agc.cpp` / `debayer_cpu.cpp` 等 `MTISP` 格式管线支持。
2. `kernel-dts-csi1-changes.patch`：`mt6765-redmi-dandelion.dts` 相对 `before-csi1` 备份的完整 51 行 diff（新增 `mipi-csi1@11c12000` PHY 节点、`seninf` `phys`/`phy-names` 加入 `csi1`、endpoint 从 `port@0` 移至 `port@1` 等）。
3. `kernel-camsv-xsize-and-cleanup.patch`：`mtk_camsv_mt6765.c` 相对带 `lab` 参数实验备份的 diff，展示清理全部实验参数恢复生产路径及核心一行修复 `u32 l_crop = 0, l_xsize = (w * fmtinfo->w_factor) - 1U, l_ysize = h - 1U;`（即 IMGO `XSIZE` 写像素宽度减一 `2103`，与 4.19 原厂反汇编完全一致）。

### 8.6 `LiveView` 后台/前台生命周期释放与恢复实测 + 13:00 前最终状态终验

**后台自动释放相机、回前台自动恢复预览（符合 Android 相机应用标准规范）**：
- 12:40–12:50 的一段 10 分钟只读观察中，前 5 分钟（12:40–12:44）`SOF` 从 `42260` 稳定增至 `49369`（满 30fps），12:46 时桌面 `Launcher3` 成为焦点窗口（`mCurrentFocus = ...QuickstepLauncher`），`LiveView` 退到后台。
- `LiveView` 进入后台后按规范关闭了相机会话：`SOF` 停止增长、`errors=0`、`recover=0`，进程 `com.dandelion.liveview`（PID 4557）与相机 provider（PID `187`）均未重启、未崩溃（墓碑恒为 `100`）。这使得相机在后台期间可以被其他应用正常打开（系统相机资源不独占泄漏）。
- 随后执行普通 `am start` 把 `LiveView` 切回前台（不杀进程、触发正常 `onResume`）：**4 秒内 `SOF` 新增 124 帧（≈31fps）**，`content-desc` 恢复为 `live_fps_30_shots_0_w_1280_h_960`——无需人工干预自动恢复预览。

**12:53–12:54 最终状态全量只读终验（离交付前几分钟的最后一次全量核对）**：
- `tools/verify_persist.py` 退出码 `0`：手机 `/vendor` 上 **48 个持久文件与电脑源文件 SHA-256 全部一致（`exact SHA match: 48; mismatch: 0`）**；`boot` 分区 SHA 为持久目标镜像 `df53d8d9d1d78cd6036a6e7d44ec2efc9f80d0df23e71b48571c8c23703a70d1`（`OK`），`recovery` 分区 SHA 为原厂 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`（`OK`）。
- 当前焦点窗口为 `com.dandelion.liveview/.MainActivity`，`content-desc` 为 `live_fps_31_shots_0_w_1280_h_960`（实时预览正常满速运行）。
- 墓碑数 `100`（从 12:09 闭环后一直到 12:54 全部测试和观察中**零新增崩溃/墓碑**）；`DCIM` 目录文件数为 `0`（零照片写入存储）；`LiveView` 包内确认 `NO_AUDIO_PERMISSION_IN_PACKAGE`。
- 电池电量 `83%`、`status: 2`（正在充电）；蓝牙 `state: ON`；Wi-Fi `enabled` 且 `Supplicant state: COMPLETED`（此时手机在多已保存开放 AP 环境中自动连上了 `<OPEN_AP>`，IP `172.21.45.88`，说明 `<SAVED_AP>` 与 `<OPEN_AP>` 之间自动重选/关联链路均正常）。
- `/data/local/tmp` 非历史临时文件计数为 `0`（12:40–12:50 观察全程为 0，后续所有测试也只走 `/vendor/bin` 或内存/stdio 落盘即删的 `ui` xml）。






---

## 9. 续修记录（13:08–14:00）：背光接入系统设置、GNSS 接入原生定位框架

在 13:00 交付本报告后，按用户“继续修”指令继续攻关未打通项，**新增背光系统 AIDL HAL 与 GNSS 系统 AIDL HAL 两项持久能力**。全程零 MIUI 闭源二进制、零假定位注入、零相机坐标/照片落盘、零录音权限授予。

### 9.1 屏幕背光接入 Android `LightsService`（已 100% 打通并持久化）

- **根因**：AOSP13 `LightsService` 第一优先级连接 AIDL `android.hardware.light.ILights/default`。原系统既无该 AIDL 声明，也无传统 HIDL light HAL（`lshal` 与 `/vendor/lib64/hw` 中均无），框架因此退回内部假灯对象（`dumpsys lights` 只改内存颜色字段，物理背光寄存器不动）。
- **方案（复用 AOSP AIDL 接口）**：编写 `zz930-lights-service`（链接 VNDK 自带 `android.hardware.light-V2-ndk.so`），返回 `HwLight{id=0, ordinal=1, type=BACKLIGHT}`，把系统灰度亮度线性映射到 `0..max_brightness(2047)` 写入 `/sys/class/backlight/14014000.dsi.0/brightness`。配套 `class hal` 自启 `.rc`、VINTF manifest `version 2` 声明，并在持久 `zz930hal-prep.sh` 中设置背光节点权限（`root:system 0664`）。
- **真机实测证据**：
  - `dumpsys lights` 显示 `Service: aidl (android.hardware.light.ILights$Stub$Proxy@...)`，`Light id=0 ordinal=1`；
  - 开机时系统亮度渐变动画**直接驱动背光节点**（kmsg/logcat 连续记录 `setLightState` 867→979→...→2047）；
  - 改设置亮度后物理 sysfs 立即变化：`screen_brightness 40` → **`brightness=321`**；`200` → **`1605`**；恢复原值 `255` → **`2047`**（精确还原）；
  - `zz930hal-prep.sh` 开机权限设置验证通过（`PREP_BACKLIGHT_PERM 0:1000 664`）。

### 9.2 GNSS 接入 Android `LocationManager`（AIDL 全链路打通，真星况已实时上行）

- **方案（复用 AOSP AIDL 接口 + 芯片固件 + GPL 开源解算，绝不使用 Cuttlefish 假位置示例数据）**：
  - 手机端新增 `zz930-gnss-service`（链接 VNDK `android.hardware.gnss-V2-ndk.so`，实现 `BnGnss` 与全部扩展接口实例），VINTF 声明 `android.hardware.gnss` `IGnss/default`（v2），补充 feature XML `android.hardware.location.gps`，补齐 `dumpsys location` 中的原生 `gps provider`；
  - 硬件层复用持久加载的第 10 个模块 `gps_drv.ko`（`/dev/stpgps`），打开时 WMT 自动给 GPS 上电并拉高外置 LNA `GPIO91`（已实测确认 GPIO91 输出高电平、`vcn28` 2.8V 使能，关闭自动下电）；
  - 开源链路：手机持久程序 `zz930-gps-bridge`（只绑回环 `127.0.0.1:39420`）经 USB `adb forward` 把字节流交给 PC 上 GPL 开源引擎 `opengps`（`ogps.py`，固件用 `libmnl` 原版 63,882B 记录、49 片拆包，541ms 内烧录完成并收到 `FE42` 核启动）。`opengps` 在 PC 内存中算出真实定位后才发往手机（`127.0.0.1:39421` 回环 socket → HAL `gnssLocationCb`）。
  - **隐私设计**：`gnss_live_feed.py` 丢弃 `ogps` 自带坐标打印、关闭状态文件保存，日志仅输出 C/N0、锁定星数与精度米数，**绝不记录或保存经纬度**。`LiveView` 的 `gnss_test` 测试分支同样只输出 `count/provider/acc/ttff`，坐标不写入日志或文件。

- **真机实测结果**：
  1. **框架绑定与双向控制全绿**：`pm list features` 含 `android.hardware.location.gps`；`dumpsys location` 含原生 `gps provider`（`identity=android[GnssService]`）；`GnssJni` 日志 `Successfully got GNSS AIDL handle. Version=2.`，`GnssManager: gnss hal initialized`。
  2. **定位会话控制链全通**：App 请求 GPS 定位时，`LiveView` 收到 `GNSS_SUBSCRIBE_OK gps enabled=true`，`gps provider` 变为 `mStarted=true` 且 `ProviderRequest[@+1s0ms, HIGH_ACCURACY]`；HAL kmsg 收到 `GNSSHAL setPositionMode minIntervalMs=1000` 与 `GNSSHAL start() invoked by framework`；停止订阅时收到 `stop()`。
  3. **HAL 服务死亡自愈通过**：热替换升级 HAL 二进制（`ctl.stop`/`mv`/`ctl.start`，5 秒完成、不重启手机）时，Android 原生监听器自动发现死亡，2.2 秒后重连成功并日志 `gnss capabilities changed to [SCHEDULING SINGLE_SHOT]`、`gnss hal restarted`，全程墓碑 100→100 零新增。
  4. **真实卫星星况已实时上行到 Android 标准 `GnssStatus` 回调**：GPS 测量帧 `FE29`（90s 内 269 帧、180s 内 551 帧，**均 0 CRC 错误**）由 `opengps` 解出信噪比 `cn0` 后发给 HAL，HAL 的 1 秒周期星况线程调用 `gnssSvStatusCb`（并自动清除 5 秒未更新的过期卫星）：
     - HAL kmsg：`GNSSHAL gnssSvStatusCb delivered svCount=1 published=1 / 6 / 11 ...`；
     - Android 系统回调 `LiveView`（标准 `GnssStatus.Callback`）：`GNSS_SV_STATUS_CB count=10 inview=1 used=0 max_cn0=13.0`（后续累计到 14 次以上回调），UI 描述为 `gnss_sv_cb_14_inview_1_used_0_...`。
   5. **卫星定位坐标（`gnssLocationCb`）暂未在室内测得真实定位，如实说明原因**：HAL 接收真实 `LOC` 定位并投递 `gnssLocationCb` 的代码已完成（含经纬度范围、精度、时间戳严格校验），且全流程**绝不注入编造坐标**。后续下午的 GNSS 搜索策略、广播星历预载、桥超时根因修复与室内信号强度物理原因分析详见 **§10.3 与 §10.4**。

### 9.3 加速度/光感/距离传感器无法直接挂 AP 主线的最终原因

- 4.19 `dandelion_defconfig` 启用的是 `CONFIG_MTK_ACCELHUB=y`、`CONFIG_MTK_ALSPSHUB=y`、`CONFIG_CUSTOM_KERNEL_SENSORHUB=y`、`CONFIG_MTK_TINYSYS_SCP_SUPPORT=y`、`CONFIG_NANOHUB=y`、`CONFIG_NANOHUB_MTK_IPI=y`。
- 驱动链追踪显示：所有 `accelhub`/`alspshub` 数据均由 `SCP_nanoHub` 通过 `scp_ipi_send`/`scp_ipi_registration` 与共享内存 FIFO 向 **SCP 协处理器固件（Nanohub/CHRE）** 索取；4.19 AP 设备树里根本没有加速度或光感芯片的 I2C 子节点，真机 AP 直连 I2C 总线扫描（6 条总线）仅充电器地址 `0x6b` 应答。
- 结论：物理传感器接在 **SCP 专用总线**上而非 AP I2C 上。7.3.8 主线内核没有 MTK `SCP_nanoHub`/`scp_ipi` 私有驱动栈（也无对应开源固件加载链），因此不是漏配 DT 节点，属于当前架构下无法直接用主线 IIO 驱动对齐的项目。

### 9.4 新增持久文件与回滚兼容、最终状态核验

- **新增 7 个纯新增文件**（均已登记进 `persist_device.py` 的 `P_DROPINS` 并同步进 `live930/persist/` 本地持久镜像目录）：
  - `vendor/bin/zz930-lights-service`、`vendor/bin/zz930-gnss-service`（`0755 0:0`）
  - `vendor/etc/init/zz930-lights.rc`、`vendor/etc/init/zz930-gnss.rc`（`0644 0:0`）
  - `vendor/etc/vintf/manifest/zz930-light.xml`、`vendor/etc/vintf/manifest/zz930-gnss.xml`（`0644 0:0`）
  - `vendor/etc/permissions/android.hardware.location.gps.xml`（`0644 0:0`）
  - 另有我们自建文件 `vendor/bin/zz930hal-prep.sh` 更新（加入背光节点权限块，不属受保护原始文件，回滚时随 `ALL_NEW_FILES` 整体删除）。
- **回滚兼容**：7 个新文件全部是纯新增（无覆盖原厂文件、无新建目录），回滚时 `pd.rollback()` 的 `rm -f` 会将它们全部删除，删除后各目录列表恢复与 `pre_lists` 完全一致；因此现有 `tools/rollback_all.py` 无需修改即可完整回滚到原版 `#219`。GNSS 源码快照保存在 PC `live930/persist/zz930_gnss.cpp.src`（不在 `P_DROPINS` 列表中，不会被推送到手机或影响回滚）。
- **13:57 终验全绿**：
  - `tools/verify_persist.py` 退出码 `0`：**`Persistent files checked: 55; exact SHA match: 55; mismatch: 0`**（48 + 7 新增 = 55 个文件全部一致）；
  - `boot` SHA `df53d8d9...` `OK`，`recovery` (`p2`) SHA `4d39e59f...` `OK`；
  - 手机已恢复前台正常相机预览 `live_fps_30_shots_0_w_1280_h_960`（CAMSV `errors: 0 recover: 0`），`DCIM_COUNT=0`；
  - 自研开源辅助 HAL 服务进程在线记录：`zz930-lights-service`、`zz930-vibrator-service`、`zz930-gnss-service`；该轮快照中的第 4 个 `zz930-ir-service` 属于早期实验性 IR 服务，后续确认本机无红外硬件，发布分支已移除该服务及全部 IR 文件（见 §5.2），此处仅作历史记录。背光恢复系统原值 `255`（sysfs `2047`）；
  - Wi-Fi 连接 `<OPEN_AP>`，网关 `172.21.1.1` ping 3/3 **0% 丢包**；蓝牙 `state: ON`；GPU `pvrsrvkm`/`pvr7_compat` 正常加载；电池充电中 `status: 2`（80%）；
  - 墓碑数始终 **100（0 新增）**，GPS 测完已自动下电（`WMT turn off GPS OK!`），`/vendor/bin/zz930-gps-bridge` 无常驻残留进程；
  - `LiveView` 已安装权限只有 `CAMERA`、`ACCESS_FINE_LOCATION` 被授予，`RECORD_AUDIO` 未授予（保持 deny），`appops` `RECORD_AUDIO` 为 `deny`。

## 10. 继续推进记录（14:00–15:00）：指纹物理存在性硬件铁证、`adb` UDC 假死自愈工具与 GNSS 辅助星历实测

在用户“继续推进，不要停”指令下继续推进剩余未打通项。所有探索均遵守零 MIUI 闭源二进制运行时原则，不碰音频/不授 `RECORD_AUDIO`，不保存/外传图像与坐标，不碰 `recovery`(`p2`)，测后完整恢复持久内核与持久环境。

### 10.1 指纹（Goodix）：硬件级探测证实本机主板物理未贴装指纹芯片

- **调查起因**：4.19 官方固件 `dandelion.dts` / `dtbo.img` 中 `spi0`（`spi@1100a000`）下配置了 `fingerprint@0`（`goodix,goodix-fp`，GPIO172 reset，SPI 8MHz，`status="okay"`），而本机 7.3.8 设备树将 `spi@1100a000` 设为 `disabled`（同机 `spi@11013000` 触摸屏正常挂在 `spi3.0` 上）。此前只能依据 DT 判断“未开总线”，不能区分“芯片在但没开驱动”还是“板子上没芯片”。小米官方 4.19 开源包中也未包含闭源 `dandelion/cust.dtsi`。
- **干净验证方法（纯临时测试，不持久改动）**：
  1. 复用上游 7.3.8 已内建 `CONFIG_SPI_MT65XX=y` 与 `CONFIG_SPI_SPIDEV=y`（`.config` 零改动），只在临时测试内核 DT 中开启 `spi@1100a000`（`compatible = "mediatek,mt6765-spi"`，pinctrl 复用 `GPIO155/156/157/158` func1 即 `SPI0_MI/CSB/MO/CLK`，子节点 `compatible = "rohm,dh2228fv"` 以匹配上游 `spidev.c` 白名单生成 `/dev/spidev0.0`）。
  2. 自写零像素/纯协议探测程序 `spidev_fp_probe`（freestanding ARM64 静态小型程序，无 `read` 像素、无网络），严格复刻 4.19 原厂 Goodix 驱动 `gf_spi_tee.c` 的开机复位与读芯片 ID 协议：
     - 复位：GPIO172 拉低 5ms → 拉高并等 80ms；
     - SPI mode 0、8MHz；两段式读取（第 1 段发 `{0xF0, addr_hi, addr_lo}`，第 2 段发 `{0xF1, ...}` 并从 RX 偏移 1 读数据）；原厂合法 ChipID 应为 `0x12A4` 或 `0x12A1`。
  3. 测试后源码和设备树 `finally` 自动恢复并重链原内核，`out/arch/arm64/boot/Image` 字节级恢复为原 SHA；手机 `p33` 刷回持久版 `df53d8d9...` 并优雅热重启回持久 Android。
- **真机实测结果（两次启动测试，第二次完整采集，`camera-align/spifp_test_result.txt`）**：
  - 临时内核 **106.1s 正常启动进 Android**（`sys.boot_completed=1`）；`spi-mt65xx` 成功绑定 `spi@1100a000`，生成 `/dev/spidev0.0`，`GPIO155–158` 在 debugfs `pinmux-pins` 中精确显示为 `1100a000.spi function func1`；相机 `provider` 与 `cameraserver` 同时保持 `running`。
  - 2 大轮 4 小组 SPI 读取（Method A 分开 CS、Method B 一次 `SPI_IOC_MESSAGE(2)` 合并 CS、寄存器 `0x0000` 与 `0x4220`），`SPI_IOC_MESSAGE` 返回码分别为 `8` 和 `11`（全部字节正常发送成功），但 **MISO 数据线回读每一个字节都是 `0xFF`**（如 `rxA` 全 `ff`、`rxB2` 全 `ff`）——没有任何从机在总线上拉低数据线应答，芯片 ID `0x12A4`/`0x12A1` 完全不存在。
  - 测后 GPIO172 自动 unexport、恢复 `MUX UNCLAIMED`，墓碑 `100 → 100` 零新增。
  - **结论**：MISO 恒上拉全 `1`、零从机响应意味着**本台国行红米 9A（`MT6762G`/`dandelion` 无指纹版）主板上物理未贴装汇顶指纹模组**；4.19 DT 中的 `goodix-fp` 只是多 SKU 共用模板节点，原厂 4.19 Goodix 驱动在这块板上 probe 读 ChipID 同样会失败退出。因此**无需也不应再为其移植私有 TEE 指纹栈**，问题已用真机总线波形级证据彻底关闭；用户亦已明确确认本机没有指纹。

### 10.2 Windows `adb` 在 UDC 重绑后“假死”的根因确认与自愈工具

- **现象与根因**：多次热重启后出现“Windows 设备管理器/USB PnP 显示 `Android Composite ADB Interface` 状态 `OK`、COM35/COM36 串口都在、COM35 串口实时日志显示手机已 `sys.boot_completed=1`，但 `adb devices` 为空”的假死。
  - 用 `ADB_TRACE=usb` 抓包确认：只要干净杀掉所有 `adb.exe` 并重启 `adb start-server`，新 server 立刻成功枚举 `\\?\USB#VID_1D6B&PID_0104&MI_04...` 并在 1ms 内完成 ADB banner 握手上线 `<DEVICE_SERIAL> device`。根因是 `t208-adb.sh` 在 `sys.boot_completed=1` 时重绑 USB UDC，旧 `adb` server 的 USB 传输端点句柄处于陈旧状态而不再重扫。
  - COM35 内核控制台也可用纯 Win32 `ctypes` 读取（注意必须把 `kernel32.CreateFileW.restype` 设为 `c_void_p`/`HANDLE`，否则 64 位句柄 `-1` 与 `wintypes.HANDLE(-1).value` 的无符号 `0xFFFFFFFFFFFFFFFF` 比较不相等，导致误判句柄有效）。
- **持久工具**：新增 `<WORK>/t211-swarm\day930\live930\tools\robust_adb_reboot.py`（纯新增工具，不在 `P_DROPINS` 中、不影响回滚）：
  - `--wait-only`：若 30 秒未见 `adb` 设备自动重启主机 `adb` 服务；检测到 `sys.boot_completed=1` 后等 6 秒让 `t208-adb.sh` UDC 重绑完成，再主动重启一次 `adb` server 做干净握手。
  - `--reboot-android`：先调持久脚本 `/vendor/bin/zz930-reboot-android` 优雅热重启（自带 `sync`），再执行上述 `--wait-only` 健壮等待。
  - 已在 SPI0 两轮测试中实测两次均在 **106.0s / 106.1s** 稳定上线并返回正确内核版本。


### 10.3 GNSS 长会话“第 240 秒必停”根因定案与持久 900 秒桥修复

- **现象**：两次独立的 360 秒 GNSS 会话均出现完全相同的诡异现象——测量周期 `epochs` 在**整第 240 秒**停止增长，连芯片 1Hz 周期帧也不再到达；用 `multiprocessing` `spawn` 真子进程隔离 `batch_poll` 批解算后依然精确停在 240 秒，彻底排除 PC 端解算器阻塞。
- **根因**：手机端 TCP↔`/dev/stpgps` 桥程序源码 `<WORK>/t211-swarm\camera-align\gnss_bridge\gps_bridge.c:129` 有一条硬编码会话寿命限制 `if (now_ms() - t_start > 240000UL) break;`——客户端连上满 240.000 秒时桥会**主动关闭 `/dev/stpgps` 并退出**（触发 `WMT turn off GPS OK!` 给 GPS 下电），因此之前所有测试的数据链路都在第 240 秒被我们自己切断。
- **修复并持久化**：将上限改为 `900000UL`（15 分钟，TCP 断开仍立即 `close` 自动下电的安全机制原样保留），重新交叉编译并部署到手机 `/vendor/bin/zz930-gps-bridge` 及持久源 `<WORK>/t211-swarm\day930\live930\persist\zz930-gps-bridge`，SHA-256 为 **`f360f0ac386a8199d23cec4e4a74959bacfd55fd50c1b27e6d301606a6fa8aaf`**。升级后多轮 240s / 360s 会话均**满周期完整跑完（`epochs=240/240`、`360/360`）**。

### 10.4 GNSS 预载星历/搜索策略/离线回放攻关、指纹物理关闭及全系统终验

#### A. 指纹模组物理结论（SPI0 真机波形级证据，详见 §10.1/§10.2）
- 在临时开启 `spi@1100a000` 并正确复用 GPIO155–158 的测试内核下，`spi-mt65xx` 成功生成 `/dev/spidev0.0`；按原厂 `gf_spi_tee.c` 协议复位 GPIO172 并做两段式 SPI mode 0 8MHz 读芯片 ID（`SPI_IOC_MESSAGE` 返回码正常 8 / 11），**MISO 回读所有字节全为 `0xFF`**（无从机拉低应答）。该测试也严格恢复了原 `p33`（`df53d8d9...`），不持久保留 `spi0` 配置。
- 结论：这台国行红米 9A 主板**物理未贴装 Goodix 指纹模组**（4.19 DT `goodix-fp` 为多 SKU 共用节点），原厂 4.19 驱动在此板上同样无法通过 ChipID 校验。此项非软件缺失，正式关闭；结合用户明确确认“这台设备没有红外，也没有指纹”，发布分支不启用指纹 HAL/驱动，也不将其列为待恢复功能。

#### B. GNSS 预载广播星历与工具链完善
- **公开广播星历下载打通**：`https://igs.bkg.bund.de` SSL 握手超时，改用**普通 HTTP `http://igs.bkg.bund.de/root_ftp/IGS/BRDC/<year>/<doy>/`** 成功下载当日 `BRDC00WRD_S_20263650000_01D_MN.rnx.gz`（370,438 字节，32 颗 GPS + 27 颗 GLONASS 星历有效），本地路径 `<WORK>/t211-swarm\camera-align\brdc_today.rnx.gz`。工具已内置自动下载与本地缓存（`--brdc` 可指定本地路径）。
- **工具改进（均持久保存于 PC，坐标不打印、不落盘、不做假定位注入）**：
  - 主工具：`<WORK>/t211-swarm\day930\live930\tools\gnss_live_agps_feed.py`（默认 `cold_focus` 模式，支持 `cold_ranked` 与 `assisted` 对照）：
    - 预载 32 颗 GPS 广播星历进 `d.nav`（卫星一锁到 `state=0x40` 立即可用轨道，无需从天空花数分钟解电文）；
    - `cold_focus` 把盲搜池从 24 颗收缩到 **≤12 颗动态强星聚焦池**（当前锁定星置顶 → 历史多次锁定或多次 `0x20+` 拉入的强候选常驻前排高频重访 → 按粗位置仰角排序补新星），让芯片对强信号候选的驻留/重访密度提升一倍；
    - 修复 `ogps` 原生 `tail()` 把 `FE03 sub 1` 长度字节写死为 `0x2E`（46 字节）而列表最多 24 颗（48 字节）的硬编码不一致问题（自定义精确 `tail` 按 `2*len` 写长度，其余 housekeeping 命令与原生完全一致）；
    - 解算侧同时保留 `ogps` 原生 `batch_poll`（改为独立 `spawn` 子进程跑，不拖慢 1Hz 主循环）并增加纯伪距 `solve_abs_alt` 滑动窗一致检验：任何周期有 ≥3 颗 `state=0x40` 同时锁定即计算一次候选，**只有 `pr_rms < 80m`、地球半径/海拔合理且在 20 秒滑动窗内 ≥3 次解算位置两两相差 <3 km 时**才调用 `ogps` 原生 `report_cold_fix` 切入 EKF 辅助跟踪，把真实定位经 HAL `LOC` 协议送入 Android `LocationManager`。解算结果仅核对卫星数、残差（米）与一致性距离（米），坐标数值从不打印也不保存。
  - 记录与离线回放工具（纯 PC 离线分析，数据来自真机原始 STP 帧）：`camera-align/gnss_record_session.py`（原始帧录制，存 `gnss_session_rec.jsonl`，2414 帧 / 335KB）、`replay_full_offline.py`（按 `PLAIN`/`descramble` 正确解转义后回放——首次回放为空是因录制存的是含 `0xCA` 转义的原始 `f.payload`，加 `descramble` 后立即解出全部 1216 条 GPS `FE29`）、`analyze_per_prn_locks.py`（逐星锁定时段与 C/N0 分析）。

#### C. GNSS 实测数据与室内信号物理结论
- **能力侧已实证**：
  - 更换 900s 桥后，芯片在新工具下实现 **360/360 周期完整运行不中断、`FE29` 测量帧数千帧 0 CRC 错误**；
  - 最佳会话实测达到 **最多 6 颗卫星同时 `state=0x40` 锁定、11 颗同时跟踪**；Android 官方 `GnssStatus` 星况回调实时报出 **`used=3`（3 颗用于定位）与 `max_cn0=27.0`**，累计星况回调超千次；Android 系统 `GNSS_KPI` 累计收到数百至近 800 条 `CN0` 报告（例如 `Number of CN0 reports: 772`、Top 4 Avg CN0 均值 20.13 dB-Hz）。
- **为什么室内暂未出坐标 fix（如实结论）**：
  - 离线逐星回放显示，室内卫星信号 C/N0 长期只有 **20–28 dB-Hz**（自由空间户外通常 40+ dB-Hz，`opengps` 作者 README 标注的“13 秒锁 5 星”也是 **Outdoors 户外**实测值）。芯片码/载波环在 20–24 dB-Hz 仍能短暂拉入（大量 `0x20–0x3f` 拉入态），但 `0x40` 锁定要求 **50bps 导航电文连续比特同步与帧同步无误码**，在 20–24 dB-Hz 下误码率高，只有室内多径信号短暂抬升到 26–28 dB-Hz 的“干净窗口”才能帧同步：例如一场 240 秒录制里 PRN 30 在 `51–238s` 累计锁定 89 个周期、PRN 21 在 `156–239s` 锁定 33 个周期、PRN 15 在 `128–141s` 锁定 7 个周期，而单周期同时锁定直方图为 **`0` 颗 129 个周期、`1` 颗 86 个周期、`2` 颗 25 个周期**（该场无 ≥3 颗同锁周期，解算器严格拒绝出欠定假坐标）。而另一场不同多径窗口曾达到 6 颗同时 `0x40`。
  - `cold_focus` 360 秒整轮实测结果（15:34 完成）：360/360 周期、1535 帧 `FE29` **0 CRC 错**、峰值 C/N0 **28.0 dB-Hz**、峰值同时跟踪 5 颗、向 HAL 发送 749 条 `SV` 星况上报、Android KPI `Number of CN0 reports: 772`；该轮室内未凑齐 ≥3 颗同锁（`cons_tested=0`），**`real_fixes=0`、`last location=null`（坚持零假定位）**。测后 GPS 自动下电 `WMT turn off GPS OK!`、桥进程干净退出、LiveView 自动恢复 `live_fps_30` 预览。
- **用户在窗边/户外一键使用方式**：
  - 将手机放在**窗边或户外开阔处**，在电脑上执行：
    `python -u <WORK>/t211-swarm\day930\live930\tools\gnss_live_agps_feed.py --seconds 360`
  - 工具会自动检查/加载 `gps_drv.ko`、推起回环 TCP 桥、下载/复用今日公开星历、启动 `LiveView` 的真实 GPS 订阅并把真实解算出的定位送入系统 `LocationManager`（所有能请求定位的 App 都会自动收到标准位置回调）；测完自动关桥给 GPS 下电并恢复相机预览。

#### D. 15:36–15:38 全系统持久终验与临时文件清理（全绿）
- **持久完整性核验**：`tools/verify_persist.py` 退出码 0：**55/55 持久文件 SHA-256 与 PC 源完全一致（mismatch=0）**，持久 `boot`（`p33`）为 `df53d8d9d1d78cd6036a6e7d44ec2efc9f80d0df23e71b48571c8c23703a70d1`（`OK`），`recovery`（`p2`）为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`（`OK`）。`--rollback` 回滚链路（`tools/rollback_all.py`）依然完整兼容。
- **进程与守护**：该轮测试现场快照中，`ps -A` 核实的自研 AIDL HAL 服务在线记录为 `zz930-gnss-service` PID 196、`zz930-lights-service` PID 205、`zz930-vibrator-service` PID 207，另含当时仍属实验性的 `zz930-ir-service` PID 203（后续确认本机物理无红外硬件，发布分支已移除该服务及全部 IR 文件，不再计入发布分支，见 §5.2）。注意在 Android toybox 里 `pgrep -x` 受 15 字节 `comm` 截断影响对长名字会漏匹配，查进程应用 `ps -A`。GPS TCP 桥在无连接时空闲为 `0` 个进程，`gps_drv` 模块常驻已加载，持久内核模块（含 `wmt_drv`、Wi-Fi/BT 各模块、`dandelion_normal_reboot`、`mt6357_auxadc`、`gps_drv`）正常在册，GPU `pvrsrvkm,pvr7_compat` 正常加载。
- **功能在线指标**：`sys.boot_completed=1`；Wi-Fi `enabled` 并连接 `<OPEN_AP>`；蓝牙 `state: ON`（`22:67:65:00:00:43`）；充电 `status: 2`（level 67%）；背光联动正常（设置值 `255` ↔ 硬件 `2047`）；相机 `Number of camera devices: 1`，`provider`/`cameraserver` 均 `running`，`LiveView` 前台预览 `content-desc="live_fps_30_shots_0_w_1280_h_960"`，CAMSV 累计 `sof=35,921, done=35,895, errors=0, recover=0`。
- **红线与隐私核验**：`DCIM_PHOTOS=0`（零照片落盘），墓碑计数 `TOMB_COUNT=100`（全程零新增崩溃），`LiveView` 运行时权限只有 `CAMERA`、`ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`（**完全没有声明或授予 `RECORD_AUDIO`**，`appops` 也是 `RECORD_AUDIO: deny`），功放 GPIO153 保持 `out lo`（`wmt_drv` 从未 `rmmod`）。
- **临时文件清理**：清理了 `/data/local/tmp/` 下首轮 SPI0 遗留的 `spidev_fp_probe` 及旧脚本遗留的 `persist_restore.img`（64MB 测试镜像，正式持久镜像 PC 端已完整保留）并执行 `sync` 落盘核验（两项均已确认不存在）；历史遗留文件 `/data/local/tmp/alsa_tool`（2026-12-26）按既定纪律原样保留未动。
