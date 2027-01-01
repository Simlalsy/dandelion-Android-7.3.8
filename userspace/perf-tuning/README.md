# Runtime performance tuning (`userspace/perf-tuning`)

Two idempotent root-owned drop-ins applied at `sys.boot_completed=1` via the same proven vendor
init trigger used by `zz930-liveview.rc`:

| Target | Mode | SHA-256 |
|---|---|---|
| `/vendor/bin/zz930-perf-tuning.sh` | 0755 | `067e03be91a04bb6ba3ae25636fb1f3dfa8bfb1241841e39b490ba0827bd4ffa` |
| `/vendor/etc/init/zz930-perf-tuning.rc` | 0644 | `20fd27ca9805f35b6542c1cf139314806f6b80aa0b984586bc6e34aacce7deff` |

## What it does

1. **ZRAM 2 GiB swap with LZ4 backend** (`/dev/block/zram0`, `vm.swappiness=100`,
   `vm.page-cluster=0`, `vm.watermark_scale_factor=50`). The `feat738` kernel also compiles the
   ZSTD zram backend; it remains selectable at runtime with
   `echo zstd > /sys/block/zram0/comp_algorithm` (LZ4 stays the default for lowest CPU cost on
   the Cortex-A53 cores).
2. **TCP socket buffers / backlog**: `net.core.rmem_max/wmem_max=4194304` (up from 256 KiB),
   `net.core.netdev_max_backlog=4096`, `tcp_rmem="4096 131072 4194304"`,
   `tcp_wmem="4096 65536 4194304"`. Android `netd` re-applies its own `tcp_rmem`/`tcp_wmem`
   values when a network connects, so the script waits up to 40 s for `wlan0` IPv4 and
   re-applies the larger buffers 3 s after the address appears.

It never touches audio, camera, GPU or WMT modules.

## Kernel features enabled but left opt-in (see `Documentation/dandelion/kernel-7.3.8-feature-enhancements.md`)

The `feat738` kernel builds in BBR, FQ, FQ-CoDel, CAKE, BFQ and ZSTD zram. Defaults remain
CUBIC + `mq/pfifo_fast` + `mq-deadline` because measured local Wi-Fi / eMMC results were mixed:

- Wi-Fi upload 8 MB phone→PC, median of 3 runs: CUBIC+default 49.9 Mbps / 111 ms avg RTT;
  BBR+FQ 40.1 Mbps / 71 ms; CUBIC+FQ-CoDel 43.4 Mbps / 76 ms; BBR+CAKE 37.3 Mbps / 101 ms.
- eMMC 4K O_DIRECT random read under 64 MB sequential O_DIRECT write load: `mq-deadline`
  avg 16.7 ms / p99 50.6 ms; BFQ avg 17.2 ms / p99 51.0 ms; kyber avg 16.3 ms / p99 51.6 ms.
- `policy4` (little cluster) `scaling_min_freq` is dynamically raised to `1179000` kHz by
  MediaTek `mediatek-cpufreq` `couple_req` (`couple_floor_khz`) while the big cluster is active;
  this is expected SoC coupling, not a bug, and is intentionally not overridden.

Opt-in commands (runtime, revert with `sysctl -w ...=cubic` / `tc qdisc replace dev wlan0 root mq`):

```sh
sysctl -w net.ipv4.tcp_congestion_control=bbr
tc qdisc replace dev wlan0 root fq        # or fq_codel / cake
echo bfq > /sys/block/mmcblk0/queue/scheduler
echo zstd > /sys/block/zram0/comp_algorithm   # after resetting zram
```

## Install / verify / rollback

```sh
sh install_device.sh install [--from-dir DIR] [--reboot]
sh install_device.sh verify
sh install_device.sh rollback [--reboot]
```

The installer performs a zero-write preflight on both targets (only absent or exact managed
SHA accepted; symlinks/non-regular/foreign files abort without writes), records the first
install state in `/data/vendor/perf_tuning_backup/manifest.tsv`, stages atomically and verifies
hashes and the executable bit. `tools/persist930/perf_tuning_layer.py` integrates cleanup with
`rollback_all.py` (fail-closed exact-SHA removal before base rollback).
