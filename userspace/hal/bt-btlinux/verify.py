import json
import os
from pathlib import Path
import subprocess as sp
import tempfile

from stage import HERE, RC, RC_SIM, SERVICE, digest
from build import BASE

LINUX_DIR = str(HERE)
HOST_DISTRO = os.environ.get('BT_HOST_DISTRO', 'Ubuntu-24.04')
BUILD_DISTRO = os.environ.get('BT_BUILD_DISTRO', 'AOSP13-Build')


def validate(work):
    common = ['--cd', LINUX_DIR, '--exec']
    isolated = ['wsl.exe', '-d', HOST_DISTRO, *common, '/usr/bin/unshare', '--net']
    builder = ['wsl.exe', '-d', BUILD_DISTRO, '-u', 'root', *common, '/usr/bin/python3', '-B']
    output = sp.check_output([*isolated, '/bin/bash', 'check_host.sh'], text=True, timeout=60).strip()
    print('ASAN_UBSAN', output, flush=True)
    sp.run([*isolated, '/usr/bin/python3', '-B', 'stage.py', work.name], check=True, timeout=240)
    sp.run([*builder, 'build.py', work.name], check=True, timeout=150)
    sp.run([*isolated, '--mount', '--pid', '--fork', '--kill-child', '--propagation', 'private', '--',
            '/usr/bin/python3', '-Bu', 'test_android.py', work.name], check=True, timeout=180)
    report = json.loads((work/'check.json').read_bytes())
    assert report['tests']['test_data'] == output and len(report['tests']) == 11
    report['host_asan_ubsan'] = output
    report['source'] = {'aosp13_btlinux': BASE, 'overlay': {name: digest((HERE/name).read_bytes())
        for name in ('bt_data.cpp', 'bt_data.h', 'btlinux_data.inc', 'build.py', 'test_data.cpp', 'test_hidl.cpp', 'check_host.sh', 'stage.py', 'test_android.py', 'verify.py')}}
    binary = work/SERVICE
    target = HERE/'vendor/bin/hw'/SERVICE
    config = HERE/'vendor/etc/init'/RC
    generated = binary.read_bytes()
    assert report['binaries'][SERVICE]['sha256'] == digest(generated)
    assert all(t not in generated for t in (b'02:01:67:12:34:56', b'HIDL_DATA_OK', b'HCI_DATA_OK', b'socketpair'))
    expected_rc = ('service vendor.bluetooth-1-1 /vendor/bin/hw/' + SERVICE +
                   ' class hal user bluetooth group bluetooth capabilities NET_ADMIN NET_RAW stdio_to_kmsg').encode().split()
    assert config.read_bytes().split() == expected_rc
    assert not (HERE/'vendor/etc/bluetooth/dandelion.bdaddr').exists()
    report['host_init_verifier'] = True
    report['sim_rc_sha256'] = digest((work/'base.rc').read_bytes())
    report['candidate'] = {target.relative_to(HERE).as_posix(): digest(generated), config.relative_to(HERE).as_posix(): digest(config.read_bytes())}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(generated)
    report['host_init_verifier_ok'] = True
    (HERE/'bt-hal-check.json').write_text(json.dumps(report, indent=2) + '\n')
    print('BT_HAL_CANDIDATE_OK', report['candidate'], flush=True)


if __name__ == '__main__':
    assert __debug__
    with tempfile.TemporaryDirectory(prefix='work-', dir=HERE) as dirpath:
        validate(Path(dirpath))
