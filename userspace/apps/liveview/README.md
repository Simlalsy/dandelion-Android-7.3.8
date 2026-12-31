# LiveView — Dandelion 相机/手电筒/振动/GNSS 验证 App

包名 `com.dandelion.liveview` 的 Android 验证应用源码，用于在红米 9A（dandelion，MT6765）的 OSS libcamera + Redroid 13 栈上验证实时取景、JPEG 拍照、相机手电筒、振动器以及系统 GNSS 定位链路。本目录只含源码与构建脚本，不附带 APK/AAB 或签名文件。

## 文件

| 文件 | 用途 |
| --- | --- |
| `AndroidManifest.xml` | 清单：`minSdkVersion 28` / `targetSdkVersion 28`，只申请 `CAMERA`、`VIBRATE`、`ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`；`android:allowBackup="false"` |
| `src/com/dandelion/liveview/MainActivity.java` | 全部界面与逻辑（Camera2、手电筒、振动、定位测试模式） |
| `res/values/strings.xml` | `app_name = LiveView` |
| `build_apk.sh` | 用 AOSP 13 预编译 SDK 工具（aapt/javac/d8/apksigner）从源码构建并签名验证用 APK |

### 关于已去除的红外功能

该设备的硬件事实是**不具备任何红外硬件**。本源码已是去除红外按钮与逻辑的 4 按钮版本：界面上只有「拍照」「手电筒」「振动」「切分辨率」。清单中没有任何红外权限；发布前对拷贝的 `MainActivity.java` 额外检查并删除了残留的一行红外管理器 import，类中不存在其任何调用、按钮或测试分支。此处的「手电筒」指相机 LED 补光灯（`CameraManager.setTorchMode`），与红外无关。应用也不申请录音权限。

## 功能与实现（与源码对应）

- **实时预览 30fps**：`Camera2` 的 `TEMPLATE_PREVIEW` 重复请求输出到 `SurfaceView`，并设置 `CONTROL_AE_TARGET_FPS_RANGE = Range(30, 30)`；每次 `onCaptureCompleted` 累加帧计数，界面每秒刷新一次实测预览 fps、当前分辨率与已拍张数。状态栏还会给出 `live_fps_...` 的 contentDescription 供自动化读取。
- **JPEG 快门，仅内存校验不落盘**：拍照用 `TEMPLATE_STILL_CAPTURE`，目标是与预览同尺寸的 `ImageReader`（`ImageFormat.JPEG`，maxImages 4），`JPEG_QUALITY=92`、`JPEG_ORIENTATION=0`、`FLASH_MODE_OFF`，同一时刻只允许一张在途（`jpegInFlight`）。回调中从 `Image` 取出字节，定位 SOI(`FFD8`) 与 EOI(`FFD9`) 裁出合法 JPEG，用 `BitmapFactory.decodeByteArray(..., inJustDecodeBounds=true)` 在内存中校验可解码并取得宽高；日志为 `SHUTTER_JPEG_OK n=... bytes=... valid=... dims=...x... savedToDisk=0`。**全程不写文件、不申请存储权限**，界面只显示张数/尺寸/大小。
- **手电筒互斥开关**：`toggleTorchFromUi()` 开灯时先置 `torchPausedPreview=true` 并 `closeCamera()` 释放相机，延迟 600 ms 后调用 `CameraManager.setTorchMode("0", true)`；再按一次先 `setTorchMode("0", false)`，若预览处于活动状态则重新开相机恢复取景。切换分辨率时也会先关手电筒。这样规避了该平台相机预览与闪光灯模式并存时的冲突。
- **振动**：`buzzFromUi()` 通过 `VibratorManager.getDefaultVibrator()` 调用 `vibrate(VibrationEffect.createOneShot(35, DEFAULT_AMPLITUDE))`，实际走本仓库的 FF-memless 振动 HAL，日志 `VIB_OK has=... ms=35`。
- **切换分辨率**：`toggleResolutionFromUi()` 在默认 `1280×960` 与最大原生尺寸 `2096×1560` 之间切换。启动时 `computeSizes()` 从相机 JPEG 输出尺寸中选择：存在 1280×960 则用 1280×960，否则用最大原生尺寸。切换时关闭当前相机会话与手电筒、更新 `SurfaceView` 固定尺寸与布局，400 ms 后重新开相机；日志 `RES_SWITCH_TO WxH`。
- **定位测试模式 `--ez gnss_test true`**：设置 `specialTestMode=true`，不启动相机，改为检查 `ACCESS_FINE_LOCATION` 已授权后向 `LocationManager` 请求 `"gps"` 提供者更新（1000 ms、0 m 距离），并注册 `GnssStatus.Callback`。`onLocationChanged` 日志 `GNSS_FIX_CB count=... provider=... acc=... age_ms=...`；卫星状态日志 `GNSS_SV_STATUS_CB count=... inview=... used=... max_cn0=...`、`GNSS_ON_FIRST_FIX_TTFF_MS=...`；每 3 秒心跳 `GNSS_HEARTBEAT ...`。界面 contentDescription 依次呈现 `gnss_waiting_first_fix`、`gnss_fix_count_...`、`gnss_sv_cb_...` 等，便于检测 HAL 是否真正把定位与星况上报到框架。

源码还保留了同类的自动化测试入口（非本次主验证项）：`--ei vib_test <ms>`（直接触发一次振动并回报 `vib_ok_...`）、`--ei torch_test 0|1`（直接开关手电筒）。使用 ADB 启动示例：

```bash
adb shell am start -n com.dandelion.liveview/.MainActivity --ez gnss_test true
```

## 构建（不附带 APK / 密钥）

`build_apk.sh` 已把硬编码路径参数化：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AOSP_ROOT` | `/home/builder/aosp` | AOSP 13 源码树，需含 `prebuilts/sdk`、`prebuilts/jdk/jdk11/linux-x86`、`prebuilts/r8/r8.jar`、`build/target/product/security/` |
| `AOSP_OUT` | `$AOSP_ROOT/out` | 仅用于找不到 SDK 自带 `apksigner.jar` 时回退查找 `host/linux-x86/framework/apksigner.jar` |
| `AOSP_JDK` | `$AOSP_ROOT/prebuilts/jdk/jdk11/linux-x86` | 构建用 JDK 11 |
| `LV_BUILD_DIR` | `/tmp/lvapk_build` | 临时编译目录（每次重建会清空） |
| `OUT_APK` | `$HERE/build/liveview.apk` | 签名后的 APK 输出路径 |
| `APK_SIGN_KEY` / `APK_SIGN_CERT` | `$AOSP_ROOT/build/target/product/security/platform.pk8` / `platform.x509.pem` | 仅引用操作者本地 AOSP 测试密钥；本仓库**不包含**任何 `.pk8`/`.pem` |

```bash
AOSP_ROOT=/path/to/aosp13 ./build_apk.sh
# 依次输出 AAPT_OK → JAVAC_OK → D8_OK → DEX_ADDED ... → APKJAR=... → 证书摘要 → APK_BUILT <bytes>
```

脚本只引用 AOSP 源码树里的平台测试密钥路径给 `apksigner` 做本地验证签名，密钥文件本身不复制、不提交；正式分发请换成自己的签名密钥。生成的 APK 位于 `build/`，属于编译产物，不应提交到公开仓库。
