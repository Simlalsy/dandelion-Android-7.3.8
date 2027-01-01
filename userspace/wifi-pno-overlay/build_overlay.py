#!/usr/bin/env python3
"""Reproducible build of the zz930WifiPnoOverlay vendor RRO APK.

Links against the exact platform resource tables pulled from the device so the
resulting resource IDs match the running Android 13 Wi-Fi APEX resources, then
signs with the AOSP platform key using apksigner. Expected canonical output:
SHA-256 e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2.
"""
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPECTED_APK_SHA256 = "e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2"


def run(cmd, env=None):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, env=env)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pull_from_device(serial, remote, dest):
    cmd = ["adb"]
    if serial:
        cmd += ["-s", serial]
    cmd += ["exec-out", "cat", remote]
    print("+", " ".join(cmd), ">", dest, flush=True)
    with open(dest, "wb") as f:
        subprocess.run(cmd, check=True, stdout=f, timeout=120)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--aapt2", default=None, help="host aapt2 binary (default: aosp-out/host/linux-x86/bin/aapt2 or PATH)")
    ap.add_argument("--apksigner", default=None, help="apksigner.jar path")
    ap.add_argument("--security-dir", default=None, help="directory containing platform.pk8 and platform.x509.pem")
    ap.add_argument("--framework-res", default=None, help="local framework-res.apk for aapt2 -I")
    ap.add_argument("--wifi-res", default=None, help="local ServiceWifiResources.apk for aapt2 -I")
    ap.add_argument("--pull-from-device", nargs="?", const="", default=None, metavar="SERIAL", help="pull resource APKs from device via adb (optional serial)")
    ap.add_argument("--out", default=str(HERE / "files" / "zz930WifiPnoOverlay.apk"))
    ap.add_argument("--no-verify-sha", action="store_true")
    args = ap.parse_args()

    aapt2 = args.aapt2 or "/home/builder/aosp-out/aosp/host/linux-x86/bin/aapt2"
    if not Path(aapt2).is_file():
        aapt2 = "aapt2"
    apksigner = args.apksigner or "/home/builder/aosp/prebuilts/sdk/tools/linux/lib/apksigner.jar"
    sec = Path(args.security_dir or "/home/builder/aosp/build/target/product/security")

    env = dict(os.environ)
    if not env.get("JAVA_HOME") and Path("/home/builder/aosp/prebuilts/jdk/jdk11/linux-x86/bin/java").is_file():
        env["JAVA_HOME"] = "/home/builder/aosp/prebuilts/jdk/jdk11/linux-x86"
        env["PATH"] = env["JAVA_HOME"] + "/bin:" + env.get("PATH", "")

    with tempfile.TemporaryDirectory(prefix="pno_rro_") as td:
        td = Path(td)
        framework_res = args.framework_res
        wifi_res = args.wifi_res
        if args.pull_from_device is not None:
            if not framework_res:
                framework_res = str(td / "framework-res.apk")
                pull_from_device(args.pull_from_device, "/system/framework/framework-res.apk", framework_res)
            if not wifi_res:
                cmd = ["adb"]
                if args.pull_from_device:
                    cmd += ["-s", args.pull_from_device]
                cmd += ["shell", "pm", "path", "com.android.wifi.resources"]
                out = subprocess.check_output(cmd, text=True).strip().splitlines()[0]
                remote = out.split("package:", 1)[1].strip()
                wifi_res = str(td / "ServiceWifiResources.apk")
                pull_from_device(args.pull_from_device, remote, wifi_res)
        if not framework_res or not wifi_res:
            ap.error("provide --framework-res and --wifi-res, or --pull-from-device")
        for p in (framework_res, wifi_res):
            if not Path(p).is_file():
                ap.error(f"resource table missing: {p}")

        compiled = td / "compiled.zip"
        unsigned = td / "zz930WifiPnoOverlay-unsigned.apk"
        signed_tmp = td / "zz930WifiPnoOverlay.apk"
        run([aapt2, "compile", "--dir", str(HERE / "res"), "-o", str(compiled)], env=env)
        run([
            aapt2, "link", "-o", str(unsigned),
            "--manifest", str(HERE / "AndroidManifest.xml"),
            "--min-sdk-version", "33", "--target-sdk-version", "33",
            "--no-resource-deduping", "--no-resource-removal",
            "-I", framework_res, "-I", wifi_res, str(compiled),
        ], env=env)
        run(["java", "-jar", apksigner, "sign", "--key", str(sec / "platform.pk8"), "--cert", str(sec / "platform.x509.pem"), str(unsigned)], env=env)
        run(["java", "-jar", apksigner, "verify", "--verbose", "--print-certs", str(unsigned)], env=env)
        shutil_move(unsigned, signed_tmp)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil_move(signed_tmp, out)
    digest = sha256_file(out)
    print(f"BUILT {out} sha256={digest}")
    if not args.no_verify_sha and digest != EXPECTED_APK_SHA256:
        print(f"ERROR: sha256 {digest} != canonical {EXPECTED_APK_SHA256}", file=sys.stderr)
        return 1
    print("WIFI_PNO_OVERLAY_BUILD_OK")
    return 0


def shutil_move(src, dst):
    os.replace(src, dst)


if __name__ == "__main__":
    sys.exit(main())
