# LiveView — Dandelion 相机/手电筒/振动/GNSS 验证 App（v1.1-aligned）

包名 `com.dandelion.liveview` 的 Android 验证应用源码，用于在红米 9A（dandelion，MT6765）的 OSS libcamera + Android 13 栈上验证实时取景、方向变换、闪光灯拍照、数码变焦/点按测光回退保护、手电筒、振动器以及系统 GNSS 定位链路。本目录只含源码与构建脚本，不附带 APK 或签名密钥。

## 文件

| 文件 | 用途 |
| --- | --- |
| `AndroidManifest.xml` | 清单：`versionCode=2` / `1.1-aligned`，只声明 `CAMERA`、`VIBRATE`、`ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`；**绝不声明 `RECORD_AUDIO`**（也不声明存储权限） |
| `src/com/dandelion/liveview/MainActivity.java` | 全部界面与逻辑（基于 `TextureView` 的实时预览、按 `SENSOR_ORIENTATION` 与屏幕方向计算精确 `Matrix.setPolyToPoly` 预览变换矩阵） |
| `res/values/strings.xml` | `app_name = LiveView` |
| `build_apk.sh` | 用 AOSP 13 预编译工具（`aapt`/`javac`/D8/`apksigner`）从源码构建并签名 APK |

为什么不用 AOSP 原生 `Camera2` 应用：原生 `Camera2` 源码将 `CAMERA` 与 `RECORD_AUDIO` 绑定为关键权限，拒绝录音权限会弹出不可取消错误并退出。本 App 全程无需录音权限。

## 功能与实现要点

- **正立预览（`SENSOR_ORIENTATION=0` 实机校准）**：通过读取 `SENSOR_ORIENTATION` 与当前屏幕显示方向计算 `rotDeg`（后置 `(sensorOrientation - dispDeg + 360) % 360`），按缓冲宽高比等比缩放居中后做 `setPolyToPoly` 映射到 View 四角（与 `TextureView` 正向矩阵语义一致）。本机后置传感器方向为 `0°`。
- **30 fps 实时预览与分辨率切换**：默认 `1280×960`，`CONTROL_AE_TARGET_FPS_RANGE` 设为 `[30, 30]`；“切分辨率”按钮（`content-desc` 固定 `btn_res`）在 `1280×960` 与最大 JPEG 原生尺寸（当前 `2096×1560`）间切换。预览状态 `content-desc` 格式为 `live_fps_<fps>_shots_<n>_w_<w>_h_<h>_zoom_<z>`。
- **内存内 JPEG 快门与 EXIF 校验**：拍照为 `TEMPLATE_STILL_CAPTURE` 输出到 `ImageReader`（`ImageFormat.JPEG`，`JPEG_QUALITY=92`），在内存中校验 `FFD8..FFD9` 和 `BitmapFactory` 解码尺寸，并用 `ExifInterface` 读 `TAG_ORIENTATION`、`TAG_F_NUMBER`、`TAG_FOCAL_LENGTH` 打印日志 `SHUTTER_JPEG_OK ... savedToDisk=0` 与 `SHUTTER_EXIF_ORI tag=1 sensorOri=0 fnum=2.2000 focal=3.4300`（写盘张数始终为 0）。
- **闪光灯单帧拍照（`btn_flash`）**：“闪光灯:关/开”切换拍照时是否发 `FLASH_MODE_SINGLE`（若 AE 模式支持 `ON_ALWAYS_FLASH` 也一并使用）。真机验证开启后单帧闪光拍照会实际触发补光灯。预览流始终保持 `FLASH_MODE_OFF`。
- **变焦与点按测光的安全回退**：
  - “变焦”（`btn_zoom`）在 HAL 报告的 `SCALER_AVAILABLE_MAX_DIGITAL_ZOOM > 1.0` 时才循环切换 `1.0x/1.5x/2.0x`（发送 `SCALER_CROP_REGION`）；当前 CPU 软 ISP 下 `maxDigitalZoom=1.0`，不会发送裁剪请求并保持 1.0x。
  - 点按预览区会用预览逆矩阵换算回 `SENSOR_INFO_ACTIVE_ARRAY_SIZE` 坐标系生成测光矩形；若 `CONTROL_MAX_REGIONS_AE == 0` 打印 `FEATURE_UNSUPPORTED reason=ae_regions` 与 `TOUCH_AE_FALLBACK` 并正常恢复预览，不崩溃。
- **预留对焦按钮（`btn_focus`）**：仅当 `LENS_INFO_MINIMUM_FOCUS_DISTANCE > 0` 时显示（当前无 VCM 驱动时 `0.0`，保持隐藏）。
- **手电筒（`btn_torch`）**：通过 `CameraManager.setTorchMode` 开关相机补光灯。为避免与打开中的相机抢占闪光灯硬件（`-EBUSY`），UI 开关手电时先关闭预览（界面顶部提示“手电筒已开启（预览暂停）”），再按一次关闭手电并恢复预览。自动化测试模式 `--ei torch_test 0|1` 不启动预览直接开关手电。
- **振动（`btn_vib`）**：调用 `VibratorManager` 触发 35ms 振动，走自研 `VibratorFf` AIDL HAL。
- **GNSS 验证模式**：`--ez gnss_test true`（布尔参数）不打开相机，直接向 `LocationManager` 的 `"gps"` 提供者请求位置与 `GnssStatus` 星况回调并打印 `GNSS_*` 日志。

## 自动化测试启动参数（类型勿混用）

```bash
# 先 force-stop 保证走 onCreate 重新读取 Intent extras
adb shell am force-stop com.dandelion.liveview

# 自动拍摄 N 张 JPEG（int 参数，必须 --ei！）
adb shell am start -n com.dandelion.liveview/.MainActivity --ei shoot_test 2

# 触发振动 N 毫秒（int 参数）
adb shell am start -n com.dandelion.liveview/.MainActivity --ei vib_test 200

# 手电筒开/关测试（int 参数 0 或 1；注意不是 --ez）
adb shell am start -n com.dandelion.liveview/.MainActivity --ei torch_test 1
adb shell am start -n com.dandelion.liveview/.MainActivity --ei torch_test 0

# GNSS 测试模式（boolean 参数，必须 --ez）
adb shell am start -n com.dandelion.liveview/.MainActivity --ez gnss_test true
```

自动化 UI 控件固定 `content-desc`（不随文字状态变化而变）：
`btn_shutter`、`btn_torch`、`btn_flash`、`btn_zoom`、`btn_res`、`btn_vib`（多摄时另有 `btn_switch_camera`；支持对焦时另有 `btn_focus`）。
结果 `content-desc`：状态 `live_fps_<fps>_shots_<n>_w_<w>_h_<h>_zoom_<z>`，最近拍照 `last_shot_ok_<ok>_shots_<n>_bytes_<b>_dims_<w>x<h>_exif_<tag>_zoom_<z>`。

## 构建（纯源码、不附带密钥）

```bash
AOSP_ROOT=/path/to/aosp13 AOSP_OUT=/path/to/aosp-out/aosp ./build_apk.sh
```

脚本参数：

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AOSP_ROOT` | `/home/builder/aosp` | AOSP 13 源码根目录（提供 `prebuilts/sdk`、`prebuilts/jdk/jdk11`、`prebuilts/r8/r8.jar` 与平台测试密钥） |
| `AOSP_OUT` | `$AOSP_ROOT/out` | 查找 `apksigner.jar` 的候选路径之一 |
| `AOSP_JDK` | `$AOSP_ROOT/prebuilts/jdk/jdk11/linux-x86` | JDK 11 |
| `LV_BUILD_DIR` | `/tmp/lvapk_build` | 临时编译目录 |
| `OUT_APK` | `$HERE/build/liveview.apk` | 输出 APK 路径 |
| `APK_SIGN_KEY` / `APK_SIGN_CERT` | AOSP `platform.pk8` / `platform.x509.pem` | 本地测试签名材料；**仓库不包含任何 `.pk8`/`.pem`** |

在 Redroid 官方 `eng`/`userdebug` 测试签名构建（系统 `platform` 证书为 AOSP 标准测试证书）下用默认测试密钥签名可直接 `pm install -r -g` 安装。若设备系统平台证书不同，指定匹配自己的 `APK_SIGN_KEY`/`APK_SIGN_CERT` 即可（本 App 不使用 signature 级别系统权限，普通签名也可安装运行）。


## orient90 兼容更新（2027-01-02）

- 配合 HAL `SENSOR_ORIENTATION` 修正（后摄 90、前摄 270）：`computeJpegOrientation()` 恢复标准公式 `(sensorOrientation + displayDegrees()) % 360`（去掉旧 0° HAL 下的 `+90` 补丁）。
- `computeSizes()` 首次启动时按 `LENS_FACING_BACK` 选择后摄（libcamera Camera2 ID 顺序可能变化，旧代码固定 index 0 会误开前摄）；日志验证 `selected=1 lensFacing=1 sensorOrientation=90 wt=4 box=720x960`。
- 前摄预览自拍镜像候选矩阵与 JPEG 方向仍待用户肉眼确认；在用户确认前，仓库不改变前摄镜像策略。
