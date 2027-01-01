#!/system/bin/sh
# zz930 runtime performance tuning for Linux 7.3.8 on dandelion.
# Idempotent, runs at sys.boot_completed=1 as root. Never touches audio or camera.
PATH=/system/bin:/system/xbin:/vendor/bin:$PATH
LOG=/data/vendor/perf_tuning.log
mkdir -p /data/vendor 2>/dev/null || true
exec >>"$LOG" 2>&1
echo "=== zz930-perf-tuning start uptime=$(cut -d' ' -f1 /proc/uptime 2>/dev/null) ==="

# 1) 2 GiB ZRAM swap (LZ4 default backend; ZSTD is also built in and selectable)
if [ -e /sys/block/zram0/disksize ]; then
    cur=$(cat /sys/block/zram0/disksize 2>/dev/null || echo 0)
    if [ "$cur" != "2147483648" ]; then
        swapoff /dev/block/zram0 2>/dev/null || true
        echo 1 > /sys/block/zram0/reset 2>/dev/null || true
        echo lz4 > /sys/block/zram0/comp_algorithm 2>/dev/null || true
        echo 2147483648 > /sys/block/zram0/disksize 2>/dev/null || true
        mkswap /dev/block/zram0 >/dev/null 2>&1 || true
    fi
    if ! grep -q '^/dev/block/zram0' /proc/swaps 2>/dev/null; then
        swapon /dev/block/zram0 2>/dev/null || true
    fi
fi

# 2) VM tuning for compressed swap and reclaim
sysctl -w vm.swappiness=100 >/dev/null 2>&1 || true
sysctl -w vm.page-cluster=0 >/dev/null 2>&1 || true
sysctl -w vm.watermark_scale_factor=50 >/dev/null 2>&1 || true

# 3) Larger TCP socket buffers and backlog (4 MiB max vs 256 KiB default)
sysctl -w net.core.rmem_max=4194304 >/dev/null 2>&1 || true
sysctl -w net.core.wmem_max=4194304 >/dev/null 2>&1 || true
sysctl -w net.core.netdev_max_backlog=4096 >/dev/null 2>&1 || true
sysctl -w net.ipv4.tcp_rmem="4096 131072 4194304" >/dev/null 2>&1 || true
sysctl -w net.ipv4.tcp_wmem="4096 65536 4194304" >/dev/null 2>&1 || true

# Android netd re-applies its own tcp_rmem/tcp_wmem when Wi-Fi gets IPv4;
# wait briefly for wlan0 IPv4 (up to 40s) then re-apply so the larger buffers stick.
n=0
while [ "$n" -lt 20 ]; do
    if ip -4 addr show wlan0 2>/dev/null | grep -q "inet "; then
        sleep 3
        sysctl -w net.ipv4.tcp_rmem="4096 131072 4194304" >/dev/null 2>&1 || true
        sysctl -w net.ipv4.tcp_wmem="4096 65536 4194304" >/dev/null 2>&1 || true
        break
    fi
    sleep 2
    n=$((n+1))
done

echo "zram_disksize=$(cat /sys/block/zram0/disksize 2>/dev/null || echo NA) comp=$(cat /sys/block/zram0/comp_algorithm 2>/dev/null || echo NA)"
echo "swaps=$(tr '\n' ';' < /proc/swaps 2>/dev/null)"
echo "tcp_cc=$(cat /proc/sys/net/ipv4/tcp_congestion_control 2>/dev/null || echo NA) rmem_max=$(cat /proc/sys/net/core/rmem_max 2>/dev/null || echo NA)"
echo "PERF_TUNING_DONE"
