#!/usr/bin/env python3
"""Deterministic Android boot.img packer over the #212 baseline container.

Only the kernel Image is replaced (gzip-compressed deterministically with mtime=0).
Ramdisk, /init, tail DTB and base cmdline are preserved from the baseline container.
Closed-source baseline boot.img is supplied via --baseline and is never committed to git.
"""
import argparse
import gzip
import hashlib
import struct
from pathlib import Path

BASELINE_SHA = '98c7570722dc6d82f28fad80e915b905f4d55b0536576b10e6b276f29bbb73d4'
DEFAULT_BASELINE = r'F:\9a\work\t207-recovery\baseline-212\boot.img'
FULL = 67108864
PAGE = 2048


def align(n, p=PAGE):
    return (n + p - 1) // p * p


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def parse(b):
    assert len(b) == FULL and b[:8] == b'ANDROID!', 'invalid boot container size/magic'
    ks, ka, rs, ra, ss, sa, ta, ps, hv, osv = struct.unpack_from('<10I', b, 8)
    assert ps == PAGE and hv == 2 and ka == 0x40080000 and ra == 0x51b00000, 'unexpected header geometry'
    hdr_size = struct.unpack_from('<I', b, 1644)[0]
    dtb_size = struct.unpack_from('<I', b, 1648)[0]
    dtb_addr = struct.unpack_from('<Q', b, 1652)[0]
    assert (hdr_size, dtb_size, dtb_addr) == (1660, 126985, 0x47880000), 'unexpected tail DTB header fields'
    roff = ps + align(ks)
    tstart = roff + align(rs)
    kg = b[ps:ps + ks]
    rg = b[roff:roff + rs]
    tail = b[tstart:tstart + align(dtb_size)]
    assert kg[:2] == b'\x1f\x8b' and rg[:2] == b'\x1f\x8b', 'kernel/ramdisk not gzip'
    assert len(tail) == align(dtb_size) and tail[:4] == b'\xd0\x0d\xfe\xed', 'invalid tail FDT'
    cmd = b[64:576].split(b'\0', 1)[0].decode('ascii')
    return {'ks': ks, 'rs': rs, 'ps': ps, 'dtb_size': dtb_size, 'kg': kg, 'rg': rg, 'tail': tail, 'cmd': cmd}


def pack(kernel_input: Path, out_path: Path, baseline: Path, cmdline_append: str = '', keep_template_cmdline: bool = False):
    tpl_bytes = baseline.read_bytes()
    assert sha256(tpl_bytes) == BASELINE_SHA, 'baseline boot.img SHA256 mismatch'
    t = parse(tpl_bytes)

    raw_input = Path(kernel_input).read_bytes()
    if raw_input[:2] == b'\x1f\x8b':
        kg = raw_input
        raw_image = gzip.decompress(kg)
    else:
        raw_image = raw_input
        kg = gzip.compress(raw_image, compresslevel=9, mtime=0)
    assert len(raw_image) > 10_000_000, f'unexpected kernel Image length {len(raw_image)}'
    assert raw_image[56:60] == b'ARMd', 'kernel payload is not an ARM64 Image'

    rg = t['rg']
    roff = PAGE + align(len(kg))
    tstart = roff + align(len(rg))
    end = tstart + len(t['tail'])
    assert end <= FULL, f'image too large for partition: end={end}'

    cmd = t['cmd']
    if not keep_template_cmdline and cmdline_append:
        toks = cmd.split(' ') + cmdline_append.split(' ')
        out_toks = []
        for tok in toks:
            if tok in out_toks:
                out_toks.remove(tok)
            out_toks.append(tok)
        cmd = ' '.join(out_toks)
    assert 'panic=15' in cmd.split(' '), 'cmdline must contain panic=15'
    cmd_b = cmd.encode('ascii')
    assert len(cmd_b) <= 511, f'cmdline too long: {len(cmd_b)}'

    header = bytearray(tpl_bytes[:PAGE])
    struct.pack_into('<I', header, 8, len(kg))
    struct.pack_into('<I', header, 16, len(rg))
    header[64:576] = cmd_b + b'\0' * (512 - len(cmd_b))
    header[576:596] = hashlib.sha1(kg + rg).digest()
    header[596:608] = b'\0' * 12

    body = bytes(header) + kg + b'\0' * (align(len(kg)) - len(kg))
    body += rg + b'\0' * (align(len(rg)) - len(rg)) + t['tail']
    assert len(body) == end
    full = body + b'\0' * (FULL - end)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(full)
    return {'out': str(out_path), 'size': len(full), 'sha256': sha256(full),
            'kernel_raw_bytes': len(raw_image), 'kernel_gz_bytes': len(kg),
            'ramdisk_gz_bytes': len(rg), 'tail_offset': tstart, 'cmdline_len': len(cmd_b)}


def selftest(baseline: Path):
    b = baseline.read_bytes()
    t = parse(b)
    tmp_gz = baseline.parent / 'dandelion-selftest-roundtrip.gz'
    out = baseline.parent / 'dandelion-selftest-roundtrip-boot.img'
    try:
        tmp_gz.write_bytes(t['kg'])
        info = pack(tmp_gz, out, baseline, keep_template_cmdline=True)
        got = out.read_bytes()
        assert got == b, 'roundtrip did not reproduce byte-exact #212 boot.img'
        print('SELFTEST PASS: byte-identical reproduction of #212 boot.img sha256=' + info['sha256'])
    finally:
        tmp_gz.unlink(missing_ok=True)
        out.unlink(missing_ok=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--baseline', type=Path, default=Path(DEFAULT_BASELINE))
    ap.add_argument('--kernel', type=Path)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--cmdline-append', default='')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args()
    if args.selftest:
        selftest(args.baseline)
    else:
        assert args.kernel and args.out, '--kernel and --out are required unless --selftest'
        import json
        print(json.dumps(pack(args.kernel, args.out, args.baseline, args.cmdline_append), indent=2))
