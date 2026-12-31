from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
LIBS = ['android.hardware.bluetooth@1.0', 'android.hardware.bluetooth@1.1', 'libhidlbase', 'liblog', 'libutils', 'libc++', 'libc', 'libdl', 'libm']
SERVICE = 'android.hardware.bluetooth@1.1-service.btlinux'
RC_SIM = 'android.hardware.bluetooth@1.1-service.sim.rc'
RC = 'android.hardware.bluetooth@1.1-service.btlinux.rc'
ARCHIVE = '8d2e83bb9b5317ac86e6ccfea91ec37c981424bc62cf6c5a1176f7c395c0af30'
FIRST_FRAME = os.environ.get('BT_FIRST_FRAME', str(HERE / 'first-frame'))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stage(work):
    sys.path.insert(0, FIRST_FRAME)
    from arm64_check import APEX, BASE, BIONIC, TABLES, VENDOR_LIB, archive_file, linker_config, property_area
    image = Path(BASE)/'userdata.ext4'
    assert sp.check_output(['sha256sum',image],text=True,timeout=180).split()[0] == ARCHIVE
    tables = {}
    for group,sha in TABLES.items():
        data = archive_file(f'{APEX}/etc/{group}.libraries.33.txt')
        assert digest(data) == sha
        tables[group] = set(data.decode('ascii').splitlines())
    llndk = tables['llndk'] | set(BIONIC)
    vndk = (tables['vndksp'] | tables['vndkcore']) - tables['vndkprivate']
    shared = {'llndk':set(),'vndkcore':set(),'vndksp':set()}
    files = deque((name+'.so',False) for name in LIBS)
    hashes = {}
    def save(path,data):
        dest = work/'root'/path
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
        hashes[path] = digest(data)
    (work/'lib').mkdir(parents=True)
    while files:
        name,system = files.popleft()
        if name in llndk or system:
            system = True
            dest,source = 'system/lib64','/system/lib64'
            if name in tables['llndk']:
                shared['llndk'].add(name)
            if name in BIONIC:
                source = '/system/apex/com.android.runtime/lib64/bionic'
        elif name in vndk:
            dest,source = VENDOR_LIB,APEX+'/lib64'
            shared['vndksp' if name in tables['vndksp'] else 'vndkcore'].add(name)
        else:
            assert name in {x+'.so' for x in LIBS[:2]},name
            dest,source = 'vendor/lib64','/vendor/lib64'
        key = dest + '/' + name
        if key in hashes:
            continue
        data = archive_file(source+'/'+name)
        assert data[:6]==b'\x7fELF\x02\x01' and struct.unpack_from('<HH',data,16)==(3,183),key
        if name in BIONIC:
            assert digest(data) == BIONIC[name]
        elf = sp.run(['llvm-readelf-18','-d','-'],input=data,capture_output=True,check=True,timeout=5).stdout.decode()
        assert 'RUNPATH' not in elf and 'RPATH' not in elf
        for need in re.findall(r'Shared library: \[([^\]]+)\]',elf):
            assert re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9+@_.-]{0,99}[.]so',need)
            files.append((need,system))
        save(key,data)
        if name[:-3] in LIBS and (not system or name in llndk):
            (work/'lib'/name).write_bytes(data)
    assert all((work/'lib'/(name+'.so')).is_file() for name in LIBS)
    loader = archive_file('/system/apex/com.android.runtime/bin/linker64')
    assert digest(loader) == BIONIC['linker64']
    save('system/bin/linker64',loader)
    save('dev/__properties__',property_area('redroid'))
    save('linkerconfig/ld.config.txt',linker_config({k:sorted(v) for k,v in shared.items()},allow_core=True).encode())
    rc = archive_file('/vendor/etc/init/'+RC_SIM)
    assert rc.split() == b'service vendor.bluetooth-1-1 /vendor/bin/hw/android.hardware.bluetooth@1.1-service.sim class hal user bluetooth group bluetooth'.split()
    (work/'base.rc').write_bytes(rc)
    (work/'runtime.json').write_text(json.dumps(hashes,indent=2)+'\n')
    print('BT_RUNTIME_OK',len(hashes),'files; Redroid sim service confirmed')


if __name__ == '__main__':
    assert __debug__ and len(sys.argv)==2 and re.fullmatch('work-[a-z0-9_]{8}',sys.argv[1])
    stage(HERE/sys.argv[1])
