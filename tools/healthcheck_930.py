#!/usr/bin/env python3
"""Read-only post-boot healthcheck for dandelion 7.3.8 (#930) non-audio stack.

Runs read-only adb commands and prints a sanitized summary (no SSIDs, MACs,
serials, volume labels/UUIDs, private IPs or card filenames).

Usage:
  python3 tools/healthcheck_930.py                     # human-readable summary
  python3 tools/healthcheck_930.py --json              # JSON output
  python3 tools/healthcheck_930.py --serial <adb-ser>  # explicit adb serial
  python3 tools/healthcheck_930.py --require-asleep    # also fail if screen is awake
  python3 tools/healthcheck_930.py --max-tombstone tombstone_41

Exit codes: 0 = all required checks pass, 1 = a check failed, 2 = device/adb error.
Never writes to partitions, never mounts/unmounts, never opens cameras or audio.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_EXPECTED_BOOT_SHA = "425950a2e71bc34f83178781e141ca1d543d6393d35fdc514cf3e2c856a3dad5"
EXPECTED_RECOVERY_SHA = "4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551"


def redact_text(s: str) -> str:
    """Strip or mask SSIDs, MACs/BSSIDs, serial-like tokens, UUIDs, labels and IPv4 addresses."""
    if not s:
        return s
    s = re.sub(r'LABEL="[^"]*"', 'LABEL="<REDACTED>"', s)
    s = re.sub(r'fsLabel=\S*', 'fsLabel=<REDACTED>', s)
    s = re.sub(r'fsUuid=\S*', 'fsUuid=<REDACTED>', s)
    s = re.sub(r'UUID="[^"]*"', 'UUID="<REDACTED>"', s)
    s = re.sub(r'SSID:\s*"[^"]*"', 'SSID: "<REDACTED>"', s, flags=re.IGNORECASE)
    s = re.sub(r'ssid:\s*"[^"]*"', 'ssid: "<REDACTED>"', s, flags=re.IGNORECASE)
    s = re.sub(r'(?i)\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b', '<MAC>', s)
    s = re.sub(r'\b[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\b', '<UUID>', s)
    s = re.sub(r'\b[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}\b', '<UUID>', s)
    s = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', '<IP>', s)
    s = re.sub(r'(/sdcard)/[^\s,)\]};]*', r'\1/<PATH_REDACTED>', s)
    s = re.sub(r'((?:/storage|/mnt/(?:media_rw|user/\d+|runtime/[a-z]+))/[^\s/,)\]};]+)/[^\s,)\]};]+', r'\1/<PATH_REDACTED>', s)
    return s


def parse_ping_loss_and_avg(text: str):
    m_loss = re.search(r'(\d+(?:\.\d+)?)%\s+packet loss', text)
    loss = float(m_loss.group(1)) if m_loss else None
    m_rtt = re.search(r'(?:rtt|round-trip)\s+min/avg/max/[^\s=]+\s*=\s*[\d.]+/([\d.]+)/', text)
    avg_ms = float(m_rtt.group(1)) if m_rtt else None
    return loss, avg_ms


def parse_fstype_public_mount(dumpsys_mount_text: str):
    """Return dict of (state, fsType, hasVisibleFlag, pathIsStorage) for public volumes."""
    vols = []
    cur = None
    for ln in dumpsys_mount_text.splitlines():
        if ln.strip().startswith("VolumeInfo{public:"):
            cur = {"state": "", "fsType": "", "mountFlags": "", "path": ""}
            vols.append(cur)
            continue
        if cur is not None:
            if "type=PUBLIC" in ln or "state=" in ln or "fsType=" in ln or "path=" in ln:
                for k in ("state", "fsType", "mountFlags"):
                    m = re.search(rf'\b{k}=([^\s]+)', ln)
                    if m:
                        cur[k] = m.group(1)
                mp = re.search(r'\bpath=(\S+)', ln)
                if mp:
                    cur["path"] = mp.group(1)
    return vols


def extract_serials_from_adb_devices(text: str):
    out = []
    for ln in text.splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[1] == "device":
            out.append(parts[0])
    return out


class AdbRunner:
    def __init__(self, serial=None, timeout=20):
        self.serial = serial
        self.timeout = timeout

    def pick_serial(self):
        if self.serial:
            return self.serial
        p = subprocess.run(["adb", "devices"], capture_output=True, timeout=15)
        if p.returncode != 0:
            raise RuntimeError("adb devices failed")
        serials = extract_serials_from_adb_devices(p.stdout.decode("utf-8", "replace"))
        if not serials:
            raise RuntimeError("no online adb device found")
        self.serial = serials[0]
        return self.serial

    def root_sh(self, script: str) -> str:
        self.pick_serial()
        p = subprocess.run(
            ["adb", "-s", self.serial, "shell", "-T", "su", "0", "sh", "-s"],
            input=script.replace("\r\n", "\n").encode("utf-8"),
            capture_output=True, timeout=self.timeout,
        )
        return p.stdout.decode("utf-8", "replace")

    def shell_sh(self, script: str) -> str:
        self.pick_serial()
        p = subprocess.run(
            ["adb", "-s", self.serial, "shell", "-T", "sh", "-s"],
            input=script.replace("\r\n", "\n").encode("utf-8"),
            capture_output=True, timeout=self.timeout,
        )
        return p.stdout.decode("utf-8", "replace")


ROOT_SCRIPT = r'''
echo "=== BOOT_SHA ==="
sha256sum /dev/block/by-name/boot 2>/dev/null || sha256sum /dev/block/mmcblk0p33
echo "=== REC_SHA ==="
sha256sum /dev/block/by-name/recovery 2>/dev/null || sha256sum /dev/block/mmcblk0p2
echo "=== GPU_MODS ==="
grep -E '^(pvrsrvkm|pvr7_compat) ' /proc/modules
echo "=== WLAN_STATE ==="
cat /sys/class/net/wlan0/operstate 2>/dev/null
cat /sys/class/net/wlan0/carrier 2>/dev/null
echo "=== WIFI_SVC ==="
dumpsys wifi 2>/dev/null | grep -m 1 'Wi-Fi is'
echo "=== CONN ==="
dumpsys connectivity 2>/dev/null | head -n 120
echo "=== BT_STATE ==="
dumpsys bluetooth_manager 2>/dev/null | grep -m 1 'state:'
echo "=== CAM_SVC ==="
getprop init.svc.vendor.camera-provider-2-4
echo "=== CAM_COUNT ==="
dumpsys media.camera 2>/dev/null | grep -m 1 'Number of camera devices:'
echo "=== SUBDEV_PERMS ==="
ls -l /dev/v4l-subdev* 2>/dev/null
echo "=== SENSOR_PWR ==="
echo "HI=$(cat /sys/bus/i2c/devices/2-0020/power/runtime_status 2>/dev/null)"
echo "GC=$(cat /sys/bus/i2c/devices/4-003f/power/runtime_status 2>/dev/null)"
echo "DAC=$(cat /sys/bus/i2c/devices/2-000c/position 2>/dev/null)"
echo "=== GNSS_SVC ==="
getprop init.svc.vendor.gnss-dandelion
echo "=== GPS_BRIDGE_PID ==="
pidof zz930-gps-bridge 2>/dev/null || true
echo "=== POWER_SETTINGS ==="
echo "STAYON=$(settings get global stay_on_while_plugged_in 2>/dev/null)"
echo "TIMEOUT=$(settings get system screen_off_timeout 2>/dev/null)"
dumpsys power 2>/dev/null | grep mWakefulness=
echo "BRIGHT=$(cat /sys/class/backlight/14014000.dsi.0/brightness 2>/dev/null)"
echo "=== AUDIO_PERM ==="
appops get com.dandelion.liveview RECORD_AUDIO 2>/dev/null
echo "=== EXFAT_FS ==="
grep -c exfat /proc/filesystems
echo "=== SD_BLOCK_PRESENT ==="
[ -d /sys/block/mmcblk1 ] && echo yes || echo no
echo "=== SD_VOLUMES ==="
sm list-volumes public 2>/dev/null | wc -l
echo "=== DUMPSYS_MOUNT ==="
dumpsys mount 2>/dev/null
echo "=== TOMB_NEWEST ==="
ls -t /data/tombstones 2>/dev/null | head -n 1
echo "=== BATTERY ==="
dumpsys battery 2>/dev/null | grep -E 'level:|status:|USB powered:|AC powered:'
echo "=== CHARGER ==="
cat /sys/class/power_supply/bq256xx-charger/input_current_limit 2>/dev/null
'''

SHELL_SCRIPT = r'''
echo "=== ROUTE_HEX ==="
cat /proc/net/route
echo "=== NONROOT_SD_LS ==="
sd=$(ls -d /storage/* 2>/dev/null | grep -v -E '/storage/(emulated|self)$' | head -n 1)
if [ -z "$sd" ]; then
    echo "SD_PATH_ABSENT"
else
    ls -1 "$sd" >/dev/null 2>&1
    rc=$?
    cnt=$(ls -1 "$sd" 2>/dev/null | wc -l)
    echo "SD_LS_RC=$rc SD_LS_COUNT=$cnt"
fi
'''


def parse_gateway_from_dumpsys_connectivity(text: str, iface: str = "wlan0"):
    """Extract '0.0.0.0/0 -> <ip> <iface>' from Android dumpsys connectivity route lists."""
    for m in re.finditer(r'0\.0\.0\.0/0\s*->\s*(\d{1,3}(?:\.\d{1,3}){3})\s+(\S+)', text):
        gw, dev = m.group(1), m.group(2)
        if dev == iface and is_valid_ipv4(gw):
            return gw
    for m in re.finditer(r'0\.0\.0\.0/0\s*->\s*(\d{1,3}(?:\.\d{1,3}){3})', text):
        if is_valid_ipv4(m.group(1)):
            return m.group(1)
    return None


def is_valid_ipv4(s: str) -> bool:
    if not isinstance(s, str) or not re.fullmatch(r'\d{1,3}(?:\.\d{1,3}){3}', s):
        return False
    return all(0 <= int(part) <= 255 for part in s.split('.'))


def parse_default_gateway(proc_net_route: str, prefer_iface: str = "wlan0"):
    candidates = []
    for ln in proc_net_route.splitlines():
        cols = ln.split()
        if len(cols) < 4 or not re.fullmatch(r'[0-9A-Fa-f]{8}', cols[1]) or not re.fullmatch(r'[0-9A-Fa-f]{8}', cols[2]):
            continue
        try:
            flags = int(cols[3], 16)
        except ValueError:
            continue
        if cols[1].upper() == "00000000" and (flags & 0x2):  # RTF_GATEWAY
            h = cols[2]
            gw = ".".join(str(int(h[i:i + 2], 16)) for i in (6, 4, 2, 0))
            if is_valid_ipv4(gw) and gw != "0.0.0.0":
                candidates.append((cols[0], gw))
    for iface, gw in candidates:
        if iface == prefer_iface:
            return gw
    return candidates[0][1] if candidates else None


def _section(text, name):
    tag = f"=== {name} ==="
    start = text.find(tag)
    if start < 0:
        return ""
    rest = text[start + len(tag):]
    nxt = rest.find("\n=== ")
    if nxt < 0:
        return rest.strip()
    return rest[:nxt].strip()


def _first_sha(sec):
    m = re.search(r'\b([0-9a-fA-F]{64})\b', sec)
    return m.group(1).lower() if m else None




def evaluate_hardware_feature_set(features: set):
    must_have = {
        "android.hardware.camera.flash",
        "android.hardware.camera.front",
        "android.hardware.camera.autofocus",
        "android.hardware.touchscreen.multitouch.jazzhand",
    }
    must_not_have = {
        "android.hardware.sensor.accelerometer",
        "android.hardware.sensor.compass",
    }
    missing = sorted(must_have - features)
    unwanted = sorted(must_not_have & features)
    return {"ok": not missing and not unwanted, "missing": missing, "unwanted_present": unwanted}


def evaluate_hardware_features(pm_features_text: str):
    s = set()
    for ln in pm_features_text.splitlines():
        ln = ln.strip()
        if ln.startswith("feature:"):
            s.add(ln[len("feature:"):].strip())
    return evaluate_hardware_feature_set(s)

def run_healthcheck(runner: AdbRunner, expect_boot_sha: str = DEFAULT_EXPECTED_BOOT_SHA,
                    require_asleep: bool = False, max_tombstone: str = None,
                    require_hardware_features: bool = False) -> dict:
    rtxt = runner.root_sh(ROOT_SCRIPT)
    stxt = runner.shell_sh(SHELL_SCRIPT)
    gw_ip = parse_gateway_from_dumpsys_connectivity(_section(rtxt, "CONN")) or parse_default_gateway(_section(stxt, "ROUTE_HEX"))
    ping_loss, ping_avg = None, None
    if gw_ip and is_valid_ipv4(gw_ip):
        pout = runner.shell_sh(f"ping -c 2 -W 2 {gw_ip} 2>&1 | tail -n 4\n")
        ping_loss, ping_avg = parse_ping_loss_and_avg(pout)

    checks = []

    def add(name, ok, detail, severity="required"):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "severity": severity})

    boot_sha = _first_sha(_section(rtxt, "BOOT_SHA"))
    rec_sha = _first_sha(_section(rtxt, "REC_SHA"))
    add("boot_partition_sha", boot_sha == expect_boot_sha, f"sha={boot_sha}")
    add("recovery_partition_untouched", rec_sha == EXPECTED_RECOVERY_SHA, f"sha={rec_sha}")

    gm = _section(rtxt, "GPU_MODS")
    add("gpu_ddk_modules_loaded", "pvrsrvkm " in gm + " " and "pvr7_compat " in gm + " ", "pvrsrvkm and pvr7_compat present" if "pvrsrvkm" in gm and "pvr7_compat" in gm else "missing DDK module")

    wst = _section(rtxt, "WLAN_STATE").split()
    wifi_svc = _section(rtxt, "WIFI_SVC")
    wlan_up = any(x.lower() == "up" for x in wst) and "1" in wst and "Wi-Fi is enabled" in wifi_svc
    wifi_ok = wlan_up and (ping_loss == 0.0)
    add("wifi_link_and_ping", wifi_ok, f"wlan_up={wlan_up}, ping_loss_pct={ping_loss}, avg_ms={ping_avg}")

    bt_sec = _section(rtxt, "BT_STATE")
    bt_on = "state: ON" in bt_sec
    add("bluetooth_service_state", "state:" in bt_sec, f"bluetooth_state={'ON' if bt_on else 'other/off'}")

    cam_svc = _section(rtxt, "CAM_SVC")
    m_cnt = re.search(r'(\d+)', _section(rtxt, "CAM_COUNT"))
    cam_cnt = int(m_cnt.group(1)) if m_cnt else 0
    add("camera_provider_and_dual_cameras", cam_svc == "running" and cam_cnt == 2, f"provider={cam_svc}, cameras={cam_cnt}")

    spw = _section(rtxt, "SENSOR_PWR")
    m_dac = re.search(r'DAC=(\d+)', spw)
    dac = int(m_dac.group(1)) if m_dac else -1
    hi_susp = "HI=suspended" in spw
    gc_susp = "GC=suspended" in spw
    cam_idle = dac == 0 and hi_susp and gc_susp
    add("camera_idle_power_state", True, f"idle={cam_idle} (dac={dac}, hi_suspended={hi_susp}, gc_suspended={gc_susp})", severity="info")

    gnss_svc = _section(rtxt, "GNSS_SVC")
    bridge_pid = _section(rtxt, "GPS_BRIDGE_PID").strip()
    add("gnss_hal_service_idle", gnss_svc == "running" and bridge_pid == "", f"gnss_svc={gnss_svc}, bridge_running={bool(bridge_pid)}")

    ps = _section(rtxt, "POWER_SETTINGS")
    stayon = re.search(r'STAYON=(\d+)', ps)
    tmo = re.search(r'TIMEOUT=(\d+)', ps)
    awake = "mWakefulness=Awake" in ps
    bright_m = re.search(r'BRIGHT=(\d+)', ps)
    bright = int(bright_m.group(1)) if bright_m else -1
    ps_ok = (stayon and stayon.group(1) == "0") and (tmo and tmo.group(1) == "60000")
    if require_asleep:
        ps_ok = bool(ps_ok) and (not awake) and bright == 0
    add("power_policy_settings", ps_ok, f"stay_on={stayon.group(1) if stayon else '?'}, timeout_ms={tmo.group(1) if tmo else '?'}, awake={awake}, bright={bright}")

    ap = _section(rtxt, "AUDIO_PERM").lower()
    add("record_audio_denied", "deny" in ap and "allow" not in ap, f"appops={ap.strip()[:40]}")

    exfat_reg = _section(rtxt, "EXFAT_FS").strip() != "0" and bool(_section(rtxt, "EXFAT_FS"))
    sd_present = _section(rtxt, "SD_BLOCK_PRESENT") == "yes"
    if not sd_present:
        add("microsd_exfat_automount", True, "no SD card present in slot (skipped)", severity="info")
    else:
        vols = parse_fstype_public_mount(_section(rtxt, "DUMPSYS_MOUNT"))
        m_exfat = any(v["state"] == "MOUNTED" and v["fsType"] == "exfat" and "VISIBLE_FOR_WRITE" in v["mountFlags"] and v["path"].startswith("/storage/") for v in vols)
        m_ls = re.search(r'SD_LS_RC=(\d+)\s+SD_LS_COUNT=(\d+)', stxt)
        ls_rc = int(m_ls.group(1)) if m_ls else -1
        ls_cnt = int(m_ls.group(2)) if m_ls else -1
        add("microsd_exfat_automount", bool(exfat_reg and m_exfat and ls_rc == 0), f"exfat_in_kernel={exfat_reg}, vold_exfat_storage_mounted={m_exfat}, nonroot_ls_rc={ls_rc}, nonroot_ls_count={ls_cnt}")

    tomb = _section(rtxt, "TOMB_NEWEST").strip()
    tomb_ok = True
    if max_tombstone:
        m_a = re.search(r'tombstone_(\d+)', tomb)
        m_b = re.search(r'tombstone_(\d+)', max_tombstone)
        if m_a and m_b:
            tomb_ok = int(m_a.group(1)) <= int(m_b.group(1))
        else:
            tomb_ok = tomb <= max_tombstone
    add("tombstones_check", tomb_ok, f"newest={tomb}")

    bat = _section(rtxt, "BATTERY")
    lvl_m = re.search(r'level:\s*(\d+)', bat)
    st_m = re.search(r'status:\s*(\d+)', bat)
    iin_m = re.search(r'(\d+)', _section(rtxt, "CHARGER"))
    add("battery_charging_policy", True, f"level={lvl_m.group(1) if lvl_m else '?'}%, status={st_m.group(1) if st_m else '?'}, iin_limit_uA={iin_m.group(1) if iin_m else '?'}", severity="info")

    if require_hardware_features:
        ftxt = runner.root_sh("pm list features 2>/dev/null\n")
        fres = evaluate_hardware_features(ftxt)
        add("hardware_feature_flags_aligned", fres["ok"],
            f"missing={fres['missing']}, unwanted_present={fres['unwanted_present']}", severity="required")

    required_ok = all(c["ok"] for c in checks if c["severity"] == "required")
    return {
        "ok": required_ok,
        "serial_hash_prefix": None,  # deliberately do not output raw serial
        "checks": checks,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only sanitized healthcheck for dandelion #930 non-audio stack")
    ap.add_argument("--serial", default=None)
    ap.add_argument("--expect-boot-sha", default=DEFAULT_EXPECTED_BOOT_SHA)
    ap.add_argument("--require-asleep", action="store_true")
    ap.add_argument("--max-tombstone", default=None, help="e.g. tombstone_41 (fail if newer tombstone exists)")
    ap.add_argument("--require-hardware-features", action="store_true", help="Require dandelion feature XML alignment (camera.flash/front/autofocus, multitouch jazzhand, unavailable motion sensors)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    runner = AdbRunner(serial=args.serial)
    try:
        rep = run_healthcheck(runner, args.expect_boot_sha, args.require_asleep, args.max_tombstone, require_hardware_features=args.require_hardware_features)
    except (subprocess.TimeoutExpired, RuntimeError, OSError) as e:
        msg = redact_text(str(e))
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"HEALTHCHECK ERROR: {msg}")
        return 2

    if args.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        for c in rep["checks"]:
            tag = "PASS" if c["ok"] else ("INFO" if c["severity"] == "info" else "FAIL")
            if c["severity"] == "info" and c["ok"] is True and c["name"] == "camera_idle_power_state":
                tag = "INFO" if "idle=False" in c["detail"] else "PASS"
            print(f"[{tag}] {c['name']}: {c['detail']}")
        print("RESULT:", "ALL_REQUIRED_CHECKS_PASSED" if rep["ok"] else "SOME_REQUIRED_CHECKS_FAILED")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
