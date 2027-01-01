#!/usr/bin/env python3
"""Verify a packed dandelion boot.img: structure, embedded DTB, ramdisk/tail/cmdline equality."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

import pack_boot as pb


def extract_init_sha(rg):
    raw = gzip.decompress(rg)
    pos = 0
    while pos + 110 <= len(raw) and raw[pos:pos + 6] == b'070701':
        fields = [int(raw[pos + 6 + i * 8: pos + 14 + i * 8], 16) for i in range(13)]
        fsize, namesize = fields[6], fields[11]
        ns = pos + 110
        name = raw[ns:ns + namesize - 1].decode('utf8', 'replace')
        ds = (ns + namesize + 3) & ~3
        data = raw[ds:ds + fsize]
        if name == 'init':
            return hashlib.sha256(data).hexdigest(), len(data)
        if name == 'TRAILER!!!':
            break
        pos = (ds + fsize + 3) & ~3
    raise AssertionError('init not found in ramdisk cpio')


def verify(boot_img: Path, baseline: Path, expected_dtb: Path = None):
    b = boot_img.read_bytes()
    t = pb.parse(b)
    base_t = pb.parse(baseline.read_bytes())
    raw = gzip.decompress(t['kg'])
    assert raw[56:60] == b'ARMd', 'not an ARM64 Image'
    init_sha, init_len = extract_init_sha(t['rg'])
    dtb_sha = None
    if expected_dtb is not None:
        dtb_b = expected_dtb.read_bytes()
        dtb_sha = hashlib.sha256(dtb_b).hexdigest()
        assert raw.find(dtb_b) >= 0, 'expected DTB not embedded byte-exact in kernel Image'
    return {
        'ok': True,
        'size': len(b),
        'sha256': pb.sha256(b),
        'kernel_raw_bytes': len(raw),
        'kernel_raw_sha256': hashlib.sha256(raw).hexdigest(),
        'embedded_dtb_sha256_verified': dtb_sha,
        'ramdisk_byte_identical_to_baseline': t['rg'] == base_t['rg'],
        'tail_byte_identical_to_baseline': t['tail'] == base_t['tail'],
        'cmdline_byte_identical_to_baseline': t['cmd'] == base_t['cmd'],
        'panic15_present': 'panic=15' in t['cmd'].split(),
        'init_elf_sha256': init_sha,
        'init_elf_bytes': init_len,
    }


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('image', type=Path)
    ap.add_argument('--baseline', type=Path, required=True, help='local #212 baseline boot.img path for comparison')
    ap.add_argument('--dtb', type=Path)
    args = ap.parse_args()
    print(json.dumps(verify(args.image, args.baseline, args.dtb), indent=2))
