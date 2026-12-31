#!/usr/bin/env python3
"""Member of the dandelion-Android-7.3.8 persistent #930 tool set.

Minimal adb session helper shared by persist_device.py and the GNSS PC tools.
No machine-specific paths or serial numbers are stored here: adb comes from
DAND_ADB / PATH, the target comes from DAND_SERIAL or the sole online device.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess as sp
import sys
import time
from datetime import datetime, timezone

ADB = os.environ.get("DAND_ADB") or "adb"
SIZE = 67108864
BOOT = "/dev/block/mmcblk0p33"
REC = "/dev/block/mmcblk0p2"
ORIG219_SHA = "11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d"
REC_SHA = "4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551"


def configure(adb=None):
    global ADB
    if adb:
        ADB = str(adb)


def check(cond, msg):
    if not cond:
        raise RuntimeError(str(msg))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def raw_run(args, timeout=15, inp=None):
    try:
        p = sp.run([str(x) for x in args], capture_output=True, input=inp, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except sp.TimeoutExpired as e:
        return 124, e.stdout or b"", (e.stderr or b"") + b" [timeout]"


def adb(*args, timeout=15):
    p = sp.run([ADB, *[str(x) for x in args]], capture_output=True, stdin=sp.DEVNULL, timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.returncode, p.stdout[-200:], p.stderr[-200:]))
    return p.stdout


def sh(t, cmd, timeout=18):
    return adb("-t", t, "shell", "-n", "-T", cmd, timeout=timeout).decode("utf-8", "replace").strip()


def devices_l():
    rc, out, err = raw_run([ADB, "devices", "-l"], timeout=8)
    if rc != 0:
        raise RuntimeError(f"adb devices failed rc={rc}: {err.decode('utf-8', 'replace')[-300:]}")
    rows = []
    for ln in out.decode("utf-8", "replace").splitlines():
        if not ln.strip() or ln.startswith("*") or ln.startswith("List of devices"):
            continue
        parts = ln.split()
        if len(parts) >= 2:
            rows.append((parts[0], parts[1], ln))
    return rows


def find_android(serial=None):
    """Serial of the Android ('device' state) target: explicit/DAND_SERIAL wins, else the sole online device."""
    want = serial or os.environ.get("DAND_SERIAL")
    cands = [s for s, st, _ in devices_l() if st == "device"]
    if want:
        return want if want in cands else None
    return cands[0] if len(cands) == 1 else None


def android_serial(serial=None):
    s = find_android(serial)
    if not s:
        raise RuntimeError("no unique Android adb device in 'device' state; set DAND_SERIAL / --serial or connect one device")
    return s


def rec_transport():
    """Transport id of the recovery ADB target. A single recovery row is used automatically."""
    want = os.environ.get("DAND_SERIAL")
    recs = [(s, ln) for s, st, ln in devices_l() if st == "recovery"]
    if not recs:
        return None
    if len(recs) > 1:
        if not want:
            return None
        recs = [(s, ln) for s, ln in recs if s == want]
        if len(recs) != 1:
            return None
    m = re.search(r"transport_id:([1-9][0-9]*)", recs[0][1])
    if not m:
        raise RuntimeError(f"adb recovery row has no transport_id: {recs[0][1]}")
    return m.group(1)


def transport():
    return rec_transport()


def identity(t):
    cmd = ("getprop ro.product.device; getprop ro.product.model; getprop ro.bootmode; getprop ro.skyward.port; "
           "uname -r; id -u; readlink -f /dev/block/by-name/boot; readlink -f /dev/block/by-name/recovery; "
           "readlink -f /dev/block/by-name/userdata; blockdev --getsize64 /dev/block/mmcblk0p33; "
           "blockdev --getsize64 /dev/block/mmcblk0p2; cat /proc/sys/kernel/random/boot_id; "
           "cat /sys/class/power_supply/battery/capacity; cat /sys/class/block/mmcblk0p33/dev; "
           'grep -q " /tmp tmpfs " /proc/mounts && echo tmpfs; '
           'if grep -qE "mmcblk0p(33|41) | /data |/by-name/(boot|userdata) " /proc/mounts; then echo busy; else echo clear; fi')
    rows = sh(t, cmd, timeout=20).splitlines()
    check(len(rows) == 16 and rows[:11] == [
        "dandelion", "M2006C3LC", "recovery", "dandelion", "4.19.127-perf-g7288046673d5", "0",
        BOOT, REC, "/dev/block/mmcblk0p41", str(SIZE), str(SIZE)], ("identity", rows))
    check(re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", rows[11]) and
          40 <= int(rows[12]) <= 100 and rows[13].startswith("259:") and rows[14:] == ["tmpfs", "clear"],
          ("session guard", rows[11:]))
    return rows[11]


def run_adb_root_stdin(ser, script, timeout=90):
    """Run a shell script on Android as root through stdin; returns (rc, combined_output)."""
    rc, out, _ = raw_run([ADB, "-s", ser, "shell", "id -u"], timeout=8)
    uid = out.decode("utf-8", "replace").strip() if rc == 0 else ""
    cmd = ["sh", "-s"] if uid == "0" else ["su", "0", "sh", "-s"]
    try:
        p = sp.run([ADB, "-s", ser, "shell", "-T", *cmd], input=(script.rstrip("\n") + "\n").encode("utf-8"),
                   capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout.decode("utf-8", "replace") + "\n" + p.stderr.decode("utf-8", "replace"))
    except sp.TimeoutExpired as e:
        so = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        se = (e.stderr or b"").decode("utf-8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return 124, so + "\n" + se + "\n[timeout]"
