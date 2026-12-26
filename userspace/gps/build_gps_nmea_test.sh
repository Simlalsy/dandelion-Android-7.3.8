#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
clang-18 --target=aarch64-linux-gnu -nostdlib -static -fno-stack-protector -fno-builtin -Os \
  -Wl,-e,_start -Wl,--build-id=none "$HERE/gps_nmea_test.c" -o "$HERE/gps_nmea_test"
chmod 0755 "$HERE/gps_nmea_test"
