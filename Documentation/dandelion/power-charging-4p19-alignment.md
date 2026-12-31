# 功耗与充电对齐报告（BQ25601/CX7601 输入限流与 BC1.2 识别、待机耗电治理）

本文记录 2026-12-31 晚针对用户反馈“耗电太快、需要充电”所做的根因定位、代码修复与真机实测结果。所有充电电流与寄存器数据均为 **Redroid Android 13 真机实测**（非模拟数据）。

## 1. 硬件与 4.19 基线事实

- **外部充电芯片**：I2C5 地址 `0x6b`（`5-006b`），7.3.8 由内核 `bq256xx_charger.c`（`CONFIG_BQ256XX=y`）驱动，`compatible = "ti,bq25601"`。4.19 原厂 DTS 节点兼容表为 `"ti,bq2560x_charger","cx,cx7601_charger"`，即硬件按 BQ25601 / CX7601 引脚与寄存器兼容型号使用。
- **4.19 原厂 DTS 充电参数**（`k65v1_64_bsp.dts`）：
  - `usb-vlim = <4600>`（VINDPM 4.6 V，CX7601 为 4.5 V）；
  - `usb-ilim = <500>`、`usb-ichg = <500>`（DT 静态初值 500 mA），**实际充电电流由 4.19 MTK charger manager 根据充电器类型（SDP/CDP/DCP）动态设置 ICL 与 CC**。
- **7.3.8 电池安全参数（已正确，未改动）**：
  - 电池最大设计电压 `voltage-max-design-microvolt = 4.4 V`（`REG04 = 0x88` 对应 4.40 V，与 4.19 CX7601 `usb-vreg = 4400` 一致）；
  - 充电恒流 `constant_charge_current = 1.5 A`（`REG02 = 0x99`）；
  - 预充 `180 mA`、截止电流 `240 mA`（与 4.19 CX7601 `precharge-current=180`、`termination-current=240` 一致）；
  - `REG09 = 0x00` 全程无充电/热敏/输入故障，`health = Good`。

## 2. 根因定位（实机寄存器与电流证据）

### 根因一：BQ25601 被标为 `has_usb_detect = false`，且 USB 事件回调不写输入限流

1. 芯片硬件 BC1.2 检测本身**在工作**。读取 `/sys/kernel/debug/regmap/5-006b/registers` 实测：
   - `REG08 = 0x54`（二进制 `0101_0100`）：`VBUS_STAT[7:5] = 0b010`（`0x40`）= **USB CDP（Charging Downstream Port，规范允许 1.5 A）**，`PG_STAT` 为 1，处于 `FAST_CHARGING`；
   - 但驱动 `POWER_SUPPLY_PROP_USB_TYPE` 查询结果却是 **`[Unknown]`**，`input_current_limit` 恒为 **`500000` µA**。
2. 源码原因（上游 `bq256xx_charger.c` 对 BQ25601 分支写漏）：
   - 芯片表 `[BQ25601]` 项写了 `.has_usb_detect = false`，`usb_type` 因此走 `else` 分支——该分支只映射 `SDP` 和 `OTG`，**把 `CDP (0x40)` 与 `DCP (0x60)` 全部落入 `default` 报为 `USB_TYPE_UNKNOWN`**；
   - `bq256xx_usb_work()` 收到 `USB_EVENT_*` 只调用 `power_supply_changed` 或打印错误，**不设置输入电流限值**；`input_current_limit` 因此永远停在 DT 初始 `500 mA`。
3. 物理后果（功率账）：500 mA 输入上限意味着外部输入功率只有约 `5 V × 0.5 A = 2.5 W`。手机自身 SoC（8 核最低 0.9/1.18 GHz）、内存、面板接口与 PMIC 待机耗电约占 1.5–2 W，**真正留给电池的充电功率只剩约 1 W（电池充入电流约 250–290 mA）**。一旦亮屏、跑相机或后台高负载，整机功耗超过输入上限，电池就会“插着线也掉电”。

### 根因二：VINDPM 盲抄 4.6 V 在压降线缆上会反噬（实测教训）

- 单独提高 IINLIM 到 1.5 A、同时把 VINDPM 设成 4.6 V 时，电池充电电流只涨到约 360 mA——因为**带载线缆压降使 USB 母线电压跌到 4.51 V，已低于 4.6 V VINDPM 阈值**，输入电压保护环路立刻强行压低输入电流。
- 实测矩阵（屏幕熄灭、纯临时 sysfs 写入）：

| `input_current_limit` | `input_voltage_limit` | 电池实测 `current_now` | 说明 |
| --- | --- | --- | --- |
| 500 mA | 4.2 V | **约 265–283 mA** | 2.5 W 输入预算扣除整机待机后仅剩约 1 W 入电池 |
| 1500 mA | 4.6 V | 约 356–388 mA | 4.6 V VINDPM 阈值高于带载母线电压，触发过压保护限流回退 |
| **1500 mA** | **4.2 V** | **约 615–646 mA** | CDP 口供电能力发挥正常，VINDPM 不卡脖子 |
| 1800 mA | 4.0 V | 约 569–649 mA | 达到该 USB 口/线缆供电平台上限，继续提高 IINLIM 无收益 |

结论：**保留 DT 的 `4.2 V` VINDPM（不盲抄 4.6 V）**，按插头类型调整 `IINLIM`。

### 根因三：开机自启脚本强制常亮屏并在后台拉起相机预览空跑

- `/vendor/etc/init/zz930-liveview.rc` 在 `sys.boot_completed=1` 执行 `/vendor/bin/zz930-liveview-start.sh`。原脚本每次开机：
  1. 写 `settings put global stay_on_while_plugged_in 7`（插电永不息屏）和 `screen_off_timeout 1800000`（30 分钟超时才息屏）；
  2. `input keyevent KEYCODE_WAKEUP` 点亮屏幕、解锁；
  3. `am start ... LiveView` **自动在前台打开相机预览**。CPU 软件 ISP 软解拜耳在 1280×960 下持续占用约 1.7 核 CPU、传感器与背光常开，即使用户根本没在用相机也在持续耗电，并覆盖用户修改的息屏设置。

### 附：旧红外实验文件在手机上的残留

- 确认本机没有红外发射硬件后，发布分支的 `persist_device.py` 早已从清单中移除 4 个旧 IR 文件；但持久手机 `/vendor` 上仍残留旧版安装的 4 个文件且 `zz930-ir-service` 以 root 常驻运行。本次已一并彻底清理并验证重启后不恢复。

## 3. 修复内容

### 3.1 内核驱动（`drivers/power/supply/bq256xx_charger.c`）

1. 将 `[BQ25601]` 芯片表的 `.has_usb_detect` 改为 `true`（与芯片实测 `REG08` BC1.2 `VBUS_STAT` 能力一致），使 Android 框架通过 `usb_type` 获得真实的 `SDP`/`CDP`/`DCP` 类型。
2. 新增轻量自包含充电策略延迟任务 `policy_work`（使用独立 `policy_lock` 与 `devm_add_action_or_reset` 注销保护，不依赖外部 `usb-phy` DT 连线）：
   - 插入充电器（`online` 且非 OTG）时按硬件 `vbus_stat` 自动设置输入电流限值，**只在目标值相对上次策略值变化时才写 I2C 寄存器**（平时每 5 秒只读状态寄存器）：
     - **CDP (`0x40`) → `1,500,000` µA（1.5 A）**；
     - **DCP (`0x60`) → `2,000,000` µA（2.0 A）**（插 2 A 墙充时给足输入预算，电池侧充电电流仍严格受电池安全上限 `1.5 A` 与 `4.40 V` 约束）；
     - **SDP (`0x20`) 与未知适配器 → `500,000` µA（500 mA）**（遵守 USB 2.0 电脑口安全限值）；
   - 拔线或未接充电器时每 15 秒检查一次，并重置 `last_policy_iindpm` 保证下次插入重新评估；
   - 手动通过 `sysfs` 修改 `input_current_limit` 不会被反复覆盖（只在插头类型切换时策略才介入）；VINDPM 保持 `4.2 V`。

### 3.2 开机脚本（`tools/persist930/persist_files/zz930-liveview-start.sh`）

- **保留**：开机授予 `CAMERA`、`ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION` 权限，`appops set CAMERA allow` 与 **`appops set RECORD_AUDIO deny`**（禁录音红线不变）。
- **修改**：显式设置 `stay_on_while_plugged_in = 0`、`screen_off_timeout = 60000`（1 分钟正常息屏）。
- **移除**：`input keyevent KEYCODE_WAKEUP`、`wm dismiss-keyguard`、`am start ... LiveView` 自动拉起预览。用户想拍照时点击桌面 `LiveView` 图标即可秒开 30 fps 预览。

### 3.3 手机持久层清理（实机已执行）

- 停止并删除旧 IR 服务残留：`/vendor/etc/init/zz930-ir.rc`、`/vendor/bin/zz930-ir-service`、`/vendor/etc/permissions/android.hardware.consumerir.xml`、`/vendor/etc/vintf/manifest/zz930-ir.xml`（清理前均已备份）。

## 4. 真机验证结果

### 验证环境

- 内核 `Image` SHA-256：`d1a6b456f01552c80db355c85cf6525b67f216d1fe5a26fcc80a988b26792f09`；持久 `boot` 分区（`p33`）SHA-256：**`e1622d31cc1752537624cbd62731f124405acc2536ef37533250cc70a11f31c7`**（`verify_boot` 确认 ramdisk/tail/cmdline 与 `#219` 基线逐字节一致，`.config` SHA 与 DTB 内嵌 FDT 均未变化）。
- `recovery`（`p2`）SHA-256 全程恒为原版 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`；刷机前完整 `cat` 备份原 64 MiB `boot` 并核对 SHA-256。

### 充电自动策略与提速实测（插电脑 CDP 口、零手动写寄存器）

- 内核启动第 **4.42 秒** 自动记录：`bq256xx-charger 5-006b: charger policy: vbus_stat=0x40 input limit -> 1500000 uA`；
- `usb_type` 自动显示 `Unknown SDP DCP [CDP] ACA`（框架识别为 CDP），`input_current_limit` 自动为 `1500000`，`input_voltage_limit` 保持 `4200000`；
- 熄屏后连续采样电池实际充入电流：**
  - 第一次开机验证：`634 / 580 / 600 / 446 / 599 mA`；
  - 完整重启后复测：`588 / 555 / 506 / 594 / 598 mA`；
  - 相对原先 `~270 mA`，同一条 USB 线充电速度提升到约 **2.1–2.3 倍**，`health = Good`，电量在短时间内从 `64%` 升至 `71%`。换用 USB 墙充（DCP）时驱动会自动给到 2.0 A 输入上限（墙充未在本轮插拔测试内，墙充实际电流以插电实测为准）。

### 重启持久与无回退验证

- 通过 Recovery 干净引导回 Android（`sys.boot_completed=1`）后：
  - `stay_on_while_plugged_in = 0`、`screen_off_timeout = 60000`、`mStayOn=false`、`mWakefulness=Asleep`、背光为 `0`；
  - 开机后 **`ps -A` 无 `com.dandelion.liveview` 运行**（不再后台偷跑预览），同时 `CAMERA` 权限与 `RECORD_AUDIO: deny` 保持就绪；
  - 4 个 IR 残留文件均不存在，`init.svc.vendor.ir-dandelion` 为空，无 IR 进程；
  - 相机 provider 与 GNSS HAL 服务均为 `running`，4 个持久 `libcamera` 库 SHA-256 与相机 4.19 对齐专项报告完全一致；
  - 手动启动 `LiveView`：立即进入 `live_fps_30`，按快门输出 `301,095 B` 有效 JPEG（`tag=1`、`f/2.2`、`3.43 mm`），`force-stop` 后 VCM DAC 归 `0`、无残留进程；
  - `/data/tombstones` 最新一条仍是修复相机生命周期前的历史 `2026-12-31 10:16 tombstone_39`，全程 **0 新增 native 崩溃**。

## 5. 使用与排错提示

- **想给手机快速充电**：优先使用正规 USB 充电头（墙充 DCP 会自动放开到 2.0 A 输入限值）；插电脑 USB 时若接的是纯 USB 2.0 SDP 口（`usb_type` 显示 `SDP`），为遵循 USB 规范仍限流 500 mA，此时熄屏静置充电最划算。
- **`zz930-reboot-android` 偶发落入 `r48` Recovery 的情况**：本次测试中出现一次热重启被引导进 `r48` Recovery 停住（Recovery 分区本身完好、内核 `boot` 分区未受影响）。若在 `adb devices` 看到设备状态为 `recovery`，在该 Recovery 下执行 `adb -s <序列号> shell sync; adb -s <序列号> reboot`（或直接 `reboot`）即可正常引导进入 Android；若回桌面后主机 `adb devices` 未刷新，可在主机执行 `adb kill-server && adb start-server`。
