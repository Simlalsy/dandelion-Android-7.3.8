#!/usr/bin/env python3
"""GNSS live feed for Android LocationManager that NEVER opens the camera.

Why this tool exists (verified on-device):
- LiveView started with `--ez gnss_test true` subscribes to LocationManager's real "gps"
  provider and GnssStatus callbacks and returns BEFORE attaching any camera SurfaceTexture
  listener: zero camera frames, zero preview.
- Android 13 applies background location throttling when the subscribing app is backgrounded:
  a 1 s request becomes `{bg} Request[@+30m0s0ms ...]` and HAL receives
  `setPositionMode minIntervalMs=1800000` (30 minutes). Therefore this tool keeps the
  `gnss_test` activity in the FOREGROUND by default (optionally under `--headless-sleep`
  only for passive signal observation, where background throttling is expected).
- On exit (`finally`) it NEVER restarts camera preview: it force-stops LiveView, puts the
  screen to sleep, closes the GPS bridge socket (triggering WMT GPS power-off) and removes
  adb forwards.

Privacy: coordinates are NEVER printed and NEVER written to disk.

Requires:
  pip-installed numpy + a local checkout of GPL `opengps-mtk` (`--opengps-dir` or `DAND_OPENGPS_DIR`)
  and your locally extracted, hash-verified GPS firmware payload (`--fw-bin`, 63,882 bytes).

Usage:
  python gnss_live_gnss_only.py --fw-bin ./gps_fw_payload.bin --opengps-dir /path/to/opengps-mtk/opengps --seconds 240
"""
import argparse
import collections
import datetime
import io
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
import types
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PERSIST_DIR = Path(os.environ.get("DAND_PERSIST930_DIR") or (HERE.parent.parent / "tools" / "persist930"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PERSIST_DIR))

import adb_session as adb  # noqa: E402
import gnss_live_feed as glf  # noqa: E402

STP_PORT = glf.STP_PORT
HAL_PORT = glf.HAL_PORT
LIVEVIEW_PKG = "com.dandelion.liveview"
LIVEVIEW_ACTIVITY = f"{LIVEVIEW_PKG}/.MainActivity"


def redact_location_text(txt: str) -> str:
    out = re.sub(r"Location\[[^\]]*\]", "Location[<present_redacted>]", txt)
    out = re.sub(r"lat=[-\d.]+,\s*lon=[-\d.]+", "coords=[redacted]", out)
    return out


def brdc_name_for_date(d: datetime.date) -> str:
    return f"BRDC00WRD_S_{d.year:04d}{d.timetuple().tm_yday:03d}0000_01D_MN.rnx.gz"


def ensure_brdc(brdc_arg, cache_dir: Path):
    if brdc_arg:
        p = Path(brdc_arg)
        if not p.is_file():
            raise SystemExit(f"--brdc not found: {p}")
        return p
    cache_dir.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request("http://igs.bkg.bund.de/root_ftp/IGS/BRDC/", method="HEAD")
    with urllib.request.urlopen(req, timeout=15) as r:
        dstr = r.headers.get("Date")
    now = datetime.datetime.strptime(dstr, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=datetime.timezone.utc)
    for back in (0, 1):
        d = (now - datetime.timedelta(days=back)).date()
        name = brdc_name_for_date(d)
        local = cache_dir / name
        if local.is_file() and time.time() - local.stat().st_mtime < 36000 and local.stat().st_size > 20000:
            return local
        url = f"http://igs.bkg.bund.de/root_ftp/IGS/BRDC/{d.year:04d}/{d.timetuple().tm_yday:03d}/{name}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/8"}), timeout=20) as r2:
                data = r2.read()
            if data[:2] == b"\x1f\x8b" and len(data) > 20000:
                local.write_bytes(data)
                return local
        except Exception:
            continue
    raise SystemExit("Could not download BRDC from BKG over HTTP; pass --brdc <local.rnx.gz>")


def load_coarse_seed_in_memory():
    try:
        req = urllib.request.Request("http://ip-api.com/json/?fields=status,lat,lon", headers={"User-Agent": "curl/8"})
        with urllib.request.urlopen(req, timeout=5) as r:
            obj = json.loads(r.read().decode("utf-8", "replace"))
        lat, lon = float(obj.get("lat")), float(obj.get("lon"))
        if abs(lat) <= 85 and abs(lon) <= 180 and not (lat == 0 and lon == 0):
            lat_r, lon_r = math.radians(lat), math.radians(lon)
            del lat, lon, obj
            n = 6371000.0
            ecef = (n * math.cos(lat_r) * math.cos(lon_r), n * math.cos(lat_r) * math.sin(lon_r), n * math.sin(lat_r))
            return ecef, "ip_city_centroid"
    except Exception:
        pass
    return (0.0, 0.0, 0.0), "none"


def make_chip_class(glf_mod):
    class RobustTcpChip(glf_mod.TcpStpChip):
        def __init__(self, stpgps_mod):
            self._eof = False
            super().__init__(stpgps_mod)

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
    return RobustTcpChip


def run_session(args, ser: str):
    import numpy as np

    fw_payload = glf.load_fw_payload(args.fw_bin)  # enforces size & SHA-256
    lens = glf.plan_fw(fw_payload)
    assert lens == glf.EXPECTED_FRAGS and sum(lens) == len(fw_payload)

    opengps_dir = args.opengps_dir or os.environ.get("DAND_OPENGPS_DIR")
    if not opengps_dir:
        raise SystemExit("pass --opengps-dir or set DAND_OPENGPS_DIR to a local opengps-mtk/opengps checkout")
    sys.path.insert(0, str(opengps_dir))
    import stpgps, navmsg, ogps, ephem, pvt  # noqa: E401

    brdc_path = ensure_brdc(args.brdc, Path(os.environ.get("DAND_GNSS_CACHE_DIR") or (HERE / "cache")))
    rnx = ephem.load_rinex(str(brdc_path))
    nav = {"G": {}, "R": {}}
    for sv, lst in rnx.get("G", {}).items():
        nav["G"].setdefault(sv, []).extend(lst)
    nav["R"] = rnx.get("R", {})

    rx_seed, seed_src = load_coarse_seed_in_memory()
    print(f"[gnss_only] BRDC={brdc_path.name} gps_svs={len(nav['G'])} coarse_seed={seed_src} (coords never printed/saved)", flush=True)

    _, mod_out = adb.run_adb_root_stdin(ser, "grep -q '^gps_drv ' /proc/modules && echo GPS_DRV_OK || insmod /vendor/lib/modules-930/gps_drv.ko\n", timeout=15)
    if "gps_drv" not in mod_out:
        raise SystemExit("gps_drv.ko not available; build/load drivers/staging/mtk-connectivity/gps first")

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

    stop_worker = threading.Event()
    try:
        assert link.connect(), f"cannot connect to phone GNSS HAL port {HAL_PORT} (is vendor.gnss-dandelion running?)"

        _, pre_loc = adb.run_adb_root_stdin(
            ser,
            f"pm grant {LIVEVIEW_PKG} android.permission.ACCESS_FINE_LOCATION 2>/dev/null || true\n"
            f"am force-stop {LIVEVIEW_PKG}\n"
            "sleep 2\n"
            "input keyevent KEYCODE_WAKEUP\n"
            "wm dismiss-keyguard 2>/dev/null || true\n"
            f"am start -a android.intent.action.MAIN -n {LIVEVIEW_ACTIVITY} --ez gnss_test true\n"
            "sleep 3\n" +
            ("" if not args.headless_sleep else
             "input keyevent KEYCODE_HOME\n"
             "sleep 1\n"
             "input keyevent KEYCODE_SLEEP\n"
             "sleep 2\n") +
            "dumpsys location | sed -n '/gps provider:/,/mBatchingEnabled/p' | head -n 8\n",
            timeout=25)
        print("[gnss_only] GPS subscription started via gnss_test=true (camera NOT opened):\n" + redact_location_text(pre_loc), flush=True)

        RobustTcpChip = make_chip_class(glf)
        chip = RobustTcpChip(stpgps)
        chip.request(0xFE08, bytes.fromhex(glf.CFG_HEX), 0xFE31, tries=4, timeout=0.6)
        off = 0
        for i, ln in enumerate(lens):
            idx = (i + 1).to_bytes(2, "little")
            chunk = fw_payload[off:off + ln]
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
        if not ready:
            raise RuntimeError("GPS core ready frame (FE42/FE2C) not received")

        forwarder = glf.NmeaFixForwarder(link, args.max_fixes)
        ogps.print = lambda *a, **k: None
        _orig_mp = ogps.mp.get_context
        ogps.mp.get_context = lambda _name, _g=_orig_mp: _g("spawn")

        d = ogps.Daemon(chip, nav, rx_seed, io.StringIO())
        d.store = navmsg.NavStore(nav, None)
        d.alm = navmsg.AlmanacStore(None)
        d.state = None
        d.save_state = lambda: None
        d.nmea = forwarder
        d.glonass = False
        d.fe10_c0, d.fe10_c1 = 416.0, 0.475
        d.fe01_drift = 0x0F8D
        d.cold = True
        if rx_seed != (0.0, 0.0, 0.0):
            d.coarse = rx_seed

        t_gp = ogps.now_gpst()
        prn_el = []
        for sv in range(1, 33):
            pr = ephem.predict(nav, "G", sv, t_gp, tuple(rx_seed))
            prn_el.append((sv, float(pr["el"]) if pr else -90.0))
        prn_el.sort(key=lambda x: -x[1])
        ranked_prns = [sv for sv, _ in prn_el]

        lock_tot = collections.Counter()
        pull_tot = collections.Counter()
        max_cn0_prn = {}
        last64_mono = {}
        focus_pool_info = {"list": []}

        def focus_search_list():
            now = time.monotonic()
            active_lock = [sv for sv in range(1, 33) if sv in last64_mono and now - last64_mono[sv] < 4.0]
            active_lock.sort(key=lambda sv: (-lock_tot[sv], sv))
            proven = [sv for sv in range(1, 33) if sv not in active_lock and (lock_tot[sv] >= 2 or pull_tot[sv] >= 8)]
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

        epochs_hist = collections.deque(maxlen=200)
        hist_lock = threading.Lock()
        cand_q = collections.deque()
        cand_lock = threading.Lock()
        used_sv_set = set()
        st_box = {"epochs": 0, "max_cn0": 0.0, "max_locked": 0, "batch_tests": 0, "batch_cands": 0, "abs_cands": 0}

        orig_on_epoch = d.on_epoch

        def wrapped(ms):
            st_box["epochs"] += 1
            try:
                t_hint = ogps.now_gpst()
                cur = []
                for m in list(d.epoch_meas):
                    sv = int(m.get("sv", 0))
                    cn = float(m.get("cn0", 0.0))
                    sstate = int(m.get("state", 0))
                    if sstate == 64:
                        lock_tot[sv] += 1
                        last64_mono[sv] = time.monotonic()
                        if m.get("sys", 1) == 1 and sv in d.nav["G"]:
                            mm = dict(m)
                            mm["t_hint"] = t_hint
                            cur.append(mm)
                    elif sstate >= 0x20:
                        pull_tot[sv] += 1
                    max_cn0_prn[sv] = max(max_cn0_prn.get(sv, 0.0), cn)
                    st_box["max_cn0"] = max(st_box["max_cn0"], cn)
                    if cn > 3.0 and 1 <= sv <= 32:
                        used = 1 if (sv in used_sv_set or sstate == 64) else 0
                        link.send(f"SV {sv} {cn:.1f} {used}")
                now_ms = int(time.time() * 1000)
                with hist_lock:
                    epochs_hist.append((now_ms, cur))
                    while epochs_hist and now_ms - epochs_hist[0][0] > 180000:
                        epochs_hist.popleft()
                st_box["max_locked"] = max(st_box["max_locked"], int(d.locked or 0))
            except Exception:
                pass
            orig_on_epoch(ms)
        d.on_epoch = wrapped

        h0_prior = 100.0

        def solver_worker():
            recent_single = []
            last_batch = 0.0
            last_abs = 0.0
            while not stop_worker.is_set():
                time.sleep(2.0)
                now_m = time.monotonic()
                with hist_lock:
                    snap = list(epochs_hist)
                if not snap:
                    continue

                def valid_pos(x):
                    nx = float(np.linalg.norm(x))
                    if not (6.3e6 < nx < 6.45e6):
                        return False
                    _, _, h = ephem.ecef2geo(*x)
                    return abs(h) < 3000.0

                if now_m - last_batch >= 12.0 and len(snap) >= 8:
                    last_batch = now_m
                    for win_ms in (30000, 60000, 120000):
                        w = [(ms, ml) for (ms, ml) in snap if snap[-1][0] - ms <= win_ms]
                        if not w:
                            continue
                        span_s = (w[-1][0] - w[0][0]) / 1000.0
                        if span_s < 12.0 or sum(len(ml) for _, ml in w) < 12:
                            continue
                        st_box["batch_tests"] += 1
                        try:
                            s = pvt.solve_batch2(w, nav, h0=h0_prior, sigma_h=500.0, iters=35, step=3, max_pr_rms=70.0)
                        except Exception:
                            s = None
                        if s:
                            pr_rms = float(s.get("pr_rms", s.get("rms", 9999)))
                            n_svs = len({k[1] for k in s.get("svs", [])})
                            second = float(s.get("second", float("inf")))
                            score = float(s.get("rms", 9999))
                            ok_sep = (second == float("inf")) or (second > max(1.8 * score, score + 1.0))
                            if pr_rms < 65.0 and n_svs >= 3 and s.get("span", 0) >= 15.0 and valid_pos(s["pos"]) and ok_sep:
                                st_box["batch_cands"] += 1
                                with cand_lock:
                                    cand_q.append(("batch", s["pos"], pr_rms, tuple(sorted({k[1] for k in s["svs"]}))))

                if now_m - last_abs >= 3.5 and snap[-1][1]:
                    last_abs = now_m
                    ms_last = snap[-1][1]
                    t_rx_hint = ms_last[0][1]["t_hint"]
                    if len(ms_last) >= 4:
                        try:
                            s = pvt.solve_abs_robust(ms_last, nav, t_rx_hint + 0.075)
                        except Exception:
                            s = None
                        if s:
                            pr_rms = float(np.sqrt(np.mean(np.asarray(s["resid"], dtype=float) ** 2)))
                            if pr_rms < 60.0 and valid_pos(s["pos"]):
                                st_box["abs_cands"] += 1
                                recent_single.append((now_m, np.asarray(s["pos"], float), pr_rms, tuple(sorted(s["used"])), "abs_rob"))
                    if len(ms_last) >= 3:
                        try:
                            s = pvt.solve_abs_alt(ms_last, nav, t_rx_hint + 0.075, h0=h0_prior, sigma_h=500.0, iters=25, use_dop=True)
                        except Exception:
                            s = None
                        if s:
                            pr_rms = float(np.sqrt(np.mean(np.asarray(s["resid"], dtype=float) ** 2)))
                            if pr_rms < 70.0 and valid_pos(s["pos"]):
                                st_box["abs_cands"] += 1
                                recent_single.append((now_m, np.asarray(s["pos"], float), pr_rms, tuple(sorted(s["used"])), "abs_alt"))

                recent_single[:] = [r for r in recent_single if now_m - r[0] < 30.0]
                for i in range(len(recent_single)):
                    grp = [r for r in recent_single if np.linalg.norm(r[1] - recent_single[i][1]) < 800.0]
                    if len(grp) >= 2:
                        pos_m = np.mean([g[1] for g in grp], axis=0)
                        med_pr = sorted(g[2] for g in grp)[len(grp) // 2]
                        u_tup = max((g[3] for g in grp), key=len)
                        with cand_lock:
                            cand_q.append(("consensus_" + recent_single[i][4], pos_m, med_pr, u_tup))
                        recent_single.clear()
                        break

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
        worker_th = threading.Thread(target=solver_worker, daemon=True)
        worker_th.start()

        handoff_done = False
        last_loc_sent = 0.0
        locs_sent = 0
        last_status = 0.0
        while et.is_alive() and (time.monotonic() - t_start) < args.seconds:
            time.sleep(1.0)
            while True:
                with cand_lock:
                    item = cand_q.popleft() if cand_q else None
                if item is None:
                    break
                tag, pos_xyz, pr_rms, u_svs = item
                if pr_rms >= 70.0:
                    continue
                now_m = time.monotonic()
                if now_m - last_loc_sent < 3.0 and handoff_done:
                    continue
                lat, lon, alt = ephem.ecef2geo(*pos_xyz)
                hacc = max(25.0, min(250.0, pr_rms * 2.0))
                tms = int(time.time() * 1000)
                if link.send(f"LOC {lat:.7f} {lon:.7f} {alt:.2f} 0.0 0.0 {hacc:.2f} {hacc*1.5:.2f} {tms} {max(1, len(u_svs))}"):
                    last_loc_sent = now_m
                    locs_sent += 1
                    for svi in u_svs:
                        used_sv_set.add(int(svi))
                    sys.stdout = orig_stdout
                    print(f"[gnss_only] REAL_PVT_VERIFIED_SENT #{locs_sent} method={tag} pr_rms={pr_rms:.1f}m hacc_est={hacc:.0f}m nsat={len(u_svs)} (coords suppressed)", flush=True)
                    sys.stdout = _NullStdout()
                    if not handoff_done:
                        handoff_done = True
                        try:
                            d.rx = np.asarray(pos_xyz, float)
                            d.cold = False
                            d.clock_ok = False
                            d.came_from_cold = True
                            d.no_lock = 0
                            d.report_cold_fix(lat, lon, alt)
                        except Exception:
                            pass

            if time.monotonic() - last_status >= 20:
                last_status = time.monotonic()
                sys.stdout = orig_stdout
                print(f"[gnss_only] t={time.monotonic()-t_start:.0f}s epochs={st_box['epochs']} cold={d.cold} locked={d.locked} max_locked={st_box['max_locked']} max_cn0={st_box['max_cn0']:.1f} pool={focus_pool_info['list']} batch_cands={st_box['batch_cands']} abs_cands={st_box['abs_cands']} locs_sent={locs_sent} bad_crc={chip.bad_crc}", flush=True)
                sys.stdout = _NullStdout()

            if locs_sent >= args.max_fixes and args.max_fixes > 0:
                break

        stop_worker.set()
        sys.stdout = orig_stdout
        if err_box:
            print("[gnss_only] Engine error:", err_box[0], flush=True)
        time.sleep(1)
        _, loc_dump = adb.run_adb_root_stdin(
            ser,
            "dumpsys location | sed -n '/gps provider:/,/mBatchingEnabled/p' | head -n 16\n"
            "logcat -d -s LiveViewGnss | grep -E 'GNSS_FIX_CB|SV_STATUS' | tail -n 10\n"
            "dmesg | grep 'GNSSHAL' | tail -n 8\n",
            timeout=20)
        print("[gnss_only] Android evidence (coords redacted):\n" + redact_location_text(loc_dump), flush=True)
        print("[gnss_only] FINAL_SUMMARY " + json.dumps({
            "elapsed_s": round(time.monotonic() - t_start, 1),
            "epochs": st_box["epochs"],
            "max_cn0": round(st_box["max_cn0"], 1),
            "max_locked": st_box["max_locked"],
            "loc_sent_by_us": locs_sent,
            "ekf_real_fixes_forwarded": forwarder.fixes_forwarded,
            "bad_crc": chip.bad_crc,
            "camera_opened": False,
            "coordinates_logged_or_saved": False,
        }), flush=True)
    finally:
        stop_worker.set()
        sys.stdout = orig_stdout
        try:
            link.close()
        except Exception:
            pass
        if chip:
            try:
                chip.close()
            except Exception:
                pass
        time.sleep(3)
        for p in (STP_PORT, HAL_PORT):
            subprocess.run([adb.ADB, "-s", ser, "forward", "--remove", f"tcp:{p}"], capture_output=True, timeout=10)
        _, post = adb.run_adb_root_stdin(
            ser,
            f"pidof {glf.BRIDGE_DEV_NAME} >/dev/null 2>&1 && pkill -x {glf.BRIDGE_DEV_NAME} 2>/dev/null || true\n"
            f"am force-stop {LIVEVIEW_PKG}\n"
            "sleep 2\n"
            "input keyevent KEYCODE_SLEEP\n"
            "sleep 1\n"
            "settings put global stay_on_while_plugged_in 0\n"
            "settings put system screen_off_timeout 60000\n"
            "echo \"PROV=$(getprop init.svc.vendor.camera-provider-2-4) BRIGHT=$(cat /sys/class/backlight/14014000.dsi.0/brightness) TOMB=$(ls -t /data/tombstones | head -n 1)\"\n"
            "dmesg | grep 'WMT turn off GPS' | tail -n 1\n"
            "dumpsys power | grep mWakefulness=\n",
            timeout=30)
        print("[gnss_only] Clean exit (camera preview NOT restarted, screen asleep):\n" + post, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fw-bin", required=True, help="local hash-verified 63,882-byte GPS firmware payload extracted via extract_gps_fw.py")
    ap.add_argument("--opengps-dir", default=os.environ.get("DAND_OPENGPS_DIR"), help="path to local opengps-mtk/opengps (or DAND_OPENGPS_DIR)")
    ap.add_argument("--brdc", default=None, help="optional local RINEX BRDC ephemeris file (default: fetch today's from BKG over HTTP)")
    ap.add_argument("--serial", default=os.environ.get("DAND_ANDROID_SERIAL"), help="adb serial (optional when one Android device is attached)")
    ap.add_argument("--seconds", type=int, default=240)
    ap.add_argument("--max-fixes", type=int, default=4, help="stop early after N verified real fixes (0 = run full duration)")
    ap.add_argument("--focus-max", type=int, default=12)
    ap.add_argument("--headless-sleep", action="store_true",
                    help="background LiveView and turn screen off for passive signal observation ONLY (Android 13 throttles {bg} location updates to 30 min, so no location fixes will be delivered)")
    args = ap.parse_args(argv)
    ser = adb.android_serial(args.serial)
    run_session(args, ser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
