# Bluetooth HIDL btlinux HAL（`android.hardware.bluetooth@1.1-service.btlinux`）加固源码与测试

基于 AOSP 13 `packages/modules/Bluetooth/system/vendor_libs/linux/interface`（`btlinux` 参考 HIDL 实现）为红米 9A（dandelion，MT6765）的 MTK 蓝牙控制器做的加固移植。上游 AOSP 文件不整份复制进本目录：`build.py` 在构建时从本机 AOSP 13 源码树读取 `bluetooth_hci.cc`、`bluetooth_hci.h`、`service.cc`（并校验其 SHA-256），用本目录的 `btlinux_data.inc` 与 `bt_data.cpp` 重写控制器打开、数据收发与生命周期，再编译不随仓库分发的服务二进制。上游 AOSP 代码按 Apache-2.0 许可；本目录只新增/收录加固实现与测试。

真机结果：自 930hal4 这一版起，蓝牙开关循环测试 **0 tombstone**，HIDL 数据通路正常。

## 文件

| 文件 | 用途 |
| --- | --- |
| `bt_data.cpp` / `bt_data.h` | 纯 C++ 用户态 HCI 控制器获取与数据帧收发：`openController(config, timeoutMs)`、`sendData()`、`receiveData()`；仅依赖 Linux/Android 系统调用与 AOSP 官方库，不依赖任何私有/闭源供应商库 |
| `btlinux_data.inc` | 在 AOSP `BluetoothHci` 类内展开的替换实现：`initialize_impl()`、`close()`、`sendDataToController()` 以及 `btIoMutex()` |
| `test_data.cpp` | 主机侧 ASAN+UBSAN 单元/状态机测试（`openController` 33 种成功/失败/重试/超时场景、线协议字节级校验、fd 泄漏检查、帧边界与写重放保护），用 `--wrap=socket/bind/send/...` 将被测代码的 HCI 调用接到模拟内核（Unix `socketpair`）上 |
| `test_hidl.cpp` | HIDL 层语义测试：包含 `test_data.cpp`（`TEST_HIDL` 宏）与生成的 `bluetooth_hci.h`，覆盖配置非法拒绝、冷启动/已存在地址重开、错误帧拒绝、重复 `initialize`、client death、`close()` 后再发数据等；期望输出 `HIDL_DATA_OK opens=3 ... fd_delta=0` |
| `check_host.sh` | 用宿主 g++ 编译 `bt_data.cpp + test_data.cpp`（`-fsanitize=address,undefined -fno-omit-frame-pointer -Werror` 及 wrap 选项）并在超时保护下运行主机测试；临时目录可用 `BT_TEST_TMPDIR` 指定，默认 `${TMPDIR:-/tmp}/bt-hal-check.<pid>`，结束后清理 |
| `stage.py` | 从本机 Redroid 13 ARM64 系统镜像/运行时归档搭建最小隔离 rootfs（linker、VNDK/LLNDK/vendor 官方库、属性区、linkerconfig），并可校验目标运行时镜像的 SHA-256；需要外部 `arm64_check` 模块（见下） |
| `build.py` | 在 AOSP 13 树中叠加并把 `bt_data.cpp`、生成的 `bluetooth_hci.cc`、`service.cc` 与两个测试编译/链接成 ARM64 被测对象，打印并校验 ELF（AArch64、无 RUNPATH/TEXTREL、DT_NEEDED 列表等） |
| `verify.py` | 主机侧总编排：宿主隔离网络跑 `check_host.sh` → `stage.py` → AOSP 构建容器跑 `build.py` → 隔离 PID/mount 的 QEMU/Android 用户态跑 `test_android.py`；汇总 `bt-hal-check.json` 并把候选产物放入 `vendor/bin/hw/`（该生成文件不提交） |
| `test_android.py` | 在隔离 chroot+QEMU 的 Android 13 运行时内，以 uid 1002 跑 `test_hidl`/`test_data`，检查地址文件各种非法形态均被拒绝且无 socket 打开、合法地址下 HCI/HIDL 数据通路与 fd 平衡 |
| `android.hardware.bluetooth@1.1-service.btlinux.rc` | init 服务定义：`/vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux`，`user bluetooth`、`group bluetooth`、`capabilities NET_ADMIN NET_RAW`、`class hal`、`stdio_to_kmsg` |

**不包含**：编译出的 ELF 服务二进制（`vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux`）、任何 `.o`/`.so`、`bt-hal-check.json` 检查产物、`__pycache__`，以及设备私有地址文件。运行时库只引用 AOSP/Android 官方组件：`android.hardware.bluetooth@1.0/1.1`、`libhidlbase`、`liblog`、`libutils`、`libc++`、`libc`、`libdl`、`libm`。源码中已确认没有任何未开源的第三方库（如旧式 netlink 私有封装库）、`libwifi-hal`、MIUI 私有 `.so` 或原厂固件引用。

## 关键修复

### 1. `openController()`：mgmt socket 分阶段上电与 `open fast phase3` 快路径

`bt_data.cpp` 不直接打开 `/dev/hci0`，而是通过 `AF_BLUETOOTH` `SOCK_RAW`（protocol 1，非阻塞、CLOEXEC）绑定 HCI channel：

1. **mgmt 配置阶段**：绑定 `HCI_CHANNEL_CONTROL`（index `0xffff`，channel 3），用 `READ_CONFIG`（op `0x0037`）读取配置；要求厂商号 `70`（MediaTek）且支持 `ADDR_MISSING`（bit 1，值 2）；若声明了其它不支持的 option 位则返回 `-EOPNOTSUPP`，非 MTK/不支持地址设置返回 `-ENODEV`。`-EAGAIN`（如索引未就绪）、`-EBUSY` 按预算重试。
2. **确保断电阶段**：`READ_INFO`（op `0x0004`，280 字节）检查 `HCI_SETTING_POWERED`（bit 0），若已上电则 `SET_POWERED`（op `0x0005`）写 0 并轮询直到掉电；无权限映射 `-EACCES`，超时 `-ETIMEDOUT`。
3. **设置公共地址阶段**：若配置缺少地址或芯片当前 BD_ADDR 与 `/vendor/etc/bluetooth/dandelion.bdaddr` 不一致，`SET_ADDRESS`（op `0x0039`，6 字节小端地址）最多 10 次；遇 `-EAGAIN`/`-EBUSY` 会重新确保掉电后再试，成功但回复 option 非 0 视为 `-EADDRNOTAVAIL`。随后进入 phase3：
   - **冷启动/地址缺失**（`missing & ADDR_MISSING`）：MTK 控制器设置地址后会自行经历一次上电→自动下电周期；代码在最多 15 s（且不超过总预算）内轮询 `READ_INFO`，先观察到 `POWERED` 置位、再观察到其清零（并等一个步进间隔确认），才继续。
   - **`open fast phase3` 快路径**：当配置已不再声明地址缺失、仅因缓存的旧地址与新地址不同而重设（典型为服务重开/快速开关）时，不等待上述“假上电”周期，只做一次带 2 s 截止的 `READ_INFO` 并记录 `open fast phase3 done powered=...`。此前重开时会陷入约 **4.58 s 的假上电周期**，超过 Fluoride 蓝牙 3 s 启动超时，导致上层 `SIGABRT`；快路径消除了这段等待，使重开在上层超时内完成。
4. **用户通道阶段**：绑定 `HCI_CHANNEL_USER`（index 0，channel 1，遇 `-EBUSY` 小睡重试直到预算耗尽），发送原始 HCI `Read BD_ADDR`（opcode `0x1009`，分组 `01 09 10 00`）并严格校验命令完成事件（event `0x0e`、plen 10、num_cmd 1、opcode `0x1009`、status 0、返回的 6 字节地址与配置一致）；全部通过才记录 `open SUCCESS user channel verified` 并返回用户通道 fd。

`sendData()` 负责在包前补 HCI packet type 并校验命令/ACL 的长度字段，按 `hci_sock_sendmsg` 的 1028 字节 MTU（含 type 字节）拒绝超长；`receiveData()` 校验 event/ACL 帧自洽，坏帧返回 `-EPROTO`/`-EMSGSIZE`/`-EOPNOTSUPP`，由上层丢弃或退出而不是把错误长度传给回调。

### 2. `configureRpcThreadpool(4, true)`：HIDL RPC 线程池 1 → 4

AOSP `service.cc` 原本 `configureRpcThreadpool(1, true)`，单线程难以同时服务 HIDL 回调、`sendHciCommand/sendAclData` 与关闭请求。`build.py` 的 `overlay()` 在拷贝出的 `service.cc` 中把这一处（断言恰好出现一次）替换为 `configureRpcThreadpool(4, true)`，再交给 AOSP Clang 编译。此改动只存在于构建生成的叠加源中，本仓库通过 `build.py` 里的覆盖逻辑可复现，不修改操作者的 AOSP 源码树。

### 3. `btIoMutex`：保护 fd 生命周期，避免 `close()` 与发送竞态导致 HIDL 崩溃

`btlinux_data.inc` 用全局 `std::mutex& btIoMutex()` 串行化三处共享 `bt_soc_fd_`/`wake_fd_`/`worker_` 的操作：

- `initialize_impl()`：先在锁内检查是否已有控制器 fd（有则拒绝重复初始化），释放锁后再调用耗时的 `openController()`；拿到新 fd 与 `eventfd`、`linkToDeath` 成功后，第二次进锁做“双重检查”再发布 `bt_soc_fd_`/`wake_fd_` 并启动 `worker_`。失败路径关闭已获取的 fd/eventfd，不泄露。
- `close()`：持有 `btIoMutex` 完成全部清理——摘除 death recipient、交换 `bt_soc_fd_ = -1`/`wake_fd_ = -1`、`eventfd_write(oldWake, 1)` 唤醒数据线程并 `join()`，最后关闭旧 wake fd 与旧控制器 fd。数据 worker 只轮询 `wake`/`fd`，`close()` 后必然退出，不再访问已释放 fd。
- `sendDataToController(type, data)`：进入时先拿同一把 `btIoMutex`，若 `bt_soc_fd_ < 0` 或 type 非 COMMAND/ACL 直接安全返回；否则在锁内调用 `dandelion::sendData()`。因此关闭过程中不可能向已关闭/被复用的 fd 写入，`sendData` 返回负数只记录 `Bluetooth controller rejected packet`，不会把异常状态传播成 HIDL `Return` 的非 OK 或触发 abort。正是这一保护让蓝牙开关循环（`close()` 与 framework 最后一次发送并发）保持 0 tombstone。

数据线程本身：`worker_` 轮询 `{wake, fd}`，收到 `POLLIN` 后 `receiveData()`；对 `-EAGAIN/-EINTR/-EOPNOTSUPP/-EPROTO/-EMSGSIZE` 继续循环（坏包丢弃），其它负值退出；有效包按首字节分派 `hciEventReceived`（0x04）或 `aclDataReceived`（0x02），回调非 OK 时退出。关闭后重开是全新 worker/fd 组合，不共享旧状态。

## 控制器地址文件 `/vendor/etc/bluetooth/dandelion.bdaddr`

`openController("/vendor/etc/bluetooth/dandelion.bdaddr", 40000)` 在打开任何 HCI socket 之前先经 `readAddress()` 校验该文件（`test_hidl` 的 `bad-config` 用例证明非法配置在零 socket 状态下即被拒绝）：

- 必须是**普通文件**（`O_NOFOLLOW` 打开并 `S_ISREG`，符号链接被拒绝），属主 `uid == 0`，且组/其他用户无写权限（`mode & 022 == 0`），即 **root:root 0644**（或更严格的 0600）。
- 内容为 **17 字节 MAC ASCII** `XX:XX:XX:XX:XX:XX`（大小写十六进制均可），或 **18 字节且第 18 字节为 `\n`**；长度必须与 `st_size` 完全一致，任何尾随字符、少字节、非十六进制都判 `-EINVAL`。
- 必须为**单播**（第一字节/地址最低位 `addr[5] & 1 == 0`，组播/广播被拒）、**非全 0**、且不能是芯片 ROM 默认地址 `00:00:46:76:63:01`（内部字节 `{01,63,76,46,00,00}`，命中返回 `-EADDRNOTAVAIL`）。
- 示例（文档化的**本地自行设置的公用地址**，不是厂商 OUI/真实出厂地址；仓库不提供该文件）：`22:67:65:00:00:43`。也可按 `<XX:XX:XX:XX:XX:XX>` 格式换成自己的本地管理单播地址。每台设备应在本地创建，不要把真实出厂地址提交到公开仓库：

```bash
# 在目标设备上（root），按需替换示例地址
printf '22:67:65:00:00:43\n' > /vendor/etc/bluetooth/dandelion.bdaddr
chown 0:0 /vendor/etc/bluetooth/dandelion.bdaddr
chmod 0644 /vendor/etc/bluetooth/dandelion.bdaddr
```

驱动侧还要求内核蓝牙 HCI 支持上述 mgmt/user channel 语义、且 SELinux/权限允许 `bluetooth` 用户（rc 中 `user bluetooth group bluetooth`，带 `NET_ADMIN NET_RAW` capability）访问 `/dev/hci0` 之类的 HCI 设备。rc 已就绪；二进制由 `build.py` 产生，不随仓库分发。

## 构建与验证环境

这些脚本是项目当时在 `AOSP 13` 源码树 + WSL 环境使用的真实流程，已去除个人机器绝对路径，改为环境变量：

| 变量 | 默认值 | 使用者 / 说明 |
| --- | --- | --- |
| `AOSP_ROOT` | `$HOME/aosp` | `build.py`：AOSP 13 源码树根（需含 `packages/modules/Bluetooth/system/vendor_libs/linux/interface` 的 `bluetooth_hci.cc/.h`、`service.cc` 及预编译 Clang r450784d）；脚本会校验三个上游文件的 SHA-256 以确认 overlay 基线一致 |
| `AOSP_OUT` | `$AOSP_ROOT/../aosp-out/aosp` | `build.py`：Soong 输出根（`soong/.intermediates` 中生成的头文件、`host/linux-x86/bin/host_init_verifier` 等）；也可直接给验证通过时使用的独立 out 路径 |
| `ANDROID_NDK_HOME` | `/opt/android-ndk-r29` | `build.py`：NDK 根目录（取 `toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33`） |
| `ANDROID_NDK_LIB` | 上述 sysroot `.../android/33` | 直接覆盖 crt 对象/NDK 库所在目录（WSL 下可指向解压在 Windows 盘的 NDK） |
| `BT_FIRST_FRAME` | `<本目录>/first-frame` | `stage.py`/`test_android.py`：外部 `first-frame` 测试辅助目录，需含可导入的 `arm64_check.py`（提供 `APEX/BASE/BIONIC/TABLES/VENDOR_LIB/archive_file/linker_config/property_area/QEMU/QEMU_SHA`）及对应系统镜像/QEMU 文件；属于项目本地测试基础设施，未随仓库分发 |
| `BT_HOST_DISTRO` | `Ubuntu-24.04` | `verify.py`：调用 `wsl.exe -d` 在隔离网络命名空间运行 `check_host.sh`、`stage.py`、`test_android.py` 的宿主 WSL 发行版（需 g++ ASAN/UBSAN、`unshare`、`python3`、可访问的 binfmt/QEMU 环境） |
| `BT_BUILD_DISTRO` | `AOSP13-Build` | `verify.py`：装有 AOSP 13 构建环境的 WSL 发行版，以 root 跑 `build.py` |
| `BT_TEST_TMPDIR` | `${TMPDIR:-/tmp}/bt-hal-check.<pid>` | `check_host.sh`：宿主测试的临时目录，退出时清理测试程序与 fixture |
| `BT_QEMU_SCRATCH` | `<系统临时目录>/bt-hal-qemu` | `test_android.py`：chroot/QEMU 临时根目录的父目录（需足够空间放运行时库） |

因此：

- **常规编译**（只需 AOSP 13 环境）：设置 `AOSP_ROOT`、`AOSP_OUT`、`ANDROID_NDK_HOME`（或 `ANDROID_NDK_LIB`），在具备 Python 3 的 Linux/WSL AOSP 构建发行版中运行 `python3 -B build.py work-xxxxxxxx`。`build.py` 要求参数为 `work-` 加 8 位小写字母/数字/下划线，并在当前目录下的该工作目录生成叠加源、对象、`built.json` 等；`HERE` 取自脚本位置。成功会为 `android.hardware.bluetooth@1.1-service.btlinux`、`test_data`、`test_hidl` 打印大小与 SHA-256 并写 `built.json`。它不会把最终 ELF 放入源码目录（那是 `verify.py` 的 `candidate` 步骤）。
- **主机 C++ 单测**：在 Linux/WSL 中直接运行本目录的 `check_host.sh`（无需 AOSP；需支持 `-Wl,--wrap` 的 g++、ASAN/UBSAN 运行库）。按 `test_data.cpp` 断言，期望输出一行 `HCI_DATA_OK total=33 rejected=23 fd_delta=0 write_replay_guard=1` 且进程返回 0。这里 `02:01:67:12:34:56` 只是测试 fixture 用的本地管理地址，不是任何真实设备地址。
- **完整 `verify.py`** 是强耦合于当时环境的端到端验证编排（Windows 侧 `wsl.exe`、两个 WSL 发行版、`unshare --net`、隔离 mount/pid 的 chroot + QEMU、Redroid 用户数据镜像哈希等），不是仓库开箱即可运行的通用测试；需按上表准备 `first-frame` 外部辅助与两个发行版。它依次执行：`check_host.sh`（ASAN/UBSAN 输出须与 `test_data` 一致）→ `stage.py` 搭建运行时 → `build.py` 编译 → `test_android.py` 在 Android 13 用户态运行 `test_hidl`/`test_data`，最终断言 11 项测试、`host_init_verifier` 对 rc 校验通过、生成二进制不含测试关键字/测试地址且不包含 `socketpair` 等。由于 `first-frame` 与 Redroid 镜像不在本目录，无法仅凭本仓库独立复现该端到端结果；上面“真机 0 tombstone”等结论来自项目在目标设备上的实测记录。

本次整理实测：在 WSL Ubuntu 24.04（g++ 13.3.0，ASAN+UBSAN）运行 `BT_TEST_TMPDIR=/tmp/bt-hal-selfcheck bash check_host.sh`，通过并输出 `HCI_DATA_OK total=33 rejected=23 fd_delta=0 write_replay_guard=1`（退出码 0）；stderr 中的 `open fast phase3 done powered=...`、`open SUCCESS user channel verified` 及各拒绝/重试日志是模拟器按用例的预期跟踪。AOSP 目标的 `build.py`/`verify.py` 未在本次整理的环境（无 AOSP 树、无 Redroid 镜像/QEMU 运行时）重新链接或上机。

### 许可

- AOSP `vendor_libs/linux/interface`（`bluetooth_hci.cc/.h`、`service.cc`）为 Apache-2.0，来自操作者本机 AOSP 13 树，本仓库不复制这些上游文件。
- `bt_data.cpp/.h`、`btlinux_data.inc`、测试与脚本为项目的加固/验证代码，按原样收录（源文件内未附单独 SPDX 头）；再分发时请同时遵守 AOSP 上游许可。
