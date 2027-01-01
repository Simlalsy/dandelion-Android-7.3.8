# 相机 4.19 对齐专项报告（脱敏版）

> **范围说明**：本文主体记录后置主摄 HI1337（13MP）与 CN3927AF 手动对焦的 4.19 对齐过程；前置相机 GC5035 的移植与双摄验证见独立的 [前置相机 GC5035 对齐专项报告](front-camera-gc5035-alignment.md)。

> 平台：Redmi 9A（dandelion，MT6765 / Helio G25）+ Linux `7.3.8-userxd+`（SMP PREEMPT，GPU DDK ABI 不变量保持不变）
> 用户态：Android 13（Redroid，`vendor` 持久在 `userdata` `mmcblk0p41`）+ OSS `libcamera`（`simple` pipeline + CPU `ipa_soft_simple`）
> 原则：不重复造轮子（内核驱动基于上游 / phhusson GKI 验证驱动 / 原厂 GPL 协议事实，用户态基于上游 `libcamera` 开源栈与 AOSP 13 Camera2 接口），**不运行任何 MIUI 32 位用户态二进制**，**不使用任何 MIUI `libmtkcam` 闭源库**，**不申请 `RECORD_AUDIO`**，**测试照片不上传、不留存于手机相册**。

## 1. 硬件拓扑与已证实的物理事实

| 部件 | 4.19 原厂事实（离线反汇编 / 原厂 GPL 源码 / Unicorn 常数读取） | 7.3.8 实现状态 |
| --- | --- | --- |
| 后置主摄 | SK Hynix HI1337，13MP 全像素阵列 `4208×3120`，I2C2（`0x11009000`）地址 `0x20`，MCLK 24 MHz，4-lane MIPI，Bayer GRBG，黑电平与增益基准 `BASEGAIN=64`（`reg_gain = gain/4 - 16` 写 `0x0213`） | `drivers/media/i2c/hi1337.c` 内建（`CONFIG_VIDEO_HI1337=y`），`get_selection` 支持 `CROP` / `CROP_BOUNDS` / `CROP_DEFAULT` / `NATIVE_SIZE` |
| 物理 CSI 路由 | `getMipiSensorPort(0)=1` → `csi1` 模拟 PHY `0x11c12000` → `seninf3`（`0x1a042000`，`port@1`） | DTS `mipi-csi1@11c12000` + `seninf port@1` endpoint（`port@0` 无 endpoint），`IMGO` DMA 满速零错误 |
| 对焦马达 VCM | `CN3927AF`（ChipNext），I2C2 7-bit 地址 `0x0c`，供电 `vcamio` 1.8V（phandle `0x202`）+ `vldo28` 2.8V（phandle `0x203`），最近对焦 7 cm（`MIN_FOCUS_DISTANCE = 14.2857 D`），焦距 `3.43 mm`、光圈 `f/2.2` | 复用并加固 `cn3927af.c`（见第 3 节），DTS `compatible="mediatek,cn3927af"` 并挂 `lens-focus = <0x400>` |
| 闪光灯 / 手电筒 | `sy7803:torch`（GPIO150）与闪光灯节点 | CameraService `setTorchMode` 与 `FLASH_MODE_SINGLE` 拍照闪光均真机生效 |
| 节点权限 | — | `zz930hal-prep.sh` 在 `post-fs-data` 设 `sy7803:torch/brightness` 为 `0:1047` `0660`，背光节点为 `0:1000` `0664`，所有 `/dev/v4l-subdev*` 为 `0:1047` `0660` |

## 2. 方向角定标与预览变换矩阵（用户多轮肉眼 + 截图联合定标）

1. **物理方向角是 `0°`，不是 `90°`**：首轮按 V4L2 `270` 推得的 `90°` 经用户实机指出方向错误，多轮旋转校准后确认原始 Bayer 缓冲在竖屏下不旋转即正立（`hi1337.c` `V4L2_CID_CAMERA_ROTATION = 0`）。Android `SENSOR_ORIENTATION` 与 EXIF `Orientation` 实测为 `0` / EXIF `tag=1`（`JPEG_ORIENTATION=0`），`camera_hal.yaml` 同步配置 `rotation: 0` 避免 `orientation does not match` 警告。
2. **`TextureView.setTransform` 矩阵语义（读 AOSP 13 `DeferredLayerUpdater.cpp` / `LayerDrawable.cpp` 源码确认）**：系统先把 Surface 纹理拉伸铺满 `View` 盒 `[0, viewW] × [0, viewH]`，再左乘 `mTransform`。因此 `setPolyToPoly` 的 `src` 必须传 **View 盒四角**（而非缓冲尺寸四角），`dst` 为缓冲四角按 `rotDeg = (sensorOrientation - displayRotationDeg + 360) % 360`（背摄）旋转并等比缩放居中后的屏幕坐标。修正后 `1280×960` 缓冲在竖屏 `TextureView` 中画面正立、比例正确、黑边居中对称。

## 3. CN3927AF VCM 手动对焦全链路（端到端真机验证）

### 3.1 内核驱动（`drivers/media/i2c/cn3927af.c`）

基于 phhusson `gki_world` 同机型真机验证的 CN3927AF 协议实现，并结合主线审查加固：

- **电源与 EDLC**：两路 `regulator_bulk` 按 `vcamio` 后 `vldo28` 顺序开启，延时 5 ms 后发送 6 个 EDLC 字（`0x8000, 0x0000, 0xeca3, 0xa114, 0xf2f0, 0xdc51`），**每字间隔 1–2 ms**（漏掉间隔会导致 EDLC 模式进不去）；显式电源状态机，不用 `pm_runtime` 自动空闲断电，子设备 `open` 上电、最后一个 `close` 归 DAC 0 后延时 5 ms 断电，消除 `power_state` 抖动。
- **DAC 写入**：寄存器无关 10-bit DAC 写 `{ pos >> 4, (pos & 0xf) << 4 }`，每次写后 **`usleep_range(20000, 21000)`（20 ms 建立延时）**，保证镜片机械行程到位。
- **V4L2 子设备与安全**：`i2c_set_clientdata(client, priv)`（注意 `v4l2-i2c` 框架默认把 clientdata 设为 `v4l2_subdev *`，pm/suspend 路径若强转为 `cn3927af_device *` 会写坏结构体，本驱动已统一为私有结构体指针）；导出 `MEDIA_ENT_F_LENS` 实体与 `V4L2_CID_FOCUS_ABSOLUTE`（0..1023），并提供 `position` / `position_raw` / `power_state` sysfs 供 bring-up 与测试核对。

### 3.2 libcamera `LensPosition` 控制链路的两个关键坑

1. **子设备节点权限**：内核新增第 4 个 V4L2 子设备节点 `/dev/v4l-subdev3` 默认权限为 `root:root 0600`，而 `dandelion-camera.rc` 只赋到 `v4l-subdev2`，导致 `cameraserver` 用户下的 libcamera `CameraLens` 打不开 VCM，表现为 **整台相机 `Number of camera devices: 0`**。已通过 `.rc` 与 `zz930hal-prep.sh`（`0:1047 0660`）持久解决，重启后自动生效。
2. **`ControlList::set` 只写预分配槽位（`src/libcamera/controls.cpp`）**：`ControlList::set(unsigned int id, const ControlValue &value)` 内部为 `ControlValue *val = find(id); if (!val) return; *val = value;`——如果 `LensPosition` 不在相机 `controlInfo_` 表中，`controls.set(controls::LensPosition, ...)` **被静默丢弃**，现象是 App 收到了 `LENS_FOCUS_DISTANCE` 且日志打印 `FOCUS_APPLIED`，但芯片 DAC 一直为 0。
   - 修复：`simple.cpp` 在 `sensor_->focusLens()` 存在时向 `Camera` 控制表注册 `controls::LensPosition`（`0..14.2857` D，默认 `0`）；请求处理中按 `diop / 14.2857 * 1023` 计算 DAC，并用 `lastFocusDac_` 去重只在 DAC 变化时下发（避免驱动 20 ms 建立延时拖慢 30 fps 预览）；在 `stopDevice()` 自动归位 `DAC 0`（线圈断电省电）。
3. **Android Camera2 API 规范事实**：查阅 AOSP 33 SDK `android.jar` 确认 **`CONTROL_AF_MODE_MANUAL` 常量并不存在**（标准 `AF_MODE` 只有 `OFF=0, AUTO=1, MACRO=2, CONTINUOUS_VIDEO=3, CONTINUOUS_PICTURE=4, EDOF=5`）。因此手动对焦标准用法是 **`CONTROL_AF_MODE = OFF` + `LENS_FOCUS_DISTANCE`**，且绝不虚报 `MANUAL`/`EDOF`（注：当时初版仅提供手动对焦故 `afAvailableModes` 为 `[OFF]`；接入第 11 节的 IPA `Af` 算法后，带 VCM 后摄的 `afAvailableModes` 已更新为 `[OFF, AUTO, CONTINUOUS_PICTURE, CONTINUOUS_VIDEO]`，定焦前摄仍保持 `[OFF]`）。

### 3.3 真机实测数据

- 芯片 I2C 实时回读 DAC 与原始寄存器：
  - DAC `100` → 原始 `0x0640`；`200` → `0x0c80`；`400` → `0x1900`；`600` → `0x2580`；`800` → `0x3200`；`1023` → `0x3ff0`；`0` → `0x0000`（100% 精确一致）。
- `LiveView`「对焦」按钮档位循环（`AF_MODE_OFF` + `LENS_FOCUS_DISTANCE`）：
  - `∞`（`0 D`）→ DAC **`0`**；`7.14 D`（约 14 cm）→ DAC **`511`**（`0x1ff0`）；`12.14 D` → DAC **`870`**（`0x3660`）；重复切换精度 100%，全程预览帧率不掉。
  - 桌面约 35 cm 距离实测焦点评测（特征区拉普拉斯方差散景指标）峰值出现在 DAC ≈ `200`，线性折算约 `2.8 D`（约 36 cm），与手机摆放距离吻合，证明光学对焦物理有效。
- 关闭 App / 退出预览后 DAC 自动回到 **`0`**；跨多次 `zz930-reboot-android` 重启后依旧工作。

## 4. CAMSV `IMGO_XSIZE` 字节单位根因与 13MP 接缝破解

### 4.1 双模式移植

将 4.19 原厂寄存器表逐对核对后，在 `hi1337.c` 提供两个默认模式（其余 5 套模式用宏门控默认关闭）：

| 模式 | 输出尺寸 | `link_freq` | `pixel_rate` | HTS × VTS | MIPI lane 速率 | 帧率 |
| --- | --- | --- | --- | --- | --- | --- |
| 默认预览 `preview_2104x1560_30fps` | `2104×1560` | 360 MHz | 288 MHz | `2880 × 3322` | 720 Mbps/lane | 30.10 fps |
| 全像素 `capture_4208x3120_30fps` | `4208×3120` | 720 MHz | 576 MHz | `5760 × 3333` | 1440 Mbps/lane | 30.00 fps |

- 两组寄存器表（各 87 对）与 4.19 `hynix_hi1337_i_Sensor.c` **逐对 100% 一致**；曝光上限与 `VTS - 7` 同步（与 4.19 `margin=7` 一致）。
- `LINK_FREQ` 采用 `v4l2_ctrl_new_int_menu`（菜单 `{240000000, 360000000, 720000000}`），因为 `seninf` 调用 `v4l2_get_link_freq` 读菜单项真实 Hz 值而非索引。
- 预览模式 `V4L2_SEL_TGT_CROP` 保守返回 `2104×1560`（保持 AGC `binning_` 为 1 与基线完全一致），`CROP_BOUNDS`/`CROP_DEFAULT`/`NATIVE_SIZE` 返回 `4208×3120`（供 `PIXEL_ARRAY_SIZE=[4208,3120]` 和 `ACTIVE_ARRAY_SIZE` 使用）。
- libcamera `simple` + CPU 软解拜耳按 `(W - 8) & ~3` 决定最大输出宽，故 HAL 全像素输出尺寸为 **`4200×3120`**。

### 4.2 接缝现象与逐层排除

首次上机 13MP 时观察到：
1. 13MP 原 JPEG 左约 80% 是完整清晰的真实画面，但在精确像素列 `x = 3362` 处出现**绝对垂直、零斜率的硬接缝**，右侧 `838` 列是一段亮粉色其他画面残片；`1280×960` JPEG 最右侧也有 `9` 列（`x = 1271..1279`）噪声细边。
2. 硬件与内核排除：`SENINF` 与 `CAMSV` 调试寄存器实时读回显示 `TG_FRMSIZE_ST` / `IMGO` 宽高正确（`4208×3120`），`CSI2_INT_STATUS_EXT=0`，`CAMSV errors=0 recover=0`；M4U/IOMMU 映射完整（白名单端口 `0x6c`），排除总线断流与地址翻译错误。
3. HAL 缓冲排除：在 `debayer_cpu.cpp` 与 `post_processor_jpeg.cpp` 临时插桩确认 JPEG 编码器读取的 `srcBuffer` 与 `DebayerCpu` 写入的是**同一个 `FrameBuffer`、同一 `seq`、同一 fd**，输出跨度与 `window_` 完全正常；进一步统计多帧亮度带分布发现 **`maxJumpX` 随 4 个 V4L2 输入缓冲 fd 严格周期重复**——证明接缝右边不是编码错位，而是**根本没有被本帧 DMA 写入的输入缓冲残留旧数据**。
4. **算术反推锁定单位**：`x=3362` 接缝对应原始行内恰好 **`width`（4208）字节** 处；`1280` 右 9 列对应原始行内恰好 **`2104` 字节** 处。也就是说 CAMSV DMA **每行只搬了 `width` 字节**，而 RAW10 一行 `width` 个像素需要 `width × 10 / 8` 字节（约为 `1.25 × width` 字节），导致每行只收到左边 80% 像素！
5. **内核源码铁证**：`IMGO_XSIZE`（`0x230`）就是 **每行 DMA 字节数减 1**（上游 `mtk_camsv_hw.c` 与本文件原始代码均为 `bpl - 1U`），与 `IMGO_STRIDE` 的字节步长配套。早年 `XSIZE=bpl-1` 看似失败的真正原因是当时 `bpl` 只按 2 字节对齐（`2630` 字节行距触发总线错误），后来 **`bpl` 4 字节对齐（`ALIGN(..., 4)`）与 `XSIZE=w-1` 被同时修改**，真正修好出流的是 `bpl` 4 对齐，而 `XSIZE=w-1` 悄悄埋下了“只写 80% 字节”的缺陷。

### 4.3 修复与验证结果

- `mtk_camsv_mt6765.c` 恢复 `l_xsize = bpl - 1U`（13MP `bpl=5260`、`IMGO_STRIDE=0x0103148c`），`mtk_camsv_video.c` 保持 `bpl = ALIGN(..., 4)`（2104→2632，4208→5260，满足 4 字节对齐检查同时匹配总线对齐）。
- 刷入持久 `boot`（SHA-256 `06b9880d...`）后实测：
  - 内核 `camsv` 事件 `sof → done` 间隔 **31.2 ms**（13MP 硬件出流满 30 fps，`done` 仅 0.3 ms，零错误）。
  - 拉回两张原 JPEG 到 PC 做逐列像素统计（经 SHA-256 核对传输无误后清理手机文件）：
    - `1280×960`（300,508 B）：左/右半幅水平梯度比 **`0.924`**，最右 8 列差分 **`3.11`**（内部 `3.24`），最强列跳变比例 `< 0.002`；
    - `4200×3120`（4,433,790 B）：左/右半幅水平梯度比 **`0.964`**，最右 8 列差分 **`5.15`**（内部 `5.36`），全图 **0 列** 存在强跳变边界；人工看图确认天花板线到右侧房间背景与蓝光设备全宽连续，接缝彻底消失。

## 5. 13MP 预览横向条纹与绿底根因（gralloc HIDL 2.0 布局后备）

JPEG 修好后，13MP **预览**仍出现横向拖影条纹和底部亮绿带，而 1280 预览正常。根因链如下：

1. 本机 `ro.hardware.gralloc = rogue`（`gralloc.rogue.so`，PowerVR HIDL gralloc 2.0，服务 `vendor.gralloc-2-0`），不支持 gralloc 4.0 的 `getPlaneLayouts()`，`CameraBuffer::Private::queryLayout()` 因此直接返回 false。
2. 原代码在 `queryLayout()` 失败后退回“平面紧凑、行距等于像素宽”的兜底假设；而 `matchesLayout()` 又用同一个构造函数去探测布局，变成“拿兜底值和兜底值比较”，永远判一致，于是预览 `0x22`（`IMPLEMENTATION_DEFINED`）流保持 `Type::Direct` 由 `DebayerCpu` 直写紧凑 NV12。
3. 新增 **`lockYCbCr` 后备查询**（`GraphicBufferMapper::lockYCbCr` 走 gralloc 2.0 原生接口）后，实测拿到 gralloc 的真实布局：

```text
4200x3120:
  yStride = 4224   (64 字节对齐后的行距，不是紧凑的 4200！)
  cStep   = 1      (平面 YUV：U 和 V 各自独立平面，chroma_step = 1，不是双平面 NV12)
  cStride = 2112   (= 4224 / 2)
  yOff    = 0，平面偏移按 gralloc 返回的真实 cb/cr 指针差计算
```

- 这完美解释了之前的现象：4200 用紧凑 `4200` 写进真实 `4224` 行距时**每行偏移 24 字节（12 像素）**形成横向错位拖影，UV 写到错误位置使部分 UV 区域保持 `0`（`U=V=0` 在 YUV→RGB 中对应亮绿色带）。
- 修复后布局不一致自动触发上游 `Type::Internal` 路径，经 `PostProcessorYuv`（`libyuv` 缩放与 `SplitUVPlane` 写入三平面）按目标真实 `stride` 和 Cb/Cr 顺序输出；同时将内部缓冲分配器从会耗尽的小 `reserved` CMA 堆改为 `/dev/dma_heap/system`。
- 真机结果：1280 预览稳定 **30 fps**、13MP 预览稳定 **6–7 fps**（预览与 13MP 拍照 JPEG 视角 100% 一致），条纹与绿带完全消失，同时开着 13MP 预览拍 13MP JPEG 也正常成功。

## 6. 4.19 3A 参数与光学元数据对齐

离线审计官方包 vendor 分区中 `hynix_hi1337_i_tuning.so` 的 `getAENVRAM` / `getAWBNVRAM`（PC/WSL 离线 capstone 反汇编，绝不在手机运行 MIUI 二进制）确认：

| 参数 | 4.19 原厂来源与数值 | libcamera 落地位置与值 |
| --- | --- | --- |
| 最大模拟增益 | `AE_NVRAM_T[0x04] = 16384`（Q10 = `16.0×`） | `hi1337.yaml` `againMax: 16.0` + `CameraSensorHelperHi1337` 范围 `[1, 16]` |
| 增益步长 | 步长码值 `4`（`4/64 = 1/16×`） | `hi1337.yaml` `againStep: 0.0625`；`gainCode(g) = clamp(round(g*16)*4, 64, 1024)` |
| 曝光目标亮度 | `AE_NVRAM_T[0x2b8] = 50`（`50/255`） | `hi1337.yaml` `target: 0.19607843` |
| 过曝/高光阈值 | `AE_NVRAM_T[0xa4] = 240`（`240/255`） | `hi1337.yaml` `highlightLevel: 0.94117647` |
| 黑电平 | 原厂 OBC 表未解码 | 采用真机直方图实测 `12/255` → `blackLevel: 3072`（16 位刻度 `12 << 8`），固定后 AE/AWB 更稳 |
| 曝光 margin / 最小快门 | `margin = 7`、`min_shutter = 7` | 驱动 `VBLANK` 动态范围对应 `VTS - 7`；低光下 `ipa_simple` 正常扩 `VBLANK` 帧周期而驱动不抛 `-ERANGE` |
| 焦距 / 光圈 / 超焦距 | `3.43 mm` / `f/2.2` / `0.3333 D`（Unicorn 离线运行 `libcam.halsensor.so` 元数据构造器读取 tag 常量） | `camera_hal.yaml`（`focal_length: 3.43`、`aperture: 2.2`）+ `camera_capabilities.cpp`（`hyperfocalDistance = 0.3333f`）；EXIF `fnum=2.2000 focal=3.4300` |
| 感光度范围 | `ISO [100, 3200]` | `camera_capabilities.cpp` `sensitivityRange {100, 3200}` |
| 像元尺寸 / 物理像面 | 像元间距约 `1.004 µm`、`PHYSICAL_SIZE [4.224, 3.136] mm`、`PIXEL_ARRAY_SIZE (4208, 3120)` | `camera_sensor_properties.cpp` `.unitCellSize = {1004, 1005}` + 驱动 `CROP_BOUNDS` |
| `AE_STATE` | 4.19 有真实收敛状态机 | `ipa_simple` AGC 跟踪相邻帧曝光/增益变化（连续 6 帧 ≤1% 判收敛）→ `controls::AeState` → `camera_device.cpp` 映射 `ANDROID_CONTROL_AE_STATE`；实测冷启动前几帧 `1 (SEARCHING)`，稳定后 `2 (CONVERGED)` |

说明：AWB 相关色温档位与 AWB CCM/LSC 由于原厂 tuple 到色温的映射未完全确认，保守未写入自定义 `locus`/`Ccm`，沿用 libcamera 自动白平衡；CPU 软 ISP 模式下 `Ccm` 和 AWB 增益通过 `debayer_cpu` 的 `combinedMatrix` 生效，`blackLevel` 生效，而 `dpc*`/`stillSharpen*` 仅被 GPU/EGL 后端消费（GPU 模式在 Redroid 容器中预览仅约 5–6 fps 且右侧有条带，因此默认固定 `mode: cpu`）。

## 7. 已验证部署产物指纹（2026-12-31 早期基线历史快照）

> **说明**：本表保留早期单后摄基线的历史指纹记录；**当前手机上实际持久运行的自动对焦 CDAF 版本 4 库与 YAML 精确 SHA-256 见第 11 节和[自动对焦专项报告](autofocus-cdaf-alignment.md)**。

以下哈希均取自**完成一次 `zz930-reboot-android` 正常重启回 Android 之后**的真机实测：

| 对象 | SHA-256 / 说明 |
| --- | --- |
| `boot` 分区（`/dev/block/mmcblk0p33`） | `06b9880d32ce60cc3182746599341f225bdd940236a4f20b76e071f07c4bf43c`（内嵌 FDT SHA-256 `80c2cb925b81c53a2965b8a27936fe9080f5d2eb812cb10e35a927241a38c42c`，size 49,819 B；内核 Image SHA-256 `539a40c6bb1254a190e5ef9fce56c40441ba96b40f999c0902317c48bf254c53`） |
| `recovery` 分区（`/dev/block/mmcblk0p2`） | `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`（从未写入） |
| 内核 `.config` | `df39f0f7bc367ae31308158fd816186f034adb86b6d220de8dc0bb06ed2b1228`（与仓库 `configs/dandelion-7.3.8.config` 逐字节一致） |
| `/vendor/lib64/libcamera-base.so` | `5d1d3aeabf45bc8fa8a17363a33253839e896800dafeddd511178a7fb9a57eaf` |
| `/vendor/lib64/libcamera.so` | `2969d05f8a0d0b4acbf957f0e4c4eb4a1df37e1ce8bccf13d8e48ebfcca88cfb` |
| `/vendor/lib64/libcamera/ipa/ipa_soft_simple.so` | `9848b3d258e284744e613ce0b4c9b938018af5af7a543f0924ca074fda8055e3` |
| `/vendor/lib64/hw/camera.redroid.so`（构建名 `camera.libcamera.so`） | `0f8741831190cf6464d1a8164a170237fb3f708651c931a4dfdc591840d7640e` |
| `dandelion-libcamera.patch`（37,694 B，17 个文件） | `bcc16a562dced9a5fbb0c829644abdfba189f176449b2947a52bdacb1e50efcb`（纯上游 `8cc8d955` 一键打补丁复现完整源码树） |
| `dandelion-camera.rc` | `def6e4a0de227a1ede643f09dcf6d635b8e31ea6971c992449e4f390add4c824` |
| `zz930hal-prep.sh` | `affcb107c3feb4d3b800abd108ad666bd93755454386ad6963e20660f1a31bb6` |
| `hi1337.yaml` / `configuration.yaml` / `camera_hal.yaml`（2026-12-31 基线历史快照） | `afcb3eb90c4590f46242d272a039aa349590b1a96befcbb19da3fce11b814a20` / `c530b2ac12eba05d96a60165c1176b9484ffefed248df6fe9fd6149a7d45fd04` / `39e590d94fd359c3f4277babe393577d12bbf248c41866eecb3f6539a270b927` |

## 8. 真机重启持久化验证流程记录

1. 重启前套件：1280×960 预览 30 fps；点击对焦按钮三次芯片 DAC 依次为 `0 → 511 → 870`；1280 JPEG `296,065 B` `valid=true`；切换至 13MP（`4200×3120`）预览正常并拍出 13MP JPEG `4,433,978 B` `valid=true`；切回 1280×960 恢复 30 fps；关闭 App 后 VCM DAC 归 `0`；`libcamera` 0 条 Error 日志；EXIF 均为 `tag=1 fnum=2.2000 focal=3.4300`。
2. 执行 `/vendor/bin/zz930-reboot-android`（Android 子 PID 命名空间内普通 `reboot()` 会被内核 `reboot_pid_ns` 拦截，必须通过本分支 `dandelion_normal_reboot` 模块直接调用 `kernel_restart(NULL)`），**97.3 秒**正常回到 Android。
3. 重启后核验：分区与 4 个 `.so` SHA-256 全部与上表一致；相机 provider `running`；GNSS `running`；Wi-Fi 开机自动重连至已保存网络且 `state=COMPLETED` 取得 IP；蓝牙 `enabled: true / state: ON`；`/dev/v4l-subdev0..3` 全部 `root:cameraserver 0660`。
4. 重启后再次完整执行同一套 1280 → 对焦三档 → 拍照 → 13MP 预览与拍照 → 切回 1280 → 关闭 App DAC 归 `0` 流程：所有断言 100% 通过，`dumpsys media.camera` 显示 `Orientation: 0`、`Facing: Back`、`Has a flash unit: true`；最新 tombstone 时间戳停留在当天早间旧记录（全程**零新增崩溃**）。



#### 补丁第 10 项（后处理线程生命周期修复）仓库原版脚本 Clean 构建真机验证记录（2026-12-31）

被测 4 个库直接由本仓库 `userspace/hal/camera/setup_workdir.sh`（应用 `dandelion-libcamera.patch` SHA `bcc16a562dced9a5fbb0c829644abdfba189f176449b2947a52bdacb1e50efcb`）在全新目录全量构建，SHA-256 与上表第 7 节 4 个库完全一致：

1. **重启前常规套件**：1280×960 预览 `live_fps_30` → 连点 3 次对焦后芯片 DAC 读回 `870` → 1280 JPEG `294,108 B`（`valid=true`，0.24 s 返回）→ 13MP 会话 1.56 s 配置完成 → 13MP JPEG `4,508,816 B`（`valid=true`、`4200×3120`，1.52 s 返回）→ EXIF `tag=1 fnum=2.2000 focal=3.4300` → 切回 1280×960 仅 1.91 s → 关闭 App 后 VCM DAC 归 `0`。
2. **定向故意中途打断压测（直击原死锁根因）**：连续 5 轮在 13MP 打印 `SHUTTER_CAPTURE_START` 后仅等待 **0.7 s**（JPEG 尚在编码途中）交替执行：第 1/3/5 轮立刻点切分辨率（`switch_mid_jpeg`），第 2/4 轮直接 `am force-stop` 再重开（`force_stop_mid_jpeg`）。**5 轮全部通过**：每轮相机在超时上限内恢复 `PREVIEW_SESSION_OK`、provider 保持 `running`、VCM DAC 归 `0`、**0 新增 tombstone**（最新 tombstone 全程保持 `2026-12-31 10:16 tombstone_39`）。
3. **重启持久化**：`/vendor/bin/zz930-reboot-android` 正常热重启 **98.9 s** 回到 Android；`boot`（`06b9880d...`）、`recovery`（`4d39e59f...`）、4 个 `.so` 与全部 5 个配置文件的 SHA-256 与第 7 节表格逐项一致；`/dev/v4l-subdev0..3` 自动为 `root:cameraserver 0660`；相机与 GNSS 服务均为 `running`。
4. **重启后常规套件**：再次 100% 通过（1280 预览 30 fps、DAC `870`、1280 JPEG `294,498 B`、13MP JPEG `4,371,187 B`、`EXIF tag=1`、切回 1280 1.90 s、关 App DAC 归 `0`）。注：重启后系统后台初始化抢 CPU 时本次 13MP JPEG 编码耗时升至 22.67 s（空闲时约 1.52 s），事件驱动等待正常完成且无报错——说明调用方必须等待快门完成而非盲目短定时器抢切。全程 `libcamera` Error 级日志数为 **0**，未新增任何 tombstone。

### 后处理线程生命周期补丁的主机并发模型验证（证据级别：电脑主机 ASan/TSan 模拟，非真机测试）

在真机充电暂停期间，按上游 `camera_stream.cpp` 中 `PostProcessorWorker`/`run()`/`~PostProcessorWorker()` 与 `CameraDevice::stop()`、`~CameraStream()` 的锁与析构结构搭建 C++ 并发模型（JPEG 编码中途随机睡眠 0.2–1.5 ms 后执行 `stop()` 拆会话），在 WSL `g++ 13.3` 下对比旧顺序与 `stopWorker()` 修复顺序：

| 模型与检测器 | 压测轮数 | 结果 |
| --- | --- | --- |
| 旧顺序（先释放 `descriptors_`/缓冲、后停 `worker_`），AddressSanitizer | 200（第 1 轮即触发） | 失败 `exit=1`：`AddressSanitizer: heap-use-after-free`（worker 线程在 `process()` 中访问已被主线程释放的 `StreamBuffer`/`RequestDescriptor` 堆内存） |
| 旧顺序（无插桩 `-O2 -pthread` 原生编译） | 300 | 段错误退出 `exit=139`（`SIGSEGV`） |
| 修复顺序（先 `stopWorker()` join 全部 worker 再释放），AddressSanitizer + LeakSanitizer | **20,000** | **全部通过 `exit=0`**（0 use-after-free、0 内存泄漏） |
| 修复顺序（`-fno-pie -no-pie -fsanitize=thread`，`setarch -R`） | **5,000** | **全部通过 `exit=0`**（0 数据竞争、0 死锁） |
| 修复顺序（无插桩 `-O2 -pthread` 原生编译） | **20,000** | **全部通过 `exit=0`** |

模型源码与日志保存在本地 `camera-align/orientation-work/worker_uaf_model.cpp` 与 `fixed_asan3.log`、`fixed_tsan4.log`。该结果证明代码结构与释放顺序层面的因果与修复有效性，最终功能与长稳仍以真机重启前后测试为准。

## 9. 尚未对齐或已知限制（明确列出，不夸大）

| 项目 | 状态 | 原因与说明 |
| --- | --- | --- |
| 前置摄像头 `GC5035`（5MP） | 已移植（后续更新） | 本报告初稿撰写时仅含单后摄；后续版本已接入 GC5035 前摄（2-lane `data-lanes=<1 3>`、MCLK 26 MHz、`camsv2` 出流 30 fps、跨重启自动加载），详见 [前置相机 GC5035 对齐专项报告](front-camera-gc5035-alignment.md)（前摄镜像/成片方向待肉眼复核） |
| 自动对焦 AF 算法 | 对比度 CDAF 已实现并跨重启验证（中心 50% ROI，见第 11 节）；PDAF 未实现 | `ipa_simple` 无 PDAF 统计输入；现支持 `AF_MODE_AUTO` + `AF_TRIGGER_START`/`CANCEL` 与连续对焦及完整手动对焦；对焦区域选择 `maxRegions` 仍为 0 |
| 数码变焦 `SCALER_MAX_ZOOM` 与点按测光区域 | 数码变焦已支持（上限 `4.0`），点按测光区域受限 | 补丁第 17 项在 CPU 软 ISP 下实现 `ScalerCrop` 空间缩放（复用 `libyuv` 双线性），`SCALER_MAX_ZOOM=4.0` 且切回 1.0× 完整恢复（见 10.5 节）；`maxRegions=[0,0,0]`，点按测光请求仍会被 HAL 拒绝，`LiveView` 捕获后打印 `FEATURE_UNSUPPORTED` 并安全回退，不崩溃 |
| 13MP 预览流畅度 | 6–7 fps（CPU 软 ISP） | 硬件出流为满 30 fps，瓶颈在纯 CPU 对 `4200×3120` RAW10 解拜耳与 `PostProcessorYuv` 转换；默认 1280×960 预览满 30 fps |
| 陀螺仪/加速度计辅助 EIS/OIS 或传感器驱动 | 未接入 | 4.19 传感器挂在 SCP 协处理器私有总线 + Nanohub，7.3.8 内核未移植 SCP IPI/Nanohub 栈 |
| 曝光锁定 / 手动 ISO / 手动快门 | 未开放 | `aeLockAvailable=false`、`aeAvailableModes=[ON]`（当前仅自动曝光模式）；4.19 AWB locus 已配 `unitGain` 启用（见第 10 节）；CCM 保守未写默认 |
| 音频相关 | 不在范围 | 相机栈与 LiveView 均不声明、不请求 `RECORD_AUDIO`，不使用麦克风；原生 AOSP `Camera2` App 强制要求录音权限，故不作为验证入口（推荐用 `LiveView` 或去除录音门控的开源验证 App） |

## 10. 4.19 AWB locus 真机启用与 CPU 软 ISP 分区统计根因修复（2027-01-01 真机验证）

本节为后摄 AWB/CCM 对齐（目标 C）的最新结论。前文第 4/7 节快照表中记录的 `hi1337.yaml` SHA `afcb3eb9...` 与 IPA `.so` 早期哈希均为 2026-12-31 基线阶段的历史快照；当前仓库默认配置与设备持久运行值以本节和第 2 节说明及 `userspace/hal/camera/README.md` 为准。

### 10.1 为什么早期直接上原厂 locus 会出现蓝紫偏色

1. **未做单位增益缩放的 MTK 原厂金样 locus**：原厂 `AWB_NVRAM_T.rLightAWBGain` 是 Q9 格式的金样模块色温轨迹。locus 节点在 4000K 附近处于荧光灯段，`r≈1.69, b≈2.67`（`b/r≈1.58`）。`ipa_simple` 的 `Awb` 在没有 `unitGain` 时默认 `unitR=1, unitB=1`；当分区灰世界无法收敛（`!zoned && !converged_`）时，`Awb::process` 会把增益设为 `atCt(darkCt_)`（默认 `darkCt=4000`）。把未经缩放的 locus 直接写入 YAML 在暗光下实测锁死在 `darkCt` 点，JPEG 均值 `RGB≈[109, 93, 136]`、`B/G≈1.46–1.58`，画面明显蓝紫偏色。
2. **CPU 软 ISP 按行统计根本不填 `awbZones`（真正的底层根因）**：在 `src/libcamera/software_isp/swstats_cpu.h` 中，`zoneRow_` 默认 `-1`，只在整帧函数 `processMtisp10Frame2` 内赋值；而 CPU 模式（`configuration.yaml` `mode: cpu`）由 `DebayerCpu` 通过 `processLine0`/`processLine2` 驱动统计，从不走 `processMtisp10Frame2`。结果 `statsBGGR12Line0` 内 `if (zoneRow_ >= 0)` 的分区填充块从不执行，192 个 `awbZones` 的 `samples` 恒为 0，`Awb::zoneGains` 每次都在 `zones.size() < kMinGreyZones(6)` 处返回 `false`。换句话说，在此之前 CPU 模式下分区灰世界、locus 灰区投影、`band` 约束全部是未生效代码。
3. **Android HAL 漏传白平衡增益结果**：IPA `awb.cpp` 写入了 `controls::ColourGains`，但 `camera_device.cpp` 结果转换未把它映射为 `ANDROID_COLOR_CORRECTION_GAINS` 且 `availableResultKeys_` 未声明该键，导致 App 端 `CaptureResult.get(COLOR_CORRECTION_GAINS)` 返回 `null`（实测日志一度打印 `awb_r=0.0`），难以直接观测 IPA 内部白平衡状态。

### 10.2 修复与单位增益标定方法

- **代码修复（补丁第 15、16 项）**：
  - 把 `zoneRow` 改为显式参数传给 `stats0_`（`processLine0`/`processLine2` 内按 `y * kAwbZonesY / window_.height` 计算并夹在 `[0, kAwbZonesY-1]`），删除共享成员 `zoneRow_`，消除多线程写竞争且不改变 `SwIspStats` 共享内存布局；`statsBGGR12Line0` 按 12-bit 尺度累加分区 `r/g/b/samples/clipped`。
  - HAL 将 `controls::ColourGains` 映射为 `{r, 1.0, 1.0, b}` 写入 `resultMetadata` 并加入 `availableResultKeys_`。
- **本模组 `unitGain` 锚定法（可复用，不重复造轮子）**：
  - 先装无 locus 的基线 YAML（只带 G1 已验证的 AE 参数与 `blackLevel`），在已补上 `ColourGains` 上报的 HAL 上从 App `A3_META` 读取 IPA 在本场景真实收敛增益：`awb_r ≈ 1.2538`、`awb_b ≈ 1.0646`（等价原始线性响应比 `R:G:B ≈ 0.80:1:0.94`）。
  - `awb.cpp` 内部将 locus 存为 `log(r * unitR)` 与 `log(b * unitB)`，因此取 `unitR = 1 / 1.2538 * norm ≈ 0.61079505`、`unitB = 1.2538 * 1.0646` 的反比标定系数（精确值 `unitGain.r=0.6107950523, unitGain.b=0.7015124839`），使 6500K（D65）locus 点的等效增益与本模组在该照明下的实测中性增益对齐；并设 `darkCt: 6500`（让未收敛时的初始/兜底点落在 D65 中性感光区，避开 4000K 荧光灯段的未收敛跳变）与 `band: 0.20`（允许灰区在 locus 两侧 ±0.20 log 带宽内自由跟随场景，超出边界时平滑投影回 locus 轨迹）。
  - 最终默认 `hi1337.yaml` 保留原厂 G1 AE 参数（`target=0.19607843`、`highlightLevel=0.94117647`、`againMax=16.0`、`againStep=0.0625`）和实测 `blackLevel: 3072`，仅新增上述 `Awb` locus/`unitGain`/`darkCt`/`band`；不含 CCM 候选（CCM 候选已做真机 A-B-A 测试，因灰区偏色与锐度下降未采纳为默认，详见 10.4 节；最终默认经 10.4 节平滑参数 A/B 优化后 SHA-256 为 `6f2dcef79988fada73917bd3581b4358f27ede95c939994c8b15298bf8ae07ed`（3,567 B；初版 locus 无平滑参数版为 `e3f37bc74537f7b8834a868a89cfe85ef02caa3f42273cebf7ef8a1d8ac46ff2`））。

### 10.3 真机 A/B/A 交叉验证结果（后摄非人像桌面场景，全程 `mode: cpu`）

- **动态增益活性验证**（每个相位独立重启一次 provider 加载新 YAML，全部温和停启、不手动 `kill`）：
  - 基线 YAML + 分区统计修复（无 locus）：14 s 内采样 15 次 `A3_META`，**15/15 个样本红增益各不相同**（动态分区灰世界已激活，均值 `r=1.4427, b=1.0451`）；
  - 4.19 locus `hi1337.yaml`：14 s 内采样 14 次，**14/14 个样本各不相同**，且稳定收敛在 `r≈1.3017, b≈1.1155` 附近（全部样本在均值 ±5% 窄幅内波动，不锁死也不漂色）。
- **A-B-A 实拍 JPEG 交叉对照**（A1 基线 → B 4.19 locus → A2 恢复基线；每次切换仅 1 次温和 provider 重启；测试照只在内存读取并拉回 PC 校验 SHA-256 后从手机立即删除，从未保存到相册）：
  - 两组基线 A1、A2 中：画面中间斜向放置的蓝色线缆被错误渲染成**橙红/棕褐色**（被彩色 RGB 灯条干扰了未约束的灰世界/灰区选择），右上方红灯带末端泛绿、左上角屏幕白边偏绿；灰垫 `R/G≈1.10, B/G≈0.96`（蓝光偏低），亮部中性点 `B/G` 在 `0.91–1.09` 间明显摆动。
  - 中间 B 组（4.19 locus + `unitGain`）：同一根斜向**线缆恢复真实蓝色**，右上灯带恢复**红色到蓝尖本色**（不再泛绿），左上屏幕白边恢复**中性白灰**，灰垫 `B/G` 提升至 `1.06`，亮部中性点达 **`R/G=0.989, B/G=1.005`**（接近 1.0 理想中性）；稳定帧锐度（拉普拉斯方差 `101.1`）与 JPEG 大小（约 `300 KB`）与基线（`100.7–104.0`、`~300 KB`）持平。切回 A2 后现象重新复现基线特征，确认差异确由 YAML 引起而非环境光漂移。
- **稳定性与跨热重启持久验证**：
  - 4 个干净全量构建库（`DAND_WORK=/root/swarm_work/cam_clean_zstats_v1`）SHA-256 与设备 `/vendor` 文件完全一致：`libcamera-base.so` `2974465e...`、`libcamera.so` `61ac47eb...`、`ipa_soft_simple.so` `31330533...`、`camera.libcamera.so`（设备 `camera.redroid.so`）`a77126aa...`。
  - 经 `/vendor/bin/zz930-reboot-android` 正常热重启 **97.6 s** 回 Android 后，`boot`（`c167d8919ac41ed813f8b43eb15084653be85c0c2476aac3ce778ac51a460c86`）与 `recovery`（`4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`）分区 SHA 未变；4 个 `.so` 与新 `hi1337.yaml` SHA 全部保留；后摄预览 `30 fps`、AWB 增益动态响应、VCM 手动对焦正常且关流归 `0`、双摄自动 `suspended`、熄屏充电、`E libcamera` 为 `0`、无新增 native 墓碑。
### 10.4 4.19 CCM 真机单变量 A-B-A 结果与 AWB 时间平滑参数优化（2027-01-01 真机实测）

#### A. CCM `gainKnots` 的两个关键使用要点（源码级核实）

1. **knot 的 `r`/`b` 坐标必须乘上本模组 `unitGain`**：`ccm.cpp:99–106` `gainMatrix` 用 `context.activeState.awb.gains`（IPA 输出的、已乘 `unitGain` 的当前模块 AWB 增益）计算 knot 比较坐标 `r = round(g0/g1*512)`、`b = round(g2/g1*512)`。原厂 MTK NVRAM `AWBGain` 是金样未缩放比值（例如 D65 附近 `b≈1.54`、暖光处 `b≈3.14`），而本模组 AWB 实际输出的蓝乘子只有约 `1.06–1.15`。若把原厂未缩放 `r`/`b` 直接写进 YAML，本模组蓝增益会永远满足 `b < last.b`，被 `if (b < last.b) { r = last.r; b = last.b; }` **永久硬裁剪到最后一档 D65 矩阵、完全不插值**。正确做法是把 knot 的 `r`、`b` 也分别乘以与 AWB locus 相同的 `unitGain.r`、`unitGain.b`（矩阵系数本身不缩放）。
2. **矩阵方向为行优先 `out = M·rgb`（行和=1 保中性）**：核对 `debayer_cpu.cpp` 的 `redCcm_`/`greenCcm_`/`blueCcm_` 填充索引（1217–1225 行）与 `STORE_PIXEL` 求和宏（147–155 行），并按中性输入 `r=g=b=100` 逐元素代入验证，`out.r = M[0][0]r+M[0][1]g+M[0][2]b`、`out.g = M[1][...]`、`out.b = M[2][...]`——即标准行优先矩阵乘法，`ccm.cpp:157` 的 `result[row][row] = 1 - sum`（每行和=1）确实保持中性灰不偏色。`Ccm` 开启链路也已核实：`Ccm::init` 置 `context.ccmEnabled=true` → `soft_simple.cpp:138` 写回 `*ccmEnabled` → `software_isp.cpp:320` 传给 `DebayerCpu::configure`。默认 `Adjust`（`saturation=1.0`）在 `ccmEnabled=true` 时不会额外叠加饱和度矩阵。

#### B. 4.19 CCM 单变量真机 A-B-A 结果（结论：测试过但未采纳为默认）

在已验证 AWB 默认参数基础上**只增加 `Ccm` 块**（`gainKnots` 的 `r`/`b` 已按 `unitGain` 缩放为 `0.682373 / 0.982998 / 1.295554` 与 `2.204558 / 1.879834 / 1.076931`，矩阵系数用原厂 `rCCM_Nvram[LV0][CT0,1,3]` Q9/512）做严格 A-B-A（仅 2 次温和 provider 停启）：

- **正面证据**：CCM 在 CPU 解拜耳上确实生效，高亮区域色彩饱和度均值从基线的 `0.103–0.128` 提升到 `0.204–0.237`，部分帧蓝色线缆饱和度与色彩鲜明度提升，全程 `30fps`、`E libcamera=0`、0 新增 tombstone。
- **未采纳原因（明确如实记录）**：
  - 灰垫中性色在部分帧出现偏品红偏移（B 组第 1 张灰垫 `R/G=1.2895, B/G=1.1455`，基线 `1.09/1.00`）；
  - 同相位内前后两次快门间颜色一致性下降（例如线缆在蓝与橙之间切换、灯带尾部由蓝转绿），锐度指标从 `~100` 降至 `82–91`，JPEG 大小从 `~298 KB` 涨到 `~344 KB`（饱和色彩噪声/伪细节增多）。
  - 机理分析：原厂 4 个 CCM 节点中 CT2 因 NVRAM 内 `b` 非单调未纳入 knot，3 节点构成的投影矩形偏离原厂完整 locus 几何；同时 `Awb::zoneGains` 在 `ccmEnabled` 时通过 `frameContext.ccm` 做灰区判定，形成 `AWB → CCM → AWB` 闭环耦合，在弱光多色 LED 场景下引起白平衡与 CCM 联动摆动。因此**默认 `hi1337.yaml` 保持只开 AWB locus、不写 `Ccm`**，不夸大也不强推未证稳定的参数。

#### C. AWB 时间平滑参数 A-B-A 优化（结论：已验证改善并设为默认）

保持已验证的 `locus`、`unitGain`、`darkCt: 6500`、`band: 0.20` 完全不动，仅将 `awb.cpp` 原生支持的两个 YAML 参数从默认（`speed=0.5`、`greyThreshold=0.15`）调为 **`speed: 0.15`、`greyThreshold: 0.10`**（更慢的时间平滑抑制灰区集合抖动，更严格的灰色判定减少偏色分区混入）做 A-B-A（每相位预热后采样 25 s 的 `A3_META`，共 25–26 个样本 + 2 张非人像 JPEG）：

| 相位 | 样本数 | 红增益均值 / 标准差 | `CV_R` | 蓝增益均值 / 标准差 | `CV_B` | 红增益 min–max | 帧率与错误 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A1（原默认） | 26 | `1.3089 / 0.0409` | `0.0312`（3.12%） | `0.9998 / 0.0283` | `0.0283` | `1.2239–1.4085` | 30 fps，`E lib=0` |
| B（加 `speed`/`greyThreshold`） | 25 | `1.3719 / 0.0135` | **`0.0099`（0.99%）** | `1.0667 / 0.0152` | **`0.0143`** | `1.3355–1.3916` | 30 fps，`E lib=0` |
| A2（恢复原默认） | 25 | `1.3271 / 0.0495` | `0.0373`（3.73%） | `1.0052 / 0.0331` | `0.0329` | `1.2405–1.4462` | 30 fps，`E lib=0` |

- **增益波动下降**：相对 A1/A2 均值，`CV_R` 下降 **71.1%**，`CV_B` 下降 **53.3%**，红增益峰谷摆幅从约 19% 收窄到约 4%。
- **颜色与白平衡无回退**：三组 6 张 JPEG 灰垫 `R/G` 全部稳定在 `1.095–1.126`（不新增偏色），灰垫 `B/G` 在 B 组更集中（`1.013–1.016`），锐度 `102.5–104.2` 与基线持平或略高，文件大小均约 `300 KB`。
- **持久默认核验**：已将上述 B 组参数配置写入设备持久 `/vendor/etc/libcamera/ipa/simple/hi1337.yaml` 与仓库 `userspace/hal/camera/configs/ipa/simple/hi1337.yaml`（3,567 B，SHA-256 **`6f2dcef79988fada73917bd3581b4358f27ede95c939994c8b15298bf8ae07ed`**），1 次温和 provider 停启生效后再次实测 20 s：`live_fps_30`、`CV_R=1.01%`、`CV_B=1.36%`、`E libcamera=0`、关流后双摄 `suspended`、VCM DAC 归 `0`、屏幕熄灭在 CDP 线充电、0 新增墓碑。
- 运维纪律全程遵守：所有 YAML 切换均为 `am force-stop` → 等 8 s → `setprop ctl.stop` → 轮询 `init.svc` 停稳 → `sleep 2` → 同目录临时文件原子 `mv` → `setprop ctl.start` 轮询 `running`；**零手动 `kill`、零强杀 provider**，测试后清理全部缓存与临时文件并恢复候选 v2 LiveView 安装包。


### 10.5 CPU 软 ISP 数码变焦（`SCALER_CROP_REGION`）原生实现与真机验证（历史限制已解决）

**更新说明**：本节早前记录“CPU 软 ISP 不支持数码变焦（`SCALER_MAX_ZOOM=1.0`）”为当时未做代码扩展前的上游架构现状。随后已在补丁第 17 项中以干净、可复现的改动打通 CPU 模式数码变焦并**已在真机完成全链路、跨热重启持久验证**；本节保留上游限制根因、三个实测排查出的坑与最终验证数据。

**1. 上游原始限制（已解除）**：上游 `DebayerCpu` 默认 `canCrop()` 为 false、`process` 以 `[[maybe_unused]] const Rectangle &crop` 忽略裁剪参数，并按 `configure()` 时固定的 `window_` 做 1:1 解拜耳；`simple.cpp` 的 `updateScalerCrop()` 因此不注册 `controls::ScalerCrop`，`SCALER_MAX_ZOOM=1.0`。本机 `mode: gpu` 虽支持纹理 UV 缩放，但在 Redroid 下实测仅 5–6 fps 且右侧花屏不可用，因此需要在 `mode: cpu` 下解决。

**2. 实现方式（复用上游 `ScalerCrop` 与 `DebayerEGL` 窗口模型 + `libyuv`，不自造控制栈）**：
- `DebayerCpu`：开放静态 `canCrop() = true`，采用 `DebayerEGL` 相同的 `kMaxCropScale = 1.05` 窗口模型计算 `centerWindow_`/`defaultWindow_`；线程行缓冲按 `maxLineWidth_` 预分配，每帧 `process` 用 `setFrameRange` 在条件变量保护下同步各线程行区间与安全行宽，解拜耳行内按 Bayer 相位解包（4 像素对齐、四周留 ≥4 px 安全边距防解包越界读），`storeYuvLines`/`process` 统一写 `renderStride_`；裁剪后写内部双平面 `bounceNv12_`，再用静态链接的 `libyuv::NV12Scale`（`kFilterBilinear`）缩放到输出 NV12（不点采样，防 1.625× 非整数降采样摩尔纹）；`stats_->setWindow(Rectangle(srcRect.size()))` 保证分区 AWB 统计窗口与画面一致。仅在输出为可写 NV12 时做空间缩放。
- `simple.cpp`：`sensorCrop_` 取 `PixelArrayActiveAreas`（原生 `4208×3120` 活动区，对应 Camera2 `SCALER_CROP_REGION` 坐标系）；在 `configure` 真正赋值 `inputCfg` 后调用 `swIsp_->configure` 前同步 `data->captureSize_ = inputCfg.size`。
- `camera_device.cpp`：`processControls` 把 `ANDROID_SCALER_CROP_REGION`（Android `MarshalQueryableRect` 原生布局 `[left, top, width, height]`，与 `Rectangle{x,y,w,h}` 一致，上游代码本就正确）传给 `controls::ScalerCrop`；**未携带该键时显式补齐默认 `activeArray`**。`build_libcamera.sh` 给 `core` 链接 `libyuv.a`（不新增 `DT_NEEDED`）。

**3. 实测排查出的两个关键根因（避免重复踩坑）**：
- **`captureSize_` 与真实 ISP 输入尺寸不一致导致画面偏移/倍率错**：枚举/探测阶段调用过 `updateScalerCrop` 会把 `captureSize_` 改成 13MP 探测尺寸（`4208×3120`），而真正开流时软 ISP 输入是 `2104×1560`；此时 `zoomCrop` 用 `captureSize_/sensorCrop_`（1:1）换算，把 `4208` 坐标直接当成 `2104` 输入像素坐标裁剪。在 `swIsp_->configure` 前把 `captureSize_` 显式同步为 `inputCfg.size` 后倍率与中心立刻精确。
- **切回 `1.0×` 视野卡住（全帧 NCC 仅 0.18）的真因——`simple` 粘性 `ScalerCrop` 语义 + `cameraserver` 增量 settings**：原版 `LiveView` 在 `1.0×` 不调用 `rb.set(SCALER_CROP_REGION)`，而 Android `cameraserver` 不会把模板默认键放进 `camera3Request->settings`（实测 `HAL_NO_KEY`），上游 `simple.cpp` `zoomCrop` 又有注释写明 *“A crop holds for the requests after it too”*（未指定 `ScalerCrop` 就保留上一次的 `scalerCrop_`），于是切回 1.0× 后一直沿用上次 `2.0×` 裁剪（帧率也是 30 fps，所以只看帧率会被迷惑）。Android `CaptureRequest.SCALER_CROP_REGION` Javadoc 明确规定缺省为 *“left as the default activeArray size”*，故在 HAL `processControls` 对缺省请求补齐 `activeArray` 后彻底修复，**无需修改任何 App 代码**，第三方 App 同样受益。另注：验证时切勿每帧 `Info` 打日志（会灌爆 logcat 环形缓冲导致 `logcat` 超时）或用手调版 `applyZoomToBuilder` 掩盖 HAL 行为，验收以原版 App 逻辑为准。

**4. 干净全量构建与真机跨热重启实测（补丁 17 项，4 库 SHA 见 `userspace/hal/camera/README.md`）**：
- 测试对象：`LiveView` 原版 `applyZoomToBuilder`（仅在测试 APK 中固定首开后摄与把 JPEG 导出到缓存以便读回 NCC 测量，绝不触碰前摄）。
- 结果（重启前 / 热重启 `96.4 s` 后各跑一遍全过）：`SCALER_MAX_ZOOM=4.0`；`1.0→1.5→2.0→1.0×` 全部 `ZOOM_APPLIED`；
  - 1.5×：最佳窗口中心 `(318.0, 240.0)`（`640×480` 归一化下与中心 `(320,240)` 误差 ≤2 px），固定理论窗口 `w=54` 处 NCC **`0.9487–0.9583`**，`w=54` 相关性高于 `w=40`（确为更宽视野），预览 **29–30 fps**；
  - 2.0×：中心 `(320.0, 240.0)`，固定理论窗口 `w=40` 处 NCC **`0.9592–0.9681`**，`w=40` 相关性高于 `w=54`（确为更窄视野），预览 **30 fps**；
  - 切回 1.0×：视野与初始 1.0× 全帧相关系数 **`0.9959`（重启前）/ `0.9983`（重启后）**，帧率回到与初始 1.0× 一致的 `18–19 fps`（对称恢复铁证，初始/1.0× 全景 1.625× 降采样 CPU 开销约 `18–19 fps`）；
  - 变焦 JPEG 仍保持 `1280×960`、`EXIF tag=1 fnum=2.2 focal=3.43`；VCM 对焦 DAC `511/870` 精确且关流归 `0`；13MP JPEG `4.29 MB` 正常；前摄全程 `suspended`；`E libcamera=0`；最新墓碑停在历史旧墓碑未新增；重启后 4 库 SHA、`boot`（`425950a2...`）与 `recovery`（`4d39e59f...`）全部核验一致；收尾恢复手机候选 v2 APK 并熄屏充电。
- 已知限制：`maxRegions` 仍为 `{0,0,0}`（点按测光/对焦区域未开放，`LiveView` 安全回退）；1.0× 全画幅预览约 18–19 fps（1.5×/2.0× 因裁剪后像素少跑满 30 fps）；空间缩放仅在输出为 NV12 时启用。

## 11. 主摄对比度自动对焦（CDAF）实现与跨重启验证（2027-01-01）

- 基于上游 `simple` 标准 `AfMode`/`AfTrigger`/`AfState`/`LensPosition` 控制接口新增 IPA `Af` 模块（`src/ipa/simple/algorithms/af.{h,cpp}`），在 `SwStatsCpu` 中统计中心 50% ROI 绿像素横向差分平方和作为对比度指标，使用确定性的 **12 统计帧预算**（起点基线 + 5 个近邻优先粗点 `102/307/512/716/921` + 3 轮冻结中心罗盘细化 `±48/±24/±12`）驱动 CN3927AF VCM。
- 后摄 `CONTROL_AF_AVAILABLE_MODES` 更新为 `[OFF, AUTO, CONTINUOUS_PICTURE, CONTINUOUS_VIDEO]`，手动对焦保持完全兼容；定焦前摄保持 `[OFF]`。DAC 由 `metadataReady` 单点去重施加，关流自动归 `0`。
- 已在全新 `DAND_WORK` 干净全量构建并持久安装到手机：补丁 **81,615 B / 24 文件**，SHA-256 `a5b481ede2708fa97e8ce91dff18df0335b093157cc4f21dac8151b6be04ee46`；4 库与 `hi1337.yaml` 在优雅热重启（98.7 s 回 Android）前后 12 项对焦断言全部通过（含从 `DAC 859` 与 `DAC 0` 两端失焦起点分别触发 `AUTO` 均到达 `FOCUSED_LOCKED(4)`、独立 Y 锐度由 ~176 提升至 ~342–385、取消 `3→0`、连续 `1→2`、`0D` 复位 `DAC=0`），0 新墓碑，`healthcheck_930.py` 14/14 全 PASS。
- 详细架构、枚举映射表、精确 SHA 与测试原始数据见 [自动对焦（CDAF）对齐专项报告](autofocus-cdaf-alignment.md)。


## 12. 预览方向/比例修正（orient90）与标准第三方相机验证（2027-01-02）

> 本节修正第 2 节早期“物理安装方向为 0°”的结论：0° 使标准第三方 Camera2 应用（如 Open Camera）预览侧转 90° 且被算成横向 `720×540` 框导致比例拉伸，与用户实机观感一致。

- **根因**：Android CDD 的 `SENSOR_ORIENTATION` 定义为“原始像素转正需顺时针旋转的角度”；本机后摄物理像素需顺时针 90° 才正立，正确值为 **90**。此前 `hi1337.c` 未注册 `V4L2_CID_CAMERA_SENSOR_ROTATION` 使 `properties::Rotation=0`，并在 `camera_device.cpp` 覆盖了 `camera_hal.yaml`。
- **修复**：`camera_device.cpp` 让显式 `camera_hal.yaml` 的 `rotation` 优先于驱动默认占位值，`camera_hal.yaml` 后摄改为 `rotation: 90`（前摄保持 `270`）。`CameraUtils::getRotationTransform` 据此设置 buffer transform `ROT_90(4)`；Open Camera `Preview.java` 得到 3:4 竖框且竖屏下不再二次旋转。
- **真机验证**：`dumpsys media.camera` 后摄 `Orientation: 90`、前摄 `270`；Open Camera（F-Droid 官方 1.57.1，Camera2 模式）预览框 `(0,272,720,1232)=720×960`，截图肉眼确认画面正立、比例正常不拉伸（前摄全程 `suspended`，未截/未拍前摄）。13MP JPEG 由 `PostProcessorJpeg` 读取请求 `JPEG_ORIENTATION`（Open Camera `Camera2Settings` 设为 90 → EXIF `Orientation=6`；旧版 0° 时为 `tag=1`）。
- **产物**：补丁 `dandelion-libcamera.patch` 82,324 B、24 文件、SHA-256 `640a0952f01c5976f2448667c204971faa9ea78f8d30f31240507c3440253d9b`（在 AF v3 81,615 B 基础上仅增 orient90 改动）；`configs/camera_hal.yaml` SHA-256 `5bc693872f67c78239d174b6297d7e38ca7efed4f0688ce62ee9b7b6f6d8621c`（318 B）。
- **当前手机 `/vendor` 运行 orient90 4 库（干净全量构建 `DAND_WORK=/root/swarm_work/cam_clean_fast_preview`，`build_libcamera.sh` `-O3` + 并行 NV12 缩放 + PreviewFast 快速预览）**：`libcamera-base.so` `66294821cf8c3b998eb327abd629ddc1ec864e7b95fce483db8821a52a875a78`（223,256 B）、`libcamera.so` `bd6e550cdbe74b34ad5a6c41bf1c720bbdc8550dfb8298a561797f6010cc384b`（3,329,032 B）、`ipa_soft_simple.so` `a5dd5826f1e12e92a03d54cda98c7525658eb08f9652f4908f1fe39aa4fe543c`（493,144 B）、`camera.redroid.so`（本地 `camera.libcamera.so`）`01d49a9c0c413aac62bcadbe59b5580659b73b0d63c5216c42490921309fe792`（857,800 B）；`hi1337.yaml` 仍为 `1bfe9fdd...`（AF v3）。补丁 `userspace/hal/camera/dandelion-libcamera.patch` 为 96,089 B、31 文件、SHA-256 `85b7964e6c8a117af6c0b41c330d55af16593c0639a2c5e532addad240c14823`。


## 13. CPU 软 ISP 线程数调优（threads 4 → 8，2027-01-02）

将 `/vendor/etc/libcamera/configuration.yaml`（仓库 `userspace/hal/camera/configs/configuration.yaml`）的 `software_isp.threads` 由 `4` 调为 `8`，其余配置不变；无需重新编译库，只读配置在 provider 启动时生效。真机后摄实测（`dumpsys media.camera` `Frames produced` 差值 / 精确时间戳，5.3 s 窗口，前摄全程 `suspended`、后摄 `active`，无 libcamera 错误）：

| `threads` | LiveView 1280×960 后摄预览 | Open Camera Camera2（预览 + 13MP JPEG 流） |
|---|---|---|
| 4（旧） | 18.56 fps / provider 总 CPU 约 249%（DebayerCpu 约 187%） | 6.02 fps / provider 总 CPU 约 290%（DebayerCpu 约 268%） |
| 6 | 21.18 fps | 8.09 fps / provider 总 CPU 约 418%（DebayerCpu 约 391%） |
| 8（新） | 24.37 fps（+31%）/ provider 总 CPU 约 345%（DebayerCpu 约 281%） | 8.44 fps（+40%）/ provider 总 CPU 约 446%（DebayerCpu 约 419%） |

结论：`threads: 8` 在 8 核 SoC 上明显改善两种预览场景的流畅度（尤其 Open Camera 挂 13MP JPEG 流时的全分辨率软解拜耳），CPU 仍有约 3.5 核余量；配置 SHA-256 由 `c530b2ac12eba05d96a60165c1176b9484ffefed248df6fe9fd6149a7d45fd04` 变为 `f4b5e94453838a81cd0481dfedb7fb757f5af42e3898f9a2f1c051cd2a5eabe5`。手机端已原子替换并核验 SHA，provider 重启后正常。

- 跨优雅热重启验证（2027-01-02）：`/vendor/bin/zz930-reboot-android` 98.1 s 回到 `sys.boot_completed=1`（新 `boot_id=5c93dd60-65ad-49eb-b8f0-c6319e61435d`），`configuration.yaml` SHA `f4b5e944...`、4 个 libcamera 库 SHA、`boot`/`recovery` 分区 SHA 全部保留；provider `running`、无活跃相机会话、前后摄均 `suspended`、墓碑仍 100、`RECORD_AUDIO` 保持 `deny`、`tcp_rmem/tcp_wmem` 持久值保持；随后已熄屏 `Asleep` 背光 0。

- 持续压力验证（2027-01-02，Open Camera 后摄预览+13MP JPEG 流，约 42 s 连续）：每 ~7.1 s 窗口帧数 28→87→148→208→266→326→385，持续 8.2–8.6 fps（无热降频）；`soc-thermal` 51.7→58.4°C、`cpu-big` 49.0→57.5°C、`cpu-little` 51.7→56.8°C、`gpu` 42.7→46.7°C、电池 21.9→22.4°C，CPU 维持 2.2 GHz/1.7 GHz 最高频，远低于 85°C/95°C passive/critical trip；测试后熄屏静置温度回落至约 35°C，前后摄 `suspended`、墓碑仍为 100。

- 回归复测（2027-01-02，`threads: 8` 配置下后摄 CDAF/AF）：手动 `12D` → `LENS_FOCUS_DISTANCE=11.9955` / VCM DAC `859`；`AF_MODE_AUTO`+`AF_TRIGGER_START` → `ACTIVE_SCAN(3)` → `FOCUSED_LOCKED(4)`（约 4.78 s，收敛 DAC `271` / `avgFocus=3.78D`）；`AF_MODE_CONTINUOUS_PICTURE` → `PASSIVE_SCAN(1)` → `PASSIVE_FOCUSED(2)`（约 4.60 s，DAC `295` / `4.12D`，与 AUTO 收敛位置一致）；手动 `0D` → DAC `0`；关闭相机后 DAC `0`；无阶段错误、无新墓碑。夜间暗场景对比度评分由 `171.0` 升至 `196.3`（约 +15%，低于此前亮场景 >25% 阈值，但锁定状态与收敛位置正常）。

- **`-O3` 编译参数采纳与交错精确 fps A/B（2027-01-02）**：修正先前只比 CPU% 的比法后，做交错 `O1→O2→O3→O3→O2→O1` 精确 fps 测量（`threads: 8`、后摄、同一补丁 `640a0952...`）：LiveView 1280×960 预览 `-O1` 24.98/24.91（avg 24.95）、`-O2` 25.59/26.32（avg 25.96）、`-O3` 26.29/26.49（avg 26.39）；Open Camera 预览 `-O1` 8.55/8.66（avg 8.61）、`-O2` 9.15/9.28（avg 9.22）、`-O3` 9.32/9.18（avg 9.25）。正式将 `build_libcamera.sh` `COMMON` 改为 `-O3 -g0`，部署对应 4 库并优雅热重启（新 `boot_id` 后库 SHA 不变、`p33`=`e8f3653a...`、healthcheck 14/14 通过、0 新墓碑）。

## 附：PreviewFast 大分辨率挂流预览快速路径（2027-01-02）

第三方 Camera2 应用同时配置小预览流（如 640×480）与全像素 JPEG 流（4200×3120）时，libcamera `simple` pipeline 因 `DebayerCpu` 仅支持单输出（`maxOutputs()=1`），把两路合并成一条 4200×3120 内部 NV12 流，导致每一帧预览都在做 13MP 全尺寸解拜耳，再由 HAL `PostProcessorYuv` 缩小到 640×480。

本次补丁在 `DebayerCpu` / `SoftwareIsp` / HAL 中加入“PreviewFast”快速路径：

1. 新控制 `controls::PreviewFast`（`control_ids_core.yaml`，在 `soft_simple` 中注册到控制表）：HAL `processControls` 按请求输出缓冲是否含 `HAL_PIXEL_FORMAT_BLOB` 置 `!hasJpeg`——纯预览帧开启快速路径，任何带 JPEG 输出缓冲的拍照帧关闭快速路径走全分辨率。
2. `DebayerCpu` 满足 MTISP 10-bit 非缩放全幅输出（≥3000×2000）条件时，预分配带对齐边界的快速 RAW 缓冲，把源 Bayer 数据按 4× 相位保持抽取成 `1048×780`，用原有 8 线程 `DebayerCpuThread` 解拜耳并写入目标 NV12 缓冲的左上角（行步长保持输出 `outputConfig_.stride`），统计窗口在帧处理期间设为该快速尺寸并在帧尾恢复，结果标记 `FrameMetadata.fastPreview=true`。
3. HAL `PostProcessorYuv` 检测 `source.metadata().fastPreview`，源宽高按快速区域（`(W/4)&~3`、`H/4`）传给 `libyuv` 缩放，输出比例与全幅完全一致（4200×3120→1048×780 为同比例 4× 抽稀）。

实测与验证（后摄，前摄全程 `suspended`，0 新增 tombstone）：

| 指标 | PAR 基线（无快速预览） | PreviewFast 版 |
|---|---|---|
| Open Camera 预览 provider CPU | 479% / 490% | **81% / 83%**（热重启后复测约 **80%**） |
| Open Camera 暗光预览 fps（画面叠加显示 `1/10s` 曝光） | 9.14 / 9.30 | **9.91 / 10.02**（重启后 10.03） |
| FP 与 PAR 预览中心区域 NCC / 亮度均值 | — | **NCC=0.9493**（FP 77.56 / PAR 77.05） |
| LiveView 后摄 1280×960 预览 | 约 29.8 fps | **29.81 fps**（不受影响） |
| Open Camera 对焦与 AWB 状态 | `PASSIVE_FOCUSED` | `PASSIVE_FOCUSED`、`awbState=CONVERGED`、镜头 `STATIONARY` |
| Open Camera 13MP JPEG | 4200×3120、锐度 119.6 | 4200×3120、FFD8/FFD9 有效、锐度 **125.0** |

补充说明（第三方 App 实测连带发现）：Open Camera 的 `Camera2Settings` 会显式下发 `CaptureRequest.JPEG_ORIENTATION`，其数值来自 `Preview.getImageVideoRotation()`，默认依赖方向传感器回调更新。由于当前 7.3.8 尚未移植 SCP 加速度计驱动，未设置方向锁定时 `current_rotation` 保持 0，HAL 忠实写入 EXIF `tag=1` 照片呈侧向（PAR 与 FP 均如此，非 PreviewFast 引入）；将 Open Camera 偏好 `preference_lock_orientation` 设为 `portrait`（锁定方向=竖屏）后，PAR 与 FP 的 13MP JPEG 均输出 EXIF `Orientation=6`，照片正立。建议在无加速度计的设备构建上把该项加入第三方相机使用说明。全链路跨优雅热重启验证：新 `boot_id`、98.2 s 回到 `boot_completed=1`、4 库 SHA 与配置全部保留、`healthcheck_930.py` 14/14 通过。
