#!/usr/bin/env bash
# Build dandelion_normal_reboot.ko as an external module in a PRIVATE output tree.
# Never touches the live kernel .config or Module.symvers in $DAND_KERNEL_OUT.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_KERNEL="${DAND_KERNEL_SRC:?Set DAND_KERNEL_SRC to kernel source tree (e.g. /root/src/day930/src)}"
OUT_KERNEL="${DAND_KERNEL_OUT:?Set DAND_KERNEL_OUT to kernel build output dir containing .config and vmlinux.symvers}"
VER="${DAND_KBUILD_VERSION:-930}"
VERMAGIC_EXPECT="${DAND_EXPECT_VERMAGIC:-7.3.8-userxd+ SMP preempt mod_unload aarch64}"
OUT_KO="${DAND_DNR_OUT_KO:-$HERE/out/dandelion_normal_reboot.ko}"
WORK_PARENT="${DAND_DNR_WORK_PARENT:-$(dirname "$OUT_KO")/kbuild_work}"

Y="$WORK_PARENT/out_private"
M="$WORK_PARENT/mod_src"
rm -rf "$Y" "$M"
mkdir -p "$Y" "$M"

cp "$OUT_KERNEL/.config" "$Y/.config"
cp "$HERE/dandelion_normal_reboot.c" "$M/dandelion_normal_reboot.c"
printf 'obj-m += dandelion_normal_reboot.o\n' > "$M/Makefile"

BASE=(make -C "$SRC_KERNEL" "O=$Y" ARCH=arm64 LLVM=1 "LOCALVERSION=+" "KBUILD_BUILD_VERSION=$VER")
"${BASE[@]}" olddefconfig
"${BASE[@]}" modules_prepare
cp "$OUT_KERNEL/vmlinux.symvers" "$Y/Module.symvers"
"${BASE[@]}" "M=$M" modules

KO="$M/dandelion_normal_reboot.ko"
test -s "$KO"
if ! grep -a -q "$VERMAGIC_EXPECT" "$KO"; then
    echo "ERROR: vermagic mismatch (expected '$VERMAGIC_EXPECT')" >&2
    exit 3
fi
if ! grep -a -q 'ksys_sync_helper' "$KO"; then
    echo "ERROR: module missing ksys_sync_helper reference" >&2
    exit 4
fi

mkdir -p "$(dirname "$OUT_KO")"
cp "$KO" "$OUT_KO"
chmod 0644 "$OUT_KO"
s=$(sha256sum "$OUT_KO")
echo "DAND_DNR_BUILD_OK $OUT_KO ${s%% *}"
