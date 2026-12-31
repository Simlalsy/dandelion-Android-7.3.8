#!/bin/bash
# Run libcamera host-side code generators directly with Ubuntu python3 + bundled libs.
set -euo pipefail
W="${DAND_WORK:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
mkdir -p "$W" && W=$(cd "$W" && pwd)
SRC="${LIBCAMERA_SRC:-$W/libcamera-src}"
GEN="$W/gen"
PYTHONPATH_DIR="$W/pylibs"
cd "$SRC"
rm -rf "$GEN"
mkdir -p "$GEN/include/libcamera/ipa" "$GEN/src/libcamera/shaders" "$GEN/src/libcamera/software_isp" "$GEN/include/libcamera/internal"
export PYTHONPATH="$PYTHONPATH_DIR:${PYTHONPATH:-}"
PY=python3
echo "[1] version.h / version.cpp"
sed -e 's/@LIBCAMERA_VERSION_MAJOR@/0/' -e 's/@LIBCAMERA_VERSION_MINOR@/7/' -e 's/@LIBCAMERA_VERSION_PATCH@/2/' include/libcamera/version.h.in > "$GEN/include/libcamera/version.h"
sed -e 's/@VCS_TAG@/0.7.2+android/' src/libcamera/version.cpp.in > "$GEN/src/libcamera/version.cpp"
echo "[2] control ids"
$PY utils/codegen/gen-controls.py -o "$GEN/include/libcamera/control_ids.h" --mode controls -t include/libcamera/control_ids.h.in -r src/libcamera/control_ranges.yaml src/libcamera/control_ids_core.yaml src/libcamera/control_ids_debug.yaml src/libcamera/control_ids_draft.yaml
$PY utils/codegen/gen-controls.py -o "$GEN/src/libcamera/control_ids.cpp" --mode controls -t src/libcamera/control_ids.cpp.in -r src/libcamera/control_ranges.yaml src/libcamera/control_ids_core.yaml src/libcamera/control_ids_debug.yaml src/libcamera/control_ids_draft.yaml
echo "[3] property ids"
$PY utils/codegen/gen-controls.py -o "$GEN/include/libcamera/property_ids.h" --mode properties -t include/libcamera/control_ids.h.in -r src/libcamera/control_ranges.yaml src/libcamera/property_ids_core.yaml src/libcamera/property_ids_draft.yaml
$PY utils/codegen/gen-controls.py -o "$GEN/src/libcamera/property_ids.cpp" --mode properties -t src/libcamera/control_ids.cpp.in -r src/libcamera/control_ranges.yaml src/libcamera/property_ids_core.yaml src/libcamera/property_ids_draft.yaml
echo "[4] formats.h"
$PY utils/codegen/gen-formats.py -o "$GEN/include/libcamera/formats.h" src/libcamera/formats.yaml include/libcamera/formats.h.in include/linux/drm_fourcc.h
echo "[5] glsl shaders"
$PY utils/codegen/gen-shader-header.py -o "$GEN/src/libcamera/shaders/glsl_shaders.h" src/libcamera/shaders/bayer_1x_packed.frag src/libcamera/shaders/bayer_mtisp10.frag src/libcamera/shaders/bayer_unpacked.frag src/libcamera/shaders/bayer_unpacked.vert src/libcamera/shaders/identity.vert
touch "$GEN/src/libcamera/software_isp/glsl_shaders.stamp"
echo "[6] tracepoints"
$PY utils/codegen/gen-tp-header.py "$GEN/include" "$GEN/include/libcamera/internal/tracepoints.h" include/libcamera/internal/tracepoints.h.in include/libcamera/internal/tracepoints/buffer_enums.tp include/libcamera/internal/tracepoints/request_enums.tp include/libcamera/internal/tracepoints/pipeline.tp include/libcamera/internal/tracepoints/request.tp
echo "[7] ok; generated:"
find "$GEN" -type f | sed "s#$GEN/##" | sort
