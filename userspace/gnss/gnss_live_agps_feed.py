#!/usr/bin/env python3
"""GNSS live feed into Android LocationManager with preloaded public BKG broadcast ephemeris.

Modes (`--mode`, default `cold_focus`):
- `cold_focus` (strongest on indoor weak signals):
  Native chip autonomous search (`cold=True`, no blind FE02 that could assert firmware), with:
  1) Preloaded today's BKG BRDC ephemeris into `d.nav` (orbits ready immediately on lock).
  2) Focused blind-search pool (max 12 PRNs instead of 24, so chip dwells/revisits strong candidates
     at 2x density): currently locked PRNs first, then PRNs with prior 0x40 locks or sustained
     pull-in (state 0x20+), then top-elevation remaining PRNs from BRDC at a transient coarse seed.
  3) Exact `FE03` byte-length fields (fixes stock `ogps.tail` hardcoded 0x2E length mismatch).
  4) Extra pure-pseudorange 3-satellite `solve_abs_alt` candidate check on every epoch with >=3
     simultaneous 0x40 locks (not restricted to %5 epochs), accepted only if pr_rms < 80 m and
     >=3 solutions within a 20 s window agree pairwise to < 3 km -> native ogps `report_cold_fix`
     handoff into EKF aided tracking. `prior` is never set.
  5) `batch_poll` runs in a real separate OS process (`spawn`) on Windows so heavy multi-epoch
     solving never stalls the 1 Hz engine loop.

Privacy: coarse seed and solution coordinates are never printed or saved. Android `dumpsys
location` output is redacted (`last location=` / `Location[...]`) before printing.

Usage:
  set DAND_OPENGPS_DIR=<path to opengps-mtk/opengps>   (or pass --opengps-dir)
  python gnss_live_agps_feed.py --fw-bin <local gps_fw_payload.bin> --seconds 360 --mode cold_focus
  (broadcast ephemeris is preloaded from today's public BKG BRDC RINEX via plain HTTP, or pass --brdc <local.rnx.gz>)
"""
import argparse
import collections
import datetime
import io
import json
import math
import multiprocessing
import os
import re
import struct
import subprocess
import sys
import threading
import time
import types
import urllib.request
from pathlib import Path

import numpy as np

_fcntl_stub = types.ModuleType("fcntl")
_fcntl_stub.ioctl = lambda *a, **k: (_ for _ in ()).throw(OSError(9, "not used"))
sys.modules.setdefault("fcntl", _fcntl_stub)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(os.environ.get("DAND_PERSIST930_DIR") or (HERE.parent.parent / "tools" / "persist930"))))

import adb_session as adb  # noqa: E402
import gnss_live_feed as glf  # noqa: E402

# Imported from the user's local opengps-mtk checkout inside main() after --opengps-dir is known.
ephem = None
STP_PORT = glf.STP_PORT
HAL_PORT = glf.HAL_PORT
CACHE_DIR = Path(os.environ.get("DAND_GNSS_CACHE_DIR") or (HERE / "cache"))


def redact_location_text(txt: str) -> str:
    out = re.sub(r"Location\[.*?\]", "Location[<present_redacted>]", txt)
    out = re.sub(r"lat=[-\d.]+,\s*lon=[-\d.]+", "coords=[redacted]", out)
    return out


def ensure_today_brdc():
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    for back in (0, 1):
        t = now - datetime.timedelta(days=back)
        y, d = t.year, t.timetuple().tm_yday
        name = f"BRDC00WRD_S_{y}{d:03d}0000_01D_MN.rnx.gz"
        local = CACHE_DIR / name
        if local.exists() and time.time() - local.stat().st_mtime < 21600:
            return str(local)
        url = f"http://igs.bkg.bund.de/root_ftp/IGS/BRDC/{y}/{d:03d}/{name}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = r.read()
            if data[:2] == b"\x1f\x8b" and len(data) > 20000:
                tmp = local.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(local)
                return str(local)
        except Exception:
            continue
    raise SystemExit("Could not download today's BRDC ephemeris from BKG over plain HTTP; pass --brdc <local.rnx.gz>")


def load_coarse_seed_in_memory():
    for url in ("http://ip-api.com/json/?fields=status,lat,lon", "https://ipwho.is/"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
            with urllib.request.urlopen(req, timeout=6) as r:
                obj = json.loads(r.read().decode("utf-8", "replace"))
            lat, lon = float(obj.get("lat")), float(obj.get("lon"))
            if abs(lat) <= 85 and abs(lon) <= 180 and not (lat == 0 and lon == 0):
                ecef = ephem.geo2ecef(lat, lon, 0.0)
                n = math.sqrt(sum(x * x for x in ecef))
                if 6.2e6 < n < 6.5e6:
                    del lat, lon, obj
                    return ecef, "ip_city_centroid"
        except Exception:
            pass
    return ephem.geo2ecef(31.233, 121.467, 0.0), "timezone_ref_city"


class RobustTcpChip(glf.TcpStpChip):
    def __init__(self, stpgps_mod, serial=None):
        self._eof = False
        super().__init__(stpgps_mod, serial=serial)

    def _reader(self):
        try:
            while not self.stop_r.is_set():
                d = self.sock.recv(16384)
                if not d:
                    break
                self.raw_q.put(d)
        except OSError:
            pass
        self._eof = True

    def recv(self, timeout):
        end = time.monotonic() + timeout
        while not self.q:
            if self._eof and self.raw_q.empty():
                raise ConnectionError("STP bridge TCP connection closed")
            self._pump()
            if self.q:
                break
            left = end - time.monotonic()
            if left <= 0:
                return None
            time.sleep(min(0.005, left))
        return self.q.popleft()


def main():
    global ephem
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=360)
    ap.add_argument("--max-fixes", type=int, default=5)
    ap.add_argument("--brdc", default=None, help="Local RINEX .rnx/.rnx.gz; default downloads today's public BKG BRDC over plain HTTP")
    ap.add_argument("--mode", choices=["cold_focus", "cold_ranked", "assisted"], default="cold_focus")
    ap.add_argument("--focus-max", type=int, default=12)
    ap.add_argument("--fw-bin", default=None, help="Local GPS firmware payload from extract_gps_fw.py (env DAND_GPS_FW_BIN)")
    ap.add_argument("--opengps-dir", default=None, help="Path to opengps-mtk 'opengps' Python package dir (env DAND_OPENGPS_DIR)")
    ap.add_argument("--serial", default=None, help="Android adb serial (env DAND_SERIAL; default sole online device)")
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB)")
    args = ap.parse_args()

    if args.adb:
        adb.configure(args.adb)
    ser = adb.android_serial(args.serial)
    sys.path.insert(0, str(Path(args.opengps_dir) if args.opengps_dir else glf.default_opengps_dir()))
    import stpgps
    import navmsg
    import ogps
    import ephem as _ephem
    import pvt
    ephem = _ephem

    brdc_path = args.brdc or ensure_today_brdc()
    rnx = ephem.load_rinex(brdc_path)
    nav = {"G": {}, "R": {}}
    for sv, lst in rnx["G"].items():
        nav["G"].setdefault(sv, []).extend(lst)
    nav["R"] = rnx.get("R", {})

    rx_seed, seed_source = load_coarse_seed_in_memory()
    print(f"[gnss_focus] BRDC loaded {Path(brdc_path).name} gps_svs={len(nav['G'])}; coarse seed source={seed_source} (not logged/saved)", flush=True)

    adb.run_adb_root_stdin(ser, "grep -q '^gps_drv ' /proc/modules && echo GPS_DRV_OK || insmod /vendor/lib/modules-930/gps_drv.ko\n", timeout=10)
    subprocess.run([adb.ADB, "-s", ser, "forward", f"tcp:{HAL_PORT}", f"tcp:{HAL_PORT}"], check=True, capture_output=True, timeout=10)

    link = glf.FeedLink()
    chip = None
    orig_stdout = sys.stdout

    class _NullStdout:
        def write(self, s):
            return len(s)
        def flush(self):
            pass
        def isatty(self):
            return False

    try:
        assert link.connect(), "cannot connect to phone GNSS HAL feed port 39421"
        _, pre_loc = adb.run_adb_root_stdin(ser, "pm grant com.dandelion.liveview android.permission.ACCESS_FINE_LOCATION 2>/dev/null\n"
                                                "pm grant com.dandelion.liveview android.permission.ACCESS_COARSE_LOCATION 2>/dev/null\n"
                                                "am force-stop com.dandelion.liveview\nsleep 1\n"
                                                "input keyevent KEYCODE_WAKEUP\nwm dismiss-keyguard\n"
                                                "am start -a android.intent.action.MAIN -n com.dandelion.liveview/.MainActivity --ez gnss_test true\n"
                                                "sleep 4\n"
                                                "dumpsys location | sed -n '/gps provider:/,/mBatchingEnabled/p' | head -n 8\n", timeout=20)
        print("[gnss_focus] Android GPS subscription active before engine:\n" + redact_location_text(pre_loc), flush=True)

        chip = RobustTcpChip(stpgps, serial=ser)
        chip.request(0xFE08, bytes.fromhex(glf.CFG_HEX), 0xFE31, tries=4, timeout=0.6)
        fw = glf.load_fw_payload(args.fw_bin)
        lens = glf.plan_fw(fw)
        assert lens == glf.EXPECTED_FRAGS and sum(lens) == glf.FW_PAYLOAD_LEN
        off = 0
        for i, ln in enumerate(lens):
            idx = (i + 1).to_bytes(2, "little")
            chunk = fw[off:off + ln]
            off += ln
            chip.request(0xFE0C, idx + chunk, 0xFE32, tries=4, timeout=1.0, match=idx)
        chip.send(0xFE05, bytes.fromhex("3200000100"))
        t_r0 = time.monotonic()
        ready = False
        while time.monotonic() - t_r0 < 4.0:
            f = chip.recv(max(0.01, 4.0 - (time.monotonic() - t_r0)))
            if f and f.mtype in (0xFE42, 0xFE2C):
                ready = True
                break
        assert ready, "GPS core ready frame not received"

        forwarder = glf.NmeaFixForwarder(link, args.max_fixes)
        ogps.print = lambda *a, **k: None
        _real_ctx_get = multiprocessing.get_context
        ogps.mp.get_context = lambda _name, _g=_real_ctx_get: _g("spawn")

        d = ogps.Daemon(chip, nav, rx_seed, io.StringIO())
        d.store = navmsg.NavStore(nav, None)
        d.alm = navmsg.AlmanacStore(None)
        d.state = None
        d.save_state = lambda: None
        d.nmea = forwarder
        d.glonass = False
        d.fe10_c0, d.fe10_c1 = 0.0, 0.475
        d.fe01_drift = 0x0F8D
        if args.mode == "assisted":
            d.cold = False
            if hasattr(d, "prior"):
                delattr(d, "prior")
        else:
            d.cold = True
            d.coarse = rx_seed

        t_gp = ogps.now_gpst()
        prn_el = []
        for sv in range(1, 33):
            p = ephem.predict(nav, "G", sv, t_gp, tuple(rx_seed))
            el = float(p["el"]) if p else -90.0
            prn_el.append((sv, el))
        prn_el.sort(key=lambda x: -x[1])
        ranked_prns = [sv for sv, _ in prn_el]

        # Per-PRN history stats updated each epoch from current epoch_meas BEFORE ogps clears them
        lock_tot = collections.Counter()
        pull_tot = collections.Counter()
        max_cn0_prn = {}
        last64_mono = {}

        if args.mode == "cold_ranked":
            d.almanac_order = lambda: ranked_prns

        focus_pool_info = {"list": []}
        if args.mode == "cold_focus":
            def focus_search_list():
                now = time.monotonic()
                active_lock = [sv for sv in range(1, 33) if sv in last64_mono and now - last64_mono[sv] < 4.0]
                active_lock.sort(key=lambda sv: (-lock_tot[sv], sv))
                proven = []
                for sv in range(1, 33):
                    if sv in active_lock:
                        continue
                    if lock_tot[sv] >= 2 or pull_tot[sv] >= 8:
                        proven.append(sv)
                proven.sort(key=lambda sv: (-(lock_tot[sv] * 3 + pull_tot[sv]), -(max_cn0_prn.get(sv, 0.0)), sv))
                out = []
                for sv in active_lock + proven + ranked_prns:
                    if sv not in out:
                        out.append(sv)
                out = out[:args.focus_max]
                focus_pool_info["list"] = out
                return out
            d.search_list = focus_search_list

            def tail_exact(svlist, search=None):
                c = d.c
                c.send(0xFE03, bytes([0, len(svlist)]) + b"".join(svlist))
                if "fe03b" not in ogps.OMIT:
                    if search:
                        c.send(0xFE03, bytes([1, (2 * len(search)) & 0xFF]) + b"".join(bytes([sv, 1]) for sv in search))
                    else:
                        c.send(0xFE03, b"\x01\x00")
                if d.epochs == 0 and "fe04" not in ogps.OMIT and not d.cold:
                    c.send(0xFE04, b"\xff" * 28)
                if "fe08" not in ogps.OMIT:
                    c.send(0xFE08, bytes.fromhex("060010a8e803ffffffff"))
                    if d.epochs == 0:
                        c.send(0xFE08, bytes.fromhex("10001000"))
                if "fe1c" not in ogps.OMIT:
                    c.send(0xFE1C, b"")
                if "fe0529" not in ogps.OMIT:
                    c.send(0xFE05, b"\x29\x00")
                d.epochs += 1

            d.tail = tail_exact

            # Extra consensus solver (pure pseudorange solve_abs_alt + 20s sliding window <3km agreement)
            orig_solve = d.solve
            recent_sols = []
            cons_state = {"hits": 0, "cand_tested": 0, "cand_pass_rms": 0, "handoff_done": False}

            def focus_solve():
                ms_now = [dict(m) for m in d.epoch_meas if m.get("state") == 64 and m.get("sv") in d.nav["G"]] if d.cold else []
                t_rx_now = d.T
                orig_solve()
                if not d.cold or cons_state["handoff_done"] or len(ms_now) < 3:
                    return
                cons_state["cand_tested"] += 1
                try:
                    s = pvt.solve_abs_alt(ms_now, d.nav, t_rx_now + 0.075, iters=15)
                except Exception:
                    s = None
                if not s:
                    return
                res = s.get("resid")
                if res is None or len(res) == 0:
                    return
                pr_rms = float(np.sqrt(np.mean(np.asarray(res, dtype=float) ** 2)))
                x = np.asarray(s["pos"], dtype=float)
                nx = float(np.linalg.norm(x))
                if not (pr_rms < 80.0 and 6.3e6 < nx < 6.45e6):
                    return
                _, _, h = ephem.ecef2geo(*x)
                if abs(h) > 6000.0:
                    return
                cons_state["cand_pass_rms"] += 1
                now_m = time.monotonic()
                recent_sols.append((now_m, x, pr_rms, tuple(sorted(s.get("used", [])))))
                while recent_sols and now_m - recent_sols[0][0] > 20.0:
                    recent_sols.pop(0)
                # Find a group of >=3 pairwise-close solutions (<3 km) within the 20s window
                best_grp = []
                for i in range(len(recent_sols)):
                    grp = [recent_sols[i]]
                    for j in range(i + 1, len(recent_sols)):
                        if all(float(np.linalg.norm(recent_sols[j][1] - g[1])) < 3000.0 for g in grp):
                            grp.append(recent_sols[j])
                    if len(grp) > len(best_grp):
                        best_grp = grp
                if len(best_grp) >= 3:
                    pos_mean = np.mean([g[1] for g in best_grp], axis=0)
                    lat, lon, h_mean = ephem.ecef2geo(*pos_mean)
                    med_pr = sorted(g[2] for g in best_grp)[len(best_grp) // 2]
                    cons_state["hits"] += 1
                    cons_state["handoff_done"] = True
                    sys.stdout = orig_stdout
                    print(f"[gnss_focus] VERIFIED_CONSENSUS_3_OF_{len(best_grp)} pr_rms_median={med_pr:.1f}m used={best_grp[0][3]} -> ogps report_cold_fix handoff (coords suppressed)", flush=True)
                    sys.stdout = _NullStdout()
                    d.rx = pos_mean
                    d.cold = False
                    d.clock_ok = False
                    d.came_from_cold = True
                    d.no_lock = 0
                    d.report_cold_fix(lat, lon, h_mean)

            d.solve = focus_solve

            orig_visible = d.visible
            def ranked_visible(t):
                out = list(orig_visible(t) or [])
                out.sort(key=lambda x: -(x[1].get("el", 0.0)))
                return out
            d.visible = ranked_visible
            cons_box = cons_state

        orig_on_epoch = d.on_epoch
        epoch_box = {"n": 0, "max_cn0": 0.0, "max_tracked": 0, "max_locked_epoch": 0, "sv_sent": 0, "clock_ok_seen": False}
        prn_cn0_max = {}

        def wrapped(ms):
            epoch_box["n"] += 1
            try:
                # Update per-PRN focus stats from current epoch_meas before ogps consumes it
                for m in d.epoch_meas:
                    sv = int(m.get("sv", 0))
                    st = int(m.get("state", 0))
                    cn = float(m.get("cn0", 0.0))
                    if st == 64:
                        lock_tot[sv] += 1
                        last64_mono[sv] = time.monotonic()
                    elif st >= 0x20:
                        pull_tot[sv] += 1
                    if cn > max_cn0_prn.get(sv, 0.0):
                        max_cn0_prn[sv] = cn
                meas = list(d.last.values()) if d.last else []
                now_m = time.monotonic()
                fresh = [m for m in meas if now_m - m.get("seen", 0) < 4.0]
                if len(fresh) > epoch_box["max_tracked"]:
                    epoch_box["max_tracked"] = len(fresh)
                for m in fresh[:32]:
                    cn0 = float(m.get("cn0", 0.0))
                    st = int(m.get("state", 0))
                    if cn0 > epoch_box["max_cn0"]:
                        epoch_box["max_cn0"] = cn0
                    sv = int(m.get("sv", 0))
                    if cn0 > prn_cn0_max.get(sv, 0.0):
                        prn_cn0_max[sv] = cn0
                    used = 1 if st == 64 else 0
                    if cn0 > 3.0 and 1 <= sv <= 32:
                        if link.send(f"SV {sv} {cn0:.1f} {used}"):
                            epoch_box["sv_sent"] += 1
            except Exception:
                pass
            orig_on_epoch(ms)
            if bool(d.clock_ok):
                epoch_box["clock_ok_seen"] = True
            if int(d.locked or 0) > epoch_box["max_locked_epoch"]:
                epoch_box["max_locked_epoch"] = int(d.locked or 0)

        d.on_epoch = wrapped
        for hx in ogps.INIT_FE05:
            if d.cold and hx == "1900000300":
                continue
            chip.send(0xFE05, bytes.fromhex(hx))

        t_start = time.monotonic()
        err_box = []
        def run_engine():
            try:
                d.run(args.seconds)
            except Exception as e:
                err_box.append(repr(e))

        et = threading.Thread(target=run_engine, daemon=True)
        et.start()
        last_status = time.monotonic()
        while et.is_alive() and (time.monotonic() - t_start) < args.seconds:
            time.sleep(1.0)
            if args.max_fixes and forwarder.fixes_forwarded >= args.max_fixes:
                break
            if time.monotonic() - last_status >= 20:
                last_status = time.monotonic()
                sys.stdout = orig_stdout
                top_locks = sorted(lock_tot.items(), key=lambda kv: -kv[1])[:8]
                extra = ""
                if args.mode == "cold_focus":
                    extra = f" pool={focus_pool_info['list']} cons_tested={cons_box['cand_tested']} cons_rms_pass={cons_box['cand_pass_rms']}"
                print(f"[gnss_focus] t={time.monotonic()-t_start:.0f}s epochs={epoch_box['n']} cold={d.cold} locked_now={d.locked} max_locked={epoch_box['max_locked_epoch']} max_tracked={epoch_box['max_tracked']} max_cn0={epoch_box['max_cn0']:.1f} top_locks={top_locks} sv_sent={epoch_box['sv_sent']} real_fixes={forwarder.fixes_forwarded} bad_crc={chip.bad_crc}{extra}", flush=True)
                sys.stdout = _NullStdout()

        sys.stdout = orig_stdout
        if err_box:
            print("[gnss_focus] Engine error:", err_box[0], flush=True)

        _, loc_dump = adb.run_adb_root_stdin(ser, r'''
echo "=== GPS PROVIDER ==="
dumpsys location | sed -n '/gps provider:/,/mBatchingEnabled/p' | head -n 14
echo "=== GNSS KPI ==="
dumpsys location | sed -n '/GNSS_KPI_START/,/GNSS_KPI_END/p' | head -n 14
echo "=== LiveView GNSS LOGS ==="
logcat -d -s LiveViewGnss | grep -E 'GNSS_FIX|FIRST_FIX|SV_STATUS' | tail -n 10
echo "=== HAL KMSG ==="
dmesg | grep 'GNSSHAL' | tail -n 18
''', timeout=20)
        print("[gnss_focus] Android side evidence (redacted):\n" + redact_location_text(loc_dump), flush=True)

        summary = {
            "mode": args.mode,
            "brdc_file": Path(brdc_path).name,
            "brdc_preloaded_svs": len(nav["G"]),
            "coarse_seed_source": seed_source,
            "elapsed_s": round(time.monotonic() - t_start, 1),
            "epochs": epoch_box["n"],
            "clock_ok_reached": epoch_box["clock_ok_seen"],
            "max_cn0": round(epoch_box["max_cn0"], 1),
            "max_tracked_svs": epoch_box["max_tracked"],
            "max_locked": epoch_box["max_locked_epoch"],
            "top_prn_lock_epochs": sorted(lock_tot.items(), key=lambda kv: -kv[1])[:12],
            "sv_msgs_sent_to_hal": epoch_box["sv_sent"],
            "real_fixes_forwarded": forwarder.fixes_forwarded,
            "fe29_frames": chip.counts.get("fe29", 0),
            "bad_crc": chip.bad_crc,
            "coordinates_logged_or_saved": False,
        }
        print("[gnss_focus] FINAL_SUMMARY " + json.dumps(summary), flush=True)
    finally:
        sys.stdout = orig_stdout
        link.close()
        if chip:
            chip.close()
        for p in (STP_PORT, HAL_PORT):
            subprocess.run([adb.ADB, "-s", ser, "forward", "--remove", f"tcp:{p}"], capture_output=True, timeout=10)
        time.sleep(2)
        _, post = adb.run_adb_root_stdin(ser, f"pgrep -x {glf.BRIDGE_DEV_NAME} || echo BRIDGE_EXITED_CLEAN\ndmesg | grep 'WMT turn off GPS' | tail -n 1\n", timeout=15)
        print("[gnss_focus] Cleanup:\n" + post, flush=True)
        _, rec = adb.run_adb_root_stdin(ser, "am force-stop com.dandelion.liveview\nsleep 2\n"
                                           "input keyevent KEYCODE_SLEEP\n"
                                           "sleep 1\n"
                                           "settings put global stay_on_while_plugged_in 0\n"
                                           "settings put system screen_off_timeout 60000\n"
                                           "echo \"BRIGHT=$(cat /sys/class/backlight/14014000.dsi.0/brightness) TOMB=$(ls -t /data/tombstones | head -n 1)\"\n"
                                           "dumpsys power | grep mWakefulness=\n", timeout=30)
        print("[gnss_focus] Clean exit (camera preview NOT restarted, screen asleep):\n" + rec, flush=True)


if __name__ == "__main__":
    main()
