#!/usr/bin/env python3
"""Robust reboot / wait helper that works around Windows `adb` stalling on USB UDC rebind.

Redroid's `t208-adb.sh` rebinds the USB UDC right at `sys.boot_completed=1`. On Windows this
frequently leaves `adb devices` empty even though Device Manager shows the adb interface OK,
until the host `adb` server is restarted.

Usage:
  python robust_adb_reboot.py --reboot-android   # graceful warm reboot + robust wait
  python robust_adb_reboot.py --wait-only        # just wait/repair host adb server until online
Target: --serial / DAND_SERIAL, otherwise the sole online Android adb device.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import adb_session as adb  # noqa: E402

ADB = adb.ADB


def restart_host_adb():
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/IM", "adb.exe"], capture_output=True, timeout=15)
    else:
        subprocess.run([ADB, "kill-server"], capture_output=True, timeout=15)
    time.sleep(2)
    subprocess.run([ADB, "start-server"], capture_output=True, timeout=15)


def find_online_serials():
    r = subprocess.run([ADB, "devices"], capture_output=True, text=True, timeout=10)
    out = []
    for ln in r.stdout.splitlines():
        p = ln.split()
        if len(p) >= 2 and p[1] == "device":
            out.append(p[0])
    return out


def wait_boot_completed(ser: str, timeout: int = 300):
    t0 = time.monotonic()
    last_kick = t0
    while time.monotonic() - t0 < timeout:
        try:
            devs = find_online_serials()
        except Exception:
            devs = []
        if ser in devs:
            try:
                _, out = adb.run_adb_root_stdin(ser, "getprop sys.boot_completed\nuname -v\n", timeout=15)
                if out.strip().startswith("1"):
                    # Give t208-adb.sh's UDC rebind a moment to settle, then refresh host adb cleanly
                    time.sleep(6)
                    restart_host_adb()
                    time.sleep(3)
                    for _ in range(12):
                        try:
                            if ser in find_online_serials():
                                _, out2 = adb.run_adb_root_stdin(ser, "getprop sys.boot_completed\nuname -v\n", timeout=15)
                                if out2.strip().startswith("1"):
                                    print(f"ONLINE serial={ser} after {time.monotonic()-t0:.1f}s: {out2.strip().splitlines()}", flush=True)
                                    return True
                        except Exception:
                            pass
                        time.sleep(2)
            except Exception:
                pass
        now = time.monotonic()
        if not devs and now - last_kick > 30:
            print(f"[robust_adb_reboot] no adb devices at {now-t0:.0f}s; restarting host adb server...", flush=True)
            try:
                restart_host_adb()
            except Exception:
                pass
            last_kick = now
        time.sleep(3)
    raise SystemExit(f"Timed out waiting for {ser} boot_completed after {timeout}s")


def main():
    ap = argparse.ArgumentParser(description="Graceful warm reboot on persistent #930 Android with host-adb recovery and boot_completed wait.")
    ap.add_argument("--serial", default=None, help="Android adb serial (default: DAND_SERIAL or sole online device)")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--reboot-android", action="store_true")
    g.add_argument("--wait-only", action="store_true")
    args = ap.parse_args()
    if args.adb:
        adb.configure(args.adb)
    global ADB
    ADB = adb.ADB
    ser = args.serial or os.environ.get("DAND_SERIAL") or adb.find_android()
    if not ser:
        raise SystemExit("no unique online Android adb device; pass --serial or set DAND_SERIAL")

    if args.reboot_android:
        print("Triggering graceful warm reboot via /vendor/bin/zz930-reboot-android ...", flush=True)
        try:
            adb.run_adb_root_stdin(ser, "sh /vendor/bin/zz930-reboot-android\n", timeout=12)
        except Exception as e:
            print(f"reboot trigger pipe closed (expected): {type(e).__name__}", flush=True)
        time.sleep(5)
        restart_host_adb()
    wait_boot_completed(ser, args.timeout)


if __name__ == "__main__":
    main()
