#!/usr/bin/env python3
"""Standalone PC-side GNSS test client for the persistent #930 GPS bridge.

Prerequisites on phone (already persisted in #930 stack):
  - gps_drv.ko auto-loaded (creates /dev/stpgps; WMT turns GPS on at open and off at close)
  - /vendor/bin/zz930-gps-bridge installed (TCP loopback bridge on 127.0.0.1:39420)

Usage (on PC):
  python gnss_tcp_client.py [--fw-bin gps_fw_payload.bin] [--seconds 60] [--opengps-dir <opengps-mtk/opengps>]

Target: --serial / DAND_SERIAL, otherwise the sole online Android adb device.
Runs pure protocol + satellite-tracking measurement test using the GPL open-source `opengps`
host engine when --opengps-dir (or DAND_OPENGPS_DIR) points to a local checkout.
Privacy: never saves lat/lon coordinates to disk; writes only frame counts, C/N0 statistics,
lock counts and redacted NMEA sentence type counts into a PC JSON file.
"""
import argparse
import collections
import hashlib
import io
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

# Stub Linux fcntl so `ogps`/`fwload` can be imported on Windows Python (we never call fcntl).
fcntl_stub = types.ModuleType("fcntl")
fcntl_stub.ioctl = lambda *a, **k: (_ for _ in ()).throw(OSError(9, "not used"))
sys.modules["fcntl"] = fcntl_stub

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(os.environ.get("DAND_PERSIST930_DIR") or (HERE.parent.parent / "tools" / "persist930"))))
import adb_session as adb  # noqa: E402

FW_HEADER = bytes.fromhex("c57c008004807b00")
FW_RECORD_LEN = 63890
FW_RECORD_SHA256 = "8e2eb1c2e65c3321ffc133bf7ef619a8c2c82926b1e183dc432a573dd6758165"
FW_PAYLOAD_LEN = 63882
FW_PAYLOAD_SHA256 = "065aca38ea66c88b179525844a5ff121e36234284caaa50f62dcb1ce81ff3523"
BRIDGE_DEV_NAME = "zz930-gps-bridge"
TCP_PORT = 39420


def load_fw_payload(path=None):
    p = Path(path) if path else Path(os.environ.get("DAND_GPS_FW_BIN") or (HERE / "gps_fw_payload.bin"))
    if not p.is_file():
        raise SystemExit(f"GPS firmware payload not found: {p}\nRun extract_gps_fw.py --libmnl <local libmnl.so> --out \"{p}\" or pass --fw-bin / DAND_GPS_FW_BIN.")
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

# Proven stock cfg from libmnl (3/3 bringup success; u16[28]=25999kHz, u16[29]=3 co-clock DCXO)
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


class MemNmea:
    def __init__(self):
        self.types = collections.Counter()
        self.fix_qual = collections.Counter()

    def write(self, text):
        for ln in text.strip().splitlines():
            ln = ln.strip()
            if not ln.startswith("$") or "*" not in ln:
                continue
            parts = ln[1:ln.index("*")].split(",")
            self.types[parts[0]] += 1
            if parts[0].endswith("GGA") and len(parts) > 6:
                self.fix_qual[f"qual_{int(parts[6] or 0)}"] += 1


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
        subprocess.run([adb.ADB, "-s", self.ser, "forward", f"tcp:{TCP_PORT}", f"tcp:{TCP_PORT}"],
                       check=True, capture_output=True, timeout=10)
        self.sock = socket.create_connection(("127.0.0.1", TCP_PORT), timeout=5)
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
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--fw-bin", default=None, help="Local GPS firmware payload from extract_gps_fw.py (env DAND_GPS_FW_BIN; default ./gps_fw_payload.bin)")
    ap.add_argument("--opengps-dir", default=None, help="Path to opengps-mtk 'opengps' Python package dir (env DAND_OPENGPS_DIR)")
    ap.add_argument("--serial", default=None, help="Android adb serial (env DAND_SERIAL; default sole online device)")
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB)")
    ap.add_argument("--out", default="", help="PC output JSON path (default: gnss_last_run_result.json next to this script)")
    args = ap.parse_args()

    if args.adb:
        adb.configure(args.adb)
    ser = adb.android_serial(args.serial)
    sys.path.insert(0, str(Path(args.opengps_dir) if args.opengps_dir else Path(os.environ.get("DAND_OPENGPS_DIR") or (HERE / "opengps"))))
    import stpgps
    import navmsg
    import pvt
    import ogps

    ogps.mp.get_context = lambda _name: _TCtx()

    # Confirm gps_drv loaded and /dev/stpgps present (read-only)
    _, chk = adb.run_adb_root_stdin(ser, "grep -q '^gps_drv ' /proc/modules && echo GPS_DRV_OK\nls -la /dev/stpgps\n", timeout=10)
    if "GPS_DRV_OK" not in chk:
        adb.run_adb_root_stdin(ser, "insmod /vendor/lib/modules-930/gps_drv.ko 2>&1 || true\n", timeout=10)

    fw = load_fw_payload(args.fw_bin)
    lens = plan_fw(fw)
    assert lens == EXPECTED_FRAGS and sum(lens) == 63882
    cfg = bytes.fromhex(CFG_HEX)
    assert len(cfg) == 106

    chip = None
    # Suppress ogps direct stdout to prevent printing coordinates
    class _NullOut:
        def write(self, s):
            return len(s)

        def flush(self):
            pass

        def isatty(self):
            return False

    orig_stdout = sys.stdout
    try:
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
        while time.monotonic() - t_r0 < 4.0:
            f = chip.recv(max(0.01, 4.0 - (time.monotonic() - t_r0)))
            if f and f.mtype in (0xFE42, 0xFE2C):
                break
        else:
            raise RuntimeError("GPS core ready frame (FE42/FE2C) not received")

        print(f"[gnss_tcp_client] FW loaded & core ready ({off} bytes, {len(lens)} chunks); running {args.seconds}s ogps engine...", flush=True)
        sys.stdout = _NullOut()
        nav = {"G": {}, "R": {}}
        mem_nmea = MemNmea()
        d = ogps.Daemon(chip, nav, (0.0, 0.0, 0.0), io.StringIO())
        d.store = navmsg.NavStore(nav, None)
        d.alm = navmsg.AlmanacStore(None)
        d.state = None
        d.nmea = mem_nmea
        d.cold = True
        d.glonass = False
        d.fe10_c0, d.fe10_c1 = 416.0, 0.475
        d.fe01_drift = 0x0F8D
        d.save_state = lambda: None

        cn0_list = []
        state_hist = collections.Counter()
        max_locked = [0]
        orig_on_epoch = d.on_epoch

        def wrapped(ms):
            for m in d.epoch_meas:
                cn0_list.append(m["cn0"])
                state_hist[hex(m["state"])] += 1
            orig_on_epoch(ms)
            if d.locked > max_locked[0]:
                max_locked[0] = d.locked

        d.on_epoch = wrapped
        for hx in ogps.INIT_FE05:
            if hx != "1900000300":
                chip.send(0xFE05, bytes.fromhex(hx))
        d.run(args.seconds)
        sys.stdout = orig_stdout

        out_path = Path(args.out) if args.out else (Path(__file__).resolve().parent / "gnss_last_run_result.json")
        summary = {
            "seconds": args.seconds,
            "fw_bytes": off,
            "fw_chunks": len(lens),
            "frames": dict(chip.counts),
            "bad_crc": chip.bad_crc,
            "fe29_frames": chip.counts.get("fe29", 0),
            "fe29_cn0_max": max(cn0_list) if cn0_list else 0,
            "fe29_cn0_avg": round(sum(cn0_list) / len(cn0_list), 2) if cn0_list else 0,
            "fe29_state_hist": dict(state_hist),
            "locked_now": d.locked,
            "max_locked": max_locked[0],
            "fixes_count": len(d.fixes),
            "coordinates_saved": False,
            "nmea_types": dict(mem_nmea.types),
        }
        out_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("[gnss_tcp_client] SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)
        print(f"[gnss_tcp_client] Saved summary (no coordinates) to {out_path}", flush=True)
    finally:
        sys.stdout = orig_stdout
        if chip:
            chip.close()
        subprocess.run([adb.ADB, "-s", ser, "forward", "--remove", f"tcp:{TCP_PORT}"], capture_output=True, timeout=10)
        time.sleep(2)
        _, post = adb.run_adb_root_stdin(ser, f"pgrep -x {BRIDGE_DEV_NAME} || echo BRIDGE_EXITED_CLEAN\ndmesg | grep 'WMT turn off GPS' | tail -n 1\n", timeout=15)
        print("[gnss_tcp_client] Cleanup check:\n" + post, flush=True)


if __name__ == "__main__":
    main()
