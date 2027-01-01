# 前置相机 GC5035 对齐专项报告（MT6765 / Linux 7.3.8）

本文记录红米 9A（`dandelion`）前置摄像头 GalaxyCore **GC5035（5MP）** 从 Linux 4.19 原厂配置提取、7.3.8 内核驱动移植、物理拓扑与 lane 定位、供电互斥修复、libcamera OSS 用户态接入、开机持久自动加载，到真机双摄并发与切换测试的完整过程与验证数据。

> **证据分层声明**：
> - 本文标记为「已真机验证」的项目均在实体红米 9A 上经过**完整重启后零手动干预**（不手动 `insmod`、不手动 `chown`）的自动化测试确认。
> - **未做肉眼/图像确认的项目明确列为待复核**：为避免在用户休息期间拍摄用户本人，前摄测试**全程未按快门、未截屏、未拉取或保存任何前摄图像**。前摄的预览左右镜像、270° 方向观感以及前摄 JPEG 成片方向，待用户在白天自然光下肉眼复核。
> - 本报告不包含任何设备序列号、Wi-Fi SSID、IP、个人路径或测试图像。

---

## 1. 硬件与 4.19 真值参数

来源：4.19 内核 GPL 源码 `drivers/misc/mediatek/imgsensor/src/common/v1/gc_gc5035_i/gc_gc5035_i_Sensor.c`、4.19 板级 `cust_mt6765_camera.dtsi` / `imgsensor_cfg_table.c`，以及对本机合法持有的 4.19 `libcam.halsensor.so` / `libcameracustom.so` 在 PC 端离线 Unicorn 模拟（**绝不在手机上运行 MIUI 32 位二进制**）得到的元数据。

| 参数 | 4.19 原厂真值 / 实测确认值 |
| --- | --- |
| 传感器型号 / Chip ID | GalaxyCore GC5035，分页页选寄存器 `0xfe`、ID 寄存器 `0xf0`/`0xf1`，读取值 **`0x5035`** |
| I2C 总线 / 7-bit 地址 | `i2c@11011000`（Linux `/dev/i2c-4`），地址 **`0x3f`**（设备树节点 `/base/soc/i2c@11011000/camera_sub@3f`） |
| MIPI CSI-2 | **2 data lanes**，RAW10（数据类型 `0x2b`），链路映射为 `mipi_port=2` |
| 物理 CSI 与 SENINF 映射 | `mipi_port=2` → 4.19 `getCSIpara` 输出 `p[1]=4`、`p[2]=3`（7.3.8 `port_to_seninf_id[2] = 4`，即 **`SENINF_5`** `0x1a044000`；`TOP_PHY_SENINF_CTL_CSI2` `0x1a040024`） |
| 模拟 PHY | `mipi-csi2` `0x11c14000`（DTS 中 `status = "okay"`，`#phy-cells = <0>`，`phy-type = 0xa`） |
| lane 映射（真机定案） | **`clock-lanes = <2>`、`data-lanes = <1 3>`**：经 `mtk_seninf.c` 规则（大于 `clock_lane` 的序号减 1）得到 `lanes = {1, 2}`，写入 `0x824` 得 **`0x09000000`** |
| MCLK 与复位 | MCLK = GPIO100 `CMMCLK1`（pinmux `(100<<8)|1 = 0x6401`，off `0x6400`），**频率必须为 26 MHz**（`camtg1_sel` 父时钟 `clk26m`，时钟 ID `103`；CAMSYS `camtg` 门控 ID `3`）；复位 GPIO102 |
| 供电轨 | `avdd` = `vcama`（2.8 V）、`dvdd` = `vcamd`（**1.2 V**，与后摄 HI1337 的 1.1 V **共用同一路 LDO**）、`dovdd` = `vcamio`（固定 1.8 V） |
| 上电时序 | RST 拉低 1ms → DOVDD 1.8V（1ms）→ DVDD 1.2V（1ms）→ AVDD 2.8V（1ms）→ RST 拉高（1ms）→ MCLK 开启（1ms）后再延时 5ms |
| 模式表 | `preview_1296x972_30fps`（HTS 1468、VTS 2036、`pixel_rate=89.7 MHz`、link_freq 224.25 MHz）与 `capture_2592x1944_30fps`（HTS 2936、VTS 2036、`pixel_rate=179.4 MHz`、link_freq 448.5 MHz）；寄存器表与 4.19 GPL 源码逐对一致 |
| Bayer 与曝光/增益 | Bayer **RGGB**（`MEDIA_BUS_FMT_SRGGB10_1X10`），`ANALOGUE_GAIN` V4L2 码值 `64..1024`（64 = 1.0x、1024 = 16.0x，1 码 = 1/64x） |
| 焦距 / 光圈 / 像面 / 方向 | 焦距 **`2.23 mm`**、光圈 **`f/2.2`**、物理像面 `2.90 × 2.17 mm`、全像素阵列 `2592×1944`、ISO `100–3200`、`V4L2_CID_CAMERA_SENSOR_ROTATION` 设为 `90`（V4L2 逆时针角）→ libcamera `ANDROID_SENSOR_ORIENTATION = 270`，`LENS_FACING_FRONT` |

### 7.3.8 媒体管线拓扑（已用 `MEDIA_IOC_G_TOPOLOGY` 实测核对）

- `gc5035`（`/dev/v4l-subdev5`）→ `seninf` sink `pad 2`（`port@2`）；
- `seninf` source `pad 5`（`port@5`）→ `camsv2`（`camsv@1a051000`，`/dev/v4l-subdev4`）→ 视频节点 `/dev/video1`；
- 后摄 `hi1337` → `seninf` sink `pad 1`（`port@1`，`port@0` 保持无 endpoint！）→ `seninf` source `pad 4`（`port@4`）→ `camsv1`（`camsv@1a050000`）→ `/dev/video0`；
- `camsv2` 关键 DT 参数：`reg = <0x00 0x1a051000 0x00 0x1000>`、`interrupts = <0x00 0xf4 0x08>`（SPI 244，低电平触发）、`clocks` 与 `camsv1` 相同、`mediatek,larb = <0x2c>`、`iommus = <0x43 0x6d>`；
- M4U 白名单：`mediatek,mt6765-iommu-ports` 由 `<0x6c>` 改为 **`<0x6c 0x6d>`**（`0x6c = M4U_PORT_CAM_SOC0` LARB3 port12，`0x6d = M4U_PORT_CAM_SOC1` LARB3 port13）。缺少 `0x6d` 时 `camsv` 的 DMA 检查会因 IOMMU 未映射而拒绝出流。

---

## 2. 五个决定性根因与修复

| # | 现象 | 根因 | 修复 | 验证证据 |
| --- | --- | --- | --- | --- |
| 1 | 加载 `gc5035` 后 probe 报 `power_on step 2 failed: -22`（`-EINVAL`），dmesg 打 `vcamd: Restricting voltage, 1200000-1100000uV` | 后摄 `hi1337` probe 时把 `dvdd`（`vcamd`）设为 `[1100000, 1100000]`，下电时只 `regulator_disable` **从不释放电压区间投票**；前摄再请求 `[1200000, 1200000]` 时 regulator 框架求消费者交集 `min=1.2V > max=1.1V` 返回 `-EINVAL` | `hi1337.c` 增加 `dvdd_voted` 跟踪并在 `disable` 后调用 `regulator_set_voltage(dvdd, 0, INT_MAX)` 释放投票；两者上电均带“已使能但电压不符返回 `-EBUSY`”保护（不强改对方电压）；`gc5035.c` 同样在下电后释放 `dvdd` 投票 | 真机前摄（`vcamd` 1200mV）与后摄（`vcamd` 1100mV）轮流开关、切换均正常，无 `-EINVAL`/`-EBUSY` 电源冲突 |
| 2 | DT 加了 `port@2` 前摄但未加载 `gc5035` 时，整个系统没有任何 `/dev/v4l-subdev*` 节点、`Number of camera devices: 0` | `seninf` 异步 notifier 必须等 DT 中**所有带 endpoint 的传感器都绑定完成**后，才在 `notifier_complete` 调 `v4l2_device_register_subdev_nodes()` 创建子设备节点 | `gc5035` 编译为外部模块放在持久目录 `/vendor/lib/modules-930/gc5035.ko`，由 `/vendor/bin/zz930-gc5035-load.sh` 在 `dandelion-camera.rc` 的 `on post-fs-data` **第一行用 `exec` 同步执行**，在 `class_start hal` 启动相机 provider **之前**完成 `insmod` 和权限设置 | 重启后无需手动操作，`gc5035` 模块自动 `Live`，`/dev/v4l-subdev0..5` 全部 `0:1047`（`cameraserver`）`0660` |
| 3 | 前摄打开时拿到了后摄尺寸 `Input 4208x3120`，或两个摄头都路由到同一个 `/dev/video0` 报 `Device or resource busy` | 内核 `drivers/media/v4l2-core/v4l2-subdev.c` 中 `v4l2_subdev_enable_streams_api` 默认 `false`，导致 `QUERYCAP` 不上报 `V4L2_SUBDEV_CAP_STREAMS`；libcamera `V4L2Subdevice::getRouting()` 在无 Streams cap 时返回**空路由表**，`simple.cpp` BFS 退化为遍历 `seninf` 所有 source pad，误把两个传感器都匹配到排在前面的 `port@4`/`camsv1` | `v4l2-subdev.c` 将 `static bool v4l2_subdev_enable_streams_api` 默认值改为 **`true`** | libcamera `simple` BFS 精确得到后摄 `2104x1560-GRBG`（`stride 2632`）走 `/dev/video0`、前摄 `1296x972-RGGB-10-MTISP`（`stride 1620`）走 `/dev/video1` |
| 4 | 只开前摄（甚至只开后摄）`STREAMON` 时内核报另一个摄头 `power_on` 失败 `-16`（`-EBUSY`），`mtk-camsv-isp: failed to get pm_runtime` | `mtk_seninf.c` 在绑定传感器时建立了带 `DL_FLAG_PM_RUNTIME` 的 `device_link`（传感器为供应商、`seninf` 为消费者；`camsv` 与 `seninf` 之间同理），开启 `seninf` runtime PM 时内核会沿供应商链把**前后两颗传感器同时拉起上电**，触发 `dvdd` 电压冲突 | `mtk_seninf.c` 两处 `device_link_add` 改为仅 `DL_FLAG_STATELESS`（去掉 `DL_FLAG_PM_RUNTIME`）；传感器供电由各自的 `s_stream` 精确控制，`seninf_enable_streams` 只对当前路由的 `input->source_sd` 调 `enable_streams` | `STREAMON` 不再连带唤醒另一颗传感器；前摄与后摄独立开关干净 |
| 5 | 前摄 `STREAMON` 成功、I2C 读到 `0x3e=0x91` 且 `vcamd=1200mV`，但 `camsv2` `sof=0`、`CSI2_DBG_PORT=0` 一帧收不到 | 两个叠加原因：①前摄 MCLK 取 24MHz 而 GC5035 寄存器 PLL 按 26MHz 晶振配置；②最初把 `data-lanes` 改成了 `<0 1>`（lane mux `{0,1}` 物理采样不到信号） | `GC5035_MCLK_RATE` 改为 **`26000000`**；DTS 中两个 front endpoint 均设为 **`clock-lanes = <2>`、`data-lanes = <1 3>`**（`0x824 = 0x09000000`） | 在全部候选 lane mux 组合中，`mux(1,2)`（即 `<1 3>`）三次独立测试 `done` 增量 97–98 帧/3s（5s 窗口 156 帧，约 31fps），其它组合均为 0；持久化后 `camsv2` `errors=0 recover=0` |

> 注：`0x824` 中 `LN*_MUX` 的 `0..3` 索引的是 PHY 的 4 个**数据输出 D0..D3**（时钟单独由 `CK_SEL_1` 选），所以 `lanes[i]` 等于 `2` 是合法的数据线选择而非时钟重叠（后摄真机值 `0x824 = 0xc9000000` 就包含 lane 值 `2`）。

---

## 3. libcamera OSS 用户态适配

1. **IPA 增益 Helper `CameraSensorHelperGc5035`**（在 `dandelion-libcamera.patch` 中，改 `src/ipa/libipa/camera_sensor_helper.cpp`）：
   - 内核 `gc5035` 驱动 `ANALOGUE_GAIN` 范围为 `64..1024`（1 码 = 1/64x），若缺 helper，软件 ISP 会把码值 `64` 当成 64x 线性增益导致严重过曝。
   - 本补丁注册 `gc5035` helper：`gainCode(gain) = clamp(round(gain*64), 64, 1024)`、`gain(code) = code/64.0`、`blackLevel_ = 4096`（10-bit 16 黑电平左移 8 位到 16 位空间；IPA 参数 `blackLevel` 在 `ipa_simple` 中按对应位宽消费）。
2. **IPA 调谐文件强约束**：
   - `ipa_soft_simple` 启动时打不开 `ipaTuningFile` 直接返回错误，导致该摄像头初始化失败。因此 `/vendor/etc/libcamera/ipa/simple/gc5035.yaml` **必须与模块/HAL 同步就位**。
   - 本仓库提供 `configs/ipa/simple/gc5035.yaml`（SHA-256 `3be8b6de8eae338a543c532a1fe9a00265e2465cdaf3f419bbf06c98301951ff`）：`blackLevel: 4096`、`target: 0.19607843`、`highlightLevel: 0.94117647`、`againMax: 16.0`、`againStep: 0.015625`（1/64x）。真机日志确认前摄 IPA 范围正确（`IPASoft: Exposure 4-2020, gain 1-16`）。
3. **静态配置 `camera_hal.yaml`**（`configs/camera_hal.yaml`，双摄版）：
   - 后摄键 `"/base/soc/i2c@11009000/camera_main@20"`：`location: back`、`rotation: 0`、`focal_length: 3.43`、`aperture: 2.2`；
   - 前摄键 `"/base/soc/i2c@11011000/camera_sub@3f"`：`location: front`、`rotation: 270`（与 `camera_device.cpp` 计算出的 `(360 - 90) % 360 = 270` 一致，避免配置旋转不匹配警告）、`focal_length: 2.23`、`aperture: 2.2`。
   - 注意：libcamera 分配 Android `cameraId`（`"0"`/`"1"`）的顺序取决于子设备异步匹配完成先后，**调用方必须按 `CameraCharacteristics.LENS_FACING` 区分前后摄，不能写死 `"0"` 是后摄**。
4. **手动对焦隔离**：
   - 前摄无 VCM 马达，DT 中不加 `lens-focus`；libcamera `simple.cpp` 对 `focusLens()` 的所有调用均判空，`LENS_FOCUS_DISTANCE` 手动对焦只作用于带 VCM 的后摄。补丁第 14 项在 HAL 层按相机是否支持 `controls::LensPosition` 区分对焦能力：前摄 `af_modes` 仅含 `OFF`（定焦镜头），实测 `minFocusDistance = 0`、`focusDistanceCalibration = UNCALIBRATED`、`flash.info.available = false`（前摄无灯），App 自动隐藏手动对焦按钮（已于真机运行时验证通过）。
5. **预览变换与前摄镜像**：
   - `LiveView` 已支持双摄切换按钮 `btn_switch_camera`（仅在 `cameraIds.length > 1` 时显示），切换时先关当前相机会话再延时打开另一颗摄像头（避免后摄 1.1V 与前摄 1.2V 的 `vcamd` 瞬时重叠）。
   - 前摄预览的水平镜像矩阵（`dst[i*2] = viewWidth - dst[i*2]`）**本次暂未加入默认 `LiveView`**，留待用户醒后肉眼确认实际镜像/旋转效果后再定。

---

## 4. 开机持久化与精确哈希溯源

### 持久文件布局

- 内核模块：`/vendor/lib/modules-930/gc5035.ko`（**放持久子目录**，不放 `/vendor` 根目录也不放 `/data/local/tmp`——两者都会在开机时被系统清理）。
- 同步加载脚本：`/vendor/bin/zz930-gc5035-load.sh`（`0755 root:root`）：
  - 校验内核版本串为 `7.3.8-userxd+ #930`；
  - 若 `/proc/modules` 中尚无 `gc5035` 则 `insmod`（`wmt_drv` 等既有模块绝不动，`gc5035` 加载后也不 `rmmod`）；
  - 最多轮询 4s 等待 ≥6 个 `v4l-subdev` 且 `4-003f/driver` 存在，然后把 `/dev/v4l-subdev*`、`/dev/video*`、`/dev/media*` 统一设为 `0:1047`（`cameraserver`）`0660`。
- 触发入口：`/vendor/etc/init/dandelion-camera.rc` 的 `on post-fs-data` 首行添加：
  `exec - root root -- /vendor/bin/zz930-gc5035-load.sh`
  （`exec` 同步阻塞保证在 `class_start hal` 启动相机 provider 之前执行完毕。）

### 源码到真机已测产物的哈希闭环

| 文件 | SHA-256 | 验证关系 |
| --- | --- | --- |
| `drivers/media/i2c/gc5035.c`（`MCLK=26MHz`） | `a9a18810d3a54ee642fdcfc59673d9d67aa9263025a46aa86d71cfbc1d91ef4a` | 在原始构建参数下重编，产出 `.ko` SHA **精确等于**手机持久分区上的 `gc5035.ko` |
| 手机 `/vendor/lib/modules-930/gc5035.ko`（仓库不提交 `.ko`） | `fd4348d212b1982d96bfa728408e3b2d692205223f6e8a5e812a474b90f386e9` | `vermagic = 7.3.8-userxd+ SMP preempt mod_unload aarch64` |
| `etc/bin/zz930-gc5035-load.sh` | `25fbd0b5af7e6697c0a7169dd61499871961aeb7252d850d1fbd620c81e34787` | 与真机持久文件 SHA 逐字节一致 |
| `etc/init/dandelion-camera.rc` | `64f257b432573475e56307f8469f6da1e93a5c984bd33da3a21a5b589249d86b` | 与真机持久文件 SHA 逐字节一致（含 `v4l-subdev3` 与 front 同步加载行） |
| `configs/ipa/simple/gc5035.yaml` | `3be8b6de8eae338a543c532a1fe9a00265e2465cdaf3f419bbf06c98301951ff` | 与真机文件 SHA 一致 |
| `configs/camera_hal.yaml` | `f1606aaea55cc84fdc256cb64f1163aa148e978e054a7f478cf87882e3505e8d` | 双摄版配置（前后摄 `rotation`/`focal`/`aperture` 均已生效） |
| `configs/ipa/simple/hi1337.yaml` | `afcb3eb90c4590f46242d272a039aa349590b1a96befcbb19da3fce11b814a20` | 保持已验证的后摄基线调参（G1 NVRAM 提取版），**不替换为未经充分光照 A/B 验证的 AWB 候选文件** |
| 早期含 Gc5035 helper 的 `ipa_soft_simple.so`（历史记录） | `32721cce7baf48fa9862e4ed6eea50cb65eb684099a23c4c538409177c96d9dd` | 早期增量路径构建，含 `CameraSensorHelperGc5035` |
| **当前手机持久 `ipa_soft_simple.so`**（干净全量构建）（当时快照） | `135679625e532a03f01e03bc809cf366263c823e4ede29ce14f9a061b8cee114` | 当前真机正在运行；含补丁第 13、14 项的整套 4 库精确 SHA 见 `userspace/hal/camera/README.md` |

持久内核（`boot` 分区 `/dev/block/mmcblk0p33`）SHA-256：
`c167d8919ac41ed813f8b43eb15084653be85c0c2476aac3ce778ac51a460c86`
- `verify_boot` 确认 ramdisk、`/init`、cmdline 和尾部 DTB 与基线 `#219` 逐字节一致；
- 内嵌 FDT（`bringup_fdt_blob.h`）SHA-256 `a938838cd89f4565033955b353eee1c219e20a6f5594347b6d5c1080f3b94295`（大小 50,851 B）；
- `recovery` 分区始终未动：`4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`；
- GPU DDK 编译 ABI 不变量（`LOCKDEP`/`PROVE_LOCKING`/`SMP`/`PREEMPTION`/`MODULE_UNLOAD`/`LOCALVERSION=-userxd`/`MODVERSIONS=n`）全部保持不变，`pvrsrvkm.ko` 正常加载。

---

## 5. 真机持久验证结果（重启后零手动干预）

在刷入上述持久 `boot` 并干净重启进入 Android 后，测试脚本**未执行任何 `insmod`、未执行任何手动 `chown`**，直接进行系统层核验与 App 自动化：

1. **模块与节点自启**：`gc5035` 已在 `/proc/modules`（自动加载），`/dev/v4l-subdev0..5` 全部为 `0:1047` `0660`；相机 provider `running`。
2. **双摄枚举与静态元数据**：`dumpsys media.camera` 报 **`Number of camera devices: 2`**：
   - 前摄 `Facing: Front`、`Orientation: 270`、光圈 `2.2`、焦距 `2.23`；
   - 后摄 `Facing: Back`、`Orientation: 0`、光圈 `2.2`、焦距 `3.43`。
3. **前摄预览出流**（通过 `/sys/bus/i2c/devices/4-003f/power/runtime_status == active` 且 `vcamd = 1200mV` 确认当前确为前摄）：
   - UI 状态 `live_fps_30`（`1280×960` 显示尺寸，`SENSOR_ORIENTATION=270`）；
   - 内核 `1a051000.camsv` 统计：4s 窗口 `done` 增量 **124**（约 **31 fps**），累计 `sof=623`、`done=620`、`errors=0`、`recover=0`、`last_err=0`。
4. **切换后摄并验证对焦与拍照**：
   - 点击 `btn_switch_camera` 切到后摄，UI `live_fps_30`；
   - 连续 3 次点击手动对焦按钮，CN3927AF 芯片 DAC 读回精确为 `0 → 511 → 870`；
   - 点击拍照：JPEG 实测 **`valid=true`、`286,773 B`、`1280×960`**，EXIF 日志 `tag=1 sensorOri=0 fnum=2.2000 focal=3.4300`。
5. **再次切回前摄**：第二次前摄会话仍然稳定 `live_fps_30`（状态栏计数 `shots_1` 与后摄已拍计数一致）。
6. **退出与省电状态**：`am force-stop` 关闭 App 后，后摄 VCM DAC 自动归 **`0`**、前摄 `gc5035` runtime 状态回到 **`suspended`**（线圈零电流、传感器断电）；背光 `0`、`mWakefulness=Asleep`、`stay_on_while_plugged_in=0`；`/data/tombstones` 最新文件时间戳未变（**0 新增 native 崩溃墓碑**）。

---

## 6. 待用户复核项与诚实边界

1. **前摄预览镜像与方向肉眼确认（未做）**：`SENSOR_ORIENTATION=270` 来自 4.19 `orientation` 字段映射，物理竖屏下前摄预览画面旋转角与左右镜像是否完全符合习惯，需要用户白天睁眼看一下屏幕确认（若镜像或角度偏差，只需调整 `LiveView` 前摄分支矩阵或 `hi1337`/`gc5035` 的 `SENSOR_ROTATION` 常量，不改硬件链路）。**本次测试为遵守隐私约束，没有拍用户本人、没有截屏、没有拉取任何前摄照片。**
2. **前摄静态拍照方向（未做）**：前摄快门与 JPEG EXIF 未在本次验证中触发，留给用户在场时做。
3. **4.19 AWB / CCM 标定候选（离线完成，未设为默认）**：从 4.19 `hynix_hi1337_i_tuning.so` 离线提取的 6 节点 AWB locus 和 Q9 CCM 已完成离线 YAML 语法与结构校验（`ipa_simple` 的 `Awb` 与 `Ccm` 源码消费规则已逐行核对一致）。但在夜间室内暗场景（后摄画面对准暗桌面，平均亮度仅约 60/255）下不适合判定白平衡优劣，且换 YAML 重启 provider 的激进操作触发了系统级卡死（见下节），因此**仓库默认后摄调参仍保持已验证的 `hi1337.yaml` 基线**。

---

## 7. 运维安全经验：ADB 失联取证结论与相机 provider 安全操作纪律

在本轮测试期间，曾观察到两次 PC 端 ADB 失联（设备显示 `offline`、旧 Wi-Fi IP ping 不通）的现象，后续取证已把真相查清：

1. **2027-01-01 凌晨那次长达 6 小时的失联（已拿到完整内核日志铁证）**：在硬复位前先从 Recovery 只读挂载 `p41` 抢救出了外层 `t164` 落盘的 `t164-kmsg.log`（1,114,355 B）。分析证明：
   - **Linux 内核和 Android `system_server` 全程没有卡死**：外层守护与 `t207-guard` 脉冲的 `uptime` 从 `26844s` 连续推进到 `27209s`（每约 121.4s 准时一条，6 小时从未间断）；`healthd` 电量上报和 Wi-Fi 驱动帧交互一直持续到关机前；全文件 `khungtaskd` 阻塞栈为 **0**、soft lockup / RCU stall 为 **0**、lockdep/WARNING/Oops 为 **0**、新增 native tombstone 为 **0**。
   - **关机是 `system_server` 正常发起的优雅关机**：日志末尾为 `init: Received sys.powerctl='reboot,userrequested' from pid: 485 (system_server)`，随后正常执行了马达反馈、WMT 蓝牙下电和 `GNSSHAL close()`。
   - 结论：**真正失联的是 `adbd` / USB 调试通道（叠加当时设置了插线不保持亮屏 `stay_on=0`、60s 息屏休眠，以及 Wi-Fi 漫游导致旧 IP 失效）**，并非内核或相机驱动把系统搞死。下次再遇 `adbd offline` 而 USB 复合设备仍在时，可优先尝试唤醒屏幕或重插 USB 线让 UDC/`adbd` 恢复，避免不必要的硬复位（硬复位后 `t164` 下次正常启动 Android 时会用 `O_TRUNC` 重写 `t164-kmsg.log`）。
2. **仍然保持严格 provider 操作纪律的原因**：虽然上面两次证明内核未死，但在相机切换/编码在途时粗暴重启 provider 确实会造成 `cameraserver` `waitUntilDrainedLocked` 超时和会话异常；另外使用**混有旧 `.o` 的增量构建目录**拼库也会引发真实的 provider 段错误（见 `userspace/hal/camera/README.md` 警示）。因此继续遵守：
   - 两次异常发生时的**测试操作共性**还包括：在相机会话刚停止后过短时间（如 1 秒）内重启 provider、手动循环 `kill -TERM` provider，或在多步脚本中盲睡固定秒数后立即切换分辨率并 dump UI。

因此在 `userspace/hal/camera/install_device.sh` 与日常测试脚本中采取以下纪律：
1. **停 provider 前先 `am force-stop` 所有相机 App 并等待至少 6–8 秒**，让 Camera2/HIDL 客户端完整断开；
2. **只用 `setprop ctl.stop vendor.camera-provider-2-4` 并轮询 `getprop init.svc.vendor.camera-provider-2-4` 等待 `init` 报告退出**，**绝不写循环遍历 `/proc` 手动 `kill -TERM` provider 的代码**；
3. 不在 JPEG 编码途中或切流未完成时强行杀 provider / 重启服务；自动化测试用事件驱动（轮询 logcat 或状态）而非固定盲睡；
4. 外层 `#219` `/init`（`t164` 守护）有一条开机 token 鉴权的 USB ACM 恢复协议，其随机 token 只在开机时通过 `ttyGS0` 发送一次，主机端若执行 `PurgeComm` 清空串口接收缓冲会永久丢失该 token。正常测试**不要对 `COM` 口调用 `PurgeComm`**，以保留原厂守护恢复通道。

---

## 8. 相关文件位置

- 驱动源码：`drivers/media/i2c/gc5035.c`、`Kconfig`/`Makefile` 条目 `CONFIG_VIDEO_GC5035`
- 板级 DTS 与内嵌 FDT：`arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts`、`drivers/misc/bringup_fdt_blob.h`
- 内核修复：`drivers/media/i2c/hi1337.c`（`dvdd_voted`）、`drivers/media/v4l2-core/v4l2-subdev.c`（Streams API 默认开）、`drivers/media/platform/mediatek/isp/mtk_seninf.c`（去 `DL_FLAG_PM_RUNTIME`）
- 用户态构建与部署：`userspace/hal/camera/`（`build_gc5035_ko.sh`、`install_device.sh`、`etc/bin/zz930-gc5035-load.sh`、`etc/init/dandelion-camera.rc`、`configs/camera_hal.yaml`、`configs/ipa/simple/gc5035.yaml`）


## 附：主摄 orient90 更新（2027-01-02）

- 后摄 `SENSOR_ORIENTATION` 已由 0 修正为 90（`camera_hal.yaml` `rotation: 90`，补丁 orient90），前摄保持 `Orientation: 270` 不变；前摄驱动、链路与元数据未变。
- 前摄预览镜像/方向与前摄 JPEG 成片方向仍待用户本人肉眼确认（不主动截/拍前摄人像）。
