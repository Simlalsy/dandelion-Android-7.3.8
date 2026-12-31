import json
import os
from pathlib import Path
import re
import resource
import subprocess as sp
import sys
import tempfile

from stage import ARCHIVE, FIRST_FRAME, HERE, SERVICE, digest


def verify(work):
    assert os.getpid() == 1 and os.geteuid() == 0 and work.parent == HERE
    sys.path.insert(0, FIRST_FRAME)
    from arm64_check import QEMU, QEMU_SHA
    assert digest(QEMU.read_bytes()) == QEMU_SHA
    runtime = json.loads((work/'runtime.json').read_bytes())
    built = json.loads((work/'built.json').read_bytes())
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    env = {'PATH':'/usr/bin:/bin:/usr/sbin','LC_ALL':'C'}
    scratch = Path(os.environ.get('BT_QEMU_SCRATCH', str(Path(tempfile.gettempdir()) / 'bt-hal-qemu')))
    scratch.mkdir(parents=True,exist_ok=True)
    report = {'target':'Redroid 13 VNDK 33 ARM64, isolated local HIDL; AF_UNIX substitutes only',
              'archive_sha256':ARCHIVE,'runtime':runtime,'binaries':built,'uid':1002,
              'hardware_access':False,'registered':False,'address_supplied':False,'tests':{}}
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        root = Path(folder)/'root'
        def put(key,data,mode=0o444):
            assert re.fullmatch('[a-zA-Z0-9_+@./-]+',key) and '..' not in key and not key.startswith('/')
            dest = root/key
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(data)
            dest.chmod(mode)
            return dest
        for key,sha in runtime.items():
            assert not key.startswith('/') and '..' not in key
            blob = (work/'root'/key).read_bytes()
            assert sha == digest(blob)
            put(key,blob,0o555 if key.endswith('/linker64') else 0o444)
        put('qemu',QEMU.read_bytes(),0o555)
        for name in (SERVICE,'test_data','test_hidl'):
            blob = (work/name).read_bytes()
            assert digest(blob)==built[name]['sha256']
            put(('vendor/bin/hw/' if name == SERVICE else 'vendor/bin/')+name,blob,0o555)
        (root/'proc').mkdir()
        sp.run(['/usr/bin/mount','-t','proc','-o','ro,nodev,nosuid,noexec','proc',root/'proc'],env=env,check=True,timeout=8)
        try:
            def run(*args):
                cmd = ['/usr/bin/setpriv','--no-new-privs','/usr/sbin/chroot','--userspec=1002:1002','--groups=1002',str(root),'/qemu','-cpu','max',*args]
                p = sp.run(cmd,cwd=root,env=env,stdin=sp.DEVNULL,capture_output=True,text=True,errors='replace',timeout=45)
                if p.returncode or 'linker: Warning:' in p.stderr:
                    raise RuntimeError(args,p.returncode,p.stdout[-1000:],p.stderr[-1800:])
                return p.stdout.strip()
            deps = run('/system/bin/linker64','--list','/vendor/bin/hw/'+SERVICE)
            assert all(lib in deps for lib in built[SERVICE]['needed']),deps
            report['linked'] = [line.split(' (0x')[0].strip() for line in deps.splitlines()]
            print('ANDROID_LINKER_OK',len(report['linked']),flush=True)
            conf = 'vendor/etc/bluetooth/dandelion.bdaddr'
            test_addr = b'02:01:67:12:34:56\n'
            invalid = {'absent':None,'rom':b'00:00:46:76:63:01','multicast':b'03:01:67:12:34:56',
                       'empty':b'00:00:00:00:00:00','malformed':b'02:01:67:12:34:5x',
                       'trailing':test_addr+b'1','writable':test_addr,'wrong-owner':test_addr,'symlink':test_addr}
            for scenario,value in invalid.items():
                if value:
                    if scenario=='symlink':
                        dest = root/conf
                        put(conf+'.target',value)
                        dest.symlink_to(dest.name+'.target')
                    else:
                        dest = put(conf,value,0o666 if scenario=='writable' else 0o444)
                    if scenario=='wrong-owner': os.chown(dest,1002,1002)
                result = run('/vendor/bin/test_hidl','bad-config')
                assert result=='HIDL_CONFIG_REFUSED sockets=0', (scenario,result)
                report['tests'][scenario] = result
                if value:
                    assert dest == root/'vendor/etc/bluetooth/dandelion.bdaddr'
                    dest.unlink()
            print('NO_SOCKET_BEFORE_ADDRESS_OK',len(invalid),flush=True)
            put(conf,test_addr)
            for key,arg,expected in [('test_data','/'+conf,'HCI_DATA_OK total=33 rejected=23 fd_delta=0 write_replay_guard=1'),
                                     ('test_hidl','ready','HIDL_DATA_OK opens=3 rejected=7 commands=3 acl_tx=3 events=3 acl_rx=3 invalid_frames_rejected=6 client_death=1 fd_delta=0')]:
                result = run('/vendor/bin/'+key,arg)
                assert result==expected,(result,expected)
                report['tests'][key] = result
                print(result,flush=True)
        finally:
            sp.run(['/usr/bin/umount',root/'proc'],env=env,check=True,timeout=7)
    (work/'check.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':
    assert __debug__ and len(sys.argv)==2 and re.fullmatch('work-[a-z0-9_]{8}',sys.argv[1])
    verify(HERE/sys.argv[1])
