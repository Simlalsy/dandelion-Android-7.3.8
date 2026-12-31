#!/usr/bin/env bash
# Build the freestanding aarch64 gps_bridge ELF from gps_bridge.c (source only; ELF is never committed).
# Usage: bash btcp.sh [output-path]   (default output: ./gps_bridge in the current directory)
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:-./gps_bridge}"
clang-18 --target=aarch64-linux-gnu -nostdlib -static -fno-stack-protector -fno-builtin -Os -Wall -Wextra "$D/gps_bridge.c" -Wl,-e,_start -Wl,--build-id=none -o "$OUT"
test -z "$(llvm-nm -u "$OUT")"
file "$OUT"
