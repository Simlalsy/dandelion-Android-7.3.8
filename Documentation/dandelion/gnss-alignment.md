# GNSS 4.19 对齐与室内定位边界专项报告（dandelion 7.3.8）

## 1. 硬件、内核与固件链路（已在真机验证）

| 环节 | 实现与真机证据 |
| --- | --- |
| WMT 供电与 `/dev/stpgps` | `drivers/staging/mtk-connectivity/gps/` 的 `gps_drv.ko`（`vermagic` 与 `7.3.8-userxd+` 一致）。通过 WMT 子系统给 GPS 功能供电，打开 `/dev/stpgps` 后芯片就绪、断开全部句柄后内核自动打印 `GPS_close: WMT turn off GPS OK!` 下电；**模块加载后从不 `rmmod`**，不影响 Wi-Fi/BT。 |
| 外部 LNA 与供电轨 | 外部 GPS LNA 控制引脚 GPIO91（pinctrl 组 `gps_lna_state_oh`）实测 `pin output (1 level)`；模拟供电轨 `vcn28` 2.8V 开启。 |
| 芯片固件下发 | 原厂固件记录总长 63,890 B = 8 B 记录头 + **63,882 B** 固件负载 + 尾部标签 `MT6765_DSP_0015_0148\0`；负载 SHA-256 `8e2eb1c2e65c3321ffc133bf7ef619a8c2c82926b1e183dc432a573dd6758165`。按 49 片切分 `[1400]*4 + [700]*4 + [1400]*28 + [700]*2 + [1400]*10 + [882]`（共 63,882 B）经 `0xFE0C` 下发，全部收到 `0xFE32` ACK，随后收到 `0xFE42` 核就绪帧。**仓库不包含闭源固件二进制**，请使用 `userspace/gnss/extract_gps_fw.py`（强校验 SHA-256 与首尾标签）从本地合法取得的 `libmnl.so` 提取。 |
| 1 Hz 测量输出 | 固件启动后稳定输出 `0xFE29` 原始观测帧（1 Hz），实测长时间运行 CRC 错误数为 **0**（本轮 300 个历元连续采集 `bad_crc=0`）。 |

## 2. 用户态桥接与 Android AIDL v2 HAL

- **桥接（`userspace/gnss/gps_bridge.c`）**：只绑定手机回环地址 `127.0.0.1:39420`，单客户端模式；连接后打开 `/dev/stpgps` 并执行初始化 ioctl，通过 `ppoll` 双向转发字节流；TCP 客户端断开或会话达到上限（900 秒）即关闭 `/dev/stpgps` 触发 GPS 下电。源码与构建说明位于 `userspace/gnss/`，持久安装位置为 `/vendor/bin/zz930-gps-bridge`（开机不常驻运行，按需拉起）。
- **GNSS AIDL HAL（`userspace/hal/gnss/zz930_gnss.cpp`）**：
  - 服务名 `android.hardware.gnss.IGnss/default`（AIDL v2），`.rc` 为 `zz930-gnss.rc`（`user root group root inet`），VINTF `zz930-gnss.xml` 与硬件特性声明 `android.hardware.location.gps.xml` 均已持久安装。
  - 在 `127.0.0.1:39421` 监听单连接回环 ASCII 协议：支持 `LOC ...`（真实解算位置回调 `gnssLocationCb`）、`SV <svid> <cn0> <used>`（星况合并后周期性调 `gnssSvStatusCb`）、`NMEA ...`；声明能力位 `SCHEDULING | SINGLE_SHOT`。
  - **诚实性保证**：所有 `injectLocation` / 惯导注入接口均为无操作返回成功或明确不支持，**绝不注入假位置**；PC 工具也不使用 Android `mock_location` / `set-test-provider-location` 接口。

## 3. 已验证范围与室内独立定位的真实边界

1. **框架链路已完全打通**：
   - `dumpsys location` 显示 `gps provider` 可用；`GnssJni` 成功获取 `IGnss` AIDL v2 句柄；
   - 启动 `LiveView` 的 `--ez gnss_test true` 模式后，`dmesg` 明确记录 `GNSSHAL setCallback invoked by framework` → `GNSSHAL start() invoked by framework` → 周期星况上报回调到达 `LiveViewGnss` 日志；
   - 在较好的卫星几何时刻，曾观测到 **11 颗卫星被跟踪、最多 6 颗同时进入 `state=0x40` 载波与时间同步锁定**，`GnssStatus` 回调 `inview` 最多 11 颗、`usedInFix` 回调真实触发。
2. **室内深处位置 `last location` 未达成的两个已证实原因（不造假定位）**：
   - **室内 RF 信号强度与几何高度角依赖**：桌面室内深处 `C/N0` 通常在 **20–28 dB-Hz** 之间波动。在 2027-01-01 的一轮完整 300 s 黑屏观测窗口中，最高 `C/N0` 仅为 **24.0 dB-Hz**，`state=0x40` 锁定卫星数为 **0**（未达到 4 颗完成电文时间同步的最低条件）。在只有 0 颗时间同步卫星时，任何软件伪距解算器都无法计算真实位置；必须到**靠窗或室外开阔处**才有足够信号信噪比。若需验证 `GnssStatus` 卫星星况本身，室内即可看到（不受 0 锁定限制）。
   - **Android 13 后台定位节流（本次真机实测确认的关键框架机制）**：当订阅定位的 App 退到后台（例如按 HOME 后熄屏）时，即便 App 代码调用 `requestLocationUpdates("gps", 1000L, ...)` 请求 1 秒一次，`dumpsys location` 也会把该监听者显示为：
     ```
     service: ProviderRequest[@+30m0s0ms, HIGH_ACCURACY, WorkSource{...}]
     listeners:
       ... {bg} Request[@+30m0s0ms HIGH_ACCURACY, minUpdateInterval=+1s0ms, ...]
     ```
     同时 HAL `dmesg` 收到 `GNSSHAL setPositionMode minIntervalMs=1800000`（**1,800,000 ms = 30 分钟**）。因此**在后台/熄屏状态下测试 GNSS 定位是测不出结果的**——即使外部向 HAL 推入真实坐标，系统也不会向被节流的 `{bg}` 监听者按秒分发！
3. **使用正确姿势做前台定位测试**：
   - `LiveView` 的 `--ez gnss_test true` 模式在 `MainActivity.onCreate` 里直接走 `startGnssSubscription()` 并 `return`（`specialTestMode=true`），**完全不挂载相机 Surface 监听、不打开相机**；只要让它保持在前台，定位请求就是未节流的 `1s`（`ProviderRequest[...]` 不带 `{bg}` 标记，`HAL` 收到正常的秒级 `minIntervalMs`）。
   - 用新增的 **`userspace/gnss/gnss_live_gnss_only.py`**（默认保持前台 `gnss_test` 模式）在**靠窗或室外**运行即可：
     ```sh
     # 先用 extract_gps_fw.py 从本地合法 libmnl.so 提取并校验固件负载，再运行：
     python3 userspace/gnss/gnss_live_gnss_only.py        --fw-bin ./gps_fw_payload.bin        --opengps-dir /path/to/opengps-mtk/opengps        --seconds 300 --max-fixes 4
     ```
     该工具特点：
     - 只请求真实 `"gps"` provider，**绝不打开相机、绝不使用 mock location**；
     - 预载当天 BKG 公开广播星历（`BRDC` RINEX，HTTP 可通）到开源 `opengps-mtk`，并用聚焦搜索池提高弱信号驻留密度；
     - 在独立后台线程同时运行多种开源求解器（多历元批处理 `solve_batch2` 滑窗、伪距+多普勒 `solve_abs_alt`、位翻转枚举 `solve_abs_robust`），只有伪距残差、地球高度约束和多解空间一致性同时达标才把真实位置发给手机 HAL；接收机自身 EKF 收敛后的 NMEA 位置也会一并送入框架；
     - **坐标永不打印到控制台、永不写入文件**（`dumpsys location` 输出中的 `Location[...]` 与经纬度一律正则脱敏后再显示）；
     - 结束（含异常退出）时**绝不重新拉起相机预览**，而是关闭 GPS 桥触发 WMT GPS 下电、移除 adb forward、`force-stop` LiveView 并熄灭屏幕充电。
   - `--headless-sleep` 参数仅用于纯被动的信号强度观测（黑屏省电），文档与 `--help` 均明确提示此模式下系统会施加 30 分钟后台定位节流，不能用于验证位置回调。

## 4. 维护与省电修复记录（2027-01-01）

- 修复了 `userspace/gnss/gnss_live_agps_feed.py` 原 `finally` 清理段末尾会重新 `am start` 拉起普通相机预览的问题：任何 GNSS 测试工具结束后都不应擅自打开相机空跑耗电发热，现已统一改为 `force-stop` LiveView + 熄屏。
- 在 `userspace/gnss/test_gnss_tools.py` 中新增纯标准库单元测试，固化了以下安全不变量（Windows 与 WSL 均已通过）：
  - 坐标脱敏函数确实屏蔽 `Location[...]` 与 `lat/lon`；
  - BKG BRDC 文件名采用 4 位年份与 3 位年积日（如 `BRDC00WRD_S_20270010000_01D_MN.rnx.gz`）；
  - GNSS 工具源码不含 `mock_location` / `set-test-provider-location`；
  - 所有 `am start` 拉起 LiveView 的语句必须显式带 `--ez gnss_test true`（保证任何路径下都绝不误开相机）。
