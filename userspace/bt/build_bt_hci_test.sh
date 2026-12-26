#!/bin/bash
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
clang-18 --target=aarch64-linux-gnu -nostdlib -static -fno-stack-protector -fno-builtin -Os \
  -Wl,-e,_start -Wl,--build-id=none bt_hci_user_test.c -o bt_hci_user_test
chmod 0755 bt_hci_user_test
file bt_hci_user_test
sha256sum bt_hci_user_test
ls -la bt_hci_user_test
