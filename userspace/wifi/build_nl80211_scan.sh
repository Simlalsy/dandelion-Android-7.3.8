#!/bin/bash
# Build nl80211_scan against kernel uapi enums (run inside WSL from repo root).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
python3 - "$REPO/include/uapi/linux/nl80211.h" "$HERE/gen_nl80211.h" <<'PY'
import re, sys
from pathlib import Path
txt = Path(sys.argv[1]).read_text()
def parse_enum(enum_name):
    m = re.search(r'enum\s+' + re.escape(enum_name) + r'\s*\{(.*?)\n\};', txt, re.S)
    assert m, enum_name
    body = re.sub(r'/\*.*?\*/', '', m.group(1), flags=re.S)
    body = re.sub(r'//[^\n]*', '', body)
    val, out = 0, {}
    for tok in body.split(','):
        tok = tok.strip()
        if not tok: continue
        if '=' in tok:
            k, v = tok.split('=', 1); k, v = k.strip(), v.strip()
            if v.startswith('0x'): val = int(v, 16)
            elif v.isdigit(): val = int(v)
            elif v in out: val = out[v]
            else: val = int(eval(v, {'__builtins__': {}}, dict(out)))
        else: k = tok
        out[k] = val; val += 1
    return out
cmds, attrs, bss = parse_enum('nl80211_commands'), parse_enum('nl80211_attrs'), parse_enum('nl80211_bss')
items = [
    ('NL80211_CMD_TRIGGER_SCAN', cmds), ('NL80211_CMD_GET_SCAN', cmds),
    ('NL80211_ATTR_IFINDEX', attrs), ('NL80211_ATTR_SCAN_SSIDS', attrs), ('NL80211_ATTR_BSS', attrs),
    ('NL80211_BSS_BSSID', bss), ('NL80211_BSS_FREQUENCY', bss), ('NL80211_BSS_SIGNAL_MBM', bss),
    ('NL80211_BSS_CAPABILITY', bss), ('NL80211_BSS_INFORMATION_ELEMENTS', bss), ('NL80211_BSS_BEACON_IES', bss),
]
Path(sys.argv[2]).write_text('\n'.join(f'#define {k} {src[k]}' for k, src in items) + '\n')
PY
clang-18 --target=aarch64-linux-gnu -nostdlib -static -fno-stack-protector -fno-builtin -Os \
  -Wl,-e,_start -Wl,--build-id=none "$HERE/nl80211_scan.c" -o "$HERE/nl80211_scan"
chmod 0755 "$HERE/nl80211_scan"
