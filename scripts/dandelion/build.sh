#!/bin/bash
# Build dandelion 7.3.8 kernel Image, modules and canonical DTB in WSL.
# Usage (in WSL):
#   KBUILD_BUILD_VERSION=216 scripts/dandelion/build.sh [OUT_DIR]
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${1:-/root/src/dandelion-repo-out}"
JOBS="${JOBS:-$(nproc)}"
VER="${KBUILD_BUILD_VERSION:-216}"

mkdir -p "$OUT"
if [ ! -f "$OUT/.config" ]; then
    cp "$REPO/configs/dandelion-7.3.8.config" "$OUT/.config"
fi

# Keep embedded FDT identical to canonical DTS before compiling
python3 "$REPO/scripts/dandelion/sync_fdt.py"
python3 "$REPO/scripts/dandelion/sync_fdt.py" --check

make -C "$REPO" O="$OUT" ARCH=arm64 LLVM=1 KBUILD_BUILD_VERSION="$VER" olddefconfig
make -C "$REPO" O="$OUT" ARCH=arm64 LLVM=1 KBUILD_BUILD_VERSION="$VER" -j"$JOBS" \
    Image modules mt6765-redmi-dandelion.dtb

# GPU DDK module ABI invariants (must match lockdep DDK pvrsrvkm.ko / pvr7_compat.ko)
rel="$(cat "$OUT/include/config/kernel.release")"
echo "kernel.release=$rel"
[ "$rel" = "7.3.8-userxd+" ] || { echo "unexpected kernel.release=$rel"; exit 1; }
for sym in CONFIG_LOCKDEP=y CONFIG_PROVE_LOCKING=y CONFIG_PREEMPTION=y CONFIG_SMP=y CONFIG_MODULE_UNLOAD=y; do
    grep -q "^${sym}\$" "$OUT/.config" || { echo "ABI config missing: $sym"; exit 1; }
done
grep -q '^# CONFIG_MODVERSIONS is not set$' "$OUT/.config" || { echo "CONFIG_MODVERSIONS must stay off"; exit 1; }

# Verify embedded DTB is byte-exact inside uncompressed kernel Image
DTB_FILE="$OUT/arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dtb"
python3 - "$OUT/arch/arm64/kernel/Image" "$DTB_FILE" <<'PY'
import hashlib, sys
img = open(sys.argv[1], 'rb').read()
dtb = open(sys.argv[2], 'rb').read()
assert img[56:60] == b'ARMd', 'not an arm64 Image'
assert dtb in img, 'canonical DTB not embedded in Image!'
print(f"IMAGE_DTB_OK image_bytes={len(img)} dtb_bytes={len(dtb)} dtb_sha256={hashlib.sha256(dtb).hexdigest()}")
PY
