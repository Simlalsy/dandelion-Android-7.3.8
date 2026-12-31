#!/bin/bash
# Build current upstream libyuv (version 2000; has NV12Scale/UVScale/scale_uv.h) as static arm64 Android lib.
set -uo pipefail
W="${DAND_WORK:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
mkdir -p "$W" && W=$(cd "$W" && pwd)
L=$W/third_party/libyuv-src
A="${AOSP_ROOT:-/home/builder/aosp}"
OUT="${AOSP_OUT:-/home/builder/aosp-out/aosp}"
GENI="$OUT/soong/.intermediates"
TOOL=$A/prebuilts/clang/host/linux-x86/clang-r450784d
CC=$TOOL/bin/clang++
OBJ=$W/out/obj/yuv
LIB=$W/out/lib
LOG=$W/out/log
mkdir -p "$OBJ" "$LIB" "$LOG"
FLAGS=(--target=aarch64-linux-android33 -fPIC -std=gnu++17 -O2 -g0 -fexceptions -fno-rtti -fstack-protector-strong
  -DLIBYUV_UNLIMITED_DATA -DLIBYUV_DISABLE_SVE -DLIBYUV_DISABLE_SVE2 -DLIBYUV_DISABLE_SME -D__ANDROID_VENDOR__ -DANDROID -nostdlibinc -nostdinc++
  -I"$L/include" -I"$L"
  -isystem "$A/external/libcxx/include" -isystem "$A/external/libcxxabi/include"
  -isystem "$GENI/bionic/libc/libc/android_vendor.33_arm64_armv8-a_shared/gen/include"
  -isystem "$A/bionic/libc/kernel/uapi/asm-arm64" -isystem "$A/bionic/libc/kernel/uapi"
  -isystem "$A/bionic/libc/kernel/android/uapi" -isystem "$A/bionic/libc/kernel/android/scsi")
matching=0; flat=0; pids=(); objs=()
for f in "$L"/source/*.cc; do
  b=$(basename "$f")
  case "$b" in *_test.cc) continue;; esac
  o=$OBJ/${b%.cc}.o
  objs+=("$o")
  ( if [ ! -f "$o" ] || [ "$f" -nt "$o" ]; then
      if "$CC" "${FLAGS[@]}" -w -c "$f" -o "$o" > "$LOG/yuv_$b.log" 2>&1; then :; else echo "FAIL $b"; grep -m2 'error:' "$LOG/yuv_$b.log" | cut -c1-220; fi
    fi ) &
  pids+=($!)
  if [ ${#pids[@]} -ge 4 ]; then wait "${pids[0]}" || true; pids=("${pids[@]:1}"); fi
done
for p in "${pids[@]}"; do wait "$p" || true; done
good=(); for o in "${objs[@]}"; do [ -s "$o" ] && good+=("$o"); done
echo "compiled ${#good[@]} / ${#objs[@]} libyuv objects"
rm -f "$LIB/libyuv.a"
"$TOOL/bin/llvm-ar" rcs "$LIB/libyuv.a" "${good[@]}" && echo "built libyuv.a $(stat -c %s "$LIB/libyuv.a")"
"$TOOL/bin/llvm-nm" --defined-only "$LIB/libyuv.a" 2>/dev/null | grep -m 4 -E "NV12Scale|UVScale" || true
[ "${#good[@]}" -eq "${#objs[@]}" ] || { echo "libyuv object count mismatch: ${#good[@]}/${#objs[@]}"; exit 1; }
test -s "$LIB/libyuv.a"
