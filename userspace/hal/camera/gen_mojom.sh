#!/bin/bash
set -euo pipefail
W="${DAND_WORK:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
mkdir -p "$W" && W=$(cd "$W" && pwd)
SRC="${LIBCAMERA_SRC:-$W/libcamera-src}"
GEN="$W/gen"
export PYTHONPATH="$W/pylibs:${PYTHONPATH:-}"
cd "$SRC"
PY=python3
echo "[1] parse core.mojom"
$PY utils/codegen/ipc/parser.py --output-root "$GEN" --input-root "$SRC" --mojoms "$SRC/include/libcamera/ipa/core.mojom"
echo "[2] parse soft.mojom"
$PY utils/codegen/ipc/parser.py --output-root "$GEN" --input-root "$SRC" --module-root "$GEN" --mojoms "$SRC/include/libcamera/ipa/soft.mojom"
echo "[3] precompile templates"
$PY utils/codegen/ipc/generate.py -o "$GEN" precompile
ls -la "$GEN/libcamera_templates.zip" "$GEN/include/libcamera/ipa/"
GENARGS="generate -d $GEN -g libcamera --bytecode_path $GEN"
cd "$GEN"
echo "[4] core header"
$PY $SRC/utils/codegen/ipc/generate.py $GENARGS --libcamera_generate_core_header --libcamera_output_path="$GEN/include/libcamera/ipa/core_ipa_interface.h" "$GEN/include/libcamera/ipa/core.mojom-module"
echo "[5] core serializer"
$PY $SRC/utils/codegen/ipc/generate.py $GENARGS --libcamera_generate_core_serializer --libcamera_output_path="$GEN/include/libcamera/ipa/core_ipa_serializer.h" "$GEN/include/libcamera/ipa/core.mojom-module"
echo "[6] soft header"
$PY $SRC/utils/codegen/ipc/generate.py $GENARGS --libcamera_generate_header --libcamera_output_path="$GEN/include/libcamera/ipa/soft_ipa_interface.h" "$GEN/include/libcamera/ipa/soft.mojom-module"
echo "[7] soft serializer"
$PY $SRC/utils/codegen/ipc/generate.py $GENARGS --libcamera_generate_serializer --libcamera_output_path="$GEN/include/libcamera/ipa/soft_ipa_serializer.h" "$GEN/include/libcamera/ipa/soft.mojom-module"
echo "[8] soft proxy h"
$PY $SRC/utils/codegen/ipc/generate.py $GENARGS --libcamera_generate_proxy_h --libcamera_output_path="$GEN/include/libcamera/ipa/soft_ipa_proxy.h" "$GEN/include/libcamera/ipa/soft.mojom-module"
echo "[9] soft proxy cpp"
mkdir -p "$GEN/src/libcamera/proxy"
$PY $SRC/utils/codegen/ipc/generate.py $GENARGS --libcamera_generate_proxy_cpp --libcamera_output_path="$GEN/src/libcamera/proxy/soft_ipa_proxy.cpp" "$GEN/include/libcamera/ipa/soft.mojom-module"
echo "[done]"
wc -l "$GEN/include/libcamera/ipa/"*.h "$GEN/src/libcamera/proxy/"*.cpp
