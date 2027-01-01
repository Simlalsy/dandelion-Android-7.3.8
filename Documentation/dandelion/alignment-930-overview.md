# dandelion-930 分支总览与上手指南

> 红米 9A（`dandelion` / MediaTek MT6765）Linux 7.3.8 内核的 `candidate/dandelion-930` 分支说明。
> 本文是上手指南与功能边界速查；逐项根因、寄存器/日志证据与历史快照见配套的 [真机对齐测试报告](alignment-930-test-report.md)。

## 1. 分支定位与基线

`candidate/dandelion-930` 基于已验证的 `candidate/dandelion-219`（`ee2173ae`），测试内核标识为 `7.3.8-userxd+ #930`。目标是在不破坏既有显示、GPU 与正常启动的前提下，把原厂 4.19 已有、且本机硬件确实存在的功能，用**开源用户态 + 上游/开源栈**对齐到 7.3.8 并持久化；不是通用刷机包，也不承诺所有 MTK 私有外设都已恢复。

- **设备树单一真源**：`arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts` 是唯一需要手工修改的板级设备树。修改后必须运行 `scripts/dandelion/sync_fdt.py`（`build.sh` 会自动先执行）重新生成内嵌 FDT 头 `drivers/misc/bringup_fdt_blob.h`，并用 `sync_fdt.py --check` 校验两者一致；不要直接手改生成头文件。
- **GPU DDK ABI 不变**：闭源 `pvrsrvkm.ko` / `pvr7_compat.ko` 按 `7.3.8-userxd+ SMP preempt mod_unload aarch64`、开启 lockdep 的 ABI 构建。不要改变 `LOCKDEP`/`PROVE_LOCKING`/`SMP`/`PREEMPTION`/`MODULE_UNLOAD`，不要把 `LOCALVERSION` 从 `-userxd` 改掉；`CONFIG_MODVERSIONS=n`。测试内核 `.config` SHA-256 为 `b982a03b1b61c85c2d51ca4f9f0d8a5eef8059a5572c6eda5db69467b0068282`，与基线一致。
- **零 MIUI 运行时二进制**：不运行原厂 32 位 MIUI 用户态 `.so`；相机拓扑与寄存器常数只来自 PC 离线反汇编/模拟研究。复用边界是公开开源代码（GPL/Apache-2.0/LGPL 等）与设备上既有的非代码芯片固件映像，仓库不重新分发它们。
- **仓库只收录开源内容**：内核源码、开源 HAL/应用源码、补丁、脚本与文档。**不提交**原厂闭源固件、由原厂库提取的固件记录、GPU 闭源 `.ko`、基线/持久 `boot.img`、`super.img` 或任何分区镜像；部署脚本只读取操作者本机合法持有的副本。
- **测试运行环境**：机内 Redroid 13 `redroid_arm64`（原厂 4.19 对照为 MIUI Android 11 32 位 vendor），使用既有的 `r48` Recovery 作为持久化/回滚脚本的执行环境；Recovery 本身不在本分支修改或发布范围内。

## 2. 本机硬件与功能矩阵

下表区分“基线已有”“#930 已持久”“硬件不存在”“平台未移植”和“未持久启用/未解出”，不要把不同状态混写为“全部功能可用”。

| 功能域 | 状态 | 实测证据与边界（真机持久 Android 下，除注明外） |
| --- | --- | --- |
| 屏幕与触摸 | 基线已有，正常 | Novatek SPI 触摸控制器挂在 `spi3.0`，开机与 UI 点击正常；本分支不改显示/触控基线。 |
| 物理按键 | 基线已有，正常 | 按键输入正常；基线保留 PMIC 8 秒长按电源键硬件复位配置。 |
| 振动马达 | **已持久** | 自研精简 AIDL `IVibrator/default` 驱动内核 `regulator-haptic` 的 `FF_RUMBLE`。50ms 请求回调历时 51ms；闭环后 45ms 请求实测 `elapsed=45ms cb=1`；归档最终回归 500ms 请求 `dur=500 mag=55704 ok=1 → timerComplete elapsed=503ms cb=1`（120ms 请求亦为 120ms）。到时自动断电、0 崩溃。 |
| 屏幕背光 | **已持久** | 自研 AIDL `ILights/default`（`BACKLIGHT`）把系统亮度线性映射到 `0..2047` 写 `/sys/class/backlight/14014000.dsi.0/brightness`。设置 `40→321`、`200→1605`、恢复 `255→2047`，`dumpsys lights` 显示 AIDL 服务在线。 |
| 充电与电量 | **已持久（内核内建）** | `bq256xx_charger` 驱动 `bq25601`（`i2c-5 0x6b`）并修正 VINDPM；MT6357 电量计 `CHARGE_COUNTER` 补丁。`dumpsys battery`：`status:2` 充电、`health:2`、库仑计数非负、电压/温度正常。 |
| Wi-Fi / SoftAP | **已持久** | 64 位开源 `libwifi-hal-dandelion.so` + AOSP 13 `wpa_supplicant` AIDL `ISupplicant/default`：开机自启并自动连接已保存 AP，扫描 8+ BSS，网关 ping 0% 丢包。另支持 AOSP 13 AIDL `hostapd` 在 `ap0` 开 SoftAP 热点（`ro.vendor.wifi.sap.interface=ap0`），跨重启启停、nl80211 信标读回与 Tethering IP 验证通过（见 [Wi-Fi SoftAP 专项报告](wifi-softap-alignment.md)）。 |
| 蓝牙（经典 + BLE） | **已持久** | 以源码加固的 AOSP `btlinux`（HIDL `bluetooth@1.1`）替换模拟器 `.sim`，真硬件控制器开机自动 `state: ON`（自设本地地址 `22:67:65:00:00:43`）。搜索到周边设备（本文脱敏为 `<NEIGHBOR_DEVICE>`），开关循环 0 崩溃、`Bluetooth crashed 0 times`，支持关闭后再开与热重启恢复。 |
| 主摄 hi1337 | **已持久** | 内核 `hi1337` + CSI1→SENINF3 修正 + CAMSV `IMGO_XSIZE` 修复 + 纯开源 `libcamera` simple pipeline / CPU `ipa_soft_simple` 3A。稳定 30fps 预览、1280×960 与 2096×1560 JPEG；20 分钟 soak 35,808 帧、10 分钟 29.69fps，均 `errors=0 recover=0`；`LiveView` 开机预授非音频权限（功耗治理后不自动拉起预览、不强制常亮屏），手动打开后 30fps、退后台释放相机、回前台自动恢复。 |
| 手电筒/闪光灯 | **已持久** | libcamera HAL `set_torch_mode` 写 `/sys/class/leds/sy7803:torch/brightness`（GPIO150），通过 `torch_mode_status_change` 回报；`CameraService` 报 `Has a flash unit: true`，亮灭回调与状态一致。 |
| GNSS 芯片与框架星况 | **已持久；坐标 fix 未解出** | `gps_drv.ko` 首次上机即启动成功：固件 49 片全 ACK，启动命令后 11ms 收到 `FE42`；框架 AIDL `IGnss/default` v2 经由原生 `LocationManager` 与 `GnssStatus` 上报。最佳会话 6 颗同时 `state=0x40` 锁定、11 颗跟踪、`used=3`、系统 KPI 772 条 CN0 报告。室内 C/N0 仅 20–28 dB-Hz，未得到真实坐标：`real_fixes=0`、`last location=null`，坚持零假定位注入。 |
| GNSS 主机解算工具 | 源码已整理；**未在手机端独立验证** | `userspace/gnss/gnss_live_agps_feed.py` 预载 BKG 公开广播星历并做强星聚焦，坐标不打印不落盘；本地 C++ 数学库 `zz930_gnss_local.hpp` 因离线真值验证未通过、为保持 `main` 只含已验证代码而未收录进发布仓库，手机端独立定位亦未上线。 |
| 正常热重启 | **已持久** | `dandelion_normal_reboot.ko` 调 `kernel_restart()` 并写 PMIC RTC 正常重启标志，`ro.boot.bootreason=reboot`；热重启约 95–98 秒直接回 Android，闭环重装后实测 92.1 秒，不落 Recovery。 |
| GPU（闭源 PowerVR DDK） | ABI 兼容，正常共存 | `pvrsrvkm` + `pvr7_compat` 在 `#930` 上 `rc=0` 加载，图形显示正常；闭源模块不入库。 |
| **红外发射（IR）** | **硬件不存在 / 已移除** | 本机物理没有红外发射器（无 IR LED）。早期仅在 PWM GPIO90 验证过 `/dev/lirc0` 波形与临时 `IConsumerIr` HAL 写入，不能发射红外光。发布分支已移除红外 HAL、feature、设备树 `pwm-ir-tx` 节点及 `LiveView` 红外按钮/`TRANSMIT_IR`，不计入可用功能。 |
| **指纹（Goodix）** | **硬件不存在 / 正式关闭** | 本机主板未贴装指纹模组。SPI0 真机按原厂 `gf_spi_tee.c` 复位并读芯片 ID，MISO 全部为 `0xFF` 无从机应答；4.19 DT 的 `goodix-fp` 是多 SKU 共用模板节点。不移植指纹 HAL/私有 TEE 栈，不列为待恢复项。 |
| 加速度/陀螺仪/光线/距离 | 平台级未移植 | 4.19 走 SCP 协处理器专用总线 + Nanohub（`ACCELHUB`/`ALSPSHUB`/`NANOHUB`/`NANOHUB_MTK_IPI`）。主线无该私有栈；AP 侧 6 条 I2C 只读扫描仅充电器 `0x6b` 应答，`sensorservice` 报 `No Sensors on the device`。为避免 `hasSystemFeature` 虚标导致第三方 App 空指针，已用独立 `<unavailable-feature>` XML 取消 `sensor.accelerometer`/`compass` 声明（见 [硬件 Feature 声明对齐报告](hardware-feature-flags-alignment.md)）。 |
| Android 音频应用层 | **未持久启用** | 仅做过严格最小侵入的内核 ALSA 验证：-50dBFS 级别 40ms 播放、150ms 内存采集非零峰值；50 个 mixer 控件逐项恢复原值（`restored_exact=1`），录音只在内存、不保存，未授予任何 App `RECORD_AUDIO`。Android Audio HAL / AudioService 未持久接入，扬声器响度/通话未测。 |
| MicroSD | ✅ 已真机自动挂载并验证 | `mmc@11240000` 已 `okay`，卡槽实插 58.6 GiB SDXC 卡（UHS-I SDR104 / 4-bit / 1.8V）；内核已补 4.19 同款 `CONFIG_EXFAT_FS=y`/`NLS_UTF8=y`，配 `/vendor/etc/fstab.redroid` `voldmanaged` 后原生 `vold` 将 exFAT 主分区自动挂载到 `/storage/<UUID>`（FUSE 对 App 可见）。详见 [MicroSD/exFAT 专项报告](microsd-exfat-alignment.md)。 |
| 相机画质精调 | 可用出图，非专业标定 | 3A 使用开源 `ipa_soft_simple` 通用调谐，未做专业 ISP 标定；`camera_hal.yaml` 的 `rotation: 90` 为默认值，未做屏幕视觉方向确认。 |

### 2.1 关键实测数值索引

以下数字来自真机日志/框架输出，完整上下文见测试报告对应章节：

- **分区完整性**：持久 `#930` `boot`（`mmcblk0p33`）64 MiB SHA-256 `df53d8d9d1d78cd6036a6e7d44ec2efc9f80d0df23e71b48571c8c23703a70d1`；原版 `#219` `boot` `11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d`；`recovery`（`mmcblk0p2`）始终 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`，从未写入。
- **相机纯驱动生产路径**：5 秒开流 `rw=2104 rh=1560 dq=151 good=151`，`irqs=302 sof=151 hw_done=151 done=151 errors=0 recover=0`，约 30.2fps。
- **相机 20 分钟 soak**：连续 20.12 分钟，`sof` 净增 35,808 帧（约 29.7fps），`errors=0 recover=0`；20/20 个采样分钟 provider PID 恒为 191、墓碑零新增；完成 4 轮 1280×960 ↔ 2096×1560 切换；内存快门 38/38 成功。SoC 57.5–61.3°C、电池 31.0–31.7°C，期间每分钟 Wi-Fi ping 0% 丢包。
- **相机 10 分钟复验 soak**：10.11 分钟 `SOF` 净增 18,014 帧（平均 29.69fps），11 个采样点均为前台 `live_fps_30_shots_0_w_1280_h_960`；`errors=0 recover=0`，provider PID 恒为 187，墓碑保持 100（0 新增）；SoC 55.6–60.3°C、电池 30.5–31.0°C。
- **拍照与隐私**：1280×960 内存校验 `n=1 bytes=232577 valid=true dims=1280x960 savedToDisk=0`；2096×1560 连拍两张为 `573997`、`572460` 字节，均有效且 `savedToDisk=0`；`/sdcard/DCIM` 始终 0 文件。
- **持久闭环**：全量回滚 → 原版 `#219` 启动验证 → 重装持久层 → 优雅热重启回归，Stage 1–8 全部通过（退出码 0）；重装后 92.1 秒回到 `boot_completed=1`、`bootreason=reboot`，`LiveView` 自启并 30fps。闭环期间与之后到 12:54 墓碑数恒为 100（零新增）。
- **持久文件哈希**：原始测试现场 12:19 `48/48`、13:57 与 15:38 `55/55` 全部精确匹配（`mismatch=0`）。发布分支去掉 4 个旧 IR 文件后为 **51 个**（38 个基础持久文件 + 13 个相机 drop-in）；历史 55/55 仍作为测试证据保留在报告中。
- **振动/手电**：`VIBHAL startPulse dur=50 ...` → `timerComplete elapsed=51ms cb=1`；`dur=45` → `elapsed=45ms cb=1`；归档 `vib_v3_final_result.txt` 记录 `dur=500 mag=55704` → `elapsed=503ms cb=1`，随后电源恢复 `disabled`。`CameraService` 报 `Has a flash unit: true`，`TORCH_ON=1`/`TORCH_OFF=0`。
- **背光 AIDL**：`dumpsys lights` 为 AIDL `ILights`；开机系统渐变直接写节点；`screen_brightness 40/200/255` 分别映射 `brightness=321/1605/2047`，节点权限 `root:system 0664`。
- **Wi-Fi/蓝牙**：Wi-Fi `Supplicant state: COMPLETED`、可扫描 8+ BSS、网关每次 ping 0% 丢包；蓝牙 `state: ON`、`Bluetooth crashed 0 times`、tombstone 增量 0、ASan/UBSan 33 场景与 QEMU linker 测试通过；`btlinux` 关闭后 fd 净增 0。
- **GNSS 固件与星况**：有效固件记录 63,882B（总记录 63,890B）拆 49 片全部 `FE32` ACK，启动后 11ms `FE42`；早期冷启动 120s+90s 共 631 个 `FE29` 测量帧、0 CRC 错；15:34 `cold_focus` 360/360 周期、1535 帧 `FE29` 0 CRC、峰值 C/N0 28.0 dB-Hz、749 条 `SV` 上报、系统 KPI `Number of CN0 reports: 772`。
- **GNSS 锁定与坐标边界**：最佳会话最多同时 6 颗 `state=0x40`、11 颗跟踪，Android `GnssStatus` 回调 `used=3`、`max_cn0=27.0`；另一场室内 240 秒录制无 ≥3 颗同锁周期，解算器严格拒绝欠定坐标。最终室内 `real_fixes=0`、`last location=null`，没有伪造坐标。
- **热重启**：`ro.boot.bootreason=reboot`，最初实测优雅热重启 95–98 秒直接回 Android；闭环恢复后一次 92.1 秒；`#219` 原版可在回滚后 `sys.boot_completed=1` 正常启动且 GPU 模块正常加载。

## 3. 关键根因与修复对照

| 问题/现象 | 根因 | 修复与落点 |
| --- | --- | --- |
| Wi-Fi HAL 切换失败，日志间隔恰为 1.025s | `/dev/wmtWifi` 为 `0600 root:root`，`wifi` 用户写 `'1'/'0'` 得 `EACCES`；HAL 重试 5×200ms | `zz930hal-prep.sh` 设 `chown 1010:1010`、`chmod 0660` 并保留 root capabilities；只写 `/dev/wmtWifi`，绝不 `rmmod wmt_drv`。 |
| `addStaInterface` 返回 `FAILURE_UNKNOWN (1)` | `wpa_supplicant` 把首个接口 `wlan0` 当作 P2P 控制接口放进 P2P 表，STA 查找失败 | `wpa_supplicant.conf` 加 `p2p_disabled=1`，使 `p2p_init_wpa_s` 保持 `NULL`；HAL XML 目录统一 `0755`。 |
| 重启后蓝牙读地址 `EACCES`，二次开关 4.58s 假上电 | Recovery `umask 077` 建目录成 `0700`；内核 `bdaddr` 复位后 `SET_PUBLIC_ADDRESS` 不触发 `power_on`，旧代码干等 4.58s 超过 Fluoride 约 3s 预算 | `btlinux` 相关新建目录统一 `0755`；`bt_data.cpp` 在 `!(missing & kAddressMissing)` 时走 `readInfoRetry` 快速开用户通道，耗时降到 1.27s。 |
| 蓝牙关闭竞态、fd 泄漏 | 单线程 RPC 池串行阻塞；日志走可常驻 socket 的 `ALOGE` | 线程池改 4，`btIoMutex()` 保护 fd；`snprintf`+`write(2,...)` 写 stderr 经 `stdio_to_kmsg` 进 dmesg，fd 净增 0；ASan/UBSan 33 场景与 QEMU linker 测试通过。 |
| 相机只有 I2C 地址、完全无帧 | `hi1337` 被挂在 CSI0/SENINF1，真实链路是 CSI1 PHY→SENINF3 | 离线 4.19 模型证明 `getMipiSensorPort(0)=1`；`.dts` 新增 `mipi-csi1@11c12000`（4 lane），endpoint 移到 `port@1`，`sync_fdt.py` 同步内嵌 FDT。真正 `mux0` 测得 `0x08380618`（2104×1560），4 条数据 lane 全部高速。 |
| 数据到 CAMSV 后 `IMGO_ERR`、不前进 | `mtk_camsv_mt6765.c` 把 `IMGO_XSIZE` 写成 bytes-per-line−1=`2629`，应为像素宽−1=`2103` | 改为 `l_xsize = (w * fmtinfo->w_factor) - 1U`；生产驱动 5s `dq=151 good=151`，30.2fps，`errors=0 recover=0`。M4U 端口白名单 `0x6c` 与 IOMMU 检查保留。 |
| 预览/拍照用户态崩溃 | `SharedFD` 误关未 dup 的原始 fd；debayer 错误路径不通知 pipeline；JPEG 目标用错源像素格式致 `numPlanes()==1` 断言 | `libcamera` 补丁：正确 `dup` 所有权、失败分支发 buffer-ready、`camera_stream.cpp` 用 `camera3Stream_->format` 得单平面 `MJPEG`；CPU 3A 线程 `8→4`，provider CPU 降至 169%，SoC 约 61–63°C 降到 57.7°C。 |
| 拍照过曝/增益不符 hi1337 | 注释误抄指数模型；原厂为线性增益 | `CameraSensorHelperHi1337`：`reg_gain = gain/4 - 16`，BASEGAIN=64（64=1x、1024=16x、步长 4），限幅 `[64,1024]`；logcat `gain 1-16`。 |
| 振动 HAL 无现成实现 | 内核只提供 `event3` 的 `FF_RUMBLE`，Android 默认 HAL 不认 | 精简 AIDL v2 服务用 `EVIOCSFF`+`EV_FF`；三重防长震：内核 `replay.length`、服务定时器、进程退出关 fd。 |
| 系统亮度设置不改变物理背光 | 原厂无 AIDL/HIDL light HAL，框架退回假灯对象 | 自研 `ILights/default` 映射 0–255 到 0–2047 写 DSI 背光节点；.rc/VINTF 持久化，`zz930hal-prep.sh` 设节点 `root:system 0664`。 |
| 充电电流受限于电脑 USB | `bq25601` 默认 VINDPM 4.6V 高于 USB 约 4.58V | `charger@6b` 的 `input-voltage-limit-microvolt` 改 4.2V；电量计补 `CHARGE_COUNTER`。 |
| GNSS 前几轮上电失败 / 主机收不到数据 | 固件记录被截断；Windows `adb.exe` 把二进制流中的 `0x1A` 当文本 EOF | 采用精确 63,890B（有效 63,882B）记录，按 1400B 块拆成 700/700，共 49 片；改走手机回环 `127.0.0.1:39420` 的 TCP→`/dev/stpgps` 桥，完全绕开 Windows adb stdin。 |
| GNSS 长会话总在第 240 秒停止 | `gps_bridge.c` 硬编码 `now_ms() - t_start > 240000UL` 主动关设备下电 | 上限改 `900000UL` 并持久部署（桥 SHA `f360f0ac...`）；240s/360s 会话完整跑满，TCP 断开立即下电机制保留。 |
| 私有传感器无法直接挂 IIO | 芯片在 SCP 专用总线，由 Nanohub 固件经 IPI 代理，不在 AP I2C | 属平台栈缺口，未强行在 AP 总线上模拟；如实标为未移植，避免错误写总线损坏外设。 |
| 热重启误入 Recovery / Windows adb “假死” | pid 命名空间拦截重启路径；UDC 重绑后 host adb 持陈旧端点句柄 | `dandelion_normal_reboot.ko` 调内核 `kernel_restart()` + RTC mark；主机侧 `tools/persist930/robust_adb_reboot.py` 在 UDC 重绑完成后重启 adb server 重建握手（报告 §10.2）。 |

### 3.1 核心代码与补丁索引

- **内核设备树**：`.dts` 中 `mipi-csi1@11c12000`、`num-lanes=<4>`、`clock-lanes=<2>`、`data-lanes=<1 3 0 4>`，`i3cam_seninf_ep` 放到 `port@1` 并更新 `phys`/`phy-names`；重生成 `bringup_fdt_blob.h` 后编译。
- **CAMSV 驱动**：`mtk_camsv_mt6765.c` 的 `l_xsize = (w * fmtinfo->w_factor) - 1U` 是帧完成核心一行；临时 `lab0..lab11` 实验参数已全部清除，交付为原生中断/recover 生产路径。
- **libcamera 开源补丁**：12 个源文件改动归档为 unified diff `libcamera-local-changes.patch`（13,342 字节）；关键为 `camera_device.cpp`（fd `dup`）、`camera_stream.cpp`（JPEG 目标格式）、`debayer_cpu.cpp`（错误路径通知）、`camera_sensor_helper.cpp`（hi1337 线性增益）、`camera3_hal.cpp`/`camera_capabilities.cpp`（手电筒）、`configuration.yaml`（`threads: 4`）。
- **内核补丁归档**：`kernel-dts-csi1-changes.patch`、`kernel-camsv-xsize-and-cleanup.patch` 与 `libcamera-local-changes.patch` 为 review/重放提供纯 LF unified diff；公开仓库的源码以最终入库文件为准。
- **用户态 HAL**：`VibratorFf.cpp`（`regulator-haptic`→AIDL）、`zz930_lights.cpp`（背光）、`zz930_gnss.cpp` + `zz930_gnss_local.hpp`（GNSS AIDL/数学库）、`btlinux` 加固源码、`LiveView` Java 源码；分别在 §4 对应目录。

## 4. 源码目录导览

| 仓库路径 | 内容 |
| --- | --- |
| `arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts` | 板级设备树单一真源：hi1337 CSI1/SENINF3 endpoint、CAMSV/M4U、充电/背光/触控等；**不含 `pwm-ir-tx` 红外节点，`goodix-fp` 未启用**。 |
| `drivers/misc/bringup_fdt_blob.h` | 由 `.dts` 生成的内嵌 FDT（`bringup_fdt_override.c` 使用），禁止与 `.dts` 脱节。 |
| `scripts/dandelion/sync_fdt.py` | `dtc -I dts -O dtb`（不带 `-@`）从 `.dts` 重新生成内嵌 FDT，`--check` 只校验。 |
| `drivers/media/i2c/hi1337.c` | hi1337 后摄传感器驱动。 |
| `drivers/media/platform/mediatek/isp/mtk_camsv_mt6765.c` | CAMSV 驱动：`IMGO_XSIZE` 像素宽度修复、M4U DMA 安全检查与原生中断/recover 路径。 |
| `drivers/power/supply/bq256xx_charger.c`、`drivers/power/supply/mt6357-gauge.c` | 充电器 VINDPM 修正与 MT6357 电量计 `CHARGE_COUNTER` 支持。 |
| `drivers/staging/mtk-connectivity/` | WMT/Wi-Fi/BTIF 等连接子系统内核源码；配合 `gps_drv` 等同树模块。 |
| `configs/dandelion-7.3.8.config` | 7.3.8 基线内核配置；保持 GPU DDK ABI 与 lockdep 等不变量。 |
| `scripts/dandelion/build.sh`、`pack_boot.py`、`verify_boot.py` | 构建内核/DTB/同树模块、用本地基线 `boot.img` 仅替换内核打包、校验打包产物与内嵌 DTB。 |
| `userspace/hal/lights/` | 背光 AIDL `ILights/default`：`zz930_lights.cpp`、构建脚本、`.rc`/VINTF 片段。 |
| `userspace/hal/vibrator/` | 振动 AIDL `IVibrator/default`：`VibratorFf.cpp`、自测与 `.rc`/VINTF；驱动 `regulator-haptic` `FF_RUMBLE`。 |
| `userspace/hal/wifi/` | 开源 Wi-Fi HAL 适配补丁（`d9a-219-fw.patch`、`dandelion-gen4m.patch`、`wmt-power.patch`）、`wpa_supplicant` 配置与启动片段。 |
| `userspace/hal/bt-btlinux/` | 加固版 AOSP `btlinux` HIDL 1.1 源码/补丁（`bt_data.cpp`、`btlinux_data.inc` 等）、构建与验证脚本；真硬件替代 `.sim`。 |
| `userspace/hal/gnss/` | GNSS 框架 AIDL `IGnss/default` v2 服务源码 `zz930_gnss.cpp` 与持久配置 `zz930-gnss.rc`、`zz930-gnss.xml`、`android.hardware.location.gps.xml`；接收回环口真实 `LOC` 后投递 `gnssLocationCb` 并周期上报星况，绝不假注入位置（坐标解算由 `userspace/gnss/` PC 端开源工具完成）。 |
| `userspace/apps/liveview/` | `LiveView`（`com.dandelion.liveview`）源码：仅申请 `CAMERA`、`VIBRATE`、`ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`（`RECORD_AUDIO` 保持 `deny`、无红外权限）；固定 `content-desc` 按钮 `btn_shutter`/`btn_torch`/`btn_flash`/`btn_zoom`/`btn_res`/`btn_vib`，有对焦马达时显示 `btn_focus`、双摄时显示 `btn_switch_camera`；支持 `--ez gnss_test true` 不打开相机的前台 GNSS 订阅测试模式。 |
| `userspace/gnss/` | PC 主机 GNSS 工具：`gnss_live_gnss_only.py`（推荐，前台 `gnss_test` 订阅、多求解器交叉验证、结束绝不重拉相机而是熄屏下电）、`gnss_live_agps_feed.py`、`gnss_live_feed.py`、`gnss_tcp_client.py`、固件哈希提取工具 `extract_gps_fw.py`、自测试 `test_gnss_tools.py`，以及设备端桥源码 `gps_bridge.c`（900 s 会话上限）。 |
| `tools/persist930/` | 持久化/核验/回滚工具：`persist_device.py`、`rollback_all.py`（依次回滚相机层、受管 SD fstab、hostapd drop-in 与硬件 feature XML 后再回滚基础层）、`verify_persist.py`、`camhal_layer.py`（相机层回滚，支持 `p41` manifest 与已知 drop-in 精准回滚）、`hostapd_layer.py`（SoftAP `hostapd` drop-in 回滚前 SHA 核验与清理）、`feature_xml_layer.py`（硬件 feature XML drop-in 回滚前 SHA 核验与清理）、`adb_session.py`、`robust_adb_reboot.py`、`persist_files/`（文本持久文件源）。 |
| `Documentation/dandelion/` | 本总览、专项报告（`camera-4p19-alignment.md`、`front-camera-gc5035-alignment.md`、`power-charging-4p19-alignment.md`、`gnss-alignment.md`）以及 `alignment-930-test-report.md`（原始测试证据与历史修订快照）。 |

## 5. 构建、部署与回滚安全须知

### 5.1 构建与打包校验

依赖与基线一致：WSL（如 Ubuntu-24.04）中的 `clang`/`ld.lld`、`dtc`、`bc`、`flex`、`bison`、`libssl-dev`、`python3`。流程：

```bash
# 在仓库根目录；build.sh 会先同步并校验 .dts -> bringup_fdt_blob.h
python3 scripts/dandelion/sync_fdt.py --check
KBUILD_BUILD_VERSION=930 bash scripts/dandelion/build.sh /root/src/dandelion-out

# 仅用本机合法持有的基线 boot.img；仓库不分发任何 boot.img
python3 scripts/dandelion/pack_boot.py --selftest --baseline <基线boot.img>
python3 scripts/dandelion/pack_boot.py --baseline <基线boot.img> --kernel <OUT>/arch/arm64/kernel/Image --out <输出boot.img>
python3 scripts/dandelion/verify_boot.py <输出boot.img> --baseline <基线boot.img> --dtb <OUT>/arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dtb
```

产物为 `OUT/arch/arm64/kernel/Image`、`mt6765-redmi-dandelion.dtb` 及同树模块。打包只替换 `gzip -9 mtime=0` 的 Image，逐字节保留 ramdisk、`/init`、cmdline 与尾部 DTB。原测试持久 `#930` 镜像 64 MiB SHA-256 为 `df53d8d9d1d78cd6036a6e7d44ec2efc9f80d0df23e71b48571c8c23703a70d1`，原版 `#219` 备份为 `11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d`；自行重编不保证时间戳/哈希逐字节相同，必须用 `verify_boot.py` 验证自己的产物。

### 5.2 部署红线

1. **只写 `boot` 分区 `/dev/block/mmcblk0p33`**（以及既有的用户 data 测试路径）。绝不写 `recovery`（`mmcblk0p2`）、`preloader`、`lk`/`lk2`、`tee`、`boot0`/`boot1` 或 GPT。原测试中 `recovery` 64 MiB SHA-256 全程为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`，从未写入。
2. 每次写 `boot` 后做 64 MiB 完整回读 SHA-256 比对；持久化/回滚脚本只在既有的 `r48` Recovery 中运行（通过 `zz930-reboot-recovery` 优雅进入，不在 Android 内直接 `reboot recovery`）。
3. **不要 `rmmod wmt_drv`**。Wi-Fi/蓝牙开关只经 HAL 写 `/dev/wmtWifi` 或标准 mgmt 接口；卸载 `wmt_drv` 会导致 `kthread_stop` 内核态卡死。
4. **不碰音频录音权限**：不给任何 App 授予 `RECORD_AUDIO`，保持 `appops ... RECORD_AUDIO deny`；不启用 Android Audio HAL/AudioService。测试产生的内存音频不落盘，混音器已逐项恢复。
5. **保持 GPU DDK ABI**：不更改 `LOCKDEP`/`SMP`/`PREEMPT`/`MODULE_UNLOAD`、`LOCALVERSION` 与 `.config` 不变量；不把闭源 GPU `.ko`、原厂固件或镜像提交到仓库。
6. **不启用来历不明的总线探测/写操作**：SCP 传感器不在 AP I2C 上，不做 AP 侧盲目初始化；SPI0 指纹测试内核配置不持久保留。

### 5.3 `verify_persist.py` 与回滚顺序

- **只读核验**：`tools/persist930/verify_persist.py` 只对设备执行 `sha256sum`，核验基础持久层文件（`persist_device.py` 管理 38 个新增文件）及 `boot`（`p33`）/`recovery`（`p2`）哈希，不写任何文件。若另存了历史 `camhal-state.json` 快照则追加其中记录的相机文件校验；不提供快照或传 `--skip-camera` 时只核验基础层（当前相机层的精确文件 SHA-256 清单与核验见 `userspace/hal/camera/README.md`）。
- **历史快照口径**：报告中的 `48/48`（12:19）、`55/55`（13:57、15:38）是原始测试现场实测，55 个中含 4 个后已移除的旧 IR 实验文件；发布分支为 51 个（38 基础 + 13 相机），不要用带 IR 的旧快照要求发布分支 55/55。
- **正向安装**：在 `r48` Recovery 中用 `persist_device.apply_persist()` 部署基础持久层后，进入 Android 用 `userspace/hal/camera/install_device.sh` 安装 libcamera 相机用户态与前摄模块。`install_device.sh` 首次安装会把旧文件备份到持久私有目录 `/data/vendor/cam930_backup`（`0700`）并写 `manifest.tsv`（记录每个文件安装前是否存在）与 `created_dirs.txt`。发布仓库只含源码/补丁/配置与脚本，不附带预编译 `.so`/`.ko` 二进制、`persist-state.json` 等机器运行态文件或分区镜像。
- **完整回滚入口**：`tools/persist930/rollback_all.py` 自动按“先相机层、后基础层”执行——① Android 内 `pm uninstall com.dandelion.liveview`；② `zz930-reboot-recovery` 优雅进入 Recovery 并做分区 precheck；③ **先回滚相机层**（Recovery 挂载 `p41` 上 `camhal_layer`：显式指定 `--camhal-state` 时按旧快照回滚；否则优先读取 `p41` 上的 `/data/vendor/cam930_backup/manifest.tsv` 恢复原备份并删除新增文件；若相机是手工部署无 manifest，则调用 `camhal_layer.rollback_known_dropins()` 按已知相机 drop-in 清单精准移除相机文件并结合 `pre_lists` 保护原有库，绝不触碰基础层自有的 `zz930hal-prep.sh`）；④ 执行 `persist_device.rollback()` 恢复 `libwifi-hal.so` 与 `.sim.rc`、删除基础新增项、核对 5 个 `DIR_LISTS` 目录列表与受保护文件 SHA 后刷回 `#219` `boot` 并 64 MiB 回读校验（`recovery` `p2` 从不写入）；⑤ 可选 `--boot-android` 进入原版 Android。
- **重要**：不要跳过相机层直接单独调用 `persist_device.rollback()`。如果 `/vendor/lib/modules-930/` 里残留相机层的 `gc5035.ko`，基础层 `rmdir vendor/lib/modules-930` 会因目录非空报错退出；如果 `/vendor/etc/init` 里残留 `dandelion-camera.rc`，目录列表比对也不匹配——两者都会让基础层在改了一半 `p41` 后中止。当前 `rollback_all.py` 默认先处理相机层正是为了消除这一断层；`--skip-camera` 仅供明确确认无相机残留的高级场景使用。

### 5.4 从旧 IR 实验快照升级的注意

早期测试机现场（报告中的 48/48、55/55 快照）曾装过临时红外 HAL。发布分支确认本机无红外硬件并移除了 `persist_device.py` 清单中的 4 个 IR 文件：

- `/vendor/etc/init/zz930-ir.rc`
- `/vendor/bin/zz930-ir-service`
- `/vendor/etc/vintf/manifest/zz930-ir.xml`
- `/vendor/etc/permissions/android.hardware.consumerir.xml`

**旧机器不要直接在新清单上覆盖 apply**（旧文件不在新清单内，会留下残余并使目录快照/核验不一致）。两种正确做法：

1. 用能识别旧快照的旧工具包先做一次干净完整回滚到原版 `#219`，再按发布分支重新安装；或
2. 在 Recovery 中先清理上述 4 个旧 IR 文件，再执行发布分支的 `apply`。

Android 侧还应**卸载旧版 `LiveView` 后重装本分支的新版 APK**（旧包仍带红外按钮与 `TRANSMIT_IR`），确认 `pm list features` 不再含 `android.hardware.consumerir`，`pm dump`/`appops` 中无 `TRANSMIT_IR` 与 `RECORD_AUDIO` 授权。完成后重启，`verify_persist.py` 以发布分支 51 文件清单（含有效相机快照时）全绿。全新机器从原版 `#219` 起步则无需清理步骤。

### 5.5 工具参数化与排障提示

- **不硬编码隐私**：发布分支 `tools/persist930` 与 `userspace/gnss` 工具不硬编码设备序列号或个人路径；目标通过 `DAND_SERIAL`/`--serial` 或唯一在线 adb 设备选择，本地工件与状态通过 `--work-dir`/`DAND_WORK_DIR`、`--boot-img`、`--orig219-img` 等指定。`camhal-state.json`、`persist-state.json` 是机器本机运行态，不入库。
- **Windows adb 假死**：若 `adb devices` 为空但串口日志已 `sys.boot_completed=1`，是 UDC 重绑后 host `adb` server 持陈旧 USB 端点句柄，不是系统未启动。可结束 host `adb.exe` 后 `adb start-server`，或按报告 §10.2 使用 `tools/persist930/robust_adb_reboot.py` 在 boot 完成并等 UDC 重绑结束后重启 host adb。
- **GNSS 会话收尾**：应确认 `WMT turn off GPS OK!`、回环桥进程退出且 `adb forward` 已移除；`gps_bridge` 会话上限已从 240s 修为 900s，TCP 断开仍立即下电。室内实测无 fix 属真实信号限制，不是可注入假坐标的故障。
- **相机生命周期**：`LiveView` 退后台应停止 `SOF` 增长但进程不重启（符合 Android 相机资源释放规范），回前台 4 秒内恢复约 30fps；若异常先看 CAMSV `errors`/`recover` 计数与墓碑增量。

## 6. 隐私与脱敏声明

- **公开文档已脱敏**：周边设备名称 → `<NEIGHBOR_DEVICE>`；Wi-Fi SSID → `<OPEN_AP>` / `<SAVED_AP>`；真实射频 BSSID/MAC → `<BSSID>` / `<BSSID_X>`（测试报告正文未出现真实 BSSID 字面值）；手机 USB/ADB 与 Recovery 序列号 → `<DEVICE_SERIAL>`；Windows 用户目录 → `<USER_HOME>`。自设的蓝牙本地地址 `22:67:65:00:00:43`、公开开源项目名/链接、BKG 公开星历入口、内核版本、SHA-256 与真实性能数据保留。
- **无凭据**：公开文档与仓库脚本不含 GitHub/云访问 token、密码、私钥或认证日志；原始实验室 PC 路径、临时日志与状态 JSON 不作为发布物分发。
- **相机不存图**：`LiveView` 的拍照只在内存中检查 JPEG `FFD8`/`FFD9` 魔数与宽高后释放，**不写图像文件、不截屏、不上传**；实测 logcat `savedToDisk=0`、`/sdcard/DCIM` 始终为空、`DCIM_COUNT=0`。
- **相机内核侧无像素读取**：内核流计数工具在机器码层验证不含像素 `read`/`mmap` 系统调用；长稳统计只读寄存器/中断计数，不采集画面内容。
- **GNSS 零假定位**：坚持**零假定位注入**，不使用任何模拟位置/占位坐标。框架 `GnssStatus` 只上行真实芯片星况；坐标解算工具关闭坐标打印与落盘（`coordinates_saved: false`）。未解出时系统 `last location` 保持 `null`，不伪造、不预置位置；测试结果 JSON 不含坐标字段。
- **录音零授予、零落盘**：`LiveView` 清单只申请相机、振动、定位权限，不声明 `RECORD_AUDIO`（`appops` 为 `deny`）。唯一一次授权下的内核 ALSA 采集仅 150ms 进入内存数组，测得 `peak=12, nonzero_pct=73.90%` 后立即 `memset` 清零并删除测试二进制，无录音文件；50 个 mixer 控件原值 100% 恢复，功放 GPIO153 保持 `out lo`。
- **发布范围**：仓库只含开源代码/补丁/脚本/文档，不附原始真机日志附件、固件、镜像或私有备份；报告中的 `F:\...` 等 PC 路径仅作测试溯源。

## 7. 已知限制与“不宣称”事项

以下边界与矩阵同等重要，避免把已验证的能力外推为未经验证的承诺：

- **红外**：本机没有红外发射硬件，发布分支不提供红外 HAL/feature/设备树节点/按钮；不能通过软件“恢复”不存在的发射器，早期 `/dev/lirc0` 只证明 PWM GPIO90 电波形。
- **指纹**：主板未贴装指纹模组，不移植指纹 HAL、TEE 指纹栈，也不作为待办功能。
- **SCP 私有传感器**：加速度、陀螺仪、光感、距离依赖 SCP Nanohub/CHRE 栈，7.3.8 主线未移植，不宣称传感器可用。
- **Android 音频**：Audio HAL/AudioService 未持久启用，未验证扬声器响度、通话音质或媒体播放；已做的只是可恢复的内核 ALSA 最小通路验证。
- **MicroSD**：已完成 SDXC exFAT 只读挂载与 Android `vold` 自动挂载到 `/storage/<UUID>` 验证（只读与系统挂载验证，未向用户卡内写入测试文件）；详见 [MicroSD/exFAT 专项报告](microsd-exfat-alignment.md)。
- **GNSS 坐标 fix**：框架星况已通，但室内未解出真实坐标，窗边/户外表现未在此次测试中验证，不承诺任何室内定位可用性。
- **GNSS 手机端独立解算**：`zz930_gnss_local.hpp` 已整理为 C++ 源码，但手机端独立接入未完成验证，不宣称离线/独立定位已上线。
- **GNSS 外部星历**：PC 工具预载的是公开 BKG 广播星历，依赖公共服务器可达性与当日数据；无法保证长期网络可用，辅助星历不改变零假注入原则。
- **相机画质**：开源软 ISP 3A 仅用默认/通用调谐，画质为“可用出图”，未做专业色温、对比度、降噪等 ISP 标定。
- **相机方向**：`rotation: 90` 是默认值，未完成视觉方向确认，实际观感以设备上用户确认为准。
- **其他外设**：NFC、陀螺罗盘等本机 4.19 无独立控制器配置，未列为差异项；不宣称已支持原厂相机的全部拍照模式/高级效果。
- **Wi‑Fi/蓝牙兼容性**：已验证开机自启、自动连接/搜索、断流重连与热重启恢复、开关循环不崩；未穷举所有 AP/路由器/蓝牙设备组合。
- **GPU**：仅验证闭源 PowerVR DDK 二进制在不变 ABI 下正常加载共存；不包含也不重实现 GPU 闭源驱动。
- **Recovery/刷机**：不发布 Recovery、preloader、lk、tee 或刷机包；`r48` Recovery 是既有测试环境前提，分支不保证其他 Recovery 或通用设备兼容。
- **正常热重启**：`dandelion_normal_reboot.ko` 的 `reboot` 行为在 `#930` 持久栈上验证，不构成对所有内核/系统状态组合的保证。

## 8. 进一步阅读

- [红米 9A 内核 7.3.8 全功能对齐与 OSS 持久化测试报告（含发布修订说明、全部根因与证据）](alignment-930-test-report.md)
- 仓库根 `README.md`：设备树同步、构建、GPU DDK ABI 红线与通用安全注意事项；本分支增量摘要可由维护者按需追加到该文件。
