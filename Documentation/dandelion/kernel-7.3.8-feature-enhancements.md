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
