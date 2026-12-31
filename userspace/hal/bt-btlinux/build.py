from pathlib import Path
import json
import os
import re
import subprocess as sp
import sys

from stage import HERE, LIBS, RC, SERVICE, digest

ROOT = Path(os.environ.get('AOSP_ROOT', str(Path.home() / 'aosp')))
SRC = ROOT/'packages/modules/Bluetooth/system/vendor_libs/linux/interface'
OUT = Path(os.environ.get('AOSP_OUT', str(ROOT.parent / 'aosp-out' / 'aosp')))
GEN = OUT/'soong/.intermediates'
TOOL = ROOT/'prebuilts/clang/host/linux-x86/clang-r450784d'
CRT = Path(os.environ.get('ANDROID_NDK_LIB', str(Path(os.environ.get('ANDROID_NDK_HOME', '/opt/android-ndk-r29')) / 'toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33')))
TARGET = '--target=aarch64-linux-android33'
BASE = {'bluetooth_hci.cc':'7fd648857a8075476ec947bf14b9a3d4fddf1bb76fe1fa38681d09fcea475221',
        'bluetooth_hci.h':'ac083357c3009a71f94a9c9a559ae08980c70758a9f94e80b5381f75751ca7fa',
        'service.cc':'13e72aa11542a0a12b94b687025eeeb592b2bcdb1a5bc474d5aad5bfd9e5eca2'}


def overlay(work):
    assert {name:digest((SRC/name).read_bytes()) for name in BASE} == BASE
    header = (SRC/'bluetooth_hci.h').read_text()
    code = (SRC/'bluetooth_hci.cc').read_text()
    def replace_span(text, start, end, replacement):
        a = text.index(start)
        b = text.index(end,a+len(start))
        return text[:a]+replacement+text[b:]
    header = replace_span(header, '#include "async_fd_watcher.h"', 'namespace android', '#include <functional>\n#include <thread>\n\n')
    header = replace_span(header, '  async::AsyncFdWatcher fd_watcher_;', '  const uint8_t HCI_DATA_TYPE_COMMAND',
                          '  int bt_soc_fd_ = -1;\n  int wake_fd_ = -1;\n  std::thread worker_;\n\n')
    header = replace_span(header, '  int waitHciDev(', '  void sendDataToController(', '')
    code = replace_span(code, '#define BTPROTO_HCI', 'namespace android', '#include <sys/eventfd.h>\n#include <mutex>\n#include <unistd.h>\n#include "bt_data.h"\n\n')
    code = replace_span(code, 'int BluetoothHci::openBtHci()', 'class BluetoothDeathRecipient :', '')
    code = replace_span(code, 'Return<void> BluetoothHci::initialize_impl(', 'Return<void> BluetoothHci::sendHciCommand(', '#include "btlinux_data.inc"\n\n')
    code = replace_span(code, 'void BluetoothHci::sendDataToController(', 'IBluetoothHci* HIDL_FETCH_IBluetoothHci', '')
    (work/'bluetooth_hci.h').write_text(header)
    (work/'bluetooth_hci.cc').write_text(code)
    svc = (SRC/'service.cc').read_text()
    assert svc.count('configureRpcThreadpool(1, true)') == 1
    svc = svc.replace('configureRpcThreadpool(1, true)', 'configureRpcThreadpool(4, true)')
    (work/'service.cc').write_text(svc)


def build(work):
    os.environ['TMPDIR'] = str(work)
    overlay(work)
    sp.run([OUT/'host/linux-x86/bin/host_init_verifier',HERE/'vendor/etc/init'/RC],check=True,timeout=10)
    includes = [work,HERE,'system/libhidl/base/include','system/libhidl/transport/include','system/libhidl/libhidlmemory/include','system/libfmq/base','system/libfmq/include',
                'system/libhwbinder/include','system/libbase/include','external/fmtlib/include','system/core/libutils/include',
                'system/unwinding/libbacktrace/include','system/core/libcutils/include_outside_system',
                'system/logging/liblog/include_vndk','system/core/libprocessgroup/include','system/core/libsystem/include',
                'system/core/libcutils/include','external/libcxxabi/include','external/libcxx/include']
    system = [GEN/'bionic/libc/libc/android_vendor.33_arm64_armv8-a_shared/gen/include',
              'bionic/libc/kernel/uapi/asm-arm64','bionic/libc/kernel/uapi','bionic/libc/kernel/android/scsi','bionic/libc/kernel/android/uapi']
    for ns,base,versions in [('hardware.bluetooth','hardware/interfaces/bluetooth',('1.0','1.1')),
                             ('hidl.base','system/libhidl/transport/base',('1.0',)),
                             ('hidl.manager','system/libhidl/transport/manager',('1.0','1.1','1.2'))]:
        for v in versions:
            system.append(GEN/base/v/f'android.{ns}@{v}_genc++_headers/gen')
    args = [TOOL/'bin/clang++',TARGET,'-std=gnu++17','-march=armv8-a','-fno-exceptions','-fno-rtti',
            '-D__ANDROID_VNDK__','-D__ANDROID_VENDOR__','-DANDROID','-DANDROID_STRICT','-D__compiler_offsetof=__builtin_offsetof',
            '-fno-strict-aliasing','-fstack-protector-strong','-fvisibility-inlines-hidden','-D_FORTIFY_SOURCE=2','-fPIE',
            '-ffunction-sections','-fdata-sections','-O2','-nostdlibinc','-nostdinc++','-Wall','-Werror',
            '-Wno-deprecated-declarations','-ffile-prefix-map='+str(work)+'=.',*['-I'+str(p) for p in includes],
            *[str(t) for p in system for t in ('-isystem',p)]]
    for src in [HERE/'bt_data.cpp',work/'bluetooth_hci.cc',work/'service.cc',HERE/'test_data.cpp',HERE/'test_hidl.cpp']:
        sp.run([*args,'-c',src,'-o',work/(src.stem+'.o')],cwd=ROOT,check=True,timeout=50)
    rt = TOOL/'lib64/clang/14.0.6/lib/linux/libclang_rt.builtins-aarch64-android.a'
    built = {}
    for name,objs in [(SERVICE,['bt_data','bluetooth_hci','service']),('test_data',['bt_data','test_data']),('test_hidl',['bt_data','bluetooth_hci','test_hidl'])]:
        target = work/name
        wraps = [] if name==SERVICE else ['-Wl,--wrap=socket,--wrap=bind,--wrap=send,--wrap=sendto,--wrap=__sendto_chk']
        sp.run([TOOL/'bin/clang++',TARGET,'-fuse-ld=lld','-nostdlib','-pie','-Wl,--dynamic-linker,/system/bin/linker64',
                '-Wl,--no-undefined,-z,now,-z,relro,-z,noexecstack,--gc-sections,--build-id=sha1,--as-needed',*wraps,
                CRT/'crtbegin_dynamic.o',*[work/(obj+'.o') for obj in objs],rt,*[work/'lib'/(lib+'.so') for lib in LIBS],
                CRT/'crtend_android.o','-o',target],check=True,timeout=35)
        sp.run([TOOL/'bin/llvm-strip','--strip-unneeded',target],check=True,timeout=10)
        elf = sp.check_output([TOOL/'bin/llvm-readelf','-hd',target],text=True,timeout=10)
        needed = re.findall(r'Shared library: \[([^\]]+)\]',elf)
        assert 'AArch64' in elf and 'RUNPATH' not in elf and 'TEXTREL' not in elf and needed
        symbols = sp.check_output([TOOL/'bin/llvm-nm','-Du',target],text=True,timeout=10)
        for sym in ('socket','bind','sendto','__sendto_chk'):
            assert bool(re.search(r'(?:^|\s)'+re.escape(sym)+r'(?:@+\w+)?\s*$',symbols,re.M)) == (name == SERVICE), (name,sym)
        data = target.read_bytes()
        if name == SERVICE:
            assert b'/vendor/etc/bluetooth/dandelion.bdaddr' in data and b'socketpair' not in data and b'rfkill' not in data
        built[name] = {'sha256':digest(data),'size':len(data),'needed':needed}
        print(name,len(data),digest(data),flush=True)
    assert {name:digest((SRC/name).read_bytes()) for name in BASE} == BASE
    (work/'built.json').write_text(json.dumps(built,indent=2)+'\n')


if __name__ == '__main__':
    assert __debug__ and len(sys.argv)==2 and re.fullmatch('work-[a-z0-9_]{8}',sys.argv[1])
    build(HERE/sys.argv[1])
