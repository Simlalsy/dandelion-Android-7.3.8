#!/bin/bash
# Standalone module build of haret ic android_external_libcamera (v0.7.2+r1 softisp)
# using the AOSP 13 clang-r450784d toolchain and the AOSP 13 generic_arm64 out tree.
# Usage: build_libcamera.sh <stage>    stage = yaml|yuv|base|core|ipa|hal|all
set -uo pipefail
STAGE=${1:-all}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
W="${DAND_WORK:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
mkdir -p "$W" && W=$(cd "$W" && pwd)
SRC="${LIBCAMERA_SRC:-$W/libcamera-src}"
GEN="$W/gen"
A="${AOSP_ROOT:-/home/builder/aosp}"
OUT="${AOSP_OUT:-/home/builder/aosp-out/aosp}"
PROD=$OUT/target/product/generic_arm64
SYS64=$PROD/system/lib64
GENI=$OUT/soong/.intermediates
TOOL=$A/prebuilts/clang/host/linux-x86/clang-r450784d
CC=$TOOL/bin/clang++
CC_C=$TOOL/bin/clang
NDK="${NDK_SYSROOT:-/opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33}"
RT=$TOOL/lib64/clang/14.0.6/lib/linux/libclang_rt.builtins-aarch64-android.a
CXXFS=$GENI/external/libcxx/libc++fs/android_arm64_armv8-a_static/libc++fs.a
OBJ=$W/out/obj
LIB=$W/out/lib
LOG=$W/out/log
mkdir -p "$OBJ/yaml" "$OBJ/base" "$OBJ/core" "$OBJ/ipa" "$OBJ/hal" "$LIB" "$LOG"

SYSINCS=(
  -isystem "$A/external/libcxx/include"
  -isystem "$A/external/libcxxabi/include"
  -isystem "$GENI/bionic/libc/libc/android_vendor.33_arm64_armv8-a_shared/gen/include"
  -isystem "$A/bionic/libc/kernel/uapi/asm-arm64"
  -isystem "$A/bionic/libc/kernel/uapi"
  -isystem "$A/bionic/libc/kernel/android/scsi"
  -isystem "$A/bionic/libc/kernel/android/uapi"
  -isystem "$A/frameworks/native/opengl/include"
  -isystem "$W/third_party/libyaml-src/include"
)

COMMON=(
  --target=aarch64-linux-android33 -fuse-ld=lld -fPIC -fvisibility-inlines-hidden
  -std=gnu++17 -O1 -g0 -frtti -fexceptions -fstack-protector-strong
  -D__ANDROID_VENDOR__ -DANDROID -D_FORTIFY_SOURCE=2 -D_GNU_SOURCE
  -DHAVE_BACKTRACE=1 -DHAVE_CLOSE_RANGE=1 -DHAVE_FILE_SEALS=1 -DHAVE_LOCALE_T=1 -DHAVE_MEMFD_CREATE=1
  '-DIPA_CONFIG_DIR="/vendor/etc/libcamera/ipa"'
  '-DIPA_PROXY_DIR="/vendor/libexec/libcamera"'
  '-DLIBCAMERA_DATA_DIR="/vendor/etc/libcamera"'
  '-DLIBCAMERA_SYSCONF_DIR="/vendor/etc/libcamera"'
  '-DIPA_MODULE_DIR="/vendor/lib64/libcamera/ipa"'
  -Wall -Wextra -Wno-c99-designator -Wno-error -Wno-missing-field-initializers -Wno-unused-parameter -Wshadow
  -include "$W/compat/android13_compat.h"
  -nostdlibinc -nostdinc++
  -I"$SRC/include" -I"$SRC/include/libcamera" -I"$GEN/include" -I"$GEN/include/libcamera" -I"$GEN/include/libcamera/ipa"
  -I"$GEN/src/libcamera/software_isp" -I"$SRC/src/ipa" -I"$SRC/src/libcamera"
  "${SYSINCS[@]}"
)
BASEFLAGS=(-DLIBCAMERA_BASE_PRIVATE)

HALINCS=(
  -isystem "$A/system/media/camera/include"
  -isystem "$A/hardware/libhardware/include"
  -isystem "$A/system/core/libutils/include"
  -isystem "$A/system/core/libcutils/include"
  -isystem "$A/system/core/libcutils/include_outside_system"
  -isystem "$A/system/logging/liblog/include"
  -isystem "$A/frameworks/native/libs/ui/include"
  -isystem "$A/frameworks/native/libs/nativebase/include"
  -isystem "$A/frameworks/native/libs/nativewindow/include"
  -isystem "$A/frameworks/native/libs/math/include"
  -isystem "$A/frameworks/native/libs/arect/include"
  -isystem "$A/system/core/libsystem/include"
  -isystem "$A/external/libexif"
  -isystem "$A/external/libjpeg-turbo"
  -isystem "$W/third_party/libyuv-src/include"
  -isystem "$A/frameworks/native/libs/binder/ndk/include_cpp"
  -isystem "$A/frameworks/native/libs/binder/ndk/include_ndk"
  -isystem "$GENI/hardware/interfaces/graphics/common/aidl/android.hardware.graphics.common-V3-ndk-source/gen/include"
  -isystem "$GENI/hardware/interfaces/graphics/common/1.0/android.hardware.graphics.common@1.0_genc++_headers/gen"
  -isystem "$GENI/hardware/interfaces/graphics/common/1.1/android.hardware.graphics.common@1.1_genc++_headers/gen"
  -isystem "$GENI/hardware/interfaces/graphics/common/1.2/android.hardware.graphics.common@1.2_genc++_headers/gen"
  -isystem "$A/system/libhidl/base/include"
  -isystem "$A/system/libhidl/transport/include"
  -isystem "$A/system/libhidl/libhidlmemory/include"
  -isystem "$A/system/libhwbinder/include"
  -isystem "$A/system/libbase/include"
  -isystem "$A/system/libfmq/include"
  -isystem "$A/system/libfmq/base"
  -isystem "$GENI/system/libhidl/transport/android.hidl.base@1.0_genc++_headers/gen"
  -isystem "$GENI/system/libhidl/transport/android.hidl.base@1.1_genc++_headers/gen"
  -isystem "$GENI/hardware/interfaces/graphics/mapper/2.0/android.hardware.graphics.mapper@2.0_genc++_headers/gen"
  -isystem "$GENI/hardware/interfaces/graphics/mapper/3.0/android.hardware.graphics.mapper@3.0_genc++_headers/gen"
  -isystem "$GENI/hardware/interfaces/graphics/mapper/4.0/android.hardware.graphics.mapper@4.0_genc++_headers/gen"
  -isystem "$GENI/hardware/interfaces/common/aidl/android.hardware.common-V2-ndk-source/gen/include"
)

run_compile() {
  local src=$1 obj=$2; shift 2
  local flags=("$@")
  local name=$(basename "$obj" .o)
  if [ -f "$obj" ] && [ "$obj" -nt "$src" ]; then return 0; fi
  if "$CC" "${flags[@]}" -c "$src" -o "$obj" > "$LOG/$name.log" 2>&1; then
    echo "ok $name"
  else
    echo "FAIL $name"; grep -m 4 -E "error:|fatal error:" "$LOG/$name.log" | cut -c1-300; sed -n '1,8p' "$LOG/$name.log" | cut -c1-300; return 1
  fi
}

parallel_compile() {  # pairs: src|obj|flagsetname
  local pids=() fails=0 pair src obj set; local flags=()
  for pair in "$@"; do
    IFS='|' read -r src obj set <<< "$pair"
    case $set in
      base) flags=("${COMMON[@]}" "${BASEFLAGS[@]}");;
      core) flags=("${COMMON[@]}" "${BASEFLAGS[@]}" -DHAVE_DEBAYER_EGL=1 -isystem "$W/third_party/libyuv-src/include");;
      ipa)  flags=("${COMMON[@]}" "${BASEFLAGS[@]}" -I"$SRC/src/ipa/simple");;
      hal)  flags=("${COMMON[@]}" "${BASEFLAGS[@]}" -I"$SRC/src/android" "${HALINCS[@]}");;
      *) echo "bad set $set"; return 1;;
    esac
    ( run_compile "$src" "$obj" "${flags[@]}" ) &
    pids+=($!)
    if [ ${#pids[@]} -ge 4 ]; then
      wait "${pids[0]}" || fails=$((fails+1)); pids=("${pids[@]:1}")
    fi
  done
  for p in "${pids[@]}"; do wait "$p" || fails=$((fails+1)); done
  return $fails
}

o() { echo "$OBJ/$1/$(echo "$2" | sed 's#^.*/src/##; s#[/.]#_#g').o"; }

build_yaml() {
  echo "== libyaml static =="
  local L=$W/third_party/libyaml-src yobjs=() f oo
  for f in "$L"/src/*.c; do
    oo=$OBJ/yaml/$(basename "$f" .c).o
    yobjs+=("$oo")
    "$CC_C" --target=aarch64-linux-android33 -fuse-ld=lld -fPIC -std=gnu11 -O2 -w -nostdlibinc -DHAVE_CONFIG_H=1 \
      -I"$L/include" -I"$L/src" -I"$W/third_party/libyaml-config" "${SYSINCS[@]}" -c "$f" -o "$oo" > "$LOG/yaml_$(basename "$f").log" 2>&1 \
      || { echo "FAIL yaml $f"; sed -n '1,15p' "$LOG/yaml_$(basename "$f").log"; return 1; }
  done
  "$TOOL/bin/llvm-ar" rcs "$LIB/libyaml.a" "${yobjs[@]}" && echo "built libyaml.a" && "$TOOL/bin/llvm-nm" --defined-only "$LIB/libyaml.a" | grep -c ' T yaml_'
}

BASE_SRCS=(
  src/libcamera/base/backtrace.cpp src/libcamera/base/bound_method.cpp src/libcamera/base/class.cpp
  src/libcamera/base/event_dispatcher.cpp src/libcamera/base/event_dispatcher_poll.cpp src/libcamera/base/event_notifier.cpp
  src/libcamera/base/file.cpp src/libcamera/base/flags.cpp src/libcamera/base/log.cpp src/libcamera/base/memfd.cpp
  src/libcamera/base/message.cpp src/libcamera/base/mutex.cpp src/libcamera/base/object.cpp src/libcamera/base/semaphore.cpp
  src/libcamera/base/shared_fd.cpp src/libcamera/base/signal.cpp src/libcamera/base/thread.cpp src/libcamera/base/timer.cpp
  src/libcamera/base/unique_fd.cpp src/libcamera/base/utils.cpp
)

build_base() {
  echo "== libcamera-base =="
  local pairs=() f flags=("${COMMON[@]}" "${BASEFLAGS[@]}")
  local objs=()
  for f in "${BASE_SRCS[@]}"; do
    pairs+=("$SRC/$f|$(o base "$f")|base"); objs+=("$(o base "$f")")
  done
  parallel_compile "${pairs[@]}" || { echo "base compile failures"; return 1; }
  "$CC" --target=aarch64-linux-android33 -fuse-ld=lld -nostdlib -shared -Wl,-soname,libcamera-base.so \
    -Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1,--as-needed \
    "$NDK/crtbegin_so.o" "${objs[@]}" "$RT" \
    "$SYS64/libc++.so" "$NDK/libc.so" "$NDK/libm.so" "$NDK/libdl.so" "$SYS64/liblog.so" \
    "$NDK/crtend_so.o" -o "$LIB/libcamera-base.so" > "$LOG/link_base.log" 2>&1 \
    || { echo "LINK FAIL base"; sed -n '1,20p' "$LOG/link_base.log" | cut -c1-300; return 1; }
  echo "linked libcamera-base.so $(stat -c %s "$LIB/libcamera-base.so")"
}

CORE_SRCS=(
  src/libcamera/bayer_format.cpp src/libcamera/byte_stream_buffer.cpp src/libcamera/camera.cpp src/libcamera/camera_controls.cpp
  src/libcamera/camera_lens.cpp src/libcamera/camera_manager.cpp src/libcamera/clock_recovery.cpp src/libcamera/color_space.cpp
  src/libcamera/control_serializer.cpp src/libcamera/control_validator.cpp src/libcamera/controls.cpp src/libcamera/converter.cpp
  src/libcamera/converter/converter_dw100.cpp src/libcamera/converter/converter_dw100_vertexmap.cpp src/libcamera/converter/converter_v4l2_m2m.cpp
  src/libcamera/debug_controls.cpp src/libcamera/delayed_controls.cpp src/libcamera/device_enumerator.cpp
  src/libcamera/device_enumerator_sysfs.cpp src/libcamera/dma_buf_allocator.cpp src/libcamera/egl.cpp src/libcamera/fence.cpp
  src/libcamera/formats.cpp src/libcamera/framebuffer.cpp src/libcamera/framebuffer_allocator.cpp src/libcamera/geometry.cpp
  src/libcamera/global_configuration.cpp src/libcamera/ipa_controls.cpp src/libcamera/ipa_data_serializer.cpp src/libcamera/ipa_interface.cpp
  src/libcamera/ipa_manager.cpp src/libcamera/ipa_module.cpp src/libcamera/ipa_proxy.cpp src/libcamera/ipc_pipe.cpp
  src/libcamera/ipc_pipe_unixsocket.cpp src/libcamera/ipc_unixsocket.cpp src/libcamera/mapped_framebuffer.cpp src/libcamera/matrix.cpp
  src/libcamera/media_device.cpp src/libcamera/media_object.cpp src/libcamera/media_pipeline.cpp src/libcamera/orientation.cpp
  src/libcamera/pipeline/simple/simple.cpp src/libcamera/pipeline_handler.cpp src/libcamera/pixel_format.cpp src/libcamera/process.cpp
  src/libcamera/pub_key.cpp src/libcamera/request.cpp src/libcamera/sensor/camera_sensor.cpp src/libcamera/sensor/camera_sensor_legacy.cpp
  src/libcamera/sensor/camera_sensor_properties.cpp src/libcamera/sensor/camera_sensor_raw.cpp src/libcamera/shared_mem_object.cpp
  src/libcamera/software_isp/benchmark.cpp src/libcamera/software_isp/debayer.cpp src/libcamera/software_isp/debayer_cpu.cpp
  src/libcamera/software_isp/burst.cpp src/libcamera/software_isp/debayer_egl.cpp src/libcamera/software_isp/software_isp.cpp
  src/libcamera/software_isp/swstats_cpu.cpp src/libcamera/source_paths.cpp src/libcamera/stream.cpp src/libcamera/sysfs.cpp
  src/libcamera/transform.cpp src/libcamera/v4l2_device.cpp src/libcamera/v4l2_pixelformat.cpp src/libcamera/v4l2_request.cpp
  src/libcamera/v4l2_subdevice.cpp src/libcamera/v4l2_videodevice.cpp src/libcamera/value_node.cpp src/libcamera/vector.cpp
  src/libcamera/yaml_parser.cpp
)
GEN_CORE=(
  "$GEN/src/libcamera/control_ids.cpp" "$GEN/src/libcamera/property_ids.cpp"
  "$GEN/src/libcamera/proxy/soft_ipa_proxy.cpp" "$GEN/src/libcamera/version.cpp"
)

build_core() {
  echo "== libcamera =="
  local pairs=() f objs=()
  for f in "${CORE_SRCS[@]}"; do
    pairs+=("$SRC/$f|$(o core "$f")|core"); objs+=("$(o core "$f")")
  done
  for f in "${GEN_CORE[@]}"; do
    pairs+=("$f|$(o core "$f")|core"); objs+=("$(o core "$f")")
  done
  parallel_compile "${pairs[@]}" || { echo "core compile failures"; return 1; }
  "$CC" --target=aarch64-linux-android33 -fuse-ld=lld -nostdlib -shared -Wl,-soname,libcamera.so \
    -Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1,--as-needed \
    "$NDK/crtbegin_so.o" "${objs[@]}" "$LIB/libyaml.a" "$LIB/libyuv.a" "$CXXFS" "$RT" \
    "$LIB/libcamera-base.so" "$SYS64/libEGL.so" "$SYS64/libGLESv2.so" "$SYS64/liblog.so" \
    "$SYS64/libc++.so" "$NDK/libc.so" "$NDK/libm.so" "$NDK/libdl.so" \
    "$NDK/crtend_so.o" -o "$LIB/libcamera.so" > "$LOG/link_core.log" 2>&1 \
    || { echo "LINK FAIL core"; sed -n '1,25p' "$LOG/link_core.log" | cut -c1-300; return 1; }
  echo "linked libcamera.so $(stat -c %s "$LIB/libcamera.so")"
}

IPA_SRCS=(
  src/ipa/libipa/agc_mean_luminance.cpp src/ipa/libipa/algorithm.cpp src/ipa/libipa/awb.cpp src/ipa/libipa/awb_bayes.cpp
  src/ipa/libipa/awb_grey.cpp src/ipa/libipa/camera_sensor_helper.cpp src/ipa/libipa/colours.cpp src/ipa/libipa/exposure_mode_helper.cpp
  src/ipa/libipa/fc_queue.cpp src/ipa/libipa/fixedpoint.cpp src/ipa/libipa/histogram.cpp src/ipa/libipa/interpolator.cpp
  src/ipa/libipa/lsc_polynomial.cpp src/ipa/libipa/lux.cpp src/ipa/libipa/module.cpp src/ipa/libipa/pwl.cpp
  src/ipa/libipa/quantized.cpp src/ipa/libipa/v4l2_params.cpp
  src/ipa/simple/algorithms/adjust.cpp src/ipa/simple/algorithms/af.cpp src/ipa/simple/algorithms/agc.cpp src/ipa/simple/algorithms/awb.cpp
  src/ipa/simple/algorithms/blc.cpp src/ipa/simple/algorithms/ccm.cpp src/ipa/simple/algorithms/flare.cpp
  src/ipa/simple/algorithms/lsc.cpp src/ipa/simple/ipa_context.cpp src/ipa/simple/soft_simple.cpp
)

build_ipa() {
  echo "== ipa_soft_simple =="
  local pairs=() f objs=()
  for f in "${IPA_SRCS[@]}"; do
    pairs+=("$SRC/$f|$(o ipa "$f")|ipa"); objs+=("$(o ipa "$f")")
  done
  parallel_compile "${pairs[@]}" || { echo "ipa compile failures"; return 1; }
  "$CC" --target=aarch64-linux-android33 -fuse-ld=lld -nostdlib -shared -Wl,-soname,ipa_soft_simple.so \
    -Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1,--as-needed \
    "$NDK/crtbegin_so.o" "${objs[@]}" "$CXXFS" "$RT" \
    "$LIB/libcamera.so" "$LIB/libcamera-base.so" "$SYS64/liblog.so" \
    "$SYS64/libc++.so" "$NDK/libc.so" "$NDK/libm.so" "$NDK/libdl.so" \
    "$NDK/crtend_so.o" -o "$LIB/ipa_soft_simple.so" > "$LOG/link_ipa.log" 2>&1 \
    || { echo "LINK FAIL ipa"; sed -n '1,25p' "$LOG/link_ipa.log" | cut -c1-300; return 1; }
  echo "linked ipa_soft_simple.so $(stat -c %s "$LIB/ipa_soft_simple.so")"
}

HAL_SRCS=(
  src/android/camera3_hal.cpp src/android/camera_capabilities.cpp src/android/camera_device.cpp src/android/camera_hal_config.cpp
  src/android/camera_hal_manager.cpp src/android/camera_metadata.cpp src/android/camera_ops.cpp src/android/camera_request.cpp
  src/android/camera_stream.cpp src/android/hal_framebuffer.cpp src/android/jpeg/chroma_denoise.cpp src/android/jpeg/encoder_libjpeg.cpp
  src/android/jpeg/luma_sharpen.cpp src/android/jpeg/exif.cpp src/android/jpeg/post_processor_jpeg.cpp src/android/jpeg/thumbnailer.cpp
  src/android/mm/android_camera_buffer.cpp src/android/mm/dmabuf_frame_buffer_allocator.cpp src/android/yuv/post_processor_yuv.cpp
)

build_hal() {
  echo "== camera.libcamera =="
  local pairs=() f objs=()
  for f in "${HAL_SRCS[@]}"; do
    pairs+=("$SRC/$f|$(o hal "$f")|hal"); objs+=("$(o hal "$f")")
  done
  parallel_compile "${pairs[@]}" || { echo "hal compile failures"; return 1; }
  local YUV=$LIB/libyuv.a
  "$CC" --target=aarch64-linux-android33 -fuse-ld=lld -nostdlib -shared -Wl,-soname,camera.libcamera.so \
    -Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1,--as-needed \
    "$NDK/crtbegin_so.o" "${objs[@]}" "$LIB/libyaml.a" "$YUV" "$CXXFS" "$RT" \
    "$LIB/libcamera.so" "$LIB/libcamera-base.so" "$SYS64/libcamera_metadata.so" "$SYS64/libcutils.so" "$SYS64/libexif.so" \
    "$SYS64/libhardware.so" "$SYS64/libjpeg.so" "$SYS64/liblog.so" "$SYS64/libui.so" "$SYS64/libutils.so" \
    "$SYS64/libc++.so" "$NDK/libc.so" "$NDK/libm.so" "$NDK/libdl.so" \
    "$NDK/crtend_so.o" -o "$LIB/camera.libcamera.so" > "$LOG/link_hal.log" 2>&1 \
    || { echo "LINK FAIL hal"; sed -n '1,30p' "$LOG/link_hal.log" | cut -c1-320; return 1; }
  echo "linked camera.libcamera.so $(stat -c %s "$LIB/camera.libcamera.so")"
}

case "$STAGE" in
  yaml) build_yaml;;
  yuv) bash "$HERE/build_yuv.sh";;
  base) build_base;;
  core) build_core;;
  ipa) build_ipa;;
  hal) build_hal;;
  all) build_yaml && bash "$HERE/build_yuv.sh" && build_base && build_core && build_ipa && build_hal;;
  *) echo "unknown stage $STAGE"; exit 2;;
esac
rc=$?
echo "STAGE=$STAGE rc=$rc"
exit $rc
