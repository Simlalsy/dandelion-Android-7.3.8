#!/usr/bin/env bash
# Canonical build entry for the PC-side helper `gps_bridge` (aarch64 static, freestanding).
# Only gps_bridge.c is shipped; the compiled ELF is a local build artifact and must not be committed.
# Requires clang-18 (aarch64 target), llvm-nm and file. Output defaults to ./gps_bridge.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec bash "$HERE/btcp.sh" "$@"
