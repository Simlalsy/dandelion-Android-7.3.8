#!/usr/bin/env python3
"""Live GNSS position feed into Android LocationManager via persistent GNSS AIDL HAL.

Data path (all in RAM, zero coordinate files written):
  MT6765 GPS core -> /dev/stpgps -> /vendor/bin/zz930-gps-bridge (127.0.0.1:39420 over USB adb)
  -> GPL open-source `opengps` host solver (PC RAM)
  -> Real fix hook -> TCP 127.0.0.1:39421 (over USB adb forward)
  -> Phone zz930-gnss-service (AIDL IGnss/default) -> IGnssCallback.gnssLocationCb
  -> Android LocationManager ("gps" provider -> passive / fused providers).

Privacy: coordinates are never printed to console, never logged to kmsg/logcat by our code,
and never saved to any JSON/file. Only fix counts, satellite counts and accuracy meters are shown.

Usage:
  set DAND_OPENGPS_DIR=<path to opengps-mtk/opengps>   (or pass --opengps-dir)
  python extract_gps_fw.py --libmnl <local vendor libmnl.so> --out gps_fw_payload.bin
  python gnss_live_feed.py --fw-bin gps_fw_payload.bin [--seconds 120] [--max-fixes 5]
"""
import argparse
import collections
import contextlib
import hashlib
import io
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

fcntl_stub = types.ModuleType("fcntl")
fcntl_stub.ioctl = lambda *a, **k: (_ for _ in ()).throw(OSError(9, "not used"))
sys.modules["fcntl"] = fcntl_stub

HERE = Path(__file__).resolve().parent
PERSIST930_DIR = Path(os.environ.get("DAND_PERSIST930_DIR") or (HERE.parent.parent / "tools" / "persist930"))
sys.path.insert(0, str(PERSIST930_DIR))
import adb_session as adb  # noqa: E402

pd = adb  # compatibility alias; the GNSS tools only use the adb session helpers
ADB_EXE = adb.ADB
FW_HEADER = bytes.fromhex("c57c008004807b00")
FW_RECORD_LEN = 63890
FW_RECORD_SHA256 = "8e2eb1c2e65c3321ffc133bf7ef619a8c2c82926b1e183dc432a573dd6758165"
FW_PAYLOAD_LEN = 63882
FW_PAYLOAD_SHA256 = "065aca38ea66c88b179525844a5ff121e36234284caaa50f62dcb1ce81ff3523"
BRIDGE_DEV_NAME = "zz930-gps-bridge"
STP_PORT = 39420
HAL_PORT = 39421


def default_fw_path():
    return Path(os.environ.get("DAND_GPS_FW_BIN") or (HERE / "gps_fw_payload.bin"))


def default_opengps_dir():
    return Path(os.environ.get("DAND_OPENGPS_DIR") or (HERE / "opengps"))


def load_fw_payload(path=None):
    """Load the locally extracted GPS firmware payload; nothing proprietary is bundled here.

    Accepts the 63,882-byte pure payload written by extract_gps_fw.py, or a
    63,890-byte record whose 8-byte header and full SHA-256 match exactly.
    """
    p = Path(path) if path else default_fw_path()
    if not p.is_file():
        raise SystemExit(f"GPS firmware payload not found: {p}\n"
                         f"Run: python extract_gps_fw.py --libmnl <local libmnl.so> --out \"{p}\" (or set --fw-bin / DAND_GPS_FW_BIN).")
    data = p.read_bytes()
    if len(data) == FW_RECORD_LEN:
        if data[:8] != FW_HEADER or hashlib.sha256(data).hexdigest() != FW_RECORD_SHA256:
            raise SystemExit(f"GPS firmware record validation failed: {p}")
        data = data[8:]
    elif len(data) != FW_PAYLOAD_LEN:
        raise SystemExit(f"unexpected GPS firmware size {len(data)} in {p}; expected {FW_PAYLOAD_LEN} (or full record {FW_RECORD_LEN})")
    if hashlib.sha256(data).hexdigest() != FW_PAYLOAD_SHA256:
        raise SystemExit(f"GPS firmware payload SHA-256 mismatch: {p}")
    return data

CFG_HEX = (
    "1a 00 00 00 00 00 c3 01 a5 02 00 00 00 00 c5 7c 00 80 04 80 7b 00 31 00 00 00 00 00 05 00 "
    "c8 00 6f 3c 49 83 e7 05 00 00 d2 00 b7 00 28 00 58 4a 1e 00 c2 37 28 00 58 4a 8f 65 03 00 "
    "01 00 28 00 ff 00 80 00 47 00 64 00 50 00 d8 00 50 00 bb 00 03 00 3c 00 6f 00 89 00 88 00 "
    "02 00 fb 00 01 00 00 00 48 49 4a 4b 4c 4d 4e 4f"
)
EXPECTED_FRAGS = [1400] * 4 + [700] * 4 + [1400] * 28 + [700] * 2 + [1400] * 10 + [882]


def plan_fw(fw: bytes):
    out = []
    for off in range(0, len(fw), 1400):
        n = min(1400, len(fw) - off)
        esc = n + sum(1 for b in fw[off:off + n] if b in (0xAA, 0xDE))
        if esc > 1413:
            out.append(700)
            n -= 700
        out.append(n)
    return out


class _TProc:
    def __init__(self, target=None, args=(), daemon=True):
        self.t = threading.Thread(target=target, args=args, daemon=daemon)

    def start(self):
        self.t.start()

    def is_alive(self):
        return self.t.is_alive()

    def join(self, t=None):
        self.t.join(t)


class _TCtx:
    def Queue(self):
        return queue.Queue()

    def Process(self, target=None, args=(), daemon=True):
        return _TProc(target, args, daemon)


class NullLog:
    def write(self, s):
        return len(s)

    def flush(self):
        pass


def redact_location_text(txt: str) -> str:
    """Strip coordinates from Android dumpsys text before it reaches the console."""
    out = re.sub(r"Location\[.*?\]", "Location[<present_redacted>]", txt)
    out = re.sub(r"lat=[-\d.]+,\s*lon=[-\d.]+", "coords=[redacted]", out)
    out = re.sub(r"gps provider:.*", "gps provider: <details withheld; see counts in FINAL_SUMMARY>", out)
    return out


class FeedLink:
    def __init__(self):
        self.lock = threading.Lock()
        self.sock = None
        self.sent_lines = 0

    def connect(self):
        try:
            s = socket.create_connection(("127.0.0.1", HAL_PORT), timeout=3)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(5)
            self.sock = s
            return True
        except OSError:
            self.sock = None
            return False

    def send(self, line: str):
        with self.lock:
            for attempt in range(2):
                if self.sock is None and not self.connect():
                    return False
                try:
                    self.sock.sendall((line + "\n").encode("ascii", "replace"))
                    self.sent_lines += 1
                    return True
                except OSError:
                    try:
                        self.sock.close()
                    except Exception:
                        pass
                    self.sock = None
            return False

    def close(self):
        with self.lock:
            if self.sock:
                try:
                    self.sock.close()
                except Exception:
                    pass
                self.sock = None


class NmeaFixForwarder:
    """Receives NMEA text from ogps on each real fix and forwards to phone GNSS HAL."""
    def __init__(self, link: FeedLink, max_fixes_target: int):
        self.link = link
        self.max_fixes_target = max_fixes_target
        self.fixes_forwarded = 0
        self.lock = threading.Lock()

    def write(self, text):
        for raw in text.strip().splitlines():
            s = raw.strip()
            if not s.startswith("$"):
                continue
            if s.startswith("$GPGGA,"):
                self.handle_gga(s)
            else:
                self.link.send("NMEA " + s)

    def flush(self):
        pass

    def handle_gga(self, sentence: str):
        body = sentence[1:sentence.index("*")] if "*" in sentence else sentence[1:]
        parts = body.split(",")
        if len(parts) < 10 or parts[6] != "1":
            return
        try:
            lat_raw = float(parts[2])
            lon_raw = float(parts[4])
            lat = int(lat_raw / 100) + (lat_raw - int(lat_raw / 100) * 100) / 60.0
            lon = int(lon_raw / 100) + (lon_raw - int(lon_raw / 100) * 100) / 60.0
            if parts[3] == "S":
                lat = -lat
            if parts[5] == "W":
                lon = -lon
            alt = float(parts[9])
            hdop = float(parts[8])
            nsat = int(parts[7])
        except (ValueError, ZeroDivisionError):
            return
        # In ogps nmea_sentences, hdop = max(0.5, rms/10) where rms is EKF position sigma (m).
        hacc = max(1.0, hdop * 10.0)
        vacc = max(2.0, hacc * 1.5)
        tms = int(time.time() * 1000)
        ok = self.link.send(f"LOC {lat:.7f} {lon:.7f} {alt:.2f} 0.0 0.0 {hacc:.2f} {vacc:.2f} {tms} {nsat}")
        with self.lock:
            if ok:
                self.fixes_forwarded += 1
                print(f"[gnss_live_feed] REAL_FIX_SENT_TO_ANDROID count={self.fixes_forwarded} nsat={nsat} hacc_est={hacc:.1f}m (coords never logged)", flush=True)


class TcpStpChip:
    def __init__(self, stpgps_mod, serial=None):
        self.stpgps = stpgps_mod
        self.ser = serial or adb.android_serial()
        adb.run_adb_root_stdin(
            self.ser,
            f"pkill -x {BRIDGE_DEV_NAME} 2>/dev/null || true\nsleep 0.2\n"
            f"( exec /vendor/bin/{BRIDGE_DEV_NAME} </dev/null >/dev/null 2>/dev/null & )\nsleep 0.4\n",
            timeout=10,
        )
        subprocess.run([adb.ADB, "-s", self.ser, "forward", f"tcp:{STP_PORT}", f"tcp:{STP_PORT}"],
                       check=True, capture_output=True, timeout=10)
        self.sock = socket.create_connection(("127.0.0.1", STP_PORT), timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.raw_q = queue.Queue()
        self.stop_r = threading.Event()
        threading.Thread(target=self._reader, daemon=True).start()
        self.rx = stpgps_mod.Deframer()
        self.q = collections.deque()
        self.counts = collections.Counter()
        self.bad_crc = 0

    def _reader(self):
        try:
            while not self.stop_r.is_set():
                d = self.sock.recv(16384)
                if not d:
                    break
                self.raw_q.put(d)
        except OSError:
            pass

    def send(self, mtype, payload=b""):
        self.sock.sendall(self.stpgps.encode(mtype, payload))

    def _pump(self):
        while True:
            try:
                chunk = self.raw_q.get_nowait()
            except queue.Empty:
                break
            for f in self.rx.feed(chunk):
                self.counts[f"{f.mtype:04x}"] += 1
                if f.ok:
                    self.q.append(f)
                else:
                    self.bad_crc += 1

    def recv(self, timeout):
        end = time.monotonic() + timeout
        while not self.q:
            self._pump()
            if self.q:
                break
            left = end - time.monotonic()
            if left <= 0:
                return None
            time.sleep(min(0.005, left))
        return self.q.popleft()

    def wait(self, mtype, timeout=1.0, payload=None):
        end = time.monotonic() + timeout
        while True:
            f = self.recv(max(0.0, end - time.monotonic()))
            if f is None:
                raise TimeoutError(f"no {hex(mtype)}")
            if f.mtype == mtype and (payload is None or f.payload[:len(payload)] == payload):
                return f

    def request(self, mtype, payload, reply, tries=4, timeout=0.5, match=None):
        for k in range(tries):
            self.send(mtype, payload)
            try:
                return self.wait(reply, timeout, match)
            except TimeoutError:
                if k == tries - 1:
                    raise

    def ioctl(self, cmd, arg=0):
        return 1 if cmd == 11 else 0

    def close(self):
        for fn in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                fn()
            except Exception:
                pass
        self.stop_r.set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--max-fixes", type=int, default=5, help="stop early after this many real fixes delivered (0 = run full seconds)")
    ap.add_argument("--fw-bin", default=None, help="Local GPS firmware payload from extract_gps_fw.py (env DAND_GPS_FW_BIN; default ./gps_fw_payload.bin)")
    ap.add_argument("--opengps-dir", default=None, help="Path to opengps-mtk 'opengps' Python package dir (env DAND_OPENGPS_DIR)")
    ap.add_argument("--serial", default=None, help="Android adb serial (env DAND_SERIAL; default sole online device)")
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB)")
    args = ap.parse_args()

    if args.adb:
        adb.configure(args.adb)
    global ADB_EXE
    ADB_EXE = adb.ADB
    ser = adb.android_serial(args.serial)
    sys.path.insert(0, str(Path(args.opengps_dir) if args.opengps_dir else default_opengps_dir()))
    import stpgps
    import navmsg
    import ogps

    ogps.mp.get_context = lambda _name: _TCtx()

    _, chk = adb.run_adb_root_stdin(ser, "grep -q '^gps_drv ' /proc/modules && echo GPS_DRV_OK\n", timeout=10)
    if "GPS_DRV_OK" not in chk:
        adb.run_adb_root_stdin(ser, "insmod /vendor/lib/modules-930/gps_drv.ko 2>&1 || true\n", timeout=10)

    fw = load_fw_payload(args.fw_bin)
    lens = plan_fw(fw)
    assert lens == EXPECTED_FRAGS and sum(lens) == 63882
    cfg = bytes.fromhex(CFG_HEX)
    assert len(cfg) == 106

    # Ensure adb forward for HAL feed port and STP bridge port
    subprocess.run([adb.ADB, "-s", ser, "forward", f"tcp:{HAL_PORT}", f"tcp:{HAL_PORT}"],
                   check=True, capture_output=True, timeout=10)

    link = FeedLink()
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
        assert link.connect(), f"cannot connect to phone GNSS HAL socket on 127.0.0.1:{HAL_PORT} (is zz930-gnss-service running?)"
        chip = TcpStpChip(stpgps, serial=ser)
        chip.request(0xFE08, cfg, 0xFE31, tries=4, timeout=0.6)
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
        print(f"[gnss_live_feed] Chip firmware loaded & ready; starting ogps engine for up to {args.seconds}s...", flush=True)

        nav = {"G": {}, "R": {}}
        forwarder = NmeaFixForwarder(link, args.max_fixes)
        sys.stdout = _NullStdout()
        d = ogps.Daemon(chip, nav, (0.0, 0.0, 0.0), NullLog())
        d.store = navmsg.NavStore(nav, None)
        d.alm = navmsg.AlmanacStore(None)
        d.state = None
        d.nmea = forwarder
        d.cold = True
        d.glonass = True
        d.fe10_c0, d.fe10_c1 = 416.0, 0.475
        d.fe01_drift = 0x0F8D
        d.save_state = lambda: None
        # Stop ogps writing coords to print (reassign global print inside ogps module to Null)
        import builtins
        ogps.print = lambda *a, **k: None

        orig_on_epoch = d.on_epoch
        epoch_box = {"n": 0, "max_cn0": 0.0, "max_tracked": 0, "max_locked_epoch": 0, "sv_sent": 0}
        state_hist = collections.Counter()

        def wrapped(ms):
            epoch_box["n"] += 1
            try:
                meas = list(d.last.values()) if d.last else []
                now_m = time.monotonic()
                fresh = [m for m in meas if now_m - m.get("seen", 0) < 3.0]
                if len(fresh) > epoch_box["max_tracked"]:
                    epoch_box["max_tracked"] = len(fresh)
                for m in fresh[:32]:
                    cn0 = float(m.get("cn0", 0.0))
                    st = int(m.get("state", 0))
                    state_hist[hex(st)] += 1
                    if cn0 > epoch_box["max_cn0"]:
                        epoch_box["max_cn0"] = cn0
                    used = 1 if st == 64 else 0
                    if cn0 > 3.0 and 1 <= int(m.get("sv", 0)) <= 32:
                        if link.send(f"SV {int(m['sv'])} {cn0:.1f} {used}"):
                            epoch_box["sv_sent"] += 1
            except Exception:
                pass
            orig_on_epoch(ms)
            if int(d.locked or 0) > epoch_box["max_locked_epoch"]:
                epoch_box["max_locked_epoch"] = int(d.locked or 0)

        d.on_epoch = wrapped
        for hx in ogps.INIT_FE05:
            if hx != "1900000300":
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
                print(f"[gnss_live_feed] running {time.monotonic()-t_start:.0f}s epochs={epoch_box['n']} locked_now={d.locked} max_locked={epoch_box['max_locked_epoch']} max_tracked={epoch_box['max_tracked']} max_cn0={epoch_box['max_cn0']:.1f} states={dict(state_hist)} sv_msgs_sent={epoch_box['sv_sent']} real_fixes={forwarder.fixes_forwarded} bad_crc={chip.bad_crc}", flush=True)
                sys.stdout = _NullStdout()

        sys.stdout = orig_stdout
        if err_box:
            print("[gnss_live_feed] Engine error:", err_box[0], flush=True)

        # Verify from Android framework side (redacted: only booleans/counts/accuracy)
        _, loc_dump = adb.run_adb_root_stdin(ser, r'''
echo "=== GPS PROVIDER SECTION ==="
dumpsys location | sed -n '/gps provider:/,/Historical Aggregate/p' | head -n 20
echo "=== GNSSHAL KMSG (no coords logged by HAL) ==="
dmesg | grep 'GNSSHAL' | tail -n 20
''', timeout=20)
        print("[gnss_live_feed] Android side evidence (redacted):\n" + redact_location_text(loc_dump), flush=True)
        summary = {
            "elapsed_s": round(time.monotonic() - t_start, 1),
            "epochs": epoch_box["n"],
            "max_cn0": round(epoch_box["max_cn0"], 1),
            "max_tracked_svs": epoch_box["max_tracked"],
            "max_locked": epoch_box["max_locked_epoch"],
            "state_hist": dict(state_hist),
            "sv_msgs_sent_to_hal": epoch_box["sv_sent"],
            "real_fixes_forwarded": forwarder.fixes_forwarded,
            "fe29_frames": chip.counts.get("fe29", 0),
            "bad_crc": chip.bad_crc,
            "coordinates_logged_or_saved": False,
        }
        print("[gnss_live_feed] FINAL_SUMMARY " + json.dumps(summary), flush=True)
    finally:
        sys.stdout = orig_stdout
        link.close()
        if chip:
            chip.close()
        for p in (STP_PORT, HAL_PORT):
            subprocess.run([adb.ADB, "-s", ser, "forward", "--remove", f"tcp:{p}"], capture_output=True, timeout=10)
        time.sleep(2)
        _, post = adb.run_adb_root_stdin(ser, f"pgrep -x {BRIDGE_DEV_NAME} || echo BRIDGE_EXITED_CLEAN\ndmesg | grep 'WMT turn off GPS' | tail -n 1\n", timeout=15)
        print("[gnss_live_feed] Cleanup:\n" + post, flush=True)


if __name__ == "__main__":
    main()
