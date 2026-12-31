# Dandelion AIDL Light HAL（`android.hardware.light`）

红米 9A（dandelion，联发科 MT6765）在 Linux 7.3.8 + Redroid 13（Android 13 用户空间）上的背光/灯 AIDL HAL。
该实现已在真机上验证通过：系统可经 AIDL 接口发现 `ILights/default` 并实际调节 LCD 背光。

## 文件

| 文件 | 用途 |
| --- | --- |
| `zz930_lights.cpp` | HAL 实现：`BnLights` 子类 `DandelionLights`，注册 `android.hardware.light.ILights/default` |
| `zz930-lights.rc` | init 服务定义 `vendor.light-dandelion`，运行 `/vendor/bin/zz930-lights-service` |
| `zz930-light.xml` | VINTF manifest 片段，声明 `android.hardware.light` AIDL version 2 `ILights/default` |
| `build.sh` | 独立交叉编译脚本（不依赖整树 `mm`/Soong），产物为 `zz930-lights-service` |

本目录只有源码、配置和构建脚本，不包含编译产物或二进制（服务可执行文件由 `build.sh` 在本机生成）。

## 实现要点

- 继承 AIDL 生成的 `aidl::android::hardware::light::BnLights`，注册实例名 `android.hardware.light.ILights/default`。
- `getLights()` 只上报一个灯：`id = 0`、`ordinal = 1`、`type = BACKLIGHT`。没有通知灯、键盘灯，也不包含任何红外遥控功能。
- `setLightState(id, state)`：
  - 仅接受 `id == 0`，其它 id 返回 `EX_UNSUPPORTED_OPERATION`。
  - 把 ARGB 颜色按 `(77*R + 150*G + 29*B) >> 8` 折算为 0..255 的亮度，再线性映射到背光 `max_brightness`（从 sysfs 读取，失败时回退 2047）：`out = (bri255 * maxb + 127) / 255`。
  - 向 `/sys/class/backlight/14014000.dsi.0/brightness` 写入十进制亮度值加换行；对 `/sys/class/backlight/14014000.dsi.0/max_brightness` 只读。
  - 打开节点失败或写入字节数不符时记录日志并返回 `STATUS_UNKNOWN_ERROR`；成功返回 OK 并打印 `bri255` 与 sysfs 值。
- `main()` 设置 binder 线程池上限 4，启动线程池，注册服务后 `joinThreadPool()`。
- init 以 root 运行，因为写 `brightness` 节点需要 root 权限。

## 许可

`zz930_lights.cpp` 是基于 AOSP `android.hardware.light` AIDL 接口（`BnLights`）编写的衍生实现，按 AOSP 接口定义的 **Apache-2.0** 许可发布/衍生。源码中不包含、不复制任何 AOSP 头文件或二进制，编译时由 AOSP 13 构建树提供生成的 `BnLights.h`。

## 依赖

- AOSP 13 源码与构建产物（VNDK 33 / `android_vendor.33`）。
- AIDL NDK 库 `android.hardware.light-V2-ndk.so`（`android_vendor.33_arm64_armv8-a_shared`）及生成的 `aidl/android/hardware/light/BnLights.h`。
- `libbinder_ndk.so`、`libc++.so`、`liblog.so`，AOSP 预编译 Clang（r450784d）与对应的 NDK sysroot 链接对象。

## 构建

`build.sh` 中所有外部路径均可通过环境变量覆盖，不再硬编码某台机器的绝对路径：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AOSP_ROOT` | `$HOME/aosp` | AOSP 13 源码树根目录（`AOSP_ROOT=/path/to/aosp13 ./build.sh`） |
| `AOSP_OUT` | `$AOSP_ROOT/out` | Soong 产物输出根目录（可用独立 out，如 `/home/builder/aosp-out/aosp`） |
| `PRODUCT_OUT` | `$AOSP_OUT/target/product/generic_arm64` | 目标产品输出目录，提供 `system/lib64` |
| `CLANG_DIR` | `$AOSP_ROOT/prebuilts/clang/host/linux-x86/clang-r450784d` | AOSP 预编译 clang 目录 |
| `CLANG_RT` | `$CLANG_DIR/lib64/clang/14.0.6/lib/linux/libclang_rt.builtins-aarch64-android.a` | 编译器内建运行时 |
| `ANDROID_NDK_HOME` / `NDK_LIB` | `/opt/android-ndk-r29` / `$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33` | 只使用 NDK 的 crt 对象与 `libc/libm/libdl`；在 WSL 下可指向解压在 Windows 盘的 NDK |
| `OUT_DIR` | `$HERE/build` | 本脚本的产物目录 |

用法示例：

```bash
AOSP_ROOT=/path/to/aosp13 AOSP_OUT=/path/to/aosp-out/aosp ./build.sh
# 成功时末尾输出 BUILD_LIGHTS_OK，并用 llvm-readelf 打印 DT_NEEDED、sha256sum 输出产物摘要
```

## 部署（参考）

1. 把 `build.sh` 生成的 `zz930-lights-service` 放到设备 `/vendor/bin/zz930-lights-service`（root:root，0755）。二进制不随本仓库分发。
2. 把 `zz930-lights.rc` 安装为 `/vendor/etc/init/zz930-lights.rc`。
3. 把 `zz930-light.xml` 并入 vendor VINTF manifest（如 `/vendor/etc/vintf/manifest/zz930-light.xml`）。
4. 重启后 `getprop | grep light` 或 `lshal`/`service list` 应能看到 `android.hardware.light.ILights/default`；调亮度时内核日志可见 `zz930-lights setLightState id=0 bri255=... -> sysfs=...`。
