# Linux 7.3.8 kernel feature enhancements (`feat738`)

Build date: 2027-01-02 (UTC+8). Base kernel tree: Linux 7.3.8 with dandelion board support;
only additive algorithm/subsystem options were enabled in `configs/dandelion-7.3.8.config`.
Device tree was restored byte-for-byte to the verified exFAT baseline (`bringup_fdt_blob.h`
embedded DTB SHA-256 `a938838cd89f4565033955b353eee1c219e20a6f5594347b6d5c1080f3b94295`).

## Build artifacts

| Artifact | SHA-256 |
|---|---|
| `configs/dandelion-7.3.8.config` | `81500cebe1de456b32af73d0d71e9883ca2dee1295e4909c57956a6135542f64` |
| `arch/arm64/boot/Image` (50,130,952 B) | `9411afe5207a603cb933a766ecfc9abd4bc6d374a5bfc5faa8fba45d3a7bbf99` |
| packed 64 MiB boot image | `e8f3653a30202ef0498461512bc6d8ff6616849133803bbd1141bdd6f64f3cd5` |
| embedded DTB (unchanged) | `a938838cd89f4565033955b353eee1c219e20a6f5594347b6d5c1080f3b94295` |

Ramdisk, boot tail and cmdline are byte-identical to the stock `#219` reference; `p33` boot was
written temporarily only after full 64 MiB backup verification and `recovery` (`p2`, SHA-256
`4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551`) was never written.
Kernel UTS release stays `7.3.8-userxd+` with vermagic
`7.3.8-userxd+ SMP preempt mod_unload aarch64`; GPU/WMT module ABI is unchanged.

## Enabled options (diff vs `ef44cc3d...` baseline)

| Symbol | Before | After | 4.19 stock |
|---|---|---|---|
| `CONFIG_TCP_CONG_BBR` | not set | `=y` | not set |
| `CONFIG_NET_SCH_FQ` | not set | `=y` | not set |
| `CONFIG_NET_SCH_FQ_CODEL` | not set | `=y` | not set |
| `CONFIG_NET_SCH_CAKE` | not set | `=y` | not set |
| `CONFIG_IOSCHED_BFQ` | not set | `=y` | not set |
| `CONFIG_BFQ_GROUP_IOSCHED` | invisible | explicit not set | absent |
| `CONFIG_BLK_ICQ` | invisible | `=y` | absent |
| `CONFIG_ZRAM_BACKEND_ZSTD` | not set | `=y` | absent |
| `CONFIG_ZSTD_COMPRESS` | not set | `=y` | `=y` (zstd lib only, no zram backend) |
| `CONFIG_ZRAM_DEF_COMP_LZ4` | `=y` | unchanged | LZO default |

All existing ABI-relevant options (`SMP`, `PREEMPT_LAZY`, `MODULE_UNLOAD`, `LOCKDEP`, no
`MODVERSIONS`, `LOCALVERSION=-userxd`, `HZ=1000`, `EXFAT_FS`, `NLS_UTF8`) remain unchanged.
`LOCKDEP` must stay enabled so `struct mutex`/lockdep layouts match the prebuilt PowerVR DDK
(`pvrsrvkm.ko` / `pvr7_compat.ko`); custom ROMs reusing this kernel must not disable it blindly.

## On-device verification (feat738 booted on DAND168VNCRAW)

- `/proc/sys/net/ipv4/tcp_available_congestion_control`: `reno bbr bic cubic lp`.
- `tc qdisc replace dev lo root fq|fq_codel|cake`: all accepted (`cake` shown by older toybox
  `tc` as `[Unknown qdisc, optlen=140]` but kernel accepted the handle).
- `/sys/block/mmcblk0/queue/scheduler`: `none [mq-deadline] kyber bfq`.
- `/sys/block/zram0/comp_algorithm`: `[lz4] zstd` (both selectable; tested `zstd` selection).
- `pvrsrvkm`, `pvr7_compat`, `wlan_drv_gen4m`, `btmtk_wmt`, `gps_drv` all loaded; SurfaceFlinger
  GLES renderer `Imagination Technologies, PowerVR Rogue GE8320, OpenGL ES 3.2`; camera provider
  running with both sensors `suspended`; Wi-Fi connected and ping gateway / 223.5.5.5 0% loss.
- No new tombstones; kernel WARN in `pvr_counting_fence_timeline_force_complete` is the
  pre-existing process-exit cleanup warning also seen on stock.

## Benchmarks (measured on feat738, screen off)

### Wi-Fi upload phone → PC (8 MB, median of 3, TeraWrt AP, PC 192.168.10.106)

| Config | Median throughput | Median avg ping RTT |
|---|---|---|
| CUBIC + default (`mq/pfifo_fast`) | 49.93 Mbps | 111.25 ms |
| BBR + `fq` | 40.14 Mbps | 71.38 ms |
| BBR + `cake` | 37.34 Mbps | 100.75 ms |
| CUBIC + `fq_codel` | 43.38 Mbps | 76.25 ms |
| BBR + default qdisc (second session) | 44.27 Mbps | 94.25 ms |
| CUBIC + default qdisc (second session) | 46.67 Mbps | 87.50 ms |

Local strong-signal 802.11n measurements show a latency-under-load trade-off; defaults are
therefore kept at CUBIC + default qdisc. The features are available opt-in for lossy/long-RTT
networks. A single disconnect of TeraWrt occurred during the first benchmark session (AP-side
`ucReasonOfDisconnect:8`), not reproducible across 12 subsequent reps with repeated qdisc changes.

### eMMC I/O scheduler (`mmcblk0`, 4K O_DIRECT random read, 150 ops, under 64 MB O_DIRECT write)

| Scheduler | Idle avg / p50 (ms) | Under-load avg / p50 / p90 / p99 (ms) |
|---|---|---|
| `mq-deadline` (default) | 0.648 / 0.586 | 16.70 / 24.68 / 34.29 / 50.62 |
| `bfq` | 0.599 / 0.548 | 17.23 / 24.37 / 36.82 / 51.02 |
| `kyber` | 0.607 / 0.555 | 16.30 / 24.18 / 38.04 / 51.65 |
| `none` | 0.549 / 0.492 | 19.46 / 0.85 / 51.39 / 70.54 (higher tail) |

BFQ is available and functional but shows parity with `mq-deadline` on this single-queue eMMC
(25 MHz legacy timing), so `mq-deadline` remains default.

## eMMC high-speed caveat (important)

Attempting HS200 (192 MHz) on this Samsung eMMC (`mt6765_compat` has `.data_tune = false`)
caused silent read corruption (EXT4 orphan error, binder crashes, adbd stream corruption) and
was fully rolled back to the verified 25 MHz legacy baseline (`425950a2...` boot). Do not enable
HS200/HS400 without proper data/command tuning (`msdc_tune_data` / pad delay calibration).
52 MHz high-speed SDR/DDR remains a candidate for a future, separately verified experiment.

## Little-cluster `min_freq` note

`policy4` `scaling_min_freq` may read `1179000` when the big cluster is active: MediaTek
`mediatek-cpufreq` `couple_req` (`couple_floor_khz`) enforces a coupled floor on the other
cluster via `freq_qos_update_request`. This is expected SoC coupling; writing `400000` is
transiently accepted then re-raised while coupled. It is intentionally not persisted as a hack.

## Runtime persistence

`userspace/perf-tuning` applies ZRAM 2 GiB swap (LZ4) and VM/TCP sysctls at
`sys.boot_completed=1`; see its README for details and opt-in BBR/FQ/CAKE/BFQ/ZSTD commands.

## Display refresh and libcamera compiler-flag verification (2027-01-02)

### Physical display refresh (`/dev/fb0`) during UI scrolling

Earlier observations of ~6 Hz `/dev/fb0` changes were measured while a CPU soft-ISP camera preview was
running at low frame rate. Re-measured with a freestanding probe (`fbmon`, 4 KB FNV hash of row y=700
every ~2 ms for 3 s) while scrolling the Settings app with backlight 0: consecutive frame changes were
spaced ~16–17 ms apart (e.g. `331, 347, 381, 415, 449, 465, ...` ms), with 143 changes over 3000 ms
(~47.7 changes/s including app-startup and swipe gaps). `SurfaceFlinger` reports
`VSYNC period: 16666666 ns` and uses synthetic vsync while HWC hardware vsync is disabled. Conclusion:
the UI/vncserver/`/dev/fb0` path is not throttled to 6 Hz; the low physical update rate previously
seen came from the camera preview producer (~6 fps at full-resolution soft debayer), not the display.

### libcamera C++ optimization flags (`-O1` vs `-O2` vs `-O3`)

`userspace/hal/camera/build_libcamera.sh` originally compiled libcamera C++ with `-O1 -g0`.
Clean full builds of `-O2` and `-O3` were produced in fresh `DAND_WORK` directories from the same
`orient90` patch (`640a0952...`, later extended by parallel NV12 scaling, see below). An initial CPU-percentage-only comparison suggested `-O2`/`-O3`
changed CPU by only ~1% (that ratio was also distorted by double-counting `/proc/<pid>/stat` with
`/proc/<pid>/task/*/stat`). A follow-up **interleaved exact-fps A/B** (`O1 → O2 → O3 → O3 → O2 → O1`,
`threads: 8`, backlight 1, rear camera) measured actual frame rates over 8 s windows from
`dumpsys media.camera`:

| C++ flag | LiveView 1280×960 preview fps (2 runs) | Open Camera Camera2 preview fps (2 runs) |
| --- | --- | --- |
| `-O1` (original baseline) | 24.98, 24.91 (avg **24.95**) | 8.55, 8.66 (avg **8.61**) |
| `-O2` | 25.59, 26.32 (avg **25.96**) | 9.15, 9.28 (avg **9.22**) |
| `-O3` | 26.29, 26.49 (avg **26.39**, **+5.8%**) | 9.32, 9.18 (avg **9.25**, **+7.4%**) |

Result: `build_libcamera.sh` `COMMON` is updated to `-O3 -g0` and the corresponding clean `-O3`
libraries were persisted on the phone (later superseded by the PreviewFast build below; see last section):
- `libcamera-base.so` (223,240 B): `d71b5b3d57f5683163b0ee456aa63b6be1eaafadc710541d23cb195b2f987ca0`
- `libcamera.so` (3,325,824 B): `9bc613c07906c8f7ee345a4f3168cbb5f2e7503aa2938493301611aa235e79c2`
- `ipa_soft_simple.so` (492,616 B): `8f4379aa48c7054c633945f1d219fa1075bacc64cd56a90ef29ea2cd66a4c8bf`
- `camera.libcamera.so` → `/vendor/lib64/hw/camera.redroid.so` (857,208 B): `6141834dbe82c8bf3f1854aff87b01cf5ab020e655616be435092e3f81d2fdbf`

Post-deploy verification: graceful warm reboot into new `boot_id` retained all four library SHAs,
`p33`=`e8f3653a...`, `p2`=`4d39e59f...`, live preview smoke passed (>15 fps), zero new tombstones,
and repository `healthcheck_930.py --require-hardware-features` passed 14/14.

### Provider CPU% measurement correction and CPU soft-ISP thread tuning

Correction (2027-01-02): the "Provider proc CPU%" column in the compiler-flag table above
double-counted provider total CPU (it summed `/proc/<pid>/stat`, which already includes all
threads, plus every `/proc/<pid>/task/*/stat`). Corrected per-thread-only measurement for the
`-O1` baseline under the same Open Camera preview is ~290% total provider CPU (DebayerCpu four
threads ~67% each = ~270%, SWIspWorker ~10%, HwBinder ~9%). The DebayerCpu per-thread sums and the
relative `-O2`/`-O3` comparison (~1–1.5% lower DebayerCpu CPU) are unaffected; `-O1` remains kept.

`software_isp.threads` tuning (configuration-only, no rebuild; rear camera, accurate
`Frames produced` delta / 5.3 s window, front `suspended`, back `active`, no libcamera errors):

| `threads` | LiveView 1280×960 fps | Open Camera preview+13MP JPEG fps | Provider CPU% (LiveView / Open Camera) |
|---|---|---|---|
| 4 (old default) | 18.56 | 6.02 | ~249% / ~290% |
| 6 | 21.18 | 8.09 | — / ~418% |
| 8 (new default) | 24.37 (+31%) | 8.44 (+40%) | ~345% / ~446% |

Decision: switch default to `threads: 8` for smoother preview (especially third-party Camera2 apps
that keep a 13MP JPEG stream configured, forcing full-resolution soft debayer per frame). CPU use
rises but still leaves ~3.5 of 8 cores free; thermal management continues via the Thermal HAL.
The updated `configuration.yaml` SHA-256 is recorded in the camera README.


### CPU saturation and uClamp/cgroup-v2 cpu-controller investigation (2027-01-02)

With `threads: 8`, a live Open Camera preview (rear camera 640×480 preview + 13MP MJPEG stream,
backlight 1, screen awake) shows the whole system nearly saturated: toybox `top` reports
`800%cpu 468%user 12%nice 168%sys 106%idle 41%irq 6%sirq`; per-process: camera provider 473%,
SurfaceFlinger 35%, Open Camera 29%, vncserver 18%, HWC 6%, cameraserver 6%. Total busy ≈694% of
800% (≈87% utilization), leaving only ~1.3 cores idle. The 8.4 fps Open Camera preview is therefore
limited by aggregate CPU (8 DebayerCpu threads + system/display), not by an unexploited core count;
further improvement requires algorithmic reduction (avoid full-res debayer for preview-only frames
when a 13MP still stream is merely configured) or a working GPU debayer path.

uClamp/cgroup-v2 investigation: `/system/etc/task_profiles.json` defines `UClampMin`, `UClampMax`
and `UClampLatencySensitive` attributes, but the performance profiles (`HighPerformance`,
`MaxPerformance`, etc.) use `JoinCgroup` on the legacy v1 `cpu` controller. `/sys/fs/cgroup/cgroup.subtree_control`
contains only `cpuset`; runtime `echo +cpu > /sys/fs/cgroup/cgroup.subtree_control` fails (rc=1),
and `cpu.uclamp.min` is absent from root and `uid_*` cgroups. Enabling the cpu controller at boot
would require changing the init cgroup descriptor (`cgroups.json`) before Android starts, which is a
boot-risk change; it was not made. Vendor task_profiles therefore remain cpuset-only (`CpuSetCpus`
SetAttribute) plus TimerSlack/empty performance actions.


### Parallel NV12 scaling in DebayerCpu (2027-01-02)

Thread sampling during rear LiveView 1280×960 preview (threads=8, -O3) showed provider total CPU ~326% (not saturated) while `SWIspWorker` alone consumed ~50% and the eight `DebayerCpu` threads ~41–48% each. The serial work was `libyuv::NV12Scale(2104×1560 → 1280×960)` inside `DebayerCpu::process`. Added `DebayerCpuThread::scaleBand()`: when `needScale && threads_.size() > 1` and exact integer bands exist (`dstH % n == 0`, even band heights, `srcH*bandDstH % dstH == 0`, even source band height), NV12 scaling is split into bands and dispatched to the existing Debayer threads; otherwise the original single-threaded path is kept. For 1280×960 the code selects 6 bands of 160 output rows (260 source rows each, exact phase alignment).

Interleaved A/B (O3 → PAR → PAR → O3, rear LiveView 1280×960): single-thread scaling 26.26 / 26.49 fps (avg **26.37**) → parallel scaling 29.84 / 29.84 fps (avg **29.84**, **+13.2%**, at the ~30 fps sensor ceiling). `SWIspWorker` CPU 50.1% → 17.4%; Debayer threads ~41–48% → ~54–64%. Clean build `DAND_WORK=/root/swarm_work/cam_clean_par_scale`, patch SHA `c7576c24...`, 24 files; deployed 4 libraries above; warm reboot retained all SHAs, `p33`=`e8f3653a...`, `p2`=`4d39e59f...`, post-reboot LiveView >28 fps / Open Camera >8 fps smoke passed, zero new tombstones, healthcheck 14/14.

### PreviewFast fast-preview decimation path (2027-01-02)

Building on `threads: 8`, `-O3` and parallel NV12 scaling, PreviewFast avoids full-resolution 13MP CPU
debayer for preview-only frames when a large JPEG stream is merely configured in the session. It adds
`controls::PreviewFast` (set by HAL when the request has no `HAL_PIXEL_FORMAT_BLOB` output buffer):
`DebayerCpu` decimates the MTISP 10-bit source Bayer data 4× (`1048×780` from `4200×3120`) and debayers
that region into the top-left of the output buffer (output stride unchanged); `FrameMetadata.fastPreview`
instructs HAL `PostProcessorYuv` to scale from that fast region. Requests carrying a JPEG buffer and
small/scale-needed streams (such as LiveView 1280×960) keep the normal path.

- Clean full build `DAND_WORK=/root/swarm_work/cam_clean_fast_preview` (`STAGE=all rc=0` via original `setup_workdir.sh`),
  source `src/`/`include/` identical to worktree and patch replay.
- Patch `userspace/hal/camera/dandelion-libcamera.patch`: 96,089 B, 31 files, SHA-256
  `85b7964e6c8a117af6c0b41c330d55af16593c0639a2c5e532addad240c14823`.
- Current persisted 4 libraries on phone `/vendor` (SHA-256):
  - `libcamera-base.so` (223,256 B): `66294821cf8c3b998eb327abd629ddc1ec864e7b95fce483db8821a52a875a78`
  - `libcamera.so` (3,329,032 B): `bd6e550cdbe74b34ad5a6c41bf1c720bbdc8550dfb8298a561797f6010cc384b`
  - `ipa_soft_simple.so` (493,144 B): `a5dd5826f1e12e92a03d54cda98c7525658eb08f9652f4908f1fe39aa4fe543c`
  - `camera.libcamera.so` → `/vendor/lib64/hw/camera.redroid.so` (857,800 B): `01d49a9c0c413aac62bcadbe59b5580659b73b0d63c5216c42490921309fe792`

Measured on phone (rear camera, front suspended, zero new tombstones): Open Camera provider CPU dropped
from **479%–490% to 81%–83%** (~80% after warm reboot), preview fps rose from 9.14/9.30 to 9.91/10.02
(dark scene exposure-limited at 1/10s). Preview image NCC vs baseline 0.9493; LiveView rear preview still
29.81 fps; Open Camera continuous AF (`PASSIVE_FOCUSED`, `CONVERGED`) and 13MP JPEG (`4200×3120`, sharpness
125.0 vs 119.6 baseline) verified. With Open Camera `preference_lock_orientation=portrait` (needed while the
SCP accelerometer stack is absent so the app supplies rotation 90 instead of 0), 13MP JPEG EXIF Orientation
is tag 6 and upright. Verified persistent across a 98.2 s graceful warm reboot into new `boot_id` with
`p33`=`e8f3653a...`, `p2`=`4d39e59f...`, and `healthcheck_930.py` 14/14 `[PASS]`.

## nl80211 NLA_F_NESTED 兼容修复（Wi-Fi RSSI / 链路速率真实上报）

### 现象

feat738 内核上 Wi-Fi 连接与 PNO 正常，但 Android 13 框架 `dumpsys wifi` 中 `mWifiInfo` 一直显示 `RSSI: -127, Link speed: -1Mbps`，`logcat` 每 ~3 秒出现一次 `wificond: Failed to get NL80211_ATTR_STA_INFO` 与 `WifiNl80211Manager: Invalid signal poll result from wificond`；而同机 `iw dev wlan0 link` / `iw dev wlan0 station get <BSSID>`（libnl 掩码）能正确显示 `signal: -18 dBm`、`tx bitrate: 65.0 MBit/s`、`rx bitrate: 1.0 MBit/s`，说明 gen4m 驱动和 nl80211 查询本身正常。

### 根因

1. Linux 7.3.8 `include/net/netlink.h` 中 `nla_nest_start()` 自动写入 `attrtype | NLA_F_NESTED (0x8000)`；`net/wireless/nl80211.c` 有 33 处输出路径（含 `NL80211_ATTR_STA_INFO`、`NL80211_STA_INFO_BSS_PARAM`、`NL80211_STA_INFO_TID_STATS`、MLO links 等）使用 `nla_nest_start()`，而扫描结果 `NL80211_ATTR_BSS` 等 79 处历史代码特意使用 `nla_nest_start_noflag()`（头文件注释明确该函数用于保持未设置 `NLA_F_NESTED` 的历史 API 向后兼容，故扫描与 PNO 不受影响）。
2. Android 13 自带 `wificond` 的 `BaseNL80211Attr::GetAttributeImpl`（`system/connectivity/wificond/net/nl80211_attribute.cpp:77`）直接比较 `header->nla_type == attr_id`，未按 `NLA_TYPE_MASK (0x3fff)` 掩码；收到 `NL80211_ATTR_STA_INFO` 实际类型为 `0x802e`，与期望的 `0x002e` 不相等，判定属性缺失并返回失败（libnl 会掩码，所以 `iw` 正常）。

### 修复

- 在 `net/wireless/nl80211.c` 将全部 33 处 `nla_nest_start(` 替换为 `nla_nest_start_noflag(`（`nla_nest_start(` 33→0，`nla_nest_start_noflag(` 79→112），统一恢复 nl80211 历史线格式（与 4.19 兼容），不修改 wificond/框架/任何 Android 镜像。
- 内核 `.config` 逐字节不变（SHA-256 `81500cebe1de456b32af73d0d71e9883ca2dee1295e4909c57956a6135542f64`），嵌入 DTB 不变（`a938838cd89f4565033955b353eee1c219e20a6f5594347b6d5c1080f3b94295`），UTS `7.3.8-userxd+` / `#930 SMP PREEMPT`、GPU/WMT 模块 ABI 与 vermagic 不变；统一 diff 见 [nl80211-nla-nest-start-noflag.diff](nl80211-nla-nest-start-noflag.diff)。
- 新内核 `Image`：50,130,952 B，SHA-256 `d7964abd296bd245888b4dcb6d870a689a62e16f847b79925b028851ba2a3aab`；64 MiB `boot`：SHA-256 **`2a58190dd5db7f8c119a9a6af7759b0d29a20760a237a38ee37f5807b71e2b92`**（PC 工件 `orientation-work/trial930nlanoflag-boot.img`，ramdisk/tail/cmdline 与 #219/feat738 逐字节一致；写前完整 64 MiB 备份旧 feat738 `e8f3653a30202ef0498461512bc6d8ff6616849133803bbd1141bdd6f64f3cd5` 到 `orientation-work/p33_64m_backup_before_nla_noflag.img`）。

### 真机验证（优雅热重启）

- `zz930-reboot-android` 后 **102.0s** 回 `sys.boot_completed=1`；`p33` = `2a58190dd5db7f8c119a9a6af7759b0d29a20760a237a38ee37f5807b71e2b92`、`p2` = `4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551` 不变。
- GPU：`pvrsrvkm` + `pvr7_compat` 加载，`SurfaceFlinger` 报告 `GLES: Imagination Technologies, PowerVR Rogue GE8320, OpenGL ES 3.2 build 1.13@5776728`；WMT 模块 `wlan_drv_gen4m`/`wmt_chrdev_wifi`/`wmt_drv` 加载；相机 4 库 + `camera_hal.yaml` + `configuration.yaml` + `hi1337.yaml` 重启前后 SHA 逐字节一致，provider `running`、双摄 idle、VCM DAC=0。
- Wi-Fi：`mWifiInfo` 显示 **`RSSI: -18, Link speed: 65Mbps, Tx Link speed: 65Mbps, Rx Link speed: 65Mbps`**（此前恒为 `RSSI: -127, Link speed: -1Mbps`），`score: 60`；清空 logcat 后唤醒采样 14s，`Failed to get NL80211_ATTR_STA_INFO` 计数为 **0**；网关 `192.168.10.1` ping 3/3（0% 丢包，平均 29.7ms）、`223.5.5.5` ping 3/3（0% 丢包，平均 46.8ms）；熄屏 PNO RRO 仍启用。
- 蓝牙 `ON`；墓碑数保持 100（无新增）；测后 `mWakefulness=Asleep`、背光 0、`screen_brightness` 设置 50、`screen_off_timeout=60000`、`stay_on_while_plugged_in=0`；`tools/healthcheck_930.py` 使用 `--expect-boot-sha 2a58190dd5db7f8c119a9a6af7759b0d29a20760a237a38ee37f5807b71e2b92` 真机 **14/14 PASS**（`ALL_REQUIRED_CHECKS_PASSED`）。


## 后续增量：Android netfilter（`quota2` + `IDLETIMER`）内核更新

在 nl80211 noflag 内核（`2a58190d...`）基础上，新增 `xt_quota2` 与 `IDLETIMER --send_nl_msg` 支持（详见 [android-netfilter-alignment.md](android-netfilter-alignment.md)）：

- 新 `.config` SHA-256 `a6c307322706ef93119d07600d19373d1786a674e4f0530f71d78b994647d438`（仅新增 `CONFIG_NETFILTER_XT_MATCH_QUOTA2=y`），嵌入 DTB 不变（`a938838c...`），release `7.3.8-userxd+` 与 GPU/WMT ABI 不变。
- 新内核 `Image` SHA-256 `9bbdf0753bbb4182973ddc9844f524b7eb29e11334dfa60b83851ef63714e31a`；当前 64 MiB `boot`（`p33`）SHA-256 **`89f018f85808cbff235012cffd4f7ab5688bfd438e5f54ed180df4b78bfe9209`**。
- `tools/healthcheck_930.py` 默认期望 boot SHA 已同步更新为该值。
