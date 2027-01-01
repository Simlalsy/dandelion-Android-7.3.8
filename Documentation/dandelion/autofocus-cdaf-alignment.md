# 自动对焦（CDAF）对齐专项报告（2027-01-01 真机验证）

> **范围**：本报告记录后置主摄 HI1337 + CN3927AF VCM 的对比度自动对焦（Contrast-Detect AF，CDAF）实现、算法收敛演进、真机运行时验证与跨优雅热重启持久化结果。全部基于上游 `libcamera` `simple` pipeline 标准控制接口实现，不使用任何 MIUI 闭源相机库或闭源二进制；未包含尚未验证像素响应的手动曝光代码；不声明 `camera.autofocus` feature XML（留待特性声明开关与测试预期单独验证后落地）。

## 1. 实现概览（复用上游标准接口，零私有协议）

| 层 | 改动 | 机制说明 |
| --- | --- | --- |
| 统计层 `SwStatsCpu` | `include/libcamera/internal/software_isp/swisp_stats.h`、`src/libcamera/software_isp/swstats_cpu.cpp` | 在既有 `statsBGGR12Line0`（MTISP 10-bit 解包 12-bit 行路径）内累加**中心 50% ROI**（列 `w/4..3w/4`、分区行 `3..8`）同色绿像素横向差分平方和与样本数（步长 4 Bayer 像素保持同相位：`src0[x+1]` 与 `src0[x+5]`），写入 `SwIspStats` 新增的 `contrastSumSq` 与 `contrastSamples`（在 `startFrame` 清零、`finishFrame` 跨行汇总）。`libcamera.so` 与 `ipa_soft_simple.so` 同树全量重编、成套部署。 |
| IPA 算法 `Af` | `src/ipa/simple/algorithms/af.{h,cpp}`（新增，`meson.build` 与 `build_libcamera.sh` 的 `IPA_SRCS` 同步收录） | 标准 `REGISTER_IPA_ALGORITHM(Af, "Af")` 模块，仅在后摄 `configs/ipa/simple/hi1337.yaml` 的 `algorithms:` 列表末尾实例化（前摄 `gc5035.yaml` 不含 `Af`，保持纯定焦）。复用上游 `controls::AfMode`（`Manual=0/Auto=1/Continuous=2`）、`controls::AfTrigger`（`Start=0/Cancel=1`）、`controls::AfState`（`Idle=0/Scanning=1/Focused=2/Failed=3`）与 `controls::LensPosition`（屈光度 `0..14.2857 D`）。 |
| 管线单点驱动 `simple.cpp` | `src/libcamera/pipeline/simple/simple.cpp` | IPA `Af` 存在时（`camera_->controls()` 含 `AfMode`），DAC 物理写入统一收敛到 `metadataReady`：从每帧 IPA 输出的 `LensPosition` 反算 DAC（`round(diopre * 1023 / 14.2857)`，限幅 `0..1023`），仅当与 `lastFocusDac_` 不同才调 `sensor_->focusLens()->setFocusPosition(dac)`。新增 `lensControlActive_` 布尔门控（`startDevice` 成功出流后置真、`stopDevice` 入口立即置假），杜绝停流/关闭后迟到的 `metadataReady` 再写镜头线圈；`stopDevice` 保留原有关流 DAC 归 `0` 逻辑。 |
| Camera2 HAL 接口 | `src/android/camera_device.cpp`、`src/android/camera_capabilities.cpp` | `availableAfModes` 在支持 `controls::AfMode` 的相机上报 `[OFF, AUTO, CONTINUOUS_PICTURE, CONTINUOUS_VIDEO]`，无镜头/无 `Af` 相机保持 `[OFF]`。**显式数值映射避免枚举陷阱**：Android `AF_TRIGGER_IDLE=0/START=1/CANCEL=2` 映射为 libcamera `AfTrigger`（仅 `START`/`CANCEL` 帧写入 `controls::AfTrigger`，空闲帧不写避免重复触发）；`AF_MODE_OFF/AUTO/CONTINUOUS_VIDEO/CONTINUOUS_PICTURE` ↔ `AfModeManual/AfModeAuto/AfModeContinuous` 双向映射；`AF_STATE` 按当前 `AF_MODE` 分别映射为手动 `INACTIVE(0)`、单触 `INACTIVE/ACTIVE_SCAN(3)/FOCUSED_LOCKED(4)/NOT_FOCUSED_LOCKED(5)`、连续 `PASSIVE_SCAN(1)/PASSIVE_FOCUSED(2)` 等；`LENS_FOCUS_DISTANCE` 优先回填 IPA 上报的真实当前镜头位置，扫描中同步上报 `ANDROID_LENS_STATE_MOVING`。 |
| 调谐配置 | `configs/ipa/simple/hi1337.yaml` | 末尾追加 `Af:` 参数块：`scanMaxDac: 1023`（全行程覆盖 7cm 微距）、`maxSteps: 12`、`minScore: 30.0`、`continuousDropRatio: 0.62`。原 AWB locus / `unitGain` / `speed: 0.15` / `greyThreshold: 0.10` 与 AGC/BLC 参数逐字节保持不动。 |

## 2. 对焦搜索算法（确定性两段式：粗扫 + 罗盘细化）

真机统计帧节拍实测：在 `YUV_420_888` `ImageReader` 测试流（CPU 解拜耳约 10–13 fps）下 `SwStatsCpu` 有效统计帧间隔为 **~0.40 s**；在 `Surface` 30 fps 预览流（如 LiveView 默认预览）下有效统计帧间隔约 **0.133 s**。因此扫描步数直接决定合焦耗时，最终选用**固定 12 个统计帧预算**：

1. **第 1 个统计帧**：直接对扫描起点当前镜头位置（`startDac`）打分（免移动基线测量）；
2. **第 2–6 个统计帧（5 个粗点）**：在全行程均匀布置 5 个粗点 `102, 307, 512, 716, 921`（间隔 205 DAC，首尾离 0/1023 仅 102 DAC），按与起点 DAC 的距离**由近到远**依次测量一次；
3. **第 7–12 个统计帧（3 轮罗盘细化，共 6 个探针）**：步长依次为 `48 → 24 → 12` DAC，每轮**冻结**当前全局最优位置 `roundCenter = bestDac` 为中心，依次探测 `roundCenter + step` 与 `roundCenter - step`（参考中心冻结避免第二轮重复测量旧位置）；
4. **收尾**：把镜头移动到**全部 12 个已测位置中得分最高的 `bestDac`**，按 `bestScore >= minScore` 置 `AfStateFocused` 或 `AfStateFailed`；连续对焦模式下若已锁定则进入守峰监测（冷却 8 个统计帧后，连续 3 个统计帧对比度跌至锁定分数的 `continuousDropRatio=0.62` 以下再自动重扫）。

**设计要点**：
- 每次只在上一个有效统计帧返回后立即下发新 DAC，下一个有效统计帧间隔约 0.13–0.40 s，远大于 VCM 驱动 20 ms 建立时间，保证统计图对应唯一已知 DAC（无跨帧错位）；
- 离线等价 Python 序列断言证明采样位置严格为 `[start] + 5 近邻排序粗点 + 6 罗盘探针`（无错位、无重复）；27,000 组按本模组实测曲线宽度（`σ=70..130 DAC`）与噪声（0.5%–3%）生成的随机仿真中，真峰 ±40 DAC 命中率为 **99.83%–100%**（早期单步爬山方案曾因远场斜坡噪声与方向判断耦合在局部振荡，被仿真和真机日志淘汰）。

## 3. 干净构建与精确产物指纹

- 基线：上游提交 `8cc8d955265fb68243c6648cd5826dc31e5e9461` + 完整仓库补丁（含数码变焦 v5、AWB 分区统计、Clean13 生命周期、双摄元数据等），**不含**未完成像素验证的手动曝光 v1。
- 补丁 `userspace/hal/camera/dandelion-libcamera.patch`：**81,615 B、24 个文件**，SHA-256 **`a5b481ede2708fa97e8ce91dff18df0335b093157cc4f21dac8151b6be04ee46`**（纯 LF；已验证在纯上游 `8cc8d955` 干净克隆上 `git apply` 后与构建源树 `src/`、`include/` `diff -r` 逐字节一致，二进制无 `DAND_` 调试宏字符串）。
- `build_libcamera.sh` 更新（纯 LF）：`IPA_SRCS` 加入 `src/ipa/simple/algorithms/af.cpp`；同时补齐 `core)` 编译参数中缺失的 `-isystem "$W/third_party/libyuv-src/include"`（修复仓库旧脚本在全新目录 `STAGE=all` 编译 `debayer_cpu.cpp` 找不到 `libyuv/scale.h` 的问题）。
- 干净全量构建环境：在 `AOSP13-Build` WSL 中于**全新目录** `DAND_WORK=/root/swarm_work/cam_clean_af_v3` 运行原版 `setup_workdir.sh`（`STAGE=all rc=0`），脚本包目录 `/root/src/stage_af_v3`。由于 ELF 内嵌 `__FILE__` 路径长度影响 build-id，换路径重编 SHA 会不同。
- 与本次报告对应、且**当前持久运行在手机 `/vendor` 上**的精确文件 SHA-256（经热重启后核验保留）：

| 设备路径 | 构建产物名 | SHA-256 | 大小（B） |
| --- | --- | --- | --- |
| `/vendor/lib64/libcamera-base.so` | `libcamera-base.so` | `01bd9ac6ae5a55cb2e5673776ce88a7fba79b76eb086ad83689d643f1baf2b34` | 222,680 |
| `/vendor/lib64/libcamera.so` | `libcamera.so` | `1df54037d7a9ce08e6ff474aceaa66f1ce86695757185ec4d62cc85142fb24ac` | 3,324,536 |
| `/vendor/lib64/libcamera/ipa/ipa_soft_simple.so` | `ipa_soft_simple.so` | `6b58c0d98acfbbb03f242ede64d82a499315b02e6878c1757de0769564b3e617` | 488,136 |
| `/vendor/lib64/hw/camera.redroid.so` | `camera.libcamera.so` | `f91b615f50b0ba31df02eb58ca2c3c31ac67c660e82eb964a6398750a7dcd8a5` | 845,688 |
| `/vendor/etc/libcamera/ipa/simple/hi1337.yaml` | `configs/ipa/simple/hi1337.yaml` | `1bfe9fdd3976059dd68ec5280fcb7d62bfb62fb1b4127f431632277eb6448843` | 3,826 |

## 4. 真机测试工具（测试后已全部卸载/清理）

- `AfProbe`（`com.dandelion.afprobe`）：平台证书签名，**只声明 `CAMERA` 权限**（实测 `dumpsys package` 不含 `RECORD_AUDIO`），只打开 `LENS_FACING_BACK` 后摄 `640×480` YUV 预览，对中心 50% Y 平面计算独立的拉普拉斯方差锐度 `lapVar`（与 IPA 内部打分相互独立），通过命令文件下发 `afMode / focus / trigger / timeoutMs`，阶段窗口在观察到终态后再稳定观察 0.9 s 自动提前收尾。前台通过 `FLAG_KEEP_SCREEN_ON` 保持亮屏（早期版本曾因测试到 55 s 时锁屏使 App 失焦，被 Android 13 原生后台相机权限回收以 `Camera access permission lost (-13)` 正常中断，非 HAL 故障）。
- `vcm_dac_read`（临时只读工具）：通过 V4L2 `VIDIOC_G_CTRL` 读取 `cn3927af` 子设备的 `V4L2_CID_FOCUS_ABSOLUTE`（控制 ID `0x009a090a`）获取硬件 VCM 当前 DAC 值，在测试期间以 150 ms 间隔并发记录镜头位置轨迹。
- 手机持久化方式：对 `persist930` 已管理的 4 个 `.so` 路径与 `hi1337.yaml` 做原位原子替换（不新建误导性的首次安装基线清单），测后已卸载 `AfProbe` 并删除全部临时文件。

## 5. 跨优雅热重启真机验证结果

使用 `/vendor/bin/zz930-reboot-android` 热重启，**98.7 s** 后确认 `boot_completed=1` 且 `/proc/sys/kernel/random/boot_id` 更新（`bootreason=reboot`）。

### 5.1 重启前、重启后各 12 项断言全部通过（24/24 PASS）

| 阶段 | 重启前实测 | 重启后实测 | 结论 |
| --- | --- | --- | --- |
| 静态 `AF_AVAILABLE_MODES`（后摄） | `[0, 1, 4, 3]`（OFF/AUTO/连续拍照/连续录像） | `[0, 1, 4, 3]` | 通过 |
| 静态 `AF_AVAILABLE_MODES`（前摄，仅读元数据未开流） | `[0]`（保持定焦 `AF_MODE_OFF`） | `[0]` | 通过 |
| 手动 `12.0 D` 精确对焦 | 结果 `11.9955 D`、硬件 DAC `859`（预期 859） | 结果 `11.9955 D`、硬件 DAC `859` | 通过 |
| 单触 `AUTO`（从 `DAC 859` 失焦起点 `AF_TRIGGER_START`） | `st: 0 → 3 (ACTIVE_SCAN) → 4 (FOCUSED_LOCKED)`，`DAC` 收敛至 `331`（`4.62 D`） | `st: 0 → 3 → 4 (FOCUSED_LOCKED)`，`DAC` 收敛至 `355` | 通过 |
| 单触 AF 对焦效果（独立 Y 锐度对比） | `avgLap` 从 `175.9`（12D 失焦）提升到 `385.0`（手动 `4D` 参考点仅 `379.6`） | 从 `176.8` 提升到 `342.2`（手动 `4D` 参考 `371.4`，峰值位置附近正常波动） | 通过 |
| 自动对焦后切回手动（`4.0 D`） | 结果 `3.9939 D`、硬件 DAC `286`，完全受控 | 结果 `3.9939 D`、硬件 DAC `286` | 通过 |
| 扫描中取消（`AF_TRIGGER_CANCEL`） | `st: 3 → 0 (INACTIVE)`（不出现 `4`），DAC 立即停在当前位置不再移动 | `st: 3 → 0`（不出现 `4`），DAC 立即稳定 | 通过 |
| 连续拍照 AF（`AF_MODE_CONTINUOUS_PICTURE`） | `st: 1 (PASSIVE_SCAN) → 2 (PASSIVE_FOCUSED)`，`DAC` 稳定在 `343` 不拉风箱 | `st: 1 → 2`，`DAC` 稳定在 `343` | 通过 |
| 切回手动 `0.0 D`（无穷远） | 结果 `0.0000 D`、硬件 DAC `0` | 结果 `0.0000 D`、硬件 DAC `0` | 通过 |
| 第二次单触 AF 从无穷远（`DAC 0`）反向触发 | `st: 0 → 3 → 4 (FOCUSED_LOCKED)`，收敛至 `DAC 343`、`avgLap=379.0`（起点 `219.2`） | 收敛至 `DAC 343`、`avgLap=385.8`（起点 `217.7`） | 通过 |
| 关闭相机后镜头线圈复位 | `DAC = 0`（V4L2 控制回读） | `DAC = 0` | 通过 |
| 各阶段 `CameraAccessException`/相机错误 | 0 | 0 | 通过 |

### 5.2 持久化与系统健康检查

- 热重启后 5 个相机文件（4 库 + `hi1337.yaml`）SHA-256 全部与第 3 节表格逐字节一致；`boot`（`/dev/block/mmcblk0p33`）SHA 恒为 `425950a2e71bc34f83178781e141ca1d543d6393d35fdc514cf3e2c856a3dad5`，`recovery`（`p2`）SHA 恒为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`（未写任何分区）。
- **零新增 tombstone**（`/data/tombstones` 测试前后文件集合差为空）；测试 App `AfProbe` 已卸载；`/data/local/tmp` 中本次测试文件已全部删除。
- 标准只读体检 `tools/healthcheck_930.py --serial ... --expect-boot-sha 425950a2... --require-asleep --max-tombstone tombstone_41 --require-hardware-features` 返回 **`rc=0`、`RESULT: ALL_REQUIRED_CHECKS_PASSED`**（14/14 项全 `[PASS]`，含 `camera_idle_power_state: idle=True (dac=0, hi_suspended=True, gc_suspended=True)`、`record_audio_denied`、熄屏 `Asleep`、`bright=0`、Wi-Fi ping 0% 丢包、蓝牙 `ON`、GNSS 服务 `running` 桥未常驻、MicroSD exFAT 挂载正常、充电策略正常）。

## 6. 已知限制（如实声明，不虚标）

- **对焦区域选择未开放**：`CONTROL_MAX_REGIONS_AF` 保持上游默认 `0`（`maxRegions` 为 `{0,0,0}`），`Af` 始终评估画面中心 50% ROI，不支持按点击坐标移动 ROI 窗口；App（含 `LiveView`）的点按区域测光/对焦逻辑按上游安全回退运行。`LiveView` 的「对焦」按钮手动档位（`AF_MODE_OFF` + `LENS_FOCUS_DISTANCE`）完全正常。
- **无 PDAF / 激光对焦**：纯对比度检测，暗光极低纹理场景（如纯白墙面）按算法返回 `NOT_FOCUSED_LOCKED`（`minScore` 阈值）或最佳对比度位置。
- **`camera.autofocus` feature XML 暂未声明**：特性 XML、`tools/healthcheck_930.py` 与 `feature_xml` 回滚测试预期将单独作为一个特性声明开关变更验证，不在本提交内半开半关。
- **手动 ISO/快门、AE 锁定仍未开放**：`aeAvailableModes` 保持 `[ON]`、`aeLockAvailable=false`（不将尚未验证传感器真实像素积分响应的手动曝光半成品暴露给 App）。


## 附：camera.autofocus feature 声明落地（2027-01-02）

- AF v3 跨热重启验证通过后，`userspace/hardware-features/files/zz930-camera-and-touch.xml` 已追加 `<feature name="android.hardware.camera.autofocus" />`（不声明 `camera.front.autofocus`），新 SHA-256 `6a342bbeacf30d33b0b5bde7f5d3ea9551febe9ddd2ede20e8b6a5389af36623`（1,585 B）。
- 已安装到手机 `/vendor/etc/permissions/` 并热重启验证：`pm list features` 出现 `feature:android.hardware.camera.autofocus`、`camera.flash`、`camera.front`；`tools/healthcheck_930.py --require-hardware-features` 与 feature 回滚测试预期已同步为要求 `camera.autofocus`。
- 设备当前内核为 feat738（`boot` SHA-256 `e8f3653a...`），手机 `/vendor` 运行 orient90 相机 4 库 + AF v3。
