# GNSS PC 工具链与 `gps_bridge` 桥源码

本目录只含源码与文档：**不含任何 GPS 固件 `.bin`、`.so`、`.apk`、`.ko` 或编译出的 ELF**。固件是 MTK/厂商专有程序，须由用户从自己合法持有的设备文件本地提取；`opengps-mtk` 求解器也是外部 GPL 工程，需你本地单独获取，本仓库不打包。

## 1. 硬件与驱动数据通路

- 持久内核模块 `gps_drv.ko` 已由持久化清单安装到 `/vendor/lib/modules-930/`，`zz930hal-prep.sh` 开机 `insmod`。它创建 `/dev/stpgps`；打开该节点时由 WMT 给 GPS 核上电，并把 **GPIO91 外部 LNA 使能拉高**、打开 **`vcn28` 2.8V** 供电；关闭节点时自动下电。
- 手机端 `/vendor/bin/zz930-gps-bridge` 是单连接 TCP↔STP 桥（`127.0.0.1:39420`，源码 `gps_bridge.c`，只收源码，ELF 本地构建后放入本地工件 `persist/zz930-gps-bridge` 由 `persist_device.py --apply` 安装）。它只在有 PC 客户端连上后才打开 `/dev/stpgps`；PC 断开（`read()==0`）立即关闭 `/dev/stpgps` 自动下电。单次会话上限是 **`900000UL` 毫秒 = 15 分钟**（已核对源码第 129 行，不是旧版 240 s）。
- 主机引擎 `opengps` 经 `adb forward tcp:39420` 读 STP 帧；真实定位经 TCP `127.0.0.1:39421`（同样 adb forward）送入手机持久 GNSS AIDL HAL `zz930-gnss-service`（`android.hardware.gnss.IGnss/default`），由 `IGnssCallback.gnssLocationCb` 交给 Android `LocationManager` 的 `gps` provider，再供 passive/fused 使用。

```
MT6765 GPS 核 → /dev/stpgps → zz930-gps-bridge:39420 → [adb forward] → PC opengps 求解
      → 真实 fix → TCP 39421 → [adb forward] → 手机 zz930-gnss-service → Android LocationManager
```

## 2. 文件清单

| 文件 | 用途 |
|---|---|
| `extract_gps_fw.py` | 从用户本地合法持有的厂商 `libmnl.so` 提取 GPS 固件；严格校验后才写出纯 payload。 |
| `gnss_live_feed.py` | 基础实时喂入：`TcpStpChip`/`FeedLink`/`NmeaFixForwarder`、`CFG_HEX`（106 字节 `FE08` 硬件配置字，不是固件程序）、49 片拆包 `plan_fw`；基础冷启动引擎，把真实 NMEA fix 转成 HAL `LOC` 行并转发星况 `SV`。 |
| `gnss_live_gnss_only.py` | **推荐（GNSS 专用、绝不打开相机）**：默认保持 `gnss_test=true` 前台订阅（避免 Android 13 对后台 `{bg}` 监听者施加 30 分钟定位节流），懒加载 `numpy`/`opengps`，多求解器（多历元 `solve_batch2` 滑窗、`solve_abs_robust`、`solve_abs_alt`）在后台线程交叉验证后才投递真实 `LOC`；结束绝不重新拉起相机，而是关闭桥给 GPS 下电并熄屏。 | 
| `gnss_live_agps_feed.py` | AGPS/聚焦变体：预载公开 BKG 广播星历 + `cold_focus` 强星聚焦池（≤12 PRN）+ 精确 `FE03` 长度尾部 + 20 s 滑动窗内 ≥3 个独立伪距解彼此 <3 km 且 `pr_rms<80 m` 的三重一致才调用 `report_cold_fix` 交接 EKF；结束同样改为熄屏清理、不再重拉相机预览。 |
| `gnss_tcp_client.py` | 独立协议/星况观测：只输出帧计数、C/N0、锁定统计与 NMEA 类型计数到 PC JSON，不含坐标。 |
| `gps_bridge.c` | freestanding aarch64 静态桥源码（直接 Linux syscall，无 libc、无 mmap、无文件写入、无 `reboot` syscall）。 |
| `build_bridge.sh` / `btcp.sh` | 本地交叉编译脚本；输出默认 `./gps_bridge`（ELF 不入库）。 |
| `test_gnss_tools.py` | 离线自测：假固件拒写、截断输入拒写、`--help`、真实 `libmnl.so` 可选校验（payload SHA、49 片计划、tamper 被拒）。 |

## 3. 前置条件

- Windows/Linux Python 3.10+；运行 AGPS 脚本需要 `numpy`。
- 本机有 `adb`（`DAND_ADB` 或 PATH）。目标选择：`--serial <S>` 或环境变量 `DAND_SERIAL`；都没设时自动使用**唯一**处于 `device` 状态的在线设备。不要把真实序列号写进配置提交到仓库。
- 本地 `opengps-mtk/opengps` Python 包（外部 GPL 工程）：设置 `DAND_OPENGPS_DIR` 或每条命令传 `--opengps-dir <.../opengps-mtk/opengps>`，需含 `ephem.py`、`ogps.py`、`stpgps.py`、`navmsg.py`、`pvt.py`。
- 持久化层已由 `out/tools/persist930` 安装，手机已启动到 Android 且 `zz930-gnss-service` 在运行（HAL 的 AIDL 注册见持久层的 `zz930-gnss.xml/.rc`）。

## 4. GPS 使用流程

### 4.1 从你自己的 `libmnl.so` 提取固件（本地，仅一次）

`libmnl.so` 是你自己设备 MIUI vendor 分区的原厂文件；仓库不附带，也不把提取出的固件提交进 git。

```bash
python extract_gps_fw.py --libmnl /path/to/your/vendor/libmnl.so --out /path/to/local/gps_fw_payload.bin
```

工具从偏移 **`0x1d7b34`** 读取 **`0xf992`（63,890）字节**记录，逐项核对：

- 整条记录 SHA‑256 == `8e2eb1c2e65c3321ffc133bf7ef619a8c2c82926b1e183dc432a573dd6758165`
- 前 8 字节 == `c57c008004807b00`
- 末尾标签 == `MT6765_DSP_0015_0148`（含结尾 NUL）
- 去掉 8 字节头后的 63,882 字节 payload SHA‑256 == `065aca38ea66c88b179525844a5ff121e36234284caaa50f62dcb1ce81ff3523`

只有全部匹配才以临时文件+原子替换写出 `--out` 并打印两个 SHA；任何不符立即非零退出且**绝不创建/覆盖输出**。缺省的本地固件路径可用 `DAND_GPS_FW_BIN` 或 `--fw-bin` 指定（默认工具目录下 `gps_fw_payload.bin`）。各实时脚本的 `load_fw_payload()` 同样会校验 payload SHA 以及（若你传的是完整 63,890 字节记录）记录 SHA/头；`plan_fw()` 必须得到 49 片 `1400×4 + 700×4 + 1400×28 + 700×2 + 1400×10 + 882` 才是已验证的 MT6765_E1_0148 映像。

### 4.2 把真实定位送进 Android LocationManager（PC 端运行）

推荐先走 `cold_focus`（弱信号更强）：

```bash
export DAND_OPENGPS_DIR=/path/to/opengps-mtk/opengps
python extract_gps_fw.py --libmnl /path/to/libmnl.so --out ./gps_fw_payload.bin
python gnss_live_agps_feed.py --fw-bin ./gps_fw_payload.bin --seconds 360
```

在 Windows PowerShell 用 `$env:DAND_OPENGPS_DIR='...'` 等等价写法，或直接传 `--opengps-dir`。脚本会：

1. 读 `gps_fw_payload.bin` 并校验；确认/补 `gps_drv.ko`（持久模块应已自动加载）；建立 `adb forward tcp:39421`（以及桥的 `tcp:39420`）。
2. 启动 `/vendor/bin/zz930-gps-bridge`（`pkill -x` 旧实例后后台执行），加载 49 片固件、等待芯片 ready 帧；给 LiveView 补定位运行时权限并切到其 GNSS 测试界面，让 Android `gps` provider 订阅。
3. `cold_focus`：把公开 BKG 广播星历预载到求解器 `nav`；未给 `--brdc` 时自动下载当天 BRDC。芯片原生自主搜星，不盲发可能触发固件异常的 `FE02`；搜索池只保留 ≤`--focus-max 12` 个最强候选（当前锁定 PRN → 历史有锁定/牵引迹象的 PRN → BKG 最高仰角补足）。`FE03` 的字节长度字段按实际 `svlist` 精确填写（修正原 `ogps.tail` 硬编码长度失配）。每个 epoch 在 ≥3 颗同时锁定（state 0x40）时尝试纯伪距 `solve_abs_alt`；只有 `pr_rms < 80 m`、高度合理，且 **20 秒滑动窗**内至少 3 个相互两两 **<3 km** 的独立解（三重一致）才认为可信，调用 `ogps.report_cold_fix` 交给 EKF 跟踪；`prior` 从不设置。`batch_poll` 用真正独立的 `spawn` 子进程，避免多历元求解卡住 1 Hz 主循环。
4. 每个真实历元把 C/N0>3 的 `SV sv cn0 used` 发给 HAL 供星况显示；ogps 只在真实 fix（GGA qual=1）出现时把 WGS84 坐标、HDOP 估算精度、卫星数编码为 HAL `LOC` 行。`FINAL_SUMMARY` 只打印历元数、C/N0、锁定数、真实 fix 计数等，不打印坐标。
5. `finally` 关闭 HAL 馈送 socket 和 STP socket → 桥读到 EOF 立即关闭 `/dev/stpgps` → WMT 下电；移除 adb forward；`pgrep`/`dmesg` 核对桥已退出及 `WMT turn off GPS`；**关闭 LiveView（`am force-stop`）并熄灭屏幕**（绝不重新拉起相机预览，避免跑完 GNSS 后相机在后台空跑耗电发热）。

基础引擎（不带 AGPS/聚焦，仅冷启动原生搜索）也可用：

```bash
python gnss_live_feed.py --fw-bin ./gps_fw_payload.bin --seconds 120 --max-fixes 5
python gnss_tcp_client.py --fw-bin ./gps_fw_payload.bin --seconds 60 --opengps-dir <...>   # 只出星况/帧统计 JSON
```

`--max-fixes N` 用于收到 N 个真实 fix 后提前收尾（0=跑满 `--seconds`）。桥单会话最长 15 分钟；`--seconds 360` 在范围内，超时请重新运行（每次重新固件加载）。

弱信号物理建议（室内实测 C/N0 只有约 **20–28 dB-Hz** 时）：

- 20–28 dB-Hz 属于很弱的跟踪/MV 级信号，室内混凝土墙、金属窗框、人体遮挡会让卫星难以稳定进入 0x40 锁定。**首选把手机移到窗边**（玻璃尽量正对天空、避开金属纱窗/防盗网/金属窗台），或到阳台/室外；让手机背面天线区域朝向窗外天空，避免手握遮挡、避免放在铁桌/笔记本上。
- 室内靠窗静置优于走动；给足时间（`--seconds 360` 让 `cold_focus` 的聚焦池有多次停留与 20 s 滑动窗积累），保持充电与定位页面**前台常亮**。**重要（Android 13 后台定位节流实测）**：切勿按 HOME 把订阅 App 退到后台——Android 13 会把后台 `{bg}` 监听者的 1 s 定位请求自动节流到 **30 分钟**（`dumpsys location` 显示 `Request[@+30m0s0ms ...]`，HAL 收到 `setPositionMode minIntervalMs=1800000`）。用 `--ez gnss_test true` 前台订阅（或默认前台运行的 `gnss_live_gnss_only.py`）可在不打开相机的前提下避免该节流。信号长期低于约 20 dB-Hz 时通常只能看到牵引态而无法得到可信定位，这是物理限制，工具不会也不能凭空造定位。详见 [GNSS 专项报告](../../Documentation/dandelion/gnss-alignment.md)。
- 先用 `--mode cold_ranked`/默认或 `gnss_tcp_client.py` 观察星况与 C/N0，确认外部 LNA 上电（刚打开节点时 C/N0 显著上升）和固件 ready；若桥立即断开，检查 `dmesg` 中 WMT/GPS 上电日志、`/dev/stpgps` 与 `gps_drv`。

## 5. 隐私与真实性

- **不打印、不落盘任何坐标**：`gnss_live_feed.py` 与 `gnss_live_agps_feed.py` 的 `FINAL_SUMMARY`、进度行、清理输出只含计数/统计；对 Android `dumpsys location` 证据先经 `redact_location_text()` 把 `Location[...]`、`lat=…,lon=…` 等敏感文段脱敏后才显示（`gnss_live_agps_feed.py` 另有 GNSS KPI/LiveView 日志过滤）。`gnss_tcp_client.py` 只把帧计数、C/N0、状态直方图、NMEA 类型计数写到本地 `gnss_last_run_result.json`（可用 `--out` 改路径），`coordinates_saved` 恒为 `False`。ogps 的 stdout 在运行期被重定向到空写入器，防止其默认打印坐标。
- **不使用假定位**：`LOC` 只由 ogps 解析真实观测并经 GGA 质量位 `qual=1` 的真实 fix 生成；`cold_focus` 共识解也仅来自真实锁定卫星的伪距；未提供任何 mock/固定坐标注入路径。
- AGPS 启动时的粗种子来自公网 IP 城市质心（`ip-api.com`/`ipwho.is`，失败则回退一个仅用于搜星排序的时区参考点）。它**只存在内存中用于天线/仰角搜索范围**，从不打印、不落盘、更不会作为位置上报给 Android；最终 fix 只能由芯片实测产生。
- 脚本不含 Wi‑Fi SSID、BSSID、个人序列号或 Windows 个人路径；`DAND_SERIAL`/`--serial` 仅用于多设备时选择目标。公开的 RINEX/星历缓存不含用户位置。

## 6. 编译 `gps_bridge`（本地 ELF，不入库）

需要 Linux 交叉环境（Ubuntu 上 `clang-18`、`llvm-nm`、`file`），`gps_bridge.c` 是 freestanding aarch64 源码（无 libc、`-nostdlib -static -Os`，入口 `_start`，直接 `svc #0`）：

```bash
cd out/userspace/gnss
bash build_bridge.sh                 # 或 bash btcp.sh；默认输出当前目录 ./gps_bridge
# 等价的编译器调用：
clang-18 --target=aarch64-linux-gnu -nostdlib -static -fno-stack-protector -fno-builtin -Os -Wall -Wextra \
  gps_bridge.c -Wl,-e,_start -Wl,--build-id=none -o ./gps_bridge
test -z "$(llvm-nm -u ./gps_bridge)" && file ./gps_bridge
```

`btcp.sh` 用脚本所在目录定位 `gps_bridge.c`，输出默认为你运行命令的当前目录 `./gps_bridge`（也可 `bash btcp.sh /your/out/path`）。编译出的 ELF 是本地工件：持久安装时复制/改名为 `<work-dir>/persist/zz930-gps-bridge`（`persist_device.py` 以 0755 安装），**不要**把 ELF 提交到仓库。`gps_bridge.c` 只绑定 `127.0.0.1:39420`，等待客户端最多 120 s，之后单连接服务至多 900 s；客户端断开后立即关 `/dev/stpgps` 下电。

## 7. 自测

```bash
# 在 out/userspace/gnss 目录
python -m py_compile extract_gps_fw.py gnss_live_feed.py gnss_live_agps_feed.py gnss_live_gnss_only.py gnss_tcp_client.py test_gnss_tools.py
python test_gnss_tools.py -v
# 可选的真实数据校验（你不提供时自动 skip，公开 clone 不依赖）：
#   DAND_TEST_LIBMNL=<你的 libmnl.so> -> 真实提取 + payload SHA + plan_fw 49 片 + tamper 被拒
```

本次整理环境实测：离线假随机 1.9MB 文件、截断输入均被拒绝且未创建/覆盖输出，`--help` 正常；带本地 `libmnl.so` 时真实提取 payload 63,882 字节、SHA 与预期一致、`plan_fw` 49 片一致、篡改首字节被固件加载校验拒绝。未打包固件或 ELF。
