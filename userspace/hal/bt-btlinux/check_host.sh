#!/bin/bash
set -eufo pipefail
ulimit -c 0
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$SCRIPT_DIR"
export TMPDIR=${BT_TEST_TMPDIR:-${TMPDIR:-/tmp}/bt-hal-check.$$}
mkdir -p "$TMPDIR"
chmod 700 "$TMPDIR"
trap 'rm -f -- "$TMPDIR/test_data" "$TMPDIR/fixture"; rmdir "$TMPDIR" 2>/dev/null || true' EXIT
printf '02:01:67:12:34:56\n' > "$TMPDIR/fixture"
chmod 600 "$TMPDIR/fixture"
g++ -std=c++17 -O1 -Wall -Wextra -Werror -fno-omit-frame-pointer -fsanitize=address,undefined -fno-sanitize-recover=all -Wl,--wrap=socket,--wrap=bind,--wrap=send,--wrap=sendto,--wrap=__sendto_chk bt_data.cpp test_data.cpp -o "$TMPDIR/test_data"
timeout 30 "$TMPDIR/test_data" "$TMPDIR/fixture"
