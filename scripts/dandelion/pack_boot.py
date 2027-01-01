#!/usr/bin/env python3
"""Deterministic Android boot.img packer over the #212 baseline container.

Only the kernel Image is replaced (gzip-compressed deterministically with mtime=0).
Ramdisk, /init, tail DTB and base cmdline are preserved from the baseline container.
Closed-source baseline boot.img is supplied via --baseline and is never committed to git.

Self-test:
  python3 scripts/dandelion/pack_boot.py --selftest
      Runs a fully self-contained synthetic-container roundtrip + verify_boot check
      (no external file needed, temporary files are auto-cleaned).
  python3 scripts/dandelion/pack_boot.py --selftest --baseline /path/to/boot.img
      Additionally verifies byte-exact roundtrip reproduction of your real #212 baseline.
"""
import argparse
import gzip
import hashlib
import json
import struct
import tempfile
from pathlib import Path

BASELINE_SHA = '98c7570722dc6d82f28fad80e915b905f4d55b0536576b10e6b276f29bbb73d4'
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


def pack(kernel_input: Path, out_path: Path, baseline: Path, cmdline_append: str = '', keep_template_cmdline: bool = False,
         expected_sha: str = BASELINE_SHA):
    tpl_bytes = baseline.read_bytes()
    assert sha256(tpl_bytes) == expected_sha, 'baseline boot.img SHA256 mismatch'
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


def _cpio_newc_entry(name: str, data: bytes, ino: int) -> bytes:
    fields = [ino, 0o100755, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0]
    hdr = b'070701' + ''.join(f'{v:08x}' for v in fields).encode('ascii')
    blob = hdr + name.encode('ascii') + b'\0'
    blob += b'\0' * ((4 - len(blob) % 4) % 4)
    blob += data
    blob += b'\0' * ((4 - len(blob) % 4) % 4)
    return blob


def make_synthetic_baseline(path: Path) -> str:
    """Build a tiny synthetic #212-geometry container in `path` (no proprietary bytes) and return its SHA."""
    kernel_raw = bytearray(12_000_000)
    kernel_raw[56:60] = b'ARMd'
    kg = gzip.compress(bytes(kernel_raw), compresslevel=9, mtime=0)
    init_elf = b'\x7fELF' + b'synthetic-init-payload' * 8
    cpio = _cpio_newc_entry('init', init_elf, 1) + _cpio_newc_entry('TRAILER!!!', b'', 2)
    cpio += b'\0' * ((512 - len(cpio) % 512) % 512)
    rg = gzip.compress(cpio, compresslevel=9, mtime=0)

    dtb_size = 126985
    tail = b'\xd0\x0d\xfe\xed' + b'\x00' * (align(dtb_size) - 4)
    cmd = b'console=ttyS0,921600n8 panic=15 androidboot.synthetic=1'
    header = bytearray(PAGE)
    header[:8] = b'ANDROID!'
    struct.pack_into('<10I', header, 8, len(kg), 0x40080000, len(rg), 0x51b00000, 0, 0, 0, PAGE, 2, 0)
    header[64:64 + len(cmd)] = cmd
    struct.pack_into('<I', header, 1644, 1660)
    struct.pack_into('<I', header, 1648, dtb_size)
    struct.pack_into('<Q', header, 1652, 0x47880000)
    header[576:596] = hashlib.sha1(kg + rg).digest()

    body = bytes(header) + kg + b'\0' * (align(len(kg)) - len(kg)) + rg + b'\0' * (align(len(rg)) - len(rg)) + tail
    full = body + b'\0' * (FULL - len(body))
    assert len(full) == FULL
    path.write_bytes(full)
    return sha256(full)


def selftest(baseline: Path = None):
    with tempfile.TemporaryDirectory(prefix='dandelion-pack-selftest-') as td:
        tdir = Path(td)
        if baseline is not None:
            b = baseline.read_bytes()
            t = parse(b)
            tmp_gz = tdir / 'roundtrip.gz'
            out = tdir / 'roundtrip-boot.img'
            tmp_gz.write_bytes(t['kg'])
            info = pack(tmp_gz, out, baseline, keep_template_cmdline=True)
            got = out.read_bytes()
            assert got == b, 'roundtrip did not reproduce byte-exact baseline boot.img'
            print('SELFTEST BASELINE PASS: byte-identical reproduction of baseline boot.img sha256=' + info['sha256'])
        else:
            syn_base = tdir / 'synthetic-baseline.img'
            syn_sha = make_synthetic_baseline(syn_base)
            t = parse(syn_base.read_bytes())
            tmp_gz = tdir / 'synthetic-roundtrip.gz'
            out = tdir / 'synthetic-roundtrip-boot.img'
            tmp_gz.write_bytes(t['kg'])
            info = pack(tmp_gz, out, syn_base, keep_template_cmdline=True, expected_sha=syn_sha)
            assert out.read_bytes() == syn_base.read_bytes(), 'synthetic roundtrip not byte-identical'
            import verify_boot as vb
            v = vb.verify(out, syn_base)
            assert v['ok'] and v['ramdisk_byte_identical_to_baseline'] and v['tail_byte_identical_to_baseline'] and v['cmdline_byte_identical_to_baseline'], v
            # Also exercise kernel replacement path (uncompressed Image -> gzip) with synthetic baseline
            new_k = tdir / 'new_Image'
            raw = bytearray(gzip.decompress(t['kg']))
            raw[1024] ^= 0x5A
            new_k.write_bytes(bytes(raw))
            out2 = tdir / 'repacked-boot.img'
            pack(new_k, out2, syn_base, expected_sha=syn_sha)
            v2 = vb.verify(out2, syn_base)
            assert v2['kernel_raw_sha256'] != v['kernel_raw_sha256'] and v2['ramdisk_byte_identical_to_baseline']
            print('SELFTEST PASS: self-contained synthetic roundtrip + verify_boot (ramdisk/tail/cmdline preserved, kernel replacement verified); temporary files auto-cleaned')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--baseline', type=Path, default=None, help='local #212 baseline boot.img path (required for packing; optional for --selftest)')
    ap.add_argument('--kernel', type=Path)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--cmdline-append', default='')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args()
    if args.selftest:
        selftest(args.baseline)
    else:
        if args.baseline is None:
            ap.error('--baseline is required for packing (path to your local #212 baseline boot.img)')
        if not (args.kernel and args.out):
            ap.error('--kernel and --out are required unless --selftest')
        print(json.dumps(pack(args.kernel, args.out, args.baseline, args.cmdline_append), indent=2))
