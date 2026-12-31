"""Push the built vibrator HAL to one adb device and run its kernel FF-memless selftest.

Device selection:
  * set DAND_SERIAL to the adb serial of the target, or
  * leave it unset to auto-select the only device reported by `adb devices` as "device".

The service binary is not shipped in this repository; build it first with build_vib.sh.
Its path can be overridden with VIB_BIN (default: <this dir>/build/zz930-vibrator-service).
"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = Path(os.environ.get("VIB_BIN", str(HERE / "build" / "zz930-vibrator-service")))
REMOTE = "/data/local/tmp/zz930-vibrator-service"
ADB = os.environ.get("ADB", "adb")


def select_serial():
    serial = os.environ.get("DAND_SERIAL")
    if serial:
        return serial
    out = subprocess.run([ADB, "devices"], check=True, capture_output=True, text=True, timeout=15).stdout
    devices = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    if len(devices) != 1:
        sys.exit(f"expected exactly one adb device in 'device' state, found {devices}; set DAND_SERIAL")
    return devices[0]


def main():
    if not BIN.is_file():
        sys.exit(f"missing {BIN}; build it first with build_vib.sh or set VIB_BIN")
    serial = select_serial()
    subprocess.run([ADB, "-s", serial, "push", str(BIN), REMOTE], check=True, capture_output=True, timeout=20)

    script = "\n".join([
        f"chmod 0755 {REMOTE}",
        f"chown 0:0 {REMOTE}",
        f"{REMOTE} --selftest-ff 2>&1",
        "echo SELFTEST_EXIT=$?",
        f"rm -f {REMOTE}",
    ]) + "\n"
    uid = subprocess.run([ADB, "-s", serial, "shell", "id -u"], check=True, capture_output=True, text=True, timeout=8).stdout.strip()
    cmd = ["sh", "-s"] if uid == "0" else ["su", "0", "sh", "-s"]
    p = subprocess.run([ADB, "-s", serial, "shell", "-T", *cmd], input=script.encode("utf-8"),
                       capture_output=True, timeout=25)
    out = p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    print(out)
    # The service returns 0 only when FF_RUMBLE upload succeeds and the regulator reports "enabled" during the pulse.
    ok = "SELFTEST_EXIT=0" in out and "SELFTEST_VIB" in out
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
