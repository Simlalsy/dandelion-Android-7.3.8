#!/usr/bin/env bash
# Build gc5035.c as an out-of-tree module matching kernel 7.3.8-userxd+ #930 (without touching kernel .config ABI).
# Default source is drivers/media/i2c/gc5035.c from this repo (or DAND_GC5035_C override).
# Required/optional env:
#   DAND_KERNEL_SRC  kernel source tree (default: repo root three levels above this script)
#   DAND_KERNEL_OUT  kernel build output dir O containing .config and vmlinux.symvers (default: $DAND_KERNEL_SRC/out)
#   DAND_KBUILD_VERSION  KBUILD_BUILD_VERSION (default: 930)
#   DAND_GC5035_OUT_KO   final .ko destination (default: <this dir>/gc5035.ko; *.ko is gitignored)
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
KSRC="${DAND_KERNEL_SRC:-$(cd "$HERE/../../.." && pwd)}"
KOUT="${DAND_KERNEL_OUT:-$KSRC/out}"
KVER="${DAND_KBUILD_VERSION:-930}"
SRC_C="${DAND_GC5035_C:-$KSRC/drivers/media/i2c/gc5035.c}"
OUT_KO="${DAND_GC5035_OUT_KO:-$HERE/gc5035.ko}"
WORK="${DAND_GC5035_WORK:-$(mktemp -d /tmp/dandelion_gc5035_kbuild_XXXXXX)}"
Y="$WORK/o"
M="$WORK/m"

[ -f "$KSRC/Makefile" ] || { echo "Invalid DAND_KERNEL_SRC: $KSRC" >&2; exit 1; }
[ -f "$KOUT/.config" ] || { echo "Missing $KOUT/.config" >&2; exit 1; }
[ -f "$KOUT/vmlinux.symvers" ] || { echo "Missing $KOUT/vmlinux.symvers (build kernel Image first)" >&2; exit 1; }
[ -f "$SRC_C" ] || { echo "Missing gc5035.c: $SRC_C" >&2; exit 1; }

mkdir -p "$Y" "$M"
cp "$SRC_C" "$M/gc5035.c"
printf 'obj-m += gc5035.o\n' > "$M/Makefile"
cp "$KOUT/.config" "$Y/.config"

make -C "$KSRC" O="$Y" ARCH=arm64 LLVM=1 LOCALVERSION=+ KBUILD_BUILD_VERSION="$KVER" olddefconfig
make -C "$KSRC" O="$Y" ARCH=arm64 LLVM=1 LOCALVERSION=+ KBUILD_BUILD_VERSION="$KVER" modules_prepare
cp "$KOUT/vmlinux.symvers" "$Y/Module.symvers"
make -C "$KSRC" O="$Y" ARCH=arm64 LLVM=1 LOCALVERSION=+ KBUILD_BUILD_VERSION="$KVER" M="$M" modules

[ -s "$M/gc5035.ko" ] || { echo "Build failed to produce gc5035.ko" >&2; exit 1; }
if ! grep -a -q '7\.3\.8-userxd+ SMP preempt mod_unload aarch64' "$M/gc5035.ko"; then
    echo "vermagic mismatch; expected 7.3.8-userxd+ SMP preempt mod_unload aarch64" >&2
    grep -a -o 'vermagic=[^[:cntrl:]]*' "$M/gc5035.ko" >&2 || true
    exit 1
fi
cp "$M/gc5035.ko" "$OUT_KO"
chmod 0644 "$OUT_KO"
sha256sum "$OUT_KO"
echo "GC5035_KO_BUILD_OK $OUT_KO (work=$WORK)"
