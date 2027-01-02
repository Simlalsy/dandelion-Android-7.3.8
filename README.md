# dandelion Linux 7.3.8 (Redmi 9A / MT6765)

[![Kernel](https://img.shields.io/badge/kernel-7.3.8--userxd%2B-blue)](https://kernel.org/)
[![SoC](https://img.shields.io/badge/SoC-MT6765%20(Helio%20G25)-orange)]()
[![Userspace](https://img.shields.io/badge/userspace-Redroid%2013%20(AOSP%2013)-green)](https://source.android.com/)
[![License](https://img.shields.io/badge/license-GPL--2.0-red)](COPYING)

红米 9A（代号 `dandelion`，SoC MediaTek MT6765 / Helio G25，6 GB RAM，PowerVR GE8320 GPU）的 **Linux 7.3.8 内核、设备树与开源用户态适配仓库**。
目标是在 **Redroid 13（Android 13，64 位）** 用户态下，把原厂 Linux 4.19（Android 11）已有的非音频硬件能力完整对齐到主线 Linux 7.3.8，并**优先复用上游开源组件**，不依赖 MIUI 32 位闭源用户态二进制。

> **证据分层说明**：本仓库严格区分「离线/编译验证」与「真机持久验证」。下文状态矩阵中标记为 ✅ 的项目均在实体红米 9A 上做过真机开关循环、重启持久性测试与稳定性回归；未通过或未启用的项目均如实列出原因。

---

## 目录

- [1. 硬件对齐现状](#1-硬件对齐现状)
- [2. 仓库目录结构](#2-仓库目录结构)
- [3. 设备树单一真源](#3-设备树单一真源)
- [4. 内核构建](#4-内核构建)
- [5. GPU DDK ABI 红线](#5-gpu-ddk-abi-红线)
- [6. boot.img 打包与校验](#6-bootimg-打包与校验)
- [7. 开源 HAL 与用户态组件](#7-开源-hal-与用户态组件)
- [8. 部署、持久化与回滚](#8-部署持久化与回滚)
- [9. GNSS 与广播星历使用](#9-gnss-与广播星历使用)
- [10. 分支说明](#10-分支说明)
- [11. 安全注意事项与红线](#11-安全注意事项与红线)
- [12. 测试报告与文档](#12-测试报告与文档)
- [13. 许可与合规声明](#13-许可与合规声明)

---

## 1. 硬件对齐现状

| 模块 | 状态 | 实现方案与真机验证结论 |
| :--- | :---: | :--- |
| 屏幕显示与触摸 | ✅ | Novatek NT36525B SPI 触摸（10 指 Type-B 多点触控，已补齐 `touchscreen.multitouch`/`distinct`/`jazzhand` feature 声明）、DSI 面板正常；背光经自研 AIDL Lights HAL 接入系统 `Brightness` 联动（设置 `screen_brightness` 可直接驱动背光） |
| 按键与唤醒 | ✅ | `mt6779-keypad` 音量加减、`mtk-pmic-keys` 电源键；PMIC 8 秒长按硬件复位已对齐 4.19 |
| 电池与充电 | ✅ | `bq25601` 充电器驱动修复 `has_usb_detect=false` 导致 BC1.2 `CDP/DCP` 误报为 `Unknown` 与输入限流卡在 500mA 的问题：内核自动按接口类型调整 IINDPM（`CDP` 1.5A、`DCP` 2.0A、`SDP` 500mA，`VINDPM` 保持 4.2V 避免带载母线降压限流），真机电池端充电电流由约 270mA 提升至 580–630mA；`mt6357-gauge` 含 `CHARGE_COUNTER` 补丁，`dumpsys battery` 充电状态与库仑计数正常 |
| Wi-Fi / SoftAP 热点 | ✅ | 7.3.8 内核 gen4m/WMT 模块 + 开源 `libwifi-hal-dandelion` + AOSP 13 AIDL `wpa_supplicant`（STA 扫描/连接/DHCP 正常）；并支持 AOSP 13 AIDL `hostapd` 在专用接口 `ap0` 开 WPA2 热点（`cmd wifi start-softap` 经跨重启实测 `SAP is enabled successfully`、`AP-ENABLED`、Tethering 网关 IP/路由正常，详见 [Wi-Fi SoftAP 专项报告](Documentation/dandelion/wifi-softap-alignment.md)）；`/dev/wmtWifi` 单字节射频开关，不重复装卸模块 |
| 蓝牙 | ✅ | 7.3.8 内核双模协议栈（`BT_LE`/`BT_RFCOMM`/`BT_BNEP`）+ AOSP HIDL `btlinux` 加固版 HAL（mgmt 地址写入、4 线程 Binder 池与 fd 互斥保护）；设置页开关循环零崩溃，真机经典蓝牙扫描可用 |
| 振动马达 | ✅ | `regulator-haptic` 的 Linux `input_ff` (`FF_RUMBLE`) 接口 + AOSP Vibrator AIDL v2 HAL（`VibratorFf`），开关周期准确，回调正常 |
| CPU 前后台调度隔离（cgroup v2 cpuset） | ✅ | 修复 Redroid Android 13 `init` 子 cgroup namespace 下 cgroup v1 `cpuset`/`cpu` 挂载被内核拒绝（`EPERM`）导致 `/dev/cpuset` 空壳、全机进程无 cpuset 亲和性隔离（全在 `0-7`）的问题：用 AOSP `libprocessgroup` 原生 `/vendor/etc/cgroups.json` + `/vendor/etc/task_profiles.json` 覆盖层启用 cgroup v2 `cpuset`（`NEEDS_ACTIVATION` 自动激活到每个 `uid_*` 层级，`pid_*` 控制文件自动归属 `system:system`），直接在应用自身 `pid_*` 叶组写 `cpuset.cpus`（不移动进程出生命周期目录，兼容 `killProcessGroup`/`force-stop`）。实测前台顶层应用自动 `0-7`、后台/缓存应用自动 `4-7` 小核簇（CPU4–7；CPU0–3 为高容量簇最高 2.2GHz），切换 <2s，`system_server`/`surfaceflinger`/`zygote` 保持 `0-7`；跨两次热重启与 `healthcheck_930.py` 14/14 验证通过，详见 [CPU 调度 cpuset 对齐报告](Documentation/dandelion/cpuset-cgroup-v2-alignment.md) |
| 内核特性增强（feat738） | ✅ | 在保持 GPU DDK/WMT 模块 ABI 与设备树逐字节不变的前提下，纯增量开启 7.3.8 原生算法特性：`TCP_CONG_BBR`、`NET_SCH_FQ`、`NET_SCH_FQ_CODEL`、`NET_SCH_CAKE`、`IOSCHED_BFQ`、`ZRAM_BACKEND_ZSTD`（默认仍 CUBIC + `mq/pfifo_fast` + `mq-deadline` + LZ4，实测本机局域网吞吐与 BFQ 延迟未见全面优势故保持保守默认、特性可运行时启用）；新 `.config` SHA-256 `81500ceb...`、`Image` SHA-256 `9411afe5...`、打包 boot SHA-256 `e8f3653a...`，真机跨热重启验证 BBR/FQ/CAKE/BFQ/ZSTD 全部可用且 GPU/Wi-Fi/BT/相机正常；详见 [内核 7.3.8 特性增强报告](Documentation/dandelion/kernel-7.3.8-feature-enhancements.md) |
| 内核 nl80211 兼容修复（Wi-Fi RSSI/链路速率） | ✅ | 修复 Linux 7.3.8 `net/wireless/nl80211.c` 中 33 处嵌套属性使用 `nla_nest_start()` 自动附加 `NLA_F_NESTED`（`0x8000`）标志、导致 Android 13 `wificond`（`header->nla_type == attr_id` 精确比较、不掩码 `NLA_TYPE_MASK`）无法解析 `NL80211_ATTR_STA_INFO` 的问题：全部改为 `nla_nest_start_noflag()`（与既有 79 处保持一致的 4.19 线格式，共 112 处）；`.config`/DTB/vermagic 与 GPU/WMT ABI 均不变，新 `Image` SHA-256 `d7964abd...`、打包 `boot` SHA-256 `2a58190d...`；真机热重启 102.0s 后 GPU/WMT/相机/蓝牙全部正常，`dumpsys wifi` 由 `RSSI: -127, Link speed: -1Mbps` 恢复为真实 `RSSI: -18, Link speed: 65Mbps`，新日志 `Failed to get NL80211_ATTR_STA_INFO` 为 0，`healthcheck_930.py` 14/14 PASS，详见 [kernel-7.3.8-feature-enhancements.md](Documentation/dandelion/kernel-7.3.8-feature-enhancements.md)。 |
| Android netfilter（`quota2` 与 `IDLETIMER --send_nl_msg`） | ✅ | 对齐 4.19/Android `netd` 网络过滤能力：移植 4.19 源码并适配 7.3.8 API 新增 `xt_quota2`（`.config` 仅新增 `CONFIG_NETFILTER_XT_MATCH_QUOTA2=y`，计数器与 `/proc/net/xt_quota` 读写/删除回收实测通过）；给上游 `xt_IDLETIMER` 补上 Android netlink uevent（`SUBSYSTEM=xt_idletimer`、`INTERFACE`、`STATE=active/inactive`、`TIME_NS`、`UID`）与到期 sysfs `0 <sec>` 格式；修复 `netd` 启动时 `quota2` 与 `IDLETIMER` 的全部 `iptables-restore` 报错（`logcat` 错误数降为 0，`bw_global_alert`/`idletimer_*` 规则全部成功挂载）；热重启实测 `healthcheck_930.py` 14/14 PASS、GPU/WMT/相机/蓝牙/Wi-Fi 正常，当前 `boot` SHA-256 `89f018f8...`、`.config` SHA-256 `a6c30732...`，详见 [android-netfilter-alignment.md](Documentation/dandelion/android-netfilter-alignment.md) |
| 真实 Power HAL（AIDL V3） | ✅ | 替换 Redroid 占位空壳 `android.hardware.power-service.example`（虚报全部模式/Boost 支持但均为空操作、ADPF 恒返回不支持）：自研 `zz930-power-service`（`userspace/hal/power/`）注册 `android.hardware.power.IPower/default` V3，诚实声明仅支持 `LOW_POWER`（cpufreq 上限实测大核 1218000/小核 1179000 kHz）与 `SUSTAINED_PERFORMANCE`（1484000/1500000 kHz）、关闭即恢复 2200000/1700000；支持 `INTERACTION`/`DISPLAY_UPDATE_IMMINENT`/`CAMERA_LAUNCH`/`CAMERA_SHOT` 临时把大核 `scaling_min_freq` 拉满至当前上限并在 10–1000ms 后恢复原值；实现真实 ADPF `createHintSession`（`sched_setattr` uclamp.min 反馈，实测 0→256→117→pause 0→resume 117→close 0），`getHintSessionPreferredRate` 返回 16666666 ns；真机热重启 95.2s 后 `ZZPOWER` 日志显示框架已实际创建多组 4 线程 hint session 并触发 type=0/1 Boost 后按时恢复，p33/p2 不变、无新墓碑、`healthcheck_930.py` 14/14 PASS，详见 [power-hal-alignment.md](Documentation/dandelion/power-hal-alignment.md)。 |
| 运行时性能调优（perf-tuning） | ✅ | `userspace/perf-tuning/` 开机 `sys.boot_completed=1` 幂等执行：2 GiB ZRAM（LZ4，ZSTD 可选）交换 + `vm.swappiness=100`/`page-cluster=0`/`watermark_scale_factor=50` + TCP 收发缓冲 4 MiB 与 `netdev_max_backlog=4096`；不触碰音频/相机/GPU/WMT。提供零写入预检安装器、`persist930/perf_tuning_layer.py` 精确 SHA 回滚层与沙箱/单元测试（安装器 6/6、回滚层 10/10） |
| Wi-Fi 熄屏 PNO 扫描与自动重连 | ✅ | `userspace/wifi-pno-overlay/` 新增平台签名静态 vendor RRO（`com.dandelion.wifi.pno.overlay`，目标 `com.android.wifi.resources`/`WifiCustomization`），把 `config_wifi_background_scan_support` 覆盖为 `true`，解决 AOSP 13 熄屏断开后只尝试 PNO 扫描、但该资源默认 `false` 导致 `reason: -3 not supported` 重试 5 次后不再重连的问题；真机热重启后 `STATE_ENABLED` 且 idmap 映射正确，熄屏主动断开后 1.19 秒经 gen4m `START_SCHED_SCAN` PNO 找回并重连（全程 `Asleep`、`wificond` PID 不变、0 新墓碑），详见 [wifi-pno-overlay-alignment.md](Documentation/dandelion/wifi-pno-overlay-alignment.md)。 |
| 主摄与手电筒 | ✅ | `hi1337` 传感器（I2C `0x20`）经物理 `csi1` (`11c12000`) → `seninf3` (`port@1`) 接入 `camsv`；CAMSV DMA 行宽 `IMGO_XSIZE = bpl - 1`（字节单位）与 `bpl` 4 字节对齐修复后，1280×960 预览满 **30 fps** 零 DMA/IOMMU 错误；OSS `libcamera`（`simple` + CPU `ipa_soft_simple`）经 HIDL Camera Provider 2.4 接入 Camera2，方向角 `90°`（`camera_hal.yaml` `rotation: 90`，标准第三方 Open Camera 实测预览正立且 3:4 比例正确），支持 JPEG、`setTorchMode` 手电筒与单帧拍照闪光灯、`AE_STATE` 收敛上报；已补齐 `android.hardware.camera.flash` 与 `android.hardware.camera.autofocus` feature 声明（后摄 CDAF 已验证，前摄定焦不声明 `camera.front.autofocus`） |
| 对焦（VCM 手动 + 对比度自动对焦 CDAF） | ✅ | ChipNext **CN3927AF** 对焦马达（I2C2 `0x0c`，`vcamio` 1.8V + `vldo28` 2.8V 两路供电、EDLC 初始化、写 DAC 后 20ms 建立延时）已内建为 V4L2 `MEDIA_ENT_F_LENS` 子设备并挂接 `lens-focus`；支持 Android 标准手动对焦（`CONTROL_AF_MODE_OFF` + `LENS_FOCUS_DISTANCE` → `LensPosition` → DAC）与**对比度自动对焦 CDAF**（IPA `Af` 模块：后摄 `AF_AVAILABLE_MODES=[0,1,4,3]`，支持 `AF_MODE_AUTO` + `AF_TRIGGER_START`/`CANCEL` 与 `CONTINUOUS_PICTURE`/`VIDEO`，规范上报 `ACTIVE_SCAN→FOCUSED_LOCKED`/`PASSIVE_SCAN→PASSIVE_FOCUSED`）；真机重启前后均从失焦位置收敛到清晰峰值（独立 Y 锐度由 ~176 升至 ~343–385），退出会话 DAC 归 0；定焦前摄保持 `AF_MODE_OFF`（[专项报告](Documentation/dandelion/autofocus-cdaf-alignment.md)） |
| 13MP 全像素模式 | ✅ | `hi1337` 双模式：默认 binning 预览 `2104×1560`（30 fps）+ 全像素 `capture_4208x3120_30fps`（`link_freq=720MHz`、4-lane 1440Mbps/lane，寄存器表与 4.19 逐对一致，像素阵列元数据 `[4208 3120]`、物理像面 `≈4.225×3.136 mm`）；软 ISP 输出上限 `4200×3120`，13MP JPEG（EXIF Orientation 严格随请求 `JPEG_ORIENTATION`；本机暂无加速度计时 Open Camera 默认发 0→tag 1，开启其“锁定方向=竖屏”后实测 90°→tag 6 画面正立）与 13MP 预览均全幅无接缝。gralloc `lockYCbCr` 后备布局查询修复了 Rogue HIDL gralloc 2.0 下 `0x22` 3 平面 YUV 预览条纹/绿底问题 |
| 前置摄像头（GC5035 5MP） | ⚠️ | 驱动与双摄链路、跨重启自动加载、前摄 30 fps 出流、前后摄元数据隔离（前摄无闪光灯/定焦/像面 2.90×2.17mm/焦距 2.23mm，手电筒绑定真实后摄 ID）与前后摄切换均已真机验证；**前摄预览左右镜像/旋转观感与前摄 JPEG 成片方向尚未肉眼复核**（测试遵守隐私未拍用户、未存图）；已补齐 `android.hardware.camera.front` feature 声明；详见[前置相机 GC5035 对齐专项报告](Documentation/dandelion/front-camera-gc5035-alignment.md) |
| 相机 / 3A 与平台已知限制 | ⚠️ | 3A 为 CPU 软件轻量实现：已按 4.19 NVRAM 对齐 `againMax=16`、目标亮度 `50/255`、高光阈值 `240/255`，并启用经真机 A-B-A 与跨重启验证的 4.19 AWB locus（配本模组实测 `unitGain`）与 AWB 时间平滑参数（`speed: 0.15` / `greyThreshold: 0.10`，实测红增益波动 CV 由 3.12% 降至 0.99%，蓝线缆色彩还原正确）；4.19 CCM 候选**已做真机 A-B-A 测试**（饱和度提升但灰区偏品红、锐度与快门间色彩一致性下降），故不作默认（详见[相机专项报告 10.4 节](Documentation/dandelion/camera-4p19-alignment.md)）；CPU 数码变焦已打通（`SCALER_MAX_ZOOM=4.0`，`1.5×/2.0×` 居中放大满 30 fps、切回 `1.0×` 完整恢复原视野并经跨重启验证；1.0× 全画幅约 18–19 fps）；点按测光（AF/AE 区域选择）未开放（App 内安全回退）；13MP 全像素挂流预览已引入 PreviewFast 快速预览路径（无 JPEG 输出的预览帧按 4× 抽稀解拜耳后缩放），Open Camera 预览 provider CPU 由约 485% 降至约 80–83%，暗光 1/10s 曝光限速下预览 9.2→10.0 fps；带 13MP JPEG 输出的拍照仍走全分辨率解拜耳；主摄已支持中心 50% ROI 对比度自动对焦（CDAF）与手动对焦，对焦区域选择 `maxRegions` 仍保持 `{0,0,0}`；PDAF、AE 锁与手动 ISO/快门尚未开放（`camera.autofocus` feature 已声明并随热重启生效） |
| GPU | ✅ | 闭源 PowerVR DDK（`pvrsrvkm.ko` / `pvr7_compat.ko`）在严格保持 GPU ABI 的前提下正常加载与渲染 |
| GNSS 定位芯片与框架 | ⚠️ | `gps_drv` 内核模块、`/dev/stpgps`、WMT GPS 供电与外部 LNA（GPIO91）均已真机打通；芯片固件完整下发后输出 1 Hz 原始测量（`FE29` CRC 零错误），AOSP GNSS AIDL v2 HAL 与 `LocationManager` 星况回调已持久运行，断开桥即自动下电。室内深处 C/N0 约 20–28 dB-Hz，坐标解算依赖靠窗/室外信号几何（不注入假定位）。**注意 Android 13 后台定位节流**：App 退后台后 1 s 请求会被系统改为 30 分钟（`{bg}` 节流），定位测试须在 `--ez gnss_test true`（不开相机）前台模式下进行；详见[GNSS 专项报告](Documentation/dandelion/gnss-alignment.md) |
| MicroSD 卡槽 | ✅ | 内核 `MMC_MTK` + 58.6 GiB SDXC 卡真机以 **UHS-I SDR104 / 4-bit / 1.8V** 枚举；补齐 4.19 同款 `CONFIG_EXFAT_FS=y`/`NLS_UTF8=y` 与 `/vendor/etc/fstab.redroid` `voldmanaged`（仅匹配 `11240000.mmc` 卡槽，绝不匹配 eMMC `11230000.mmc`）后，原生 `vold` 自动跑 `fsck.exfat` 并把 exFAT 主分区挂载到 `/storage/<UUID>`（FUSE 对 App 可见，`mountFlags=VISIBLE_FOR_WRITE`），跨冷重启验证通过；详见 [MicroSD/exFAT 专项报告](Documentation/dandelion/microsd-exfat-alignment.md) |
| 红外发射 | ❌ 无硬件 | 经实机确认本机**没有红外发射器（无 IR LED）**。早期 `/dev/lirc0` 仅验证了 GPIO90 PWM 波形，正式分支已移除 `pwm-ir-tx` 设备树节点、红外 HAL 与 `consumerir` 声明 |
| 指纹识别 | ❌ 无硬件 | 经实机 SPI0 探测（MISO 恒 `0xFF`）与用户确认，本机**未装配 Goodix 指纹模组**（4.19 DT 中的节点属多 SKU 共用模板），正式关闭该项 |
| 加速度/陀螺仪/光感/距离传感器 | 🚧 未移植 | 原厂 4.19 经 SCP 协处理器私有总线 + Nanohub 固件采样（`ACCELHUB`/`ALSPSHUB`/`NANOHUB_MTK_IPI`），物理芯片不挂在 AP I2C 上；主线 7.3.8 无对应 SCP IPI/Nanohub 栈，`sensorservice` 为 0 传感器。为避免虚标 feature 导致第三方 App 空指针崩溃，已通过独立 `<unavailable-feature>` XML 取消模板继承来的 `sensor.accelerometer`/`sensor.compass` 声明（不动模板原文件，未来 SCP 栈移植后删除该文件即恢复），见 [硬件 Feature 声明对齐报告](Documentation/dandelion/hardware-feature-flags-alignment.md) |
| Android 音频应用层 | 🚧 未持久启用 | 内核 ALSA 播放与采集硬件通路已做最小安全验证（测后恢复原值、不保存录音）；Android `AudioService` 与持久 Audio HAL 未默认启用 |
| 自定义 ROM 设备树（AOSP 13 主机编译验证） | 🧪 主机编译验证 | 新增完整 `device/xiaomi/dandelion/` 设备树：5 个原生 OSS HAL（Power AIDL V3/Light V2/Vibrator V2/GNSS V2/Thermal HIDL 2.0）+ 2 个 RRO + AOSP 13 源码直编 Wi-Fi 栈（`wpa_supplicant`/`hostapd`/`libwifi-hal-dandelion-ctrl`/`libwifi-hal-dandelion`/`android.hardware.wifi@1.0-service-dandelion`）+ btlinux 加固蓝牙 HAL + 8 个 GPL 内核配套模块（5.7 MB，vermagic `7.3.8-userxd+`）+ 可复现内核 `Image.gz`/`board.dtb` 预置与闭源 DDK/CONSYS 固件提取边界；在 AOSP 13 `android-13.0.0_r84` 真实主机编译通过 `check-vintf-all`、`bootimage`（67,108,864 B header v2）、`vendorimage` 与 `host_init_verifier`；**尚未把自定义 ROM 刷入真机**；详见 [完整设备树交付报告](Documentation/dandelion/custom-rom-device-tree.md) |

---

## 2. 仓库目录结构

与 dandelion 适配直接相关的目录如下（其余为标准 Linux 7.3.8 内核源码树）：

```text
arch/arm64/boot/dts/mediatek/
  mt6765-redmi-dandelion.dts        # 本板唯一权威设备树源文件（板级 DTS）
configs/
  dandelion-7.3.8.config            # 真机验证的内核配置基线（含 GPU DDK ABI 不变量）
drivers/
  media/i2c/hi1337.c                # hi1337 主摄 V4L2 传感器驱动（双模式 2104x1560 / 4208x3120，方向角 0°，dvdd 投票释放）
  media/i2c/gc5035.c                # GC5035 前摄 V4L2 传感器驱动（1296x972 / 2592x1944 模式，MCLK 26MHz，作为外部模块按需加载）
  media/i2c/cn3927af.c              # CN3927AF VCM 对焦马达 V4L2 lens 子设备驱动（手动对焦）
  media/platform/mediatek/isp/      # SENINF / CAMSV 接收与 DMA 驱动（含 IMGO_XSIZE=bpl-1、bpl 4 字节对齐及双摄去 PM 连带唤醒）
  staging/mtk-connectivity/         # MTK WMT / Wi-Fi (gen4m) / BT / GPS 内核驱动（含 WMT 竞态修复）
scripts/dandelion/
  build.sh                          # 内核一键构建与 ABI/内嵌 DTB 自动校验
  sync_fdt.py                       # .dts -> bringup_fdt_blob.h 同步工具
  pack_boot.py / verify_boot.py     # 替换内核 Image 并校验基线分区布局
tools/persist930/                   # 持久化部署、完整性核验与一键回滚脚本（用户自备本地镜像）
userspace/
  hal/lights/                       # 背光/灯 AIDL HAL 源码与 VINTF 配置
  hal/gnss/                         # GNSS AIDL HAL 源码与周期星况上报
  hal/vibrator/                     # 振动 AIDL HAL 源码（FF_RUMBLE）
  hal/thermal/                      # 真实热区温度 HIDL Thermal HAL（替换 Redroid mock，含安装/回滚与测试）
  cgroup-cpuset/                    # cgroup v2 cpuset 前后台大小核隔离 vendor 覆盖包（含安装/回滚与沙箱测试）
  perf-tuning/                      # 7.3.8 运行时性能调优 drop-in（ZRAM 2GiB + VM/TCP sysctls，含安装/回滚与测试）
  wifi-pno-overlay/                 # Wi-Fi 熄屏 PNO 静态 vendor RRO（覆盖 config_wifi_background_scan_support，含构建/安装/回滚与沙箱测试）
  hal/bt-btlinux/                   # 蓝牙 HIDL btlinux HAL 加固源码与测试
  hal/wifi/                         # Wi-Fi OSS HAL 补丁、配置与复用说明
  hal/camera/                       # OSS libcamera 补丁、构建脚本（含 gc5035.ko 外部模块构建）、双摄 IPA/HAL 配置、设备端安装与回滚脚本
  apps/liveview/                    # LiveView 验证 App 源码（预览/JPEG/手电/闪光/变焦回退/手动对焦/振动，无录音权限）
  gnss/                             # GNSS 桥源码、PC 辅助解算脚本、固件哈希提取工具与星历工具
  bt/ wifi/ gps/ usb-adb/           # 早期已收录的命令行测试器与 USB FFS ADB 守护脚本
  hardware-features/                # 硬件 feature 声明对齐包（闪光灯/前摄/多点触控与未移植传感器 feature 修正，零改动原模板 XML）
device/xiaomi/dandelion/            # 完整 Android 13 自定义 ROM 设备树（AOSP 13 主机编译验证，含原生 HAL/连通性源码直编/内核模块安装/离线测试）
Documentation/dandelion/            # 详细对齐测试报告与分支总览文档
```

---

## 3. 设备树单一真源

本板在 Linux 中实际使用的设备树源码唯一权威位置为：

`arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts`

**为什么改 `.dts` 后还要同步 `bringup_fdt_blob.h`？**
该平台厂商 LK 不认识现代内核 FDT 布局，内核在 `setup_arch()` 阶段通过 `drivers/misc/bringup_fdt_override.c` 中的 `bringup_override_fdt()`：
1. 先用 LK 传入的 FDT 做早期内存扫描（`memblock`）与保留区预留；
2. 再把 `initial_boot_params` 切换到内核 `.rodata` 中内嵌的 `bringup_board_dtb`（定义在 `drivers/misc/bringup_fdt_blob.h`），用于随后的 `unflatten_device_tree()`。

`boot.img` 尾部打包的 DTB 与基线保持逐字节一致（不动 LK 侧早期显示参数）。LK 传入的 SoC 温度校准数据（`atag,devinfo`）由 `dandelion_publish_devinfo_atag()` 桥接到 `/chosen`，供 DT 中 `thermal-sensor` 的 nvmem cell 读取。

**标准修改流程**：修改 `.dts` 后必须同步内嵌 FDT（`build.sh` 也会自动执行）：

```bash
python3 scripts/dandelion/sync_fdt.py          # 从 .dts 生成 bringup_fdt_blob.h
python3 scripts/dandelion/sync_fdt.py --check  # CI 式一致性校验，不一致返回非零
```

同步脚本使用 `dtc -I dts -O dtb`（不带 `-@`）生成无 `__symbols__` 扁平节点、与 LK 兼容的内嵌 DTB。

---

## 4. 内核构建

### 依赖环境
- Linux / WSL 2 发行版（已验证 Ubuntu 24.04）；
- 编译依赖：`clang`（已验证 `clang-18` / `ld.lld-18`）、`dtc`、`bc`、`flex`、`bison`、`libssl-dev`、`python3`。

> 建议在 Linux 原生文件系统（ext4）中存放本仓库源码。内核源码包含大小写不同的同名头文件（如 `xt_DSCP.h` 与 `xt_dscp.h`）与符号链接，在 Windows NTFS 上直接检出会导致文件丢失。

### 一键构建

```bash
# 在仓库根目录运行（在 WSL 中执行）
KBUILD_BUILD_VERSION=930 bash scripts/dandelion/build.sh /root/src/dandelion-out
```

产物（输出在指定的 `OUT` 目录中）：
- `arch/arm64/boot/Image`：内核镜像（`kernel.release` 为 `7.3.8-userxd+`）；
- `arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dtb`：板级 DTB；
- 同树内核模块：含 `drivers/staging/mtk-connectivity/` 下的 WMT/Wi-Fi/BT/GNSS `.ko` 及 `mt6357-auxadc.ko` 等。

`configs/dandelion-7.3.8.config` 为真机验证过的 `.config` 基线（`build.sh` 每次构建都会将其复制到输出目录并执行 `olddefconfig`）。

**外置 SD 卡 / exFAT**：内核基线已含 4.19 同款 `CONFIG_EXFAT_FS=y`、`CONFIG_NLS_UTF8=y`；若需 Android 原生 `vold` 开机自动把 SD 卡 exFAT 分区挂载到 `/storage/<UUID>`（不碰 `/system`、不匹配 eMMC），可在 root 下执行 `tools/microsd/install_sd_fstab.sh` 后正常重启（详见 [MicroSD/exFAT 专项报告](Documentation/dandelion/microsd-exfat-alignment.md)）。

---

## 5. GPU DDK ABI 红线

GPU 内核模块 `pvrsrvkm.ko` 与 `pvr7_compat.ko` 是针对特定内核 ABI 预编译的闭源模块（`CONFIG_MODVERSIONS=n`），其要求的 `vermagic` 与结构体布局必须精确匹配：

`7.3.8-userxd+ SMP preempt mod_unload aarch64`

因此**严禁**修改以下任何配置项：
- **不要**关闭或改变 `CONFIG_LOCKDEP` / `CONFIG_PROVE_LOCKING` / `CONFIG_SMP` / `CONFIG_PREEMPTION` / `CONFIG_MODULE_UNLOAD`；
- **不要**开启 `CONFIG_MODVERSIONS`；
- **不要**把 `CONFIG_LOCALVERSION` 从 `-userxd` 改成其它字符串。

`scripts/dandelion/build.sh` 每次构建都会自动断言上述配置不变量，并验证 `bringup_fdt_blob.h` 中的 DTB 字节序列精确内嵌于生成的 `Image` 中。

---

## 6. boot.img 打包与校验

仓库**不提交**原厂固件、闭源 GPU `.ko`、基线 `boot.img` 或任何 `super.img` / MIUI `vendor` 二进制内容。

打包脚本读取你**本地合法持有**的基线 `boot.img`，仅替换其中的内核 `Image`（`gzip -9 mtime=0`），逐字节保留 ramdisk、`/init`、cmdline 和尾部 DTB：

```bash
# 自测试：无外部文件即可运行内置合成基线往返与 verify_boot 校验（临时文件自动清理）；
# 也可以传 --baseline /path/to/baseline-boot.img 额外验证你本地真实 #212 基线的逐字节往返：
python3 scripts/dandelion/pack_boot.py --selftest

# 打包新 boot.img 并校验结构
python3 scripts/dandelion/pack_boot.py \
  --baseline /path/to/baseline-boot.img \
  --kernel /path/to/out/arch/arm64/boot/Image \
  --out /path/to/output-boot.img
python3 scripts/dandelion/verify_boot.py /path/to/output-boot.img \
  --baseline /path/to/baseline-boot.img \
  --dtb /path/to/out/arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dtb
```

> 说明：`pack_boot.py` 与 `verify_boot.py` **不设默认基线路径**，真实打包/校验必须显式传 `--baseline` 指向你本地合法持有、SHA-256 与 `#212` 基线（`98c75707...`）一致的 `boot.img`；基线 `boot.img` 本身绝不提交进仓库。

### 一键只读健康检查（含自动脱敏）

刷机或重启后可用仓库自带工具 `tools/healthcheck_930.py`（纯 Python 标准库，只发只读 adb 命令，不改分区/不挂载/不开相机和音频）快速核对非音频子系统状态：

```bash
python3 tools/healthcheck_930.py --require-asleep --max-tombstone tombstone_41
# 或输出 JSON（便于脚本接入）：
python3 tools/healthcheck_930.py --json
```

- 覆盖项：`boot`/`recovery` SHA、GPU DDK 模块、Wi-Fi 链路状态与默认网关 ping（解析 `dumpsys connectivity` 路由表）、蓝牙状态、相机 provider 与双摄枚举、SD exFAT 在 `vold` 的挂载与非 root 可读性（未插卡自动标跳过）、GNSS 服务与桥休眠、`stay_on`/息屏策略、`RECORD_AUDIO: deny`、墓碑计数；
- 全部输出在主机端统一脱敏（不输出 SSID、MAC/BSSID、卷标/UUID、IPv4 地址、文件名/子路径）；`--max-tombstone` 可传入已知最新墓碑名以严格断言零新增崩溃；
- 两个实测经验避免误判：① Wi-Fi 在息屏休眠时 `mWifiInfo` 里的 `RSSI: -127`、`Link speed: -1Mbps` 是 gen4m 驱动挂起 RSSI 轮询的占位值，只要 `wlan0` `carrier=1` 且 `ping` 0% 丢包即链路正常；② 对 `/storage/<UUID>` 的直接 `ls` 若用未授予存储权限的应用 UID（如 LiveView 无 `READ_EXTERNAL_STORAGE`）会被拒绝，这是 Android 13 作用域存储的正常行为——本机已用非 root `shell`（`sdcard_r`/`sdcard_rw` 组）实测可正常列出卷内条目。

配套纯主机单元测试：`python3 tools/test_healthcheck_930.py`（覆盖脱敏、ping 解析、卷状态解析、默认网关解析与模拟执行，无需连接手机）。

---

## 7. 开源 HAL 与用户态组件

各子目录均附带独立的 `README.md`（说明源码出处、编译方法、配置放置路径与根因注释），所有编译产物均不提交进 Git 历史：

- **Thermal HIDL HAL（真实热区温度）**：`userspace/hal/thermal/`（替换 Redroid 内置 AOSP mock 假 `30.8°C` 传感器；读取 5 个真实内核热区与 2 个 `cpufreq` 冷却设备，阈值取自内核 `passive`/`critical` trip 且不设 `SHUTDOWN` 防误关机；含参数化构建脚本与安装/回滚脚本）。
- **7.3.8 内核特性增强（feat738）与运行时性能调优**：内核纯增量开启 BBR/FQ/FQ-CoDel/CAKE/BFQ/ZSTD（配置见 `configs/dandelion-7.3.8.config`，说明与基准见 [kernel-7.3.8-feature-enhancements.md](Documentation/dandelion/kernel-7.3.8-feature-enhancements.md)）；`userspace/perf-tuning/` 在开机完成后持久启用 2 GiB ZRAM 交换与 VM/TCP sysctls，并已纳入 `rollback_all.py` 全局零写入预检与精确 SHA 清理。
- **Lights / GNSS / Vibrator AIDL HAL**：`userspace/hal/lights/`、`userspace/hal/gnss/`、`userspace/hal/vibrator/`（基于 AOSP 13 `hardware/interfaces` 接口定义，Apache-2.0）。
- **蓝牙 btlinux HIDL HAL**：`userspace/hal/bt-btlinux/`（基于 AOSP `hardware/interfaces/bluetooth/.../vendor_libs/linux` 开源接口实现加固，包含 `close()`/重开并发安全、mgmt 地址配置快路径与离线 ASan/QEMU 测试）。
- **Wi-Fi HAL**：`userspace/hal/wifi/`（上游开源 `haretic/android_device_rabbit_r1` 的 `connectivity/wifi_hal` + 本板补丁，以及 AOSP `wpa_supplicant` gen4m 适配配置）。核心要点：
  - `/dev/wmtWifi` 需设为 `wifi` 组可读写（`1010:1010`, `0660`），否则电源切换超时；
  - `wpa_supplicant.conf` 必须包含 `p2p_disabled=1`，避免 `wlan0` 被登记到 P2P 接口表导致 AIDL `addStaInterface` 返回 `FAILURE_UNKNOWN`。
- **Wi-Fi SoftAP 热点**：`userspace/wifi/softap/`（AOSP 13 `hostapd` AIDL 构建脚本、`.rc`、VINTF XML、`install_device.sh` 安装/回滚脚本与沙箱测试）。核心要点是 `ro.vendor.wifi.sap.interface=ap0`（避免回退选择被 STA 占用的 `wlan0`）、VINTF XML 带 `<version>1</version>`、调试配置文件不能放 `0771 shell:shell` 的 `/data/local/tmp`。熄屏 PNO 说明见 [Wi-Fi SoftAP 专项报告](Documentation/dandelion/wifi-softap-alignment.md)。
- **优雅热重启刷盘修复**：`tools/dandelion_normal_reboot/`（外部模块源码与独立私有 `out` 构建脚本）。`reboot_notifier` 中加入 `ksys_sync_helper()`，修复直接调 `kernel_restart(NULL)` 跳过 `sync` 导致热重启前刚写入文件变 `0` 字节或丢失的问题；包装脚本也加了 `sync`。
- **相机用户态栈**：`userspace/hal/camera/`（完整可复现构建与部署说明见该目录 `README.md`，主摄根因与 4.19 参数对齐细节见 [相机 4.19 对齐专项报告](Documentation/dandelion/camera-4p19-alignment.md)，前摄驱动与双摄链路见 [前置相机 GC5035 对齐专项报告](Documentation/dandelion/front-camera-gc5035-alignment.md)）。基于上游 `libcamera`（`simple` pipeline + CPU `ipa_soft_simple`）固定提交打本地补丁构建，包含：4.19 NVRAM 提取的曝光/增益参数、HI1337 `BASEGAIN=64` 与 GC5035 1/64x 码值增益曲线、`f/2.2`/`3.43 mm`/`ISO 100–3200`/超焦距元数据、像元尺寸、`AE_STATE` 收敛判定、CN3927AF 手动对焦全链路（`LensPosition` 控制表注册与退出自动 DAC 归 0）、手电筒/闪光灯接口、JPEG 缓冲平面修复、`soft_ipa_proxy` 启动断言保护、Rogue HIDL gralloc 2.0 `lockYCbCr` 真实平面布局后备和 `/dev/dma_heap/system` 内部缓冲分配，以及双摄 `camera_hal.yaml` 与开机前同步加载 `gc5035.ko` 的脚本。相机 HAL 层绝不保存图像到磁盘。
- [功耗与充电对齐报告（输入限流/BC1.2 识别、后台空转与常亮治理）](Documentation/dandelion/power-charging-4p19-alignment.md)
- **LiveView 验证 App**：`userspace/apps/liveview/`（仅申请 `CAMERA`、`VIBRATE` 与定位权限，不申请任何麦克风/录音权限；JPEG 默认仅在内存中校验 `FFD8`/`FFD9` 头尾、解码尺寸与 EXIF 参数，不写相册）。支持 1280×960（30 fps）与 13MP（`4200×3120`）切换、单帧闪光灯拍照、手电筒互斥联动、固定 `content-desc` 便于自动化测试与手动对焦档位。

---

## 8. 部署、持久化与回滚

> 说明：完整回滚顺序为“卸载 LiveView → Recovery 全局零写入预检（检查受管 `hostapd`、feature XML、Thermal HAL、cpuset/cgroup vendor JSON 与 perf-tuning 与 wifi-pno overlay drop-in 是否被修改/符号链接化，若有则在写任何 `p41` 字节前中止）→ 统一相机层清理（manifest + 受 `pre_lists`/`preserved_rels` 保护的已知相机文件清扫）→ 清理外置 SD 卡自动挂载 `fstab`（仅当内容与受管行严格一致时移除）→ 清理精确 SHA 匹配的 SoftAP `hostapd` drop-in → 清理精确 SHA 匹配的硬件 feature XML drop-in → 基础持久层 `pd.rollback()`（内置写盘前只读预演，若有未知外来残留文件会零写入中止）→ 刷回原版 `#219` `boot` 64 MiB 全量回读校验”。

> **警告**：`tools/persist930/` 脚本会直接修改设备 `/vendor`（位于 userdata 分区 `mmcblk0p41` 上的 Redroid 根文件系统）和 `boot` 分区。务必先完整阅读脚本头部与 `Documentation/dandelion/alignment-930-overview.md` 的升级/回滚前置条件。

- **安装**：将本仓库构建出的模块、用户自行准备的固件、以及 `userspace/hal/` 中编译出的 HAL 二进制与源码整理到工作目录后，使用 `tools/persist930/` 中的部署脚本执行原子写入与 SHA-256 核对。
- **升级注意**：若设备上曾安装过包含早期红外测试组件的旧版持久层，升级到去红外新版前请先删除旧的红外 4 个文件（`zz930-ir-service`、`zz930-ir.rc`、`zz930-ir.xml`、`android.hardware.consumerir.xml`）并 `sync`，或先做一次干净回滚再重新安装。
- **完整性核验**：运行 `verify_persist.py` 核对持久文件 SHA-256 与 `boot` / `recovery` 分区哈希。
- **回滚**：使用 `tools/persist930/rollback_all.py` 做完整可逆回滚。它在 Recovery 挂载 `p41` 后先做**全局零写入预检**（`hap.precheck_hostapd_dropins`、`fxl.precheck_feature_xmls`、`th.precheck_thermal_layer`、`ccl.precheck_cpuset_cgroup_layer` 与 `pfl.precheck_perf_tuning_layer` 只读核对 SHA/类型，发现修改过的受管 `hostapd` 或 feature XML 时在零 `p41` 写入状态下抛错中止），然后依次执行：① **统一相机层回滚 `cam.rollback_camera_layer`**（有 `/data/vendor/cam930_backup/manifest.tsv` 时先按 manifest 恢复，再补一轮受 `pre_lists`/`preserved_rels` 保护的已知相机文件清扫，覆盖 `dandelion-camera.xml`、`android.hardware.camera.xml`、provider 二进制、`uncalibrated.yaml` 与 `gc5035` 全套文件）；② **SD 卡 `fstab.redroid`**（仅内容与受管行严格一致时移除，用户改过或符号链接保留）；③ **SoftAP `hostapd`** 与 ④ **硬件 feature XML**（精确 SHA 匹配清理）；⑤ **基础层 `pd.rollback()`**——它**先执行只读预检**，在 PC 侧推演回滚后 5 个 `DIR_LISTS` 目录列表与受保护文件 SHA 完全匹配后才写盘，若仍残留未知文件（如 `--skip-camera` 跳过的文件或用户自放文件）立即抛出 `ROLLBACK_PREFLIGHT_ABORT_ZERO_P41_WRITES`，**绝不写 `p41` 也绝不刷 `boot`**（手机保持可从原 `#930` 正常启动）。预检通过后恢复 `libwifi-hal.so` 与模拟蓝牙 `.sim.rc`、删除基础 drop-in 并刷回原始 `#219` 做 64 MiB 逐字节回读校验（`boot` SHA-256 `11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d`，`recovery` 分区 `p2` 从不写入）。
- **相机用户态与前摄模块安装**：主摄/前摄的 `.so`、`ipa_simple` 调谐配置、双摄 `camera_hal.yaml`、`dandelion-camera.rc` 及前摄 `gc5035.ko`/`zz930-gc5035-load.sh` 请使用 `userspace/hal/camera/install_device.sh` 统一安装与回滚。首次安装时会把原始文件备份到持久私有目录 `/data/vendor/cam930_backup`（`0700`）并写入 `manifest.tsv`（记录各文件首次安装前是否存在）与 `created_dirs.txt`，后续重复安装升级不会覆盖原始基线；`sh install_device.sh <STAGE> rollback` 可精确恢复安装前的 `/vendor` 文件与目录状态，回滚后自动归档备份目录防二次误操作。安装前摄后建议重启一次，让 `post-fs-data` 同步加载在相机 provider 启动前完成绑定。
- **优雅重启**：Android 运行在子 PID 命名空间中，`reboot()` 系统调用会被内核拦截而不执行正常 `kernel_restart`。本分支提供的持久重启脚本通过 `dandelion_normal_reboot` 内核模块直接调用 `kernel_restart(NULL)` / `kernel_restart("recovery")`，从而正常重启进 Android 或进 Recovery，而不是掉回引导异常模式；模块 `reboot_notifier` 已加入 `ksys_sync_helper()` 并在包装脚本中先执行 `sync`，避免热重启丢失刚写入的文件。
- **硬件 feature 声明对齐**：`userspace/hardware-features/`（含 `install_device.sh` 安装/回滚与沙箱测试）。用两个独立 XML 修正通用 Redroid 模板与实际硬件的 feature 错位（补 `camera.flash`/`camera.front`/jazzhand 多点触控声明；用官方 `<unavailable-feature>` 取消未移植的加速度/指南针虚标声明），不改任何原模板文件。若需让 `healthcheck_930.py` 一并核验这些 feature 声明，加 `--require-hardware-features` 参数。

---

## 9. GNSS 与广播星历使用

1. **固件合规获取**：仓库不包含 MediaTek 闭源 GPS 固件二进制。`userspace/gnss/extract_gps_fw.py` 可从你本地合法提取的 `libmnl.so` 中按精确偏移与长度提取固件记录，并**强校验记录 SHA-256、头部与尾部标签**，校验通过才写出固件 payload（校验失败立即退出）。
2. **设备内桥接**：`userspace/gnss/gps_bridge.c` 在设备回环地址 `127.0.0.1` 提供临时 TCP 字节桥到 `/dev/stpgps`（桥客户端断开即自动关闭 `/dev/stpgps`，触发 WMT GPS 下电，最长会话上限 900 秒）。
3. **PC 辅助定位工具**：`userspace/gnss/gnss_live_gnss_only.py`（推荐，默认保持前台 `--ez gnss_test true` 订阅，**不打开相机**）与 `gnss_live_agps_feed.py` 自动从德国联邦制图与大地测量局（BKG）公开 HTTP 目录下载当天 IGS 广播星历（`BRDC` RINEX）预载入开源 `opengps-mtk` 解算器，将真实卫星解算的位置和星况通过回环链路送入手机的 AOSP GNSS HAL。**工具不打印、不保存坐标，结束退出时绝不重新拉起相机预览，而是关闭桥给 GPS 下电并熄屏**。测试与运维细节见 [GNSS 4.19 对齐与室内定位边界专项报告](Documentation/dandelion/gnss-alignment.md)。
4. **Android 13 后台定位节流与信号边界（重要实测结论）**：如果订阅定位的 App 退到后台（HOME / 熄屏），Android 13 会把 1 s 定位请求节流到 **30 分钟**（`dumpsys` 显示 `{bg} Request[@+30m0s0ms ...]`，HAL 收到 `setPositionMode minIntervalMs=1800000`）——所以**定位测试必须保持 `gnss_test` 前台运行**（此模式不打开相机），并尽量在靠窗/室外进行；室内深处 `C/N0` 约 20–28 dB-Hz 时取决于卫星几何可能达不到 4 颗时间同步锁定，此情况下工具**绝不注入假定位**，框架「绑定 + 周期星况上报」链路本身已真机验证可用。

---

## 10. 分支说明

- **`main`**：默认主分支，整合经过真机验证的 dandelion 7.3.8 内核、开源 HAL 源码、构建与维护工具。
- **`candidate/dandelion-930`**：本轮相机 / Wi-Fi / 蓝牙 / 背光 / GNSS / 振动全面对齐的开发集成分支（基于 `candidate/dandelion-219` 合并入 `main`）。
- **`candidate/dandelion-219`**：历史 `#219` 候选基线（包含 M4U IOMMU 端口白名单框架与 RTC 闹钟回调）。
- **`offline/i3-camsv-pm2-20261228`**：早期离线 CAMSV PM2 实验归档分支，仅作历史参考。

---

## 11. 安全注意事项与红线

1. **分区写入红线**：**绝不写 `recovery`（`/dev/block/mmcblk0p2`）、`preloader`、GPT、`lk`/`lk2`、`boot0`/`boot1` 或 `tee`**。只有 `boot` 分区（`/dev/block/mmcblk0p33`）在刷入已验证内核时被持久更新；刷写前必须用完整 `cat` 将当前 64 MiB `boot` 备份到电脑并核对 SHA-256（绝不能用不带 `iflag=fullblock` 的 `dd` 读回做备份），刷后立即全分区回读校验 SHA-256；回滚原版基线时使用原版 `#219` `boot` 镜像（SHA-256 `11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d`）与 `tools/persist930/` 回滚脚本。
2. **WMT 模块红线**：`wmt_drv` 一旦加载应保持常驻（Wi-Fi 射频开关只写 `/dev/wmtWifi` 的 `1`/`0` 单字节），**绝不 `rmmod wmt_drv`**（会触发 `kthread_stop` 内核卡死）。
3. **看门狗与异常重启**：内核命令行保留 `panic=15`。内置 T133 返回 Recovery 驱动 `/dev/t133_return` 的最大超时上限为 **120000 ms**，每次开机只能 arm 一次。
4. **调试期暴露面**：当前开发阶段 `ro.adb.secure=0`、SELinux 为 permissive/disabled，请只连接可信电脑，切勿在不可信公共网络暴露 ADB 或调试端口。
5. **隐私红线**：相机测试不保存/外传图像；GNSS 工具不记录坐标；任何测试程序均不授予、不请求麦克风录音权限（`RECORD_AUDIO`）。

---

## 12. 测试报告与文档

- [功能对齐与持久化总览](Documentation/dandelion/alignment-930-overview.md)：架构说明、根因对照、快速上手与回滚清单。
- [完整真机对齐测试报告（脱敏版）](Documentation/dandelion/alignment-930-test-report.md)：包含 Wi-Fi/BT 全协议栈测试、相机 30 fps 长稳 soak、20 步全量回滚往返验证、55 项持久文件哈希一致性核验等原始数据（SSID、MAC、周边设备名与设备序列号已脱敏）。
- [相机 4.19 对齐专项报告（脱敏版）](Documentation/dandelion/camera-4p19-alignment.md)：方向角定标与 `TextureView` 变换矩阵、CAMSV `IMGO_XSIZE` 字节单位根因与 13MP 接缝破解、CN3927AF 手动对焦全链路、gralloc `lockYCbCr` 布局修复、4.19 NVRAM 3A 与 AWB locus 参数、CPU 分区统计根因修复与真机重启持久化核验数据。
- [自动对焦（CDAF）对齐专项报告](Documentation/dandelion/autofocus-cdaf-alignment.md)：IPA `Af` 算法与标准 AF 控制/状态映射、中心 ROI 对比度统计、12 步粗扫+罗盘细化搜索、跨热重启真机对焦/取消/连续/手动与 DAC 复位全量验证数据。
- [真实热区 Thermal HAL 对齐报告](Documentation/dandelion/thermal-hal-alignment.md)：替换 Redroid 内置 AOSP mock 假 30.8°C 传感器，读取 5 个真实热区与 2 个 cpufreq 冷却设备，安全阈值与幂等回滚设计、跨热重启真机验证。
- [Linux 7.3.8 内核特性增强报告](Documentation/dandelion/kernel-7.3.8-feature-enhancements.md)：feat738 纯增量启用 BBR/FQ/FQ-CoDel/CAKE/BFQ/ZSTD zram，产物 SHA-256、真机验证与 Wi-Fi/eMMC 基准、eMMC HS200 数据损坏教训与 LOCKDEP ABI 说明。
- [Wi-Fi SoftAP 热点与热重启刷盘专项报告](Documentation/dandelion/wifi-softap-alignment.md)：AIDL `hostapd` 接入、`ro.vendor.wifi.sap.interface=ap0` 接口选择、VINTF `<version>1</version>`、跨重启热点启停与 Tethering 网关实测数据、熄屏 PNO 说明，以及 `dandelion_normal_reboot` 加入 `ksys_sync_helper` 根治热重启丢文件的根因。
- [Wi-Fi 熄屏 PNO 扫描对齐报告](Documentation/dandelion/wifi-pno-overlay-alignment.md)：静态 vendor RRO 覆盖 `config_wifi_background_scan_support=true`，利用 gen4m nl80211 `START_SCHED_SCAN` 打通熄屏 PNO，真机熄屏断开后 1.19 秒自动重连。
- [GNSS 4.19 对齐与室内定位边界专项报告（脱敏版）](Documentation/dandelion/gnss-alignment.md)：固件校验下发、外部 LNA/WMT 供电与桥接自动下电、AIDL v2 HAL 星况回调、室内弱信号与 Android 13 后台 `{bg}` 30 分钟定位节流实测证据及安全前台测试方法。
- [前置相机 GC5035 对齐专项报告（脱敏版）](Documentation/dandelion/front-camera-gc5035-alignment.md)：GC5035 2-lane 物理端口与 lane 定案、MCLK 26MHz、`vcamd` 1.1V/1.2V 共享轨投票冲突修复、`seninf` PM 连带唤醒解耦、Streams API 路由修复、开机前同步 `insmod` 持久化与真机双摄切换验证数据、待肉眼复核项与 provider 安全运维纪律。
- [硬件 Feature 声明对齐专项报告（脱敏版）](Documentation/dandelion/hardware-feature-flags-alignment.md)：`SystemConfig` `<unavailable-feature>` 机制源码依据、闪光灯/前摄/10 指多点触控 feature 补齐与传感器虚标取消的原因、真机安装↔回滚↔重装跨重启双向闭环验证数据。
- [完整类原生 ROM 设备树交付报告](Documentation/dandelion/custom-rom-device-tree.md)：`device/xiaomi/dandelion/` 设备树结构、原生 HAL/Wi-Fi/BT 源码直编、GPL 内核模块、AOSP 13 主机真实构建记录（`check-vintf-all`/`bootimage`/`vendorimage`/`host_init_verifier`）、复现命令与诚实边界清单（未刷真机、音频/RIL/SCP 传感器/GPU DDK 边界）。

---

## 13. 许可与合规声明

- **内核源码**：遵循 Linux 内核 **GPL-2.0** 许可（见根目录 `COPYING` 及各源文件 SPDX 标识）。
- **用户态 HAL 与工具**：源自 AOSP 13 的 HAL 代码遵循 **Apache-2.0**；相机相关说明对应的上游 `libcamera` 遵循 **GPL-2.0**（本仓库提供对应的源码与本地修改补丁）；PC 端 GNSS 解算脚本调用 GPL-2.0 开源项目 `opengps-mtk`；Wi-Fi HAL 补丁基于公开开源仓库 `haretic/android_device_rabbit_r1`。
- **不包含闭源二进制**：本仓库不托管任何小米 MIUI 用户态二进制、提取的芯片固件文件、闭源 PowerVR 内核模块或整机镜像；这些组件如需使用，须由使用者从自有合法渠道本地获取并自行承担其许可约束。
