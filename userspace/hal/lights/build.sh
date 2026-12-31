#!/bin/bash
# Standalone cross-build of zz930_lights.cpp against an AOSP 13 (VNDK 33) build tree.
# Usage: AOSP_ROOT=/path/to/aosp13 [AOSP_OUT=...] ./build.sh
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
AOSP_ROOT=${AOSP_ROOT:-$HOME/aosp}
AOSP_OUT=${AOSP_OUT:-$AOSP_ROOT/out}
PRODUCT_OUT=${PRODUCT_OUT:-$AOSP_OUT/target/product/generic_arm64}
SYS64=$PRODUCT_OUT/system/lib64
GENI=$AOSP_OUT/soong/.intermediates
CLANG_DIR=${CLANG_DIR:-$AOSP_ROOT/prebuilts/clang/host/linux-x86/clang-r450784d}
CC=$CLANG_DIR/bin/clang++
CLANG_RT=${CLANG_RT:-$CLANG_DIR/lib64/clang/14.0.6/lib/linux/libclang_rt.builtins-aarch64-android.a}
NDK_LIB=${NDK_LIB:-${ANDROID_NDK_HOME:-/opt/android-ndk-r29}/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33}
OUT_DIR=${OUT_DIR:-$HERE/build}

LBNDK=$GENI/frameworks/native/libs/binder/ndk/libbinder_ndk/android_vendor.33_arm64_armv8-a_shared/libbinder_ndk.so
LSO=$GENI/hardware/interfaces/light/aidl/android.hardware.light-V2-ndk/android_vendor.33_arm64_armv8-a_shared/android.hardware.light-V2-ndk.so
LGEN=$GENI/hardware/interfaces/light/aidl/android.hardware.light-V2-ndk-source/gen/include
LIBCINC=$GENI/bionic/libc/libc/android_vendor.33_arm64_armv8-a_shared/gen/include

for f in "$CC" "$CLANG_RT" "$SYS64/libc++.so" "$SYS64/liblog.so" "$LBNDK" "$LSO" \
         "$LGEN/aidl/android/hardware/light/BnLights.h" "$LIBCINC" \
         "$NDK_LIB/crtbegin_dynamic.o" "$NDK_LIB/crtend_android.o" \
         "$NDK_LIB/libc.so" "$NDK_LIB/libm.so" "$NDK_LIB/libdl.so"; do
  if [ ! -e "$f" ]; then
    echo "missing build input: $f" >&2
    echo "set AOSP_ROOT / AOSP_OUT / PRODUCT_OUT / CLANG_DIR / CLANG_RT / ANDROID_NDK_HOME / NDK_LIB" >&2
    exit 1
  fi
done

mkdir -p "$OUT_DIR"
OBJ=$OUT_DIR/zz930-lights-service.o
BIN=$OUT_DIR/zz930-lights-service

echo "=== Compiling zz930_lights.cpp ==="
"$CC" \
  --target=aarch64-linux-android33 -fuse-ld=lld -fPIE -fPIC -std=gnu++17 -O2 -fno-rtti -fexceptions \
  -D__ANDROID_VENDOR__ -DANDROID -D_GNU_SOURCE -D_FORTIFY_SOURCE=2 \
  -nostdlibinc -nostdinc++ \
  -Wno-error -Wall \
  -isystem "$AOSP_ROOT/external/libcxx/include" \
  -isystem "$AOSP_ROOT/external/libcxxabi/include" \
  -isystem "$LIBCINC" \
  -isystem "$AOSP_ROOT/bionic/libc/kernel/uapi/asm-arm64" \
  -isystem "$AOSP_ROOT/bionic/libc/kernel/uapi" \
  -isystem "$AOSP_ROOT/bionic/libc/kernel/android/scsi" \
  -isystem "$AOSP_ROOT/bionic/libc/kernel/android/uapi" \
  -isystem "$AOSP_ROOT/frameworks/native/libs/binder/ndk/include" \
  -isystem "$AOSP_ROOT/frameworks/native/libs/binder/ndk/include_ndk" \
  -isystem "$AOSP_ROOT/frameworks/native/libs/binder/ndk/include_cpp" \
  -isystem "$AOSP_ROOT/frameworks/native/libs/binder/ndk/include_platform" \
  -isystem "$AOSP_ROOT/frameworks/native/libs/binder/include" \
  -isystem "$AOSP_ROOT/system/libbase/include" \
  -isystem "$AOSP_ROOT/system/logging/liblog/include" \
  -I"$LGEN" \
  -c "$HERE/zz930_lights.cpp" -o "$OBJ"
test -f "$OBJ"

echo "=== Linking $BIN ==="
"$CC" --target=aarch64-linux-android33 -fuse-ld=lld -nostdlib -pie \
  -Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections \
  "$NDK_LIB/crtbegin_dynamic.o" "$OBJ" \
  "$LSO" "$LBNDK" "$SYS64/libc++.so" "$SYS64/liblog.so" \
  "$NDK_LIB/libc.so" "$NDK_LIB/libm.so" "$NDK_LIB/libdl.so" "$CLANG_RT" \
  "$NDK_LIB/crtend_android.o" -o "$BIN"
test -f "$BIN"

echo "=== DT_NEEDED ==="
"$CLANG_DIR/bin/llvm-readelf" -d "$BIN" | grep -E "NEEDED|SONAME"
sha256sum "$BIN"
echo BUILD_LIGHTS_OK
