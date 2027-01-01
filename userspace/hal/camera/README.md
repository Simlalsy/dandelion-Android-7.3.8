# 相机开源栈（OSS libcamera + CPU `ipa_soft_simple`）

本目录包含 dandelion（Redmi 9A / MT6765，后置主摄 SK Hynix **HI1337**）在 7.3.8 内核上使用的**全开源相机用户态栈**：上游 `libcamera` `simple` pipeline + 软件 ISP（CPU 解拜耳 `ipa_soft_simple`），通过标准 HIDL `android.hardware.camera.provider@2.4` 接入 Android Camera2 框架。

- **不使用任何 MIUI 闭源 `libmtkcam` / `libcameracustom` 用户态库**，不使用任何闭源相机二进制 blob。
- **不依赖录音权限**：配套 `LiveView`（`userspace/apps/liveview/`）和 AOSP `DevCamera` 去门控版均不声明、不请求 `RECORD_AUDIO`。原生 AOSP `Camera2` 应用源码强制要求 `RECORD_AUDIO`（见 `CameraActivity` 权限检查），因此在本项目中不作为测试入口。
- **方向与光学元数据**：本机后置主摄 `SENSOR_ORIENTATION = 90`（`camera_hal.yaml` `rotation: 90`，CDD 定义的“原始像素转正需顺时针 90°”；此前 0° 会让标准第三方相机预览侧转并拉伸）；光圈 **f/2.2**、焦距 **3.43 mm**、感光度范围 **ISO 100–3200**、超焦距 **0.3333 D** 均取自 4.19 原厂元数据并经真机 EXIF 验证。
- **图像隐私**：所有测试工具默认内存中处理 JPEG、不写入手机相册（`savedToDisk=0`），不往公开仓库提交任何测试照片。

## 1. 上游来源、补丁与许可证归属

| 组成 | 来源与版本 | 许可证 |
| --- | --- | --- |
| libcamera 基础源码 | `https://github.com/haretic/android_external_libcamera.git`，固定提交 `8cc8d955265fb68243c6648cd5826dc31e5e9461`（基于 libcamera `0.7.2+r1 softisp`，上游已含 MediaTek `MTISP` RAW10 格式与着色器支持） | 核心 `LGPL-2.1-or-later`，Android HAL / IPA 模块按各文件 SPDX（`Apache-2.0`、`BSD-2-Clause`、`GPL-2.0` 等） |
| 本项目本地修改 | `dandelion-libcamera.patch`（相对上述精确提交的 `src/` 与 `include/` 完整统一补丁，纯 LF） | 与原文件各自上游许可证保持一致 |
| `libyaml` | `0.2.5`（`https://github.com/yaml/libyaml`，`setup_workdir.sh` 自动拉取） | MIT |
| `libyuv` | 提交 `3cd1e08fbb06dba5658f0d69a56eddbaddcbf627`（版本 2000，`setup_workdir.sh` 自动拉取；AOSP 13 自带 `external/libyuv` r1732 缺少 `NV12Scale`/`UVScale`，故使用新版独立编译静态 `libyuv.a`） | BSD-3-Clause |
| Python `ply` | `3.11`（mojom 解析依赖，纯 Python；`setup_workdir.sh` 通过 PyPI 官方 JSON 接口下载源码包并**校验 SHA-256** 后解压到 `pylibs/`，**无需 pip**） | BSD |

本仓库不提交任何编译好的 `.so` 二进制，仅提交补丁、配置与可复现构建脚本。

## 2. `dandelion-libcamera.patch` 修复与功能内容

1. **句柄与崩溃修复**：`src/android/camera_device.cpp` 中 `SharedFD fd{ rawFd }` 不 `dup` 导致 fd 双关闭的问题改为正确接管/复制语义；`src/libcamera/software_isp/debayer_cpu.cpp` `mmap` 失败分支补齐 `outputBufferReady`/`inputBufferReady` 回调，避免断言崩溃。
2. **JPEG 平面断言修复**：`src/android/camera_stream.cpp` 对后处理输出流（如 `JPEG`）原先错误使用源流 `configuration()`（`NV12` 双平面）构造目标缓冲，导致 `post_processor_jpeg` 触发 `assert(destination->numPlanes() == 1)`；现根据输出流格式（`camera3Stream_->format`）解析真实像素格式构造目标缓冲。
3. **手电筒与闪光灯支持**：
   - `camera3_hal.cpp` 实现 `hal_set_torch_mode`（写 `/sys/class/leds/sy7803:torch/brightness` 并通过 `torch_mode_status_change` 回调通知框架状态），`hal_set_callbacks` 保存回调；
   - `camera_capabilities.cpp` 对**后摄**（且补光灯节点存在）上报 `android.flash.info.available = true`，前摄如实上报 `false`（见第 14 项）；
   - 真机验证 Camera2 `FLASH_MODE_SINGLE` 单帧闪光拍照可真实触发闪光灯管补光（暗场景 JPEG 从 ~240KB 增至 ~555KB，`valid=true`）。
4. **HI1337 增益模型**：`src/ipa/libipa/camera_sensor_helper.cpp` 的 `CameraSensorHelperHi1337` 按原厂 `BASEGAIN = 64` 线性模型映射：寄存器 `0x0213 = gain/4 - 16`，码值 `64..1024`、步长 `4` 对应实际增益 **`1.0x..16.0x`（步长 `1/16x`）**，使 `ipa_simple` 日志报告正确的 `gain 1-16` 范围。
5. **真实 `AE_STATE` 状态上报**：
   - `src/ipa/simple/algorithms/agc.cpp` / `agc.h`：每次 `configure` 重置跟踪，按**实际施加给传感器的曝光行数与模拟增益连续 6 帧相对变化 ≤1%** 判定已收敛，输出 `AeStateConverged(2)`，否则输出 `AeStateSearching(1)`（只写结果元数据，不改曝光控制算法）；
   - `src/android/camera_device.cpp` 将 `metadata.get(controls::AeState)` 映射到 `ANDROID_CONTROL_AE_STATE`（不再硬编码写死 `CONVERGED`）。真机冷启动前 ~15 帧实测报 `1 (SEARCHING)`，亮度稳定后持续报 `2 (CONVERGED)`。
6. **4.19 静态元数据对齐**：`camera_capabilities.cpp` 将上游硬编码占位的 `sensitivityRange {32, 2400}` 改为 **`{100, 3200}`**，`hyperfocalDistance` 由 `0` 改为 **`0.3333f`**（均来自 4.19 `libcam.halsensor.so` 构造函数元数据）。
7. **手动对焦（VCM）支持（真机端到端验证）**：
   - `camera_capabilities.cpp`：`LENS_INFO_MINIMUM_FOCUS_DISTANCE` 设为 4.19 原厂 7cm 微距对应的 **`14.2857f` D**，`LENS_INFO_FOCUS_DISTANCE_CALIBRATION` 如实上报 **`APPROXIMATE`**（线性近似映射，非逐颗标定曲线）；请求模板默认 `LENS_FOCUS_DISTANCE = 0.0f`（无穷远）。遵循 Android Camera2 规范（`AF_MODE` 枚举不含 `MANUAL`），手动对焦通过 **`CONTROL_AF_MODE = OFF` + `LENS_FOCUS_DISTANCE`** 触发；带 VCM 的后摄在 IPA `Af` 算法（见第 18 项）启用时 `afAvailableModes` 为 **`[OFF, AUTO, CONTINUOUS_PICTURE, CONTINUOUS_VIDEO]`**（不虚报未实现的 `MACRO`/`EDOF`），定焦前摄保持诚实的 `[OFF]`。
   - `camera_device.cpp`：在 `processControls()` 中把 `AF_MODE_OFF` 下的 `LENS_FOCUS_DISTANCE`（限幅 `0..14.2857` D、检查 `isfinite`）写入 libcamera `controls::LensPosition`，并在结果元数据中回填 `ANDROID_LENS_FOCUS_DISTANCE`。
   - `simple.cpp`：在 `generateControls()` 中（仅当 `sensor_->focusLens()` 非空时）向 `Camera` 控制表注册 `LensPosition`（范围 `0..14.2857`、默认 `0.0`，**否则 `ControlList::set` 会因槽位不存在而静默丢弃**）；在 `queueRequestDevice()` 中把屈光度线性映射为 DAC `round(diop * 1023 / 14.2857)`（限幅 `0..1023`），并用成员 `lastFocusDac_` 记忆上次施加值，**只在目标 DAC 变化时调用 `focusLens()->setFocusPosition()`**，避免驱动内 20ms DAC 建立延时拖慢 30fps 稳态帧率；在 `stopDevice()` 中自动将 VCM 归位 `DAC 0`（线圈电流归零）并重置 `lastFocusDac_ = -1`，防止用户停在近摄档位退出 App 后持续耗电。
8. **像元尺寸与物理像面元数据**：`src/libcamera/sensor/camera_sensor_properties.cpp` 为 `hi1337` 补充 `.unitCellSize = { 1004, 1005 }`（单位 nm 纳米，对应约 1.004 µm 像元间距），HAL 据此计算的 `SENSOR_INFO_PHYSICAL_SIZE` 为约 `4.225 × 3.136 mm`（与 4.19 原厂 `4.224 × 3.136 mm` 一致）；并为 `gc5035` 补充 `.unitCellSize = { 1119, 1116 }`，前摄 `SENSOR_INFO_PHYSICAL_SIZE` 为 `2.900 × 2.170 mm`（与 4.19 原厂 `2.90 × 2.17 mm` 一致）。
9. **编译兼容**：`include/libcamera/base/utils.h` 为 Android 13 LLVM 14 libc++ 增加 `Duration` 相除的运算符重载；`exposure_mode_helper.cpp` 与 `lux.cpp` 将 chrono 时长相除改为 `.count()` 比值；`debayer_egl.cpp` 将 C++20 `string_view::starts_with` 改为 C++17 `substr` 写法（Android 13 clang-14 默认 gnu++17）。
10. **PowerVR Rogue / HIDL gralloc 2.0 预览布局与内部缓冲分配器修复（13MP 预览条纹根因修复）**：
   - `src/android/mm/android_camera_buffer.cpp`：本机 `gralloc.rogue.so` 是 HIDL gralloc 2.0，`getPlaneLayouts()`（gralloc 4.0 接口）不返回布局，原代码于是退回“紧凑双平面 NV12、`stride = width`”假布局，导致 `matchesLayout` 拿假布局比假布局恒为真、预览 `(direct)` 直写 gralloc。实际上 gralloc 为 `0x22`（`IMPLEMENTATION_DEFINED`）Surface 分配的是 **3 平面平面 YUV**（如 `4200×3120` 时 `yStride=4224`、`cStride=2112`、`chroma_step=1`），旧直写每行错位且 UV 写错平面，表现为横向拖影条纹 + 底部未写 UV=0 的亮绿带。现补充 **`lockYCbCr` 后备查询**（仅对 NV12/NV21 启用），读取真实 `ystride/cstride/chroma_step` 与相对偏移，按相邻偏移差精确计算各平面 `size`（绝不越界/重叠），正确判定半平面色度交换 `swapsChroma` 或 3 平面 `[Y, Cb, Cr]` 顺序（与 `PostProcessorYuv` 的 `SplitUVPlane` 写入顺序一致）。布局不一致时上游既有逻辑自动把预览流改为 `Type::Internal`，经 `PostProcessorYuv`（`libyuv::NV12Scale` / `SplitUVPlane`）写入目标真实布局，1280 与 13MP 预览均彻底干净正立。
   - `src/android/mm/dmabuf_frame_buffer_allocator.cpp`：内部帧缓冲分配器由 `CmaHeap | SystemHeap | UMaBuf` 改为 **仅 `SystemHeap`（`/dev/dma_heap/system`）**。原先优先命中 `/dev/dma_heap/reserved`（小容量预留 CMA 堆），单张 13MP NV12（约 19.6MB）JPEG 尚可分配，切成 `Type::Internal` 预览多帧在途池后 CMA 耗尽报 `dma-heap allocation failure`。内部缓冲仅供 CPU 软件 ISP 与编码器读写，使用分页系统内存堆既不占 CMA 也消除分配失败。
11. **IPA 代理启动期断言修复（生成后处理）**：上游 mojom 模板为 `IPAProxySoftThreaded` 生成的 `setSensorControlsHandler`、`setIspParamsHandler`、`metadataReadyHandler` 含有 `ASSERT(state_ != ProxyStopped)`。在 libcamera `simple` 管线中，provider 启动枚举阶段 `CameraCapabilities::initializeStreamConfigurations()` 会执行 `Camera::configure()` 并在 IPA 代理仍处于 `ProxyStopped` 状态时触发 `setSensorControls` 信号，直接断言 SIGABRT 崩溃（真机 tombstone 回溯已实证）。`setup_workdir.sh` 在生成 mojom 代码后自动将这 3 处断言精确替换为 `if (state_ == ProxyStopped) return;`（带数量==3 严格校验），保证正常推流期信号不受影响。


12. **后处理工作线程先停止再释放资源（修复拍照中切流/关相机死锁）**：上游 `CameraDevice::stop()` 在 `camera_->stop()` 后直接 `descriptors_ = {}` 并 `streams_.clear()`，而 `CameraStream::~CameraStream()` 又在析构函数体里先 `allocatedBuffers_.clear()`/`allocator_.reset()`、之后才析构成员 `worker_` 去 join 后处理线程。当 13MP 高负载 JPEG 仍在 `PostProcessorWorker` 线程内编码时切分辨率（`configureStreams()` 入口即调用 `stop()`）或关闭相机，worker 线程会继续访问已被释放的 `streamBuffer->request`（在编码与 `streamProcessingComplete()` 中解引用并加锁）以及已释放的源帧缓冲（use-after-free / 死锁，真机上会导致 provider 乃至依赖它的系统服务与 adbd 失去响应）。本补丁新增 `CameraStream::stopWorker()`：在 `CameraDevice::stop()` 释放 `descriptors_`/`streams_` 之前先 join 停止全部 worker 线程，并在 `~CameraStream()` 函数体最开头先 `worker_.reset()`，同时为 `process()` 增加 `worker_` 空指针防御。
13. **GC5035 前置摄像头增益 Helper**：`src/ipa/libipa/camera_sensor_helper.cpp` 新增 `CameraSensorHelperGc5035` 并注册 `"gc5035"`：内核 `gc5035` 驱动的 `ANALOGUE_GAIN` 范围为 `64..1024`（64 = 1.0x、1024 = 16.0x，1 码 = 1/64x），`gainCode(gain)` 返回 `clamp(round(gain*64), 64, 1024)`，`gain(code)` 返回 `code/64.0`，`blackLevel_` 设为 `4096`。缺少该 helper 时软件 ISP 会把码值 64 当作 64x 线性增益导致严重过曝。
14. **多摄像头静态元数据与手电筒归属隔离（双摄真机运行时验证）**：
    - `camera_capabilities.cpp`：`flash.info.available` 仅对 `CAMERA_FACING_BACK` 且补光灯节点存在的相机报 `true`，无前灯的前摄报 `false`；`minimumFocusDistance`（`14.2857` 或 `0.0`）、`hyperfocalDistance`（`0.3333` 或 `0.0`）、`focusDistanceCalibration`（`APPROXIMATE` 或 `UNCALIBRATED`）以及请求模板中是否写入 `LENS_FOCUS_DISTANCE` 默认值，全部按该相机 `camera_->controls()` 是否包含 `controls::LensPosition`（即有 VCM 对焦马达）决定。修复前前摄会错误继承后摄的闪光灯与 `14.2857 D` 对焦参数。
    - `camera_device.cpp`：仅当相机支持 `controls::LensPosition` 时处理 `LENS_FOCUS_DISTANCE` 并执行 `controls.set(LensPosition)`，彻底消除无对焦马达前摄初始化时的 `Control 0x00000028 is not valid` `E libcamera` 报错。
    - `camera3_hal.cpp`：`hal_set_torch_mode` 不再写死只允许 `camera_id == "0"`（libcamera 相机 ID `"0"`/`"1"` 随子设备枚举顺序变化），改为遍历 `CameraHalManager` 找到 `CAMERA_FACING_BACK` 的真实相机 ID 进行匹配；前摄不再能误绑定或点亮后摄闪光灯。
15. **Android 白平衡增益结果元数据上报（`ANDROID_COLOR_CORRECTION_GAINS`）**：`camera_device.cpp` 在构造结果 `resultMetadata` 时读取 IPA `controls::ColourGains`（`ipa_simple` 的 `Awb` 每帧写入 `{r, b}`），按 Camera2 4 元素顺序 `{rGain, 1.0f, 1.0f, bGain}` 写入 `ANDROID_COLOR_CORRECTION_GAINS`；`camera_capabilities.cpp` 将其加入 `availableResultKeys_`。修复前框架端 `CaptureResult.get(COLOR_CORRECTION_GAINS)` 恒为 `null`（App 读到的实时白平衡增益为 0）。
16. **CPU 软 ISP 按行统计补齐白平衡分区 `awbZones`（分区灰世界与 locus 约束的根因修复）**：上游 `SwStatsCpu` 仅在整帧路径 `processMtisp10Frame2`（供 `mode: gpu`/EGL 路径调用）里设置 `zoneRow_`；CPU 模式 `DebayerCpu` 走的是多线程按行路径 `processLine0`/`processLine2`（从不调用 `processFrame`），导致共享成员 `zoneRow_` 永远为 `-1`，`statsBGGR12Line0` 中的分区累加分支从未执行，`awbZones`（16×12 共 192 个分区）恒全 0。因此 `ipa_simple` 的 `Awb::zoneGains` 永远因有效灰区数 `< 6` 返回 `false`，分区灰世界与 locus 投影在 CPU 模式下完全未生效。本补丁把 `zoneRow` 改为显式函数参数传入 `stats0_`（删除共享成员 `zoneRow_`，避免多线程写竞争，且不改动共享内存 `SwIspStats` 结构 ABI）：`processLine0`/`processLine2` 按当前行号 `y` 映射到 `0..kAwbZonesY-1` 分区并传入，`statsBGGR12Line0` 按 12-bit 尺度累加各分区 `r/g/b/samples/clipped`（数值尺度与 AGC/AWB 的 `zoneBlack = black * 16` 预期一致）。
17. **CPU 软 ISP 数码变焦（`SCALER_CROP_REGION`，对齐 Camera2 `activeArray` 坐标系）**：上游 `DebayerCpu` 未开放裁剪与空间缩放（`canCrop()` 恒 false、`process` 忽略 `crop` 参数）。本补丁在不引入 `mode: gpu`（本机 Redroid 下低帧率且花屏）的前提下，复用上游 `simple` 管线与 `DebayerEGL` 的 `ScalerCrop` 控制架构在 CPU 后端原生实现变焦：
   - `debayer_cpu.h` / `debayer_cpu.cpp`：`DebayerCpu::canCrop()` 静态返回 `true`；按 `DebayerEGL` 的 `kMaxCropScale=1.05` 与窗口/渲染步长模型计算 `centerWindow_`/`defaultWindow_`/`renderStride_`；行缓冲按 `maxLineWidth_` 预分配并以 `setFrameRange` 逐帧安全同步（受 `workPendingMutex_` 条件变量保护，无跨线程数据竞争）；非 1:1 裁剪窗口时先解拜耳到内部双平面缓冲 `bounceNv12_`，再调用静态链接的 **`libyuv::NV12Scale`（双线性滤波 `kFilterBilinear`）** 缩放到输出 NV12；统计窗口 `stats_->setWindow` 同步为当前裁剪尺寸，保持分区 AWB/AGC 统计一致；仅在输出为可写 NV12 时启用空间缩放。
   - `simple.cpp`：`sensorCrop_` 按 Camera2 规范优先取 `PixelArrayActiveAreas`（本机 4 合 1 binning 下原生 `4208×3120` 活动阵列）而非 binning 后模拟裁剪框；并在实际配置 `inputCfg` 后、调用 `swIsp_->configure` 前同步 `data->captureSize_ = inputCfg.size`，保证 `zoomCrop` 的比例换算分母与实际传给软 ISP 的输入像素尺寸（`2104×1560`）严格一致。
   - `camera_device.cpp`：`processControls` 在请求未携带 `ANDROID_SCALER_CROP_REGION` 时，按 `CaptureRequest.SCALER_CROP_REGION` 官方 Javadoc 缺省语义（*"left as the default activeArray size"*）显式下发 `activeArray` 给 `controls::ScalerCrop`——因为上游 `simple` 的 `zoomCrop` 设计是“未指定 `ScalerCrop` 时保持上一次裁剪”（粘性状态），而 Android `cameraserver` 又只把显式设置的键放进 `camera3Request->settings`，若不在 HAL 补齐缺省 `activeArray`，App 切回 `1.0×`（不写 crop）就会一直停在上一档放大视野。同时 `build_libcamera.sh` 为 `core` 静态链接已构建好的 `libyuv.a`（不新增任何动态 `DT_NEEDED`）。

18. **主摄对比度自动对焦（CDAF）算法与 Camera2 AF 控制链路（第 18 项，真机跨重启验证）**：
   - 新增上游标准 IPA 算法 `src/ipa/simple/algorithms/af.{h,cpp}`（`meson.build` 与 `build_libcamera.sh` 的 `IPA_SRCS` 同步收录），仅在后摄 `hi1337.yaml` 实例化（定焦前摄 `gc5035.yaml` 不含 `Af`，保持 `afModes=[OFF]`）。在 `SwStatsCpu` 的 `statsBGGR12Line0` 中累加中心 50% ROI 同色绿像素横向差分平方和写入 `SwIspStats`（新增 `contrastSumSq`/`contrastSamples`，`libcamera.so` 与 `ipa_soft_simple.so` 成套干净重编）。
   - 搜索算法为确定性的**起点基线 + 5 个近邻优先全行程粗点 + 3 轮（步长 `48/24/12`）冻结中心罗盘细化**共 12 个统计帧预算（30 fps 预览下约 `1.6 s`），收尾停在全局最高分对应的 `bestDac`；连续模式锁定后做守峰监测，明显失焦自动重扫。
   - DAC 物理写入在 IPA `Af` 存在时统一由 `simple.cpp` 的 `metadataReady` 按 IPA 输出的 `LensPosition` 去重执行，并受 `lensControlActive_` 停流门控保护，`stopDevice` 归位 DAC 0。
   - `camera_device.cpp` 完成 Android ↔ libcamera 枚举映射（`AF_TRIGGER_IDLE/START/CANCEL` → 仅在 START/CANCEL 帧写 `controls::AfTrigger`；`AF_STATE` 按模式映射 `ACTIVE_SCAN/FOCUSED_LOCKED/NOT_FOCUSED_LOCKED` 或 `PASSIVE_SCAN/PASSIVE_FOCUSED`；`LENS_FOCUS_DISTANCE` 回填真实镜头位置；扫描时报 `LENS_STATE_MOVING`）。详见 [自动对焦 CDAF 对齐专项报告](../../../Documentation/dandelion/autofocus-cdaf-alignment.md)。

## 3. 从零复现构建

### 3.1 构建环境要求

- WSL Linux（`Ubuntu-24.04` 或 AOSP 编译发行版均可，需能联网拉取上游仓库）：
  - `python3`（3.10+，**不需要 pip**）、`git`；
  - 本机内已编译过 `generic_arm64` 的 **AOSP 13** 源码树与 `out` 目录（用于提供 `libc++`、HIDL 生成头文件、`libcamera_metadata.so`、`libc++fs.a` 等；增量编译相机模块不会重跑 `systemimage`，不碰系统镜像）。
- AOSP 预置交叉编译器：`$AOSP_ROOT/prebuilts/clang/host/linux-x86/clang-r450784d`。
- NDK `android-33` sysroot（`usr/lib/aarch64-linux-android/33` 目录，提供 arm64 版 `crtbegin_so.o`、`libc.so`、`libm.so`、`libdl.so`；解压的 NDK r29 或兼容 sysroot 均可）。

环境变量（均可用同名环境变量覆盖默认值）：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DAND_WORK` | `<本目录>/build-work` | 独立构建工作目录（包含 `out/`、`gen/`、`compat/` 等） |
| `LIBCAMERA_SRC` | `$DAND_WORK/libcamera-src` | libcamera 源码目录（脚本自动克隆到固定 commit 并打补丁） |
| `AOSP_ROOT` | `/home/builder/aosp` | AOSP 13 源码根目录 |
| `AOSP_OUT` | `/home/builder/aosp-out/aosp` | AOSP `out/` 目录路径 |
| `NDK_SYSROOT` | `/opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33` | NDK `usr/lib/aarch64-linux-android/33` 绝对路径（建议显式导出） |

### 3.2 一键构建

在 WSL 终端中执行：

```bash
export AOSP_ROOT=/path/to/aosp
export AOSP_OUT=/path/to/aosp/out
export NDK_SYSROOT=/path/to/ndk/sysroot/usr/lib/aarch64-linux-android/33
bash setup_workdir.sh
```

`setup_workdir.sh` 自动完成：
1. 克隆 `haretic/android_external_libcamera` 并检出 `8cc8d955...`、应用 `dandelion-libcamera.patch`；
2. 拉取 `libyaml 0.2.5`、`libyuv`（固定提交 `3cd1e08f...`）并复制 `compat/` 与 `libyaml-config/` 头文件；
3. 从 PyPI 下载并校验 `ply==3.11` 源码包到 `pylibs/`；
4. 运行 `gen_codegen.sh`（生成 `control_ids`/`property_ids`/`formats`/`glsl_shaders` 头文件与 `.cpp`）和 `gen_mojom.sh`（生成 `soft` IPA 接口/序列化/代理头文件与 `.cpp`）；
5. 将生成的 `soft_ipa_proxy.cpp` 中 3 处启动期 `ProxyStopped` 断言改为优雅早返回；
6. 编译 `libyaml.a`、`libyuv.a`、`libcamera-base.so`、`libcamera.so`、`ipa_soft_simple.so`、`camera.libcamera.so`。

增量构建单个目标（脚本按 `.o` mtime 跳过未修改文件）：

```bash
bash build_libcamera.sh ipa   # 只重编 IPA（约 5~20 秒）
bash build_libcamera.sh hal   # 只重编 Android HAL 库（约 2~10 秒）
bash build_libcamera.sh all   # yaml + libyuv + base + core + ipa + hal 全套
```

编译产物位于 `$DAND_WORK/out/lib/`：`libcamera-base.so`、`libcamera.so`、`ipa_soft_simple.so`、`camera.libcamera.so`。

### 构建可复现性与增量编译注意事项

- `setup_workdir.sh` 把上游源码固定到 `8cc8d955`、补丁与 mojom/codegen 生成步骤固定，**应用补丁后的源码树（`src/` 与 `include/`）逐字节可复现**。
- 仓库内 `build_libcamera.sh` 为单文件 `.cpp` mtime 增量跳过脚本（不跟踪头文件依赖）：**修改公共头文件或补丁后，请换全新 `DAND_WORK` 目录运行 `setup_workdir.sh` 全量重编**，不要复用旧 `out/obj`，以免新旧头文件 `.o` 混链。
- ELF 的 `LOG`/`ASSERT` 宏内嵌编译时源码绝对路径（`__FILE__`）：只要 `DAND_WORK` 路径长度不同，二进制内字符串偏移与 ELF 对齐就会变化，`.so` 的 SHA-256 也随之不同（功能代码逻辑一致）。因此**跨机器构建出的 `.so` 不要求 SHA 相等**，但同一干净构建批次安装到设备后、并在重启前后核对的 4 个 `.so` SHA-256 应完全一致。

## 4. 部署到设备（vendor）

所有 `.so` 与配置文件属主均为 `root:root`、权限 `0644`；所有目录权限 `0755`。
**先关闭所有相机应用并停 provider，再原子替换文件**（直接覆盖运行中 ELF 或流开启状态下杀 provider 可能导致框架 `cameraserver` 崩溃）：

```bash
am force-stop com.dandelion.liveview
setprop ctl.stop vendor.camera-provider-2-4
# ... 按下表复制到 .new 临时文件后 mv 原子替换，并 sync ...
setprop ctl.start vendor.camera-provider-2-4
```

| 来源文件 | 设备目标路径 |
| --- | --- |
| `out/lib/libcamera-base.so` | `/vendor/lib64/libcamera-base.so` |
| `out/lib/libcamera.so` | `/vendor/lib64/libcamera.so` |
| `out/lib/ipa_soft_simple.so` | `/vendor/lib64/libcamera/ipa/ipa_soft_simple.so` |
| `out/lib/camera.libcamera.so` | `/vendor/lib64/hw/camera.redroid.so`（Redroid 相机框架默认加载 `hw/camera.redroid.so`） |
| `configs/configuration.yaml` | `/vendor/etc/libcamera/configuration.yaml` |
| `configs/camera_hal.yaml` | `/vendor/etc/libcamera/camera_hal.yaml` |
| `configs/ipa/simple/hi1337.yaml` | `/vendor/etc/libcamera/ipa/simple/hi1337.yaml` |
| `configs/ipa/simple/gc5035.yaml` | `/vendor/etc/libcamera/ipa/simple/gc5035.yaml`（前摄 GC5035 调谐文件；前摄启用时**必须存在**，否则该摄头 `ipa->init` 失败） |
| 上游 `src/ipa/simple/data/uncalibrated.yaml` | `/vendor/etc/libcamera/ipa/simple/uncalibrated.yaml`（软件 ISP 回退标定文件） |
| `etc/init/dandelion-camera.rc` | `/vendor/etc/init/dandelion-camera.rc`（`on post-fs-data` 首行同步 `exec` `zz930-gc5035-load.sh`） |
| `etc/bin/zz930-gc5035-load.sh` | `/vendor/bin/zz930-gc5035-load.sh`（权限 `0755` `root:root`） |
| `build_gc5035_ko.sh` 编出的 `gc5035.ko` | `/vendor/lib/modules-930/gc5035.ko`（权限 `0644` `root:root`；**放持久子目录**，勿放 `/vendor` 根目录或跨重启放 `/data/local/tmp`，二者开机都会被清理） |
| `etc/vintf/reference-camera-provider-2.4.xml` | **仅作参考片段，不要直接拷入 `manifest/`**：本机 `/vendor/etc/vintf/manifest.xml` 已声明 `android.hardware.camera.provider` `@2.4::ICameraProvider/legacy/0`；若目标系统确实未声明，参照该片段合并进现有 `manifest.xml`（重复声明会导致 VINTF 冲突） |
| 仓库 `tools/persist930/persist_files/zz930hal-prep.sh` | `/vendor/bin/zz930hal-prep.sh`（权限 `0755`） |

部署与运行说明：
- `dandelion-camera.rc` 已在 `on post-fs-data` 中设置 `/dev/media0`、`/dev/video*`、`/dev/v4l-subdev0..3`（双摄启用时前摄模块同步加载后会出现 `v4l-subdev0..5`，由加载脚本和 `zz930hal-prep.sh` 一并设为 `0:1047` `0660`）和 `/dev/dma_heap/*` 权限；并在 `on post-fs-data` **首行**同步执行 `exec - root root -- /vendor/bin/zz930-gc5035-load.sh`（仅当内核为 `7.3.8-userxd+ #930` 且 `/vendor/lib/modules-930/gc5035.ko` 存在时 `insmod`）。**为什么必须在 `post-fs-data` 同步加载 `gc5035.ko`？** `seninf` 的异步 notifier 会等 DT 中所有带 endpoint 的传感器都绑定完成才创建 `/dev/v4l-subdev*` 节点；若 `gc5035` 在相机 provider 启动后才加载，provider 启动时后摄子设备节点尚未生成，会枚举到 0 个摄像头。必须在 `class_start hal` 之前同步 `insmod` 完成绑定。
- 手电筒需要 `/sys/class/leds/sy7803:torch/brightness` 对相机服务可写：`tools/persist930/persist_files/zz930hal-prep.sh` 将其设为 `chown 0:1047`、`chmod 0660`；同一脚本开机 `post-fs-data` 阶段对 `/dev/v4l-subdev*` 统一执行 `chown 0:1047` + `chmod 0660`（覆盖 VCM 新增的 `v4l-subdev3`），并对背光节点设为 `0:1000` `0664`。
- 本目录附带设备端一键原子安装与回滚脚本 **`install_device.sh`**（在手机上以 root 运行；自动把首次安装前的原始文件备份到持久私有目录 **`/data/vendor/cam930_backup`**（`0700`，跨重启且不受 `/data/local/tmp` 临时清理影响），并在 `manifest.tsv` 中记录每个受管文件在首次安装前**是否存在**：重复 `install` 升级不会覆盖原始基线；`rollback` 对安装前存在的文件恢复原备份并校验 SHA-256，对本次新引入的文件（如 `dandelion-camera.rc`、`camera.redroid.so`、`gc5035.yaml` 等）彻底删除，最后归档备份目录防止二次误回滚。全程经 `.new.$$` 临时文件原子替换并安全重启 provider，绝不手动 `kill` provider）：
  - 若相机是通过手工部署或旧版脚本写入的（手机 `/data/vendor/cam930_backup` 不存在），`install_device.sh rollback` 会明确拒绝半回滚并退出；请使用 PC 端 `tools/persist930/rollback_all.py`（已升级为在 Recovery 挂载 `p41` 时先自动回滚相机层，再做基础持久层回滚和 `#219` boot 恢复），保证不会因 `vendor/lib/modules-930` 里残留 `gc5035.ko` 或 `vendor/etc/init` 里残留 `dandelion-camera.rc` 而在基础层回滚中途报错退出。

```bash
# 在 PC 上把编译产物与本目录配置、rc、prep 脚本放到暂存目录后 push 到手机 /data/local/tmp/cam_stage，
# 保持 install_device.sh 注释里列出的目录层级，然后在手机 root shell 执行：
sh /data/local/tmp/cam_stage/install_device.sh /data/local/tmp/cam_stage           # 安装
sh /data/local/tmp/cam_stage/install_device.sh /data/local/tmp/cam_stage rollback  # 精确回到首次安装前的 /vendor 状态
```

  - 离线沙箱测试 `test_install_device_sandbox.py`（Linux / WSL 下运行 `python3 test_install_device_sandbox.py`）会用真实 `sh` 在临时假根目录中执行 `install_device.sh` 本体，验证首次安装 → 升级重装 → 回滚完全还原目录与文件、已存在的 `gc5035.yaml`/加载脚本/`.ko` 被正确恢复而不被误删、二次回滚安全拒绝。

- `hi1337.yaml` 由 libcamera 软件 ISP 按传感器型号 `hi1337` 自动从 `/vendor/etc/libcamera/ipa/simple/hi1337.yaml` 加载。

## 5. 配套内核要求（必须与本分支内核配套）

本仓库内核分支已包含以下真机验证的内核改动（缺少任何一项都会导致不出流、方向错误或崩溃）：
1. 物理 CSI 端口在 **`csi1` (`0x11c12000`) → `seninf3`（`seninf` `port@1`）**，DT 中 `port@0` 无 endpoint，4 lane MIPI，时钟/复位/供电按 `hi1337` DT 节点配置。
2. `drivers/media/i2c/hi1337.c`：`SENSOR_ROTATION=0`（本机实测物理方向）、`get_selection` 支持 `CROP`/`CROP_BOUNDS`/`NATIVE_SIZE`，`VBLANK` 动态修改同步更新 `EXPOSURE` 上限 `vts - 7`（与 4.19 `margin=7` 一致）。
3. `drivers/media/i2c/cn3927af.c`：CN3927AF 镜头马达 VCM 子设备驱动（`compatible = "mediatek,cn3927af"`、I2C2 地址 `0x0c`、`vcamio-supply` + `vldo28-supply` 两路供电、EDLC 初始化 6 字且每字间隔 1–2ms、写 DAC 后 20ms 建立延时、`i2c_set_clientdata` 指向私有结构体、`MEDIA_ENT_F_LENS` + `V4L2_CID_FOCUS_ABSOLUTE`、调试 `position`/`position_raw`/`power_state` sysfs 节点）。DTS 中 `hi1337` 节点需含 `lens-focus = <0x400>` 指向 `camera_main_af@c` 的 `phandle = <0x400>`，建立 ancillary 媒体链路。
4. `drivers/media/platform/mediatek/isp/mtk_camsv_mt6765.c`：`IMGO_XSIZE`（`0x230`）写 **`bpl - 1U`（每行 DMA 字节数减 1）**，与 `IMGO_STRIDE` 字节行步长 `l_stride = stride | bpl` 一致（上游 `mtk_camsv_hw.c` 同样写 `bpl - 1U`；像素域宽度由 `TG_SEN_GRAB_PXL` 负责）。**根因考据**：早期 `bpl` 只按 2 字节对齐（`2104` 宽得到 `2630` 字节）时 DMA 异常；后来同时做了“`bpl` 4 字节对齐（`2632`）”与“把 `XSIZE` 改为像素宽 `w-1`（`2103`）”两个改动——真正修好 DMA 的是 **`bpl` 4 字节对齐**，而 `XSIZE=w-1` 反而让 DMA 每行只搬 `width` 字节（RAW10 每像素仅 1 字节），使 13MP JPEG 右 20%（`x=3362` 起）残留缓冲内上一帧旧画面、1280 JPEG 右侧 9 列为未写噪声。改回 `bpl - 1U` 后，13MP 硬件流满 30fps 零错误，两张分辨率 JPEG 全宽连续无接缝。
5. `drivers/media/platform/mediatek/isp/mtk_camsv_video.c`：`bytesperline` 按 **4 字节**对齐（`2104` 宽 RAW10 对应 `stride = 2632` 而非 2630）——硬件 DMA 的 `IMGO_STRIDE` 行距与 V4L2 `bytesperline` 同步取该值，CPU 模式下画面无错位（实测 30fps），同时消除非 4 对齐行距。
6. `drivers/media/i2c/hi1337.c` 双模式：`mode 0` 默认 `preview_2104x1560_30fps`（`link_freq=360MHz`、`pixel_rate=288MHz`、`HTS=2880`、`VTS=3322`，`V4L2_SEL_TGT_CROP` 返回 `2104×1560` 使 AGC `binning_` 比例保持 1），`mode 1` 全像素 `capture_4208x3120_30fps`（`link_freq=720MHz`、`pixel_rate=576MHz`、4-lane `1440Mbps/lane`、`HTS=5760`、`VTS=3333`，寄存器表与 4.19 逐对一致）；`LINK_FREQ` 为菜单 `{240000000, 360000000, 720000000}` 供 `seninf` 正确读取链路频率；`CROP_BOUNDS`/`CROP_DEFAULT`/`NATIVE_SIZE` 返回 `4208×3120` 供 `PIXEL_ARRAY_SIZE` 与 `SENSOR_INFO_ACTIVE_ARRAY_SIZE` 上报。软件 ISP 软解拜耳最大有效输出宽为 `(W - 8) & ~3`，因此 HAL 对全像素输出的 JPEG/预览尺寸为 **`4200×3120`**（直接请求 `4208×3120` 会被 `Adjusted` 拒绝）。
7. 修改 `.dts` 后必须执行 `python3 -IB scripts/dandelion/sync_fdt.py` 同步内嵌 FDT（`drivers/misc/bringup_fdt_blob.h`），并保证 `configs/dandelion-7.3.8.config` 含 `CONFIG_VIDEO_HI1337=y` 与 `CONFIG_VIDEO_CN3927AF=y`。`CONFIG_VIDEO_GC5035` 默认不内建（前摄 `gc5035` 以**外部模块**方式按 `build_gc5035_ko.sh` 编译为 `gc5035.ko` 安装，从而不改动内核 `.config` 的编译 ABI 选项）。基线 `configs/dandelion-7.3.8.config` 含 `# CONFIG_VIDEO_GC5035 is not set`（显式 `n`，保证 `olddefconfig` 幂等不改 `.config` 文本；该配置文件 SHA-256 为 `2aaba104ae79f9a887c6db67ffe89bc198a7f0461c393dcf0831984e7bf5e2ac`，有效 `CONFIG_*` 赋值与原基线 2373 条完全一致）。
8. **前摄 GC5035 内核配套改动（启用双摄时必需）**：
   - `drivers/media/i2c/gc5035.c` + `Kconfig`/`Makefile` 条目（默认 `n`），物理参数：`i2c@11011000` 地址 `0x3f`、2-lane `clock-lanes = <2>` / `data-lanes = <1 3>`、`mclk`（GPIO100 `CMMCLK1`）速率 **26 MHz**（`clock-names = "mclk", "camtg"` 对应时钟 ID `103` 与 `3`）、复位 GPIO102、`avdd`/`dvdd`/`dovdd` supplies；
   - `hi1337.c` 共享 `dvdd`（`vcamd`）投票释放（`dvdd_voted` 标记 + 下电 `regulator_set_voltage(r, 0, INT_MAX)`，电压被其它摄头占用且不符时返回 `-EBUSY`），与 `gc5035.c` 同样的投票释放规则配套，消除前后摄 1.1V/1.2V 电压交集冲突；
   - `drivers/media/v4l2-core/v4l2-subdev.c`：`v4l2_subdev_enable_streams_api` 默认设为 `true`（否则 libcamera `getRouting` 返回空路由，双摄会错误回退到同一媒体管道）；
   - `drivers/media/platform/mediatek/isp/mtk_seninf.c`：传感器/CAMSV 与 `seninf` 之间的 `device_link_add` 改为仅 `DL_FLAG_STATELESS`（去掉 `DL_FLAG_PM_RUNTIME`，避免 `seninf` runtime PM 把两颗传感器同时拉起上电撞电压）；
   - 设备树 `seninf` `port@2` 接前摄 endpoint、`port@5` 接 `camsv@1a051000`（`interrupts = <0x00 0xf4 0x08>`），`m4u` 的 `mediatek,mt6765-iommu-ports` 包含 `<0x6c 0x6d>`，`port@0` 保持无 endpoint。

## 6. 4.19 参数对齐明细与已知边界

### 已真机验证对齐项

| 项目 | 4.19 原厂参数 / 来源 | 当前实现与真机验证 |
| --- | --- | --- |
| 预览帧率 | `2104×1560` binning 模式 VTS 3322，10.0 µs/行，约 30 fps | `1280×960` 预览稳定 **30 fps**（CPU 解拜耳约 18 ms/帧）；全宽 `2096×1560` 约 23 fps（CPU 软 ISP 算力开销） |
| 双模式与 13MP 拍照 | 预览 `2104×1560@30fps`、全像素 `4208×3120@30fps`（7 套模式表之一） | 双模式已合入并真机验证：`1280×960` 预览 30 fps、13MP 预览（软 ISP 输出 `4200×3120`）6–7 fps；13MP 原 JPEG `4200×3120` 约 4.4 MB、`valid=true`、EXIF `tag=1 fnum=2.2 focal=3.43`；内核 `sof/done` 间隔 31.2 ms（满 30fps、零错误）；`lockYCbCr` + `PostProcessorYuv` 修复后 13MP 预览条纹与绿带彻底消失 |
| 像元尺寸与物理像面 | `PHYSICAL_SIZE = [4.224, 3.136]` mm，全像素阵列 `4208×3120`（约 1.004 µm 像元间距） | `unitCellSize = {1004, 1005}` + `CROP_BOUNDS` 数组，`physicalSize≈[4.2248, 3.1356]`、`pixelArraySize=[4208 3120]`、`activeArraySize=[0 0 4208 3120]` |
| 光圈 / 焦距 | `f/2.2` / `3.43 mm`（模拟 4.19 `libcam.halsensor.so` 构造函数 tag `0x00090000`/`0x00090002`） | `camera_hal.yaml` 配置后 `dumpsys` 为 `2.2` / `3.43`，JPEG `EXIF` 实测 `fnum=2.2000 focal=3.4300` |
| 感光度 / 超焦距 | `ISO [100, 3200]` / `0.3333 D`（模拟 tag `0x000f0001` / `0x00090004`） | `dumpsys` 实测 `sensitivityRange=[100 3200]`、`hyperfocalDistance=0.3333` |
| 曝光 margin / 最大增益 | `margin=7`、曝光最小 `7` 行；`AE_NVRAM_T` `u4MaxGain=16384`（Q10 = **16.0×**），精确步长 `1/16x` | 驱动 `s_ctrl(VBLANK)` 同步 `vts - 7` 上限；`hi1337.yaml` 设 `againMax: 16.0`、`againStep: 0.0625` |
| AE 目标 / 高光阈值 | `u4AETarget=50`（`50/255`）、`u4OverExpThres=240`（`240/255`） | `hi1337.yaml` 设 `target: 0.19607843`、`highlightLevel: 0.94117647`，真机光刺激下 ISO 正常双向调节 |
| 黑电平锁定 | 原厂 OBC 标定表未解出 | `blackLevel: 3072`（实机自动黑电平直方图锁定在 `12/255` 水平），消除黑电平随画面漂移，AE/AWB 统计更稳 |
| AWB 色温 locus 与本模组缩放 | 原厂 `AWB_NVRAM_T.rLightAWBGain[]` Q9 增益表（2300/2850/3750/5100/6500K） | 默认 `hi1337.yaml` 启用 6 节点 locus，并用 `unitGain`（`r=0.610795, b=0.701512`）把原厂金样轨迹按本模组实测中性增益锚定，`darkCt=6500`、`band=0.20`（真机 A-B-A 实拍交叉验证） |
| 方向与镜像 | 镜像 `IMAGE_NORMAL`；`SENSOR_ORIENTATION=90`（`camera_hal.yaml` `rotation: 90`，CDD 语义） | Open Camera（标准第三方 Camera2）真机实测预览正立、3:4 比例正确；EXIF Orientation 随请求 `JPEG_ORIENTATION`（Open Camera 设 90→tag 6）；旧 0° 结论已由 orient90 修正 |

### 已知限制（不夸大功能）

- **CPU 软 ISP 数码变焦已支持（`SCALER_MAX_ZOOM=4.0`，原生 `4208×3120` 活动阵列坐标）**：复用 `libyuv::NV12Scale` 双线性缩放实现 `1.0–4.0×` 平滑数码变焦（点按测光/对焦区域 `maxRegions` 仍保持上游 `{0,0,0}`，`LiveView` 点击预览区域仍走安全回退不崩溃）。真机使用**未改 `applyZoomToBuilder` 的原版 LiveView 变焦逻辑**实测：`1.0→1.5→2.0→1.0×` 切换全部生效、1.5×/2.0× 画面精确居中（误差 ≤2px）且满 `29–30 fps`、切回 `1.0×` 与初始 `1.0×` 全帧相关系数 **`0.9959–0.9983`** 完全恢复；1.0× 全画幅（1.625× 降采样）因需先解拜耳 324 万像素再缩小，帧率约 `18–19 fps`。该功能跨热重启持久保留验证通过。
- **13MP 预览帧率受 CPU 软解拜耳算力约束**：传感器与 CAMSV 在 13MP 模式下满 30 fps 出流（JPEG 已完整全像素输出），但 CPU 软解拜耳 + `PostProcessorYuv` 在 13MP 预览下约 6–7 fps；日常预览使用默认 1280×960（30 fps）体验流畅，13MP 主要用于高像素拍照与全像面取景核对。
- **`mode: gpu` 在 Redroid 容器中实测不可用**：EGL 能初始化（`EGL 1.4 Android META-EGL`），在 `stride 2632` 下能启动渲染，但实测预览只有 **约 5–6 fps** 且画面右侧出现噪点/错位条带（Redroid 容器 EGL/dmabuf 导入与显示转换层问题）。因此 `configuration.yaml` 固定 `mode: cpu`。
- **手动对焦与对比度自动对焦（CDAF）均已打通并跨重启验证**：`minFocusDistance=14.2857`（7cm）、`focusDistanceCalibration=APPROXIMATE`；带 VCM 的后摄 `afAvailableModes=[0, 1, 4, 3]`（`OFF` 手动 + `AUTO` 单触 + `CONTINUOUS_PICTURE`/`CONTINUOUS_VIDEO` 连续），定焦前摄 `afAvailableModes=[0]`。手动对焦点击 `LiveView`「对焦」按钮（`AF_MODE_OFF` + `LENS_FOCUS_DISTANCE`）芯片 DAC 精确跟随（`0D`→`0`、`4D`→`286`、`12D`→`859`、`14.29D`→`1023`）；单触自动对焦（`AF_TRIGGER_START`）从 `DAC 859`（`12D` 失焦）或 `DAC 0`（`0D` 失焦）均走出 `0→3(ACTIVE_SCAN)→4(FOCUSED_LOCKED)` 并收敛到 `DAC 331–355`（画面锐度从 ~176 提升到 ~342–385）；`AF_TRIGGER_CANCEL` 走 `3→0(INACTIVE)` 立即停镜；连续对焦走 `1(PASSIVE_SCAN)→2(PASSIVE_FOCUSED)` 锁定不拉风箱；关闭相机后 DAC 自动归 `0`。**未开放项**：对焦区域选择（`maxRegions` 仍为 `{0,0,0}`，AF 始终对中心 50% ROI）、PDAF、AE 锁定与手动 ISO/快门模式（`aeAvailableModes=[1]`、`aeLockAvailable=false`）。`camera.autofocus` feature XML 已声明并随热重启生效（`pm list features` 含 `android.hardware.camera.autofocus`，前摄定焦不声明 `camera.front.autofocus`）。
- **前置摄像头（GC5035 5MP）状态**：内核驱动、双摄 media 路由、前摄 `1296×972` 预览 30 fps 出流（`camsv2` `errors=0 recover=0`）、跨重启自动加载与前后摄切换均已真机验证（`Number of camera devices: 2`，前摄 `Facing: Front, Orientation: 270`、光圈 `2.2`、焦距 `2.23 mm`）。前摄为定焦（无 VCM，`af_modes=[OFF]`、`minFocusDistance=0`）。**前摄预览的左右镜像/旋转肉眼观感与前摄 JPEG 成片方向尚未肉眼确认**（测试遵守隐私约束未拍用户、未存图）。详见 [前置相机 GC5035 对齐专项报告](../../../Documentation/dandelion/front-camera-gc5035-alignment.md)。注意 libcamera 分配 Android `cameraId`（`"0"`/`"1"`）顺序取决于子设备异步绑定顺序，请按 `LENS_FACING` 判断前后摄而非写死 ID。
- **AWB 已启用 4.19 locus（配 `unitGain`），CCM 保守未设为默认**：默认 `hi1337.yaml` 现包含 4.19 原厂 6 节点 AWB locus + 本模组 `unitGain` 缩放 + 时间平滑参数 `speed: 0.15`、`greyThreshold: 0.10`（当前 YAML（含新增 `Af` 参数块）SHA-256 `1bfe9fdd3976059dd68ec5280fcb7d62bfb62fb1b4127f431632277eb6448843`；此前实测彩色灯变化环境下红/蓝增益变异系数分别下降 **71% / 53%**），配合补丁第 15、16 项已在真机完成 A-B-A 实拍交叉验证与跨热重启持久验证（详见第 4 节对齐表下方说明与相机 4.19 对齐专项报告第 10 节）。4.19 CCM 矩阵候选虽已通过离线数值仿真（行和=1 保中性灰），但尚未做真机 A/B 对比，故暂不作为默认配置写入。注意：**若只抄原厂 MTK locus 而不设置本模组 `unitGain`，在暗光场景未收敛时会被锁死在 `darkCt` 处的未缩放高蓝比值上导致明显蓝紫偏色**。

### 前置 GC5035 启用后的真机持久与干净构建验证（2027-01-01 真机实测）

- 当前双摄持久内核 `boot` 分区 SHA-256 为 `2a58190dd5db7f8c119a9a6af7759b0d29a20760a237a38ee37f5807b71e2b92`（nl80211 `nla_nest_start_noflag` 兼容修复内核，见 `Documentation/dandelion/kernel-7.3.8-feature-enhancements.md`；此前 exFAT 基线为 `425950a2...`），`recovery` 分区始终为 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551` 未改动。
- 重启后零手动 `insmod` / `chown`：前摄自动加载绑定、2 摄像头在线（`Front Orientation: 270` / `Back Orientation: 0`）；前摄预览 `live_fps_30`（`camsv2` 4s `done` 增量 124，`errors=0`），切换后摄 30 fps 且手动对焦 DAC `0/511/870` 精确、后摄 JPEG `286,773 B`（`valid=true`、`EXIF tag=1 fnum=2.2 focal=3.43`），再切回前摄仍 `live_fps_30`；关闭 App 后 VCM DAC 归 0、前摄进入 `suspended`、0 新增墓碑。
- **当前补丁与手机持久运行库的精确对应关系（含第 13–18 项自动对焦 CDAF，干净全量编译 + 真机运行时 + 跨热重启持久验证）**：
  - `dandelion-libcamera.patch`：大小 **96,089 B**、31 个文件，SHA-256 **`85b7964e6c8a117af6c0b41c330d55af16593c0639a2c5e532addad240c14823`**（含 orient90：`camera_device.cpp` 中 `camera_hal.yaml` 显式 rotation 优先于驱动默认 0，`camera_hal.yaml` `rotation: 90`、并行 NV12 缩放及 PreviewFast 快速预览路径）；已独立核验纯上游 `8cc8d955` 应用该补丁后的 `src/` 与 `include/` 与干净构建树逐字节 **零差异**（补丁内不含任何 `DAND_` 调试打印语句）。
  - 以下 4 个库由本目录原版 `setup_workdir.sh`（配合同目录更新后的 `build_libcamera.sh` 链接 `libyuv.a`）在**全新 `DAND_WORK` 目录**中全量干净编译（`STAGE=all rc=0`）得出，构建产物已逐一断言不含调试统计代码字符串。这批库已原子安装到手机 `/vendor` 持久目录并跨热重启持久验证，**当前手机上实际运行的 4 个 `.so` SHA-256 与下表完全一致**：
    - `libcamera-base.so`：`66294821cf8c3b998eb327abd629ddc1ec864e7b95fce483db8821a52a875a78`（223,256 B，`-O3` 构建）
    - `libcamera.so`：`bd6e550cdbe74b34ad5a6c41bf1c720bbdc8550dfb8298a561797f6010cc384b`（3,329,032 B，`-O3` 构建）
    - `ipa_soft_simple.so`（含 `CameraSensorHelperGc5035` 与 `Af`）：`a5dd5826f1e12e92a03d54cda98c7525658eb08f9652f4908f1fe39aa4fe543c`（493,144 B，`-O3` 构建）
    - `camera.libcamera.so`（设备上 `camera.redroid.so`）：`01d49a9c0c413aac62bcadbe59b5580659b73b0d63c5216c42490921309fe792`（857,800 B，`-O3` 构建）
  - `configs/camera_hal.yaml` SHA-256 **`5bc693872f67c78239d174b6297d7e38ca7efed4f0688ce62ee9b7b6f6d8621c`**（318 B，后摄 `rotation: 90`、前摄 `rotation: 270`）。上述 orient90 4 库与 YAML 已真机热切换并用 Open Camera（标准第三方 Camera2）验证预览正立、3:4 比例正确（此前 AF v3 的 4 库 SHA 为历史记录）。
  - 默认 IPA 调谐文件 `configs/ipa/simple/hi1337.yaml` SHA-256 为 **`1bfe9fdd3976059dd68ec5280fcb7d62bfb62fb1b4127f431632277eb6448843`**（3,826 B，在原 AWB/AGC 参数上末尾追加 `Af` 参数块，与手机 `/vendor/etc/libcamera/ipa/simple/hi1337.yaml` 逐字节一致）。通过机内 `/vendor/bin/zz930-reboot-android` 正常热重启（98.7 s 回到 Android `boot_completed=1` 且 `boot_id` 更新）后，`boot`（`425950a2...`）与 `recovery`（`4d39e59f...`）分区 SHA 原封不动，上述 4 个 `.so` 与 `hi1337.yaml` SHA 全部保留；重启前与重启后两轮各 12 项自动对焦断言全部通过（手动/单触自动/取消/连续/无穷远起点二次触发/关流 DAC 归 0/前摄定焦元数据隔离），**0 新增 tombstone**，仓库标准只读体检 `healthcheck_930.py` 14/14 全部 `[PASS]`。
  - 上述当前 AF v3 干净构建所用的精确路径环境为：`DAND_WORK=/root/swarm_work/cam_clean_af_v3`、脚本包暂存目录 `/root/src/stage_af_v3`。由于 ELF `__FILE__` 内嵌路径字符串长度变化会影响对齐与 build-id，换其它目录路径重编会得到不同 `.so` SHA-256（源码逻辑完全相同），切勿把非同一构建路径的 SHA 混为一谈。
  - **增量 `.o` 缓存教训（重要警示）**：在复现本组修改时，曾使用旧的增量工作目录运行 `build_libcamera.sh core`；由于早前恢复 `debayer_cpu.cpp` 时保留了旧文件 `mtime`，小于目录中此前编译含调试代码版本的 `debayer_cpu.o` 时间戳，增量脚本跳过编译并链接了旧 `.o`，导致相机 provider 启动后在 `SWIspWorker`（`DebayerCpu::process`）发生段错误（生成 native tombstone）。**随后立即回滚手机为 Clean13 原库恢复安全，再改用全新 `DAND_WORK` 跑原版 `setup_workdir.sh` 干净全量编译（`DAND_DIAG` 为 0）后，双摄测试完全恢复正常、0 新增墓碑。** 因此：**任何用于上机或发布的库，一律在全新 `DAND_WORK` 中通过 `setup_workdir.sh` 干净全量构建，切勿在复用过源文件的增量 `.o` 目录里拼库。**
  - **真机双摄元数据与运行时验证结果（2027-01-01 真机实测）**：
    - 后摄静态元数据：`Facing: Back`、`Orientation: 0`、`flash.info.available = true`、`minimumFocusDistance = 14.2857`、`hyperfocalDistance = 0.3333`、`focusDistanceCalibration = APPROXIMATE`、`availableFocalLengths = [3.43]`、`availableApertures = [2.2]`、`physicalSize = [4.2248, 3.1356] mm`；
    - 前摄静态元数据：`Facing: Front`、`Orientation: 270`、`jpeg.orientation = 270`、`flash.info.available = false`、`minimumFocusDistance = 0.0`、`hyperfocalDistance = 0.0`、`focusDistanceCalibration = UNCALIBRATED`、`availableFocalLengths = [2.23]`、`availableApertures = [2.2]`、`physicalSize = [2.9004, 2.1695] mm`；
    - 运行时验证（仅开预览读元数据与帧率，**未按快门、未落盘任何图像**）：前摄 `flash_hw=false`、`min_focus=0.00`、`focus_hw=false`，UI 中 `btn_focus` 自动隐藏，预览 `live_fps_30`；切到后摄后 `flash_hw=true`、`min_focus=14.29`、`focus_hw=true`，`btn_focus` 正常显示，预览 `live_fps_30`；**全程 `E libcamera` 日志条数为 0**；测试结束后双摄均回到 `suspended`、VCM DAC 归 `0`、背光 `0`、屏幕 `Asleep`、provider `running`、**0 新增 tombstone**。

### 历史参考：后摄单摄 Clean13 重启持久化验证摘要（2026-12-31 真机实测）

- 单后摄时期 `boot` 分区 SHA-256 为 `06b9880d32ce60cc3182746599341f225bdd940236a4f20b76e071f07c4bf43c`，`recovery`（`/dev/block/mmcblk0p2`）始终为未改动的 `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`。
- 通过 `/vendor/bin/zz930-reboot-android` 正常热重启（97.3 s 回到 Android）后，4 个 `.so` 库、YAML 配置、`.rc` 与 `zz930hal-prep.sh` 全部按原 SHA-256 保留；`/dev/v4l-subdev0..3` 自动为 `root:cameraserver 0660`。
- 重启后完整相机流程全部通过：1280×960 预览 30 fps → 对焦三档芯片 DAC 回读 `0 / 511 / 870` → 1280 JPEG（`valid=true`，EXIF `tag=1`）→ 切 13MP 预览（`4200×3120`）→ 13MP JPEG（约 4.44 MB，`valid=true`）→ 切回 1280 恢复 30 fps → 关闭 App 后 VCM DAC 自动归 `0`；libcamera 0 错误，全程无新增 tombstone；Wi-Fi 开机自动重连、蓝牙 `state: ON`、GNSS 服务 `running`。
- 仓库 `userspace/hal/camera/setup_workdir.sh` 在干净目录（含本补丁第 10 项生命周期修复）从零构建并部署、验证的 4 个 `.so` SHA-256：
  - `libcamera-base.so`：`5d1d3aeabf45bc8fa8a17363a33253839e896800dafeddd511178a7fb9a57eaf`
  - `libcamera.so`：`2969d05f8a0d0b4acbf957f0e4c4eb4a1df37e1ce8bccf13d8e48ebfcca88cfb`
  - `ipa_soft_simple.so`：`9848b3d258e284744e613ce0b4c9b938018af5af7a543f0924ca074fda8055e3`
  - `camera.libcamera.so`（设备上 `camera.redroid.so`）：`0f8741831190cf6464d1a8164a170237fb3f708651c931a4dfdc591840d7640e`


## CPU 软 ISP 线程数调优（threads: 8，2027-01-02）

`configs/configuration.yaml` 的 `software_isp.threads` 从 `4` 调整为 `8`（其余字段不变），基于真机后摄实测：

| `threads` | LiveView 1280×960 后摄预览 fps | Open Camera (Camera2 预览+13MP JPEG 流) fps |
|---|---|---|
| 4（旧默认） | 18.56 | 6.02 |
| 6 | 21.18 | 8.09 |
| 8（新默认） | 24.37 | 8.44 |

- 测量方法：`dumpsys media.camera` 的 `Frames produced` 差值除以 5.3 s 采样窗口（精确 `date +%s%N` 时间戳）；全程后摄，前摄 `4-003f` `suspended`、后摄 `2-0020` `active`，无 `libcamera:E` 错误。
- 线程级 CPU（`/proc/<provider>/task/*/stat` 求和）：`threads=4` 时 LiveView 约 249%（DebayerCpu 4 线程约 187%）、Open Camera 约 290%（DebayerCpu 约 268%）；`threads=8` 时 LiveView 约 345%（DebayerCpu 8 线程各约 50%，合计约 281%）、Open Camera 约 446%（DebayerCpu 合计约 419%）。8 线程仍留有余量且预览更流畅，故采用 `threads: 8`。
- 早期报告（`alignment-930-test-report.md` / `alignment-930-overview.md`）中 `threads: 4` 的省电记录是历史状态；在 CPU 软 ISP 全分辨率解拜耳场景下 8 线程预览帧率更高，本配置为当前默认。
- 更新后 `configs/configuration.yaml` SHA-256：`f4b5e94453838a81cd0481dfedb7fb757f5af42e3898f9a2f1c051cd2a5eabe5`（旧 `threads: 4` 为 `c530b2ac...`）。

- 跨优雅热重启验证（2027-01-02）：`/vendor/bin/zz930-reboot-android` 98.1 s 回到 `sys.boot_completed=1`（新 `boot_id=5c93dd60-65ad-49eb-b8f0-c6319e61435d`），`configuration.yaml` SHA `f4b5e944...`、4 个 libcamera 库 SHA、`boot`/`recovery` 分区 SHA 全部保留；provider `running`、无活跃相机会话、前后摄均 `suspended`、墓碑仍 100、`RECORD_AUDIO` 保持 `deny`、`tcp_rmem/tcp_wmem` 持久值保持；随后已熄屏 `Asleep` 背光 0。

- 持续压力验证（2027-01-02，Open Camera 后摄预览+13MP JPEG 流，约 42 s 连续）：每 ~7.1 s 窗口帧数 28→87→148→208→266→326→385，持续 8.2–8.6 fps（无热降频）；`soc-thermal` 51.7→58.4°C、`cpu-big` 49.0→57.5°C、`cpu-little` 51.7→56.8°C、`gpu` 42.7→46.7°C、电池 21.9→22.4°C，CPU 维持 2.2 GHz/1.7 GHz 最高频，远低于 85°C/95°C passive/critical trip；测试后熄屏静置温度回落至约 35°C，前后摄 `suspended`、墓碑仍为 100。

- 回归复测（2027-01-02，`threads: 8` 配置下后摄 CDAF/AF）：手动 `12D` → `LENS_FOCUS_DISTANCE=11.9955` / VCM DAC `859`；`AF_MODE_AUTO`+`AF_TRIGGER_START` → `ACTIVE_SCAN(3)` → `FOCUSED_LOCKED(4)`（约 4.78 s，收敛 DAC `271` / `avgFocus=3.78D`）；`AF_MODE_CONTINUOUS_PICTURE` → `PASSIVE_SCAN(1)` → `PASSIVE_FOCUSED(2)`（约 4.60 s，DAC `295` / `4.12D`，与 AUTO 收敛位置一致）；手动 `0D` → DAC `0`；关闭相机后 DAC `0`；无阶段错误、无新墓碑。夜间暗场景对比度评分由 `171.0` 升至 `196.3`（约 +15%，低于此前亮场景 >25% 阈值，但锁定状态与收敛位置正常）。

- **`-O3` 编译优化已采用**（2027-01-02）：`build_libcamera.sh` 的 C++ `COMMON` 由 `-O1 -g0` 改为 `-O3 -g0`。同补丁（`640a0952...`）全新 `DAND_WORK` 干净全量构建交错精确 fps 实测：LiveView 后摄 1280×960 预览 `-O1` 24.95 fps → `-O3` 26.39 fps（**+5.8%**），Open Camera Camera2 预览 8.61 fps → 9.25 fps（**+7.4%**）。4 库已持久部署并通过优雅热重启与 healthcheck（14/14）验证。

- **`DebayerCpu` 并行 NV12 缩放（2027-01-02）**：`DebayerCpu::process` 的 `libyuv::NV12Scale` 原先在 `SWIspWorker` 单线程串行执行（LiveView 1280×960 时该线程 CPU 约 50%）。新增 `DebayerCpuThread::scaleBand()`，当 `needScale && threads_.size()>1` 且 `srcH*bandDstH % dstH == 0`、条带源/目标行均为偶数时，把输出按条带（1280×960 时 6 条带 × 160 行，源 260 行/条带，精确整数相位）并行分发给 `DebayerCpu` 线程；条件不满足自动回退原单线程路径。交错 A/B：LiveView 1280×960 预览 `-O3` 单线程缩放 26.26/26.49（avg **26.37 fps**）→ 并行缩放 29.84/29.84（avg **29.84 fps，+13.2%**，接近传感器 30fps），`SWIspWorker` CPU 50%→17.4%；Open Camera 预览不变（DebayerCpu `needScale=false`），无新墓碑。4 库已持久部署并通过优雅热重启、LiveView/Open Camera 冒烟与 healthcheck（14/14）。

- **PreviewFast 大分辨率挂流预览快速路径（2027-01-02，已持久并推 main）**：针对第三方 Camera2 应用（如 Open Camera 640×480 预览 + 4200×3120 JPEG）因 `DebayerCpu` 单输出而挂 4200×3120 内部流、每帧全尺寸解拜耳的问题，新增自定义 libcamera 控制 `controls::PreviewFast`：HAL 在无 `HAL_PIXEL_FORMAT_BLOB` 输出缓冲的请求上置 true；`DebayerCpu` 在 MTISP 10-bit 且大输出（≥3000×2000）条件下把原始 Bayer 行/列按 4× 相位保持抽稀为 `fastW×fastH`（4200×3120→`1048×780`）后走常规多线程解拜耳到输出缓冲左上角，并通过 `FrameMetadata.fastPreview` 标记，HAL `PostProcessorYuv` 只对这块快速区域做 `NV12Scale`/`ScalePlane`/`UVScale`；任何带 JPEG 缓冲的拍照请求自动走原全分辨率解拜耳，LiveView 小输出流不受影响。交错 A/B 真机结果：Open Camera provider CPU 由 **479%–490% 降至 81%–83%**（重启后复测仍约 80%），暗光 `1/10s` 曝光限速下预览由 9.14/9.30 fps 升至 9.91/10.02 fps；FP 预览截图与基线中心区域 NCC=0.9493（均值 77.56 vs 77.05），LiveView 后摄 29.81 fps 不受影响，Open Camera AF 正常（`PASSIVE_FOCUSED`/`CONVERGED`），13MP JPEG 4200×3120 有效且锐度与基线一致（125.0 vs 119.6）。已跨 98.2 s 优雅热重启保留全部 4 库 SHA 并通过 `healthcheck_930.py` 14/14。
  - **Open Camera 无加速度计下 EXIF 方向注意**：本 7.3.8 版本尚未移植 SCP 加速度计栈，Open Camera 默认“锁定方向=none”依赖方向传感器更新拍摄旋转角，默认会对 JPEG 下发 `JPEG_ORIENTATION=0`（EXIF `tag=1`）；在 Open Camera 设置中把“锁定方向”设为 **竖屏（portrait）** 后，真机实测请求方向为 90°、JPEG EXIF `Orientation=6` 且画面正立（本机已设置该偏好；HAL 严格按请求的 `JPEG_ORIENTATION` 写 EXIF，未做篡改）。
