#!/usr/bin/env python3
"""Persistent #930 install / health / rollback driver for Redmi 9A (dandelion).

Only touches p41 (/data via recovery mount) and p33 (boot). Never writes p2
(recovery). Local-only artifacts (.ko, .so, ELF services, boot images and the
BT address seed) are NOT shipped in the public repository: point
DAND_WORK_DIR / --work-dir at a directory holding them (see README.md).
"""
import argparse
import hashlib
import json
import os
import re
import subprocess as sp
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import adb_session as r  # noqa: E402

ORIG219_SHA = "11f5f65d84e7a3a8b209d19b2f8ebd826126d862bb42faa8a9d18c368acfa62d"
REC_SHA = "4d39e59f4585e7bbfc846631ccb45b5bb116a2d551744c3e89f6560f484bd551"
ORIG_LW_SHA = "004de50e8d648d924d318ba9e675aff51d01672915b91885cf81a0eca3e5729d"
ORIG_SIM_SHA = "e47de624e3f80adc7f5cea69c24a8f6c66a6f923512e851d4f78b42eb8516829"
KREBOOT_SHA = "e24e3b3ee65bcf4a68a04589ea7291efa8b7ffd48d3e86d9b512900136eed7df"

WORK_DIR = SCRIPT_DIR
P = BACKUP_DIR = STATE_JSON = None
PERSIST_BOOT_IMG = ORIG219 = None
PERSIST_BOOT_SHA = None
TEXT_DIR_OVERRIDE = None
WIFI_DIR = MODULES_DIR = KREBOOT = None
P_DROPINS = P_SPECIAL_NEW = ALL_NEW_FILES = NEW_DIRS = MKDIR_ORDER = RMDIR_ORDER = None

KO_FILES = [
    "mt6357-auxadc.ko", "mtk_btif_drv.ko", "wmt_drv.ko", "btmtk_wmt.ko",
    "wmt_chrdev_wifi.ko", "wlan_drv_gen4m.ko", "gps_drv.ko",
]

LIBWIFI_REL = "vendor/lib64/libwifi-hal.so"
SIM_RC_REL = "vendor/etc/init/android.hardware.bluetooth@1.1-service.sim.rc"
SIM_BAK_REL = SIM_RC_REL + ".bak"

PROTECTED_EXISTING = [
    "vendor/bin/t208-adb.sh",
    "vendor/etc/init/t208-adb-daily.rc",
    "vendor/etc/init/d9a-219.rc",
    "vendor/etc/init/android.hardware.wifi@1.0-service.rc",
    "vendor/etc/vintf/manifest.xml",
    "vendor/etc/vintf/manifest/android.hardware.wifi@1.0-service.xml",
]
DIR_LISTS = [
    ("init", "vendor/etc/init"),
    ("vintf_manifest", "vendor/etc/vintf/manifest"),
    ("permissions", "vendor/etc/permissions"),
    ("bin_hw", "vendor/bin/hw"),
    ("lib64", "vendor/lib64"),
]
def _text(name):
    cands = []
    if TEXT_DIR_OVERRIDE is not None:
        cands.append(TEXT_DIR_OVERRIDE / name)
    cands += [P / name, WORK_DIR / name, SCRIPT_DIR / "persist_files" / name]
    for c in cands:
        if c.is_file():
            return c
    return SCRIPT_DIR / "persist_files" / name


def _first(*paths):
    for c in paths:
        if c.is_file():
            return c
    return paths[0]


def _build_tables():
    global P_DROPINS, P_SPECIAL_NEW, ALL_NEW_FILES, NEW_DIRS, MKDIR_ORDER, RMDIR_ORDER
    P_DROPINS = [
        ("vendor/etc/init/zz930hal.rc", _text("zz930hal.rc"), "0644", "0:0"),
        ("vendor/bin/zz930hal-prep.sh", _text("zz930hal-prep.sh"), "0755", "0:0"),
        ("vendor/bin/zz930-kreboot", KREBOOT, "0755", "0:0"),
        ("vendor/bin/zz930-bt-mgmt-set-addr", WORK_DIR / "payload930/bin/bt_mgmt_set_addr", "0755", "0:0"),
        ("vendor/bin/zz930-bt-mgmt-ctl-vis", WORK_DIR / "payload930/bin/bt_mgmt_ctl_vis", "0755", "0:0"),
        ("vendor/lib64/libwifi-hal-dandelion.so", WIFI_DIR / "vendor/lib64/libwifi-hal-dandelion.so", "0644", "0:0"),
        ("vendor/bin/hw/wpa_supplicant", WIFI_DIR / "vendor/bin/hw/wpa_supplicant", "0755", "0:0"),
        ("vendor/etc/init/android.hardware.wifi.supplicant-service.rc", _text("wpa_supplicant.rc"), "0644", "0:0"),
        ("vendor/etc/vintf/manifest/android.hardware.wifi.supplicant.xml", _text("android.hardware.wifi.supplicant.xml"), "0644", "0:0"),
        ("vendor/etc/permissions/android.hardware.bluetooth_le.xml", _text("android.hardware.bluetooth_le.xml"), "0644", "0:0"),
        ("vendor/etc/init/android.hardware.bluetooth@1.1-service.btlinux.rc",
         WORK_DIR / "bt-hal-build/vendor/etc/init/android.hardware.bluetooth@1.1-service.btlinux.rc", "0644", "0:0"),
        ("vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux",
         WORK_DIR / "bt-hal-build/vendor/bin/hw/android.hardware.bluetooth@1.1-service.btlinux", "0755", "0:0"),
        ("vendor/bin/zz930-vibrator-service", P / "zz930-vibrator-service", "0755", "0:0"),
        ("vendor/etc/init/zz930-vibrator.rc", _text("zz930-vibrator.rc"), "0644", "0:0"),
        ("vendor/etc/vintf/manifest/zz930-vibrator.xml", _text("zz930-vibrator.xml"), "0644", "0:0"),
        ("vendor/etc/init/zz930-liveview.rc", _text("zz930-liveview.rc"), "0644", "0:0"),
        ("vendor/bin/zz930-liveview-start.sh", _text("zz930-liveview-start.sh"), "0755", "0:0"),
        ("vendor/bin/zz930-gps-bridge", P / "zz930-gps-bridge", "0755", "0:0"),
        ("vendor/bin/zz930-lights-service", P / "zz930-lights-service", "0755", "0:0"),
        ("vendor/bin/zz930-gnss-service", P / "zz930-gnss-service", "0755", "0:0"),
        ("vendor/etc/init/zz930-lights.rc", _text("zz930-lights.rc"), "0644", "0:0"),
        ("vendor/etc/init/zz930-gnss.rc", _text("zz930-gnss.rc"), "0644", "0:0"),
        ("vendor/etc/vintf/manifest/zz930-light.xml", _text("zz930-light.xml"), "0644", "0:0"),
        ("vendor/etc/vintf/manifest/zz930-gnss.xml", _text("zz930-gnss.xml"), "0644", "0:0"),
        ("vendor/etc/permissions/android.hardware.location.gps.xml", _text("android.hardware.location.gps.xml"), "0644", "0:0"),
    ]
    bdaddr = Path(os.environ.get("DAND_BDADDR") or (WORK_DIR / "dandelion.bdaddr"))
    P_SPECIAL_NEW = [
        ("vendor/etc/wifi/wpa_supplicant.conf", _text("wpa_supplicant_930hal.conf"), "0660", "1010:1010"),
        ("vendor/etc/wifi/vendor_hals/libwifi-hal-dandelion.xml", _text("libwifi-hal-dandelion.xml"), "0644", "0:0"),
        ("vendor/etc/bluetooth/dandelion.bdaddr", bdaddr, "0644", "0:0"),

        ("vendor/lib/modules-930/dandelion_normal_reboot.ko", _first(P / "dandelion_normal_reboot.ko", MODULES_DIR / "dandelion_normal_reboot.ko"), "0644", "0:0"),
        ("vendor/bin/zz930-reboot-android", _text("zz930-reboot-android"), "0755", "0:0"),
        ("vendor/bin/zz930-reboot-recovery", _text("zz930-reboot-recovery"), "0755", "0:0"),
    ] + [(f"vendor/lib/modules-930/{k}", MODULES_DIR / k, "0644", "0:0") for k in KO_FILES]
    ALL_NEW_FILES = [rel for rel, *_ in P_DROPINS + P_SPECIAL_NEW]
    NEW_DIRS = ["vendor/etc/wifi", "vendor/etc/wifi/vendor_hals", "vendor/etc/bluetooth", "vendor/lib/modules-930"]
    MKDIR_ORDER = sorted(NEW_DIRS, key=lambda s: s.count("/"))
    RMDIR_ORDER = sorted(NEW_DIRS, key=lambda s: -s.count("/"))


def configure(work_dir=None, boot_img=None, orig219_img=None, text_dir=None, adb=None, serial=None,
              wifi_dir=None, modules_dir=None, kreboot=None):
    """Resolve every path from CLI/env relative to a local work directory (never a personal absolute path)."""
    global WORK_DIR, P, BACKUP_DIR, STATE_JSON, PERSIST_BOOT_IMG, ORIG219, PERSIST_BOOT_SHA
    global TEXT_DIR_OVERRIDE, WIFI_DIR, MODULES_DIR, KREBOOT, ADB
    WORK_DIR = Path(work_dir or os.environ.get("DAND_WORK_DIR") or SCRIPT_DIR).resolve()
    P = WORK_DIR / "persist"
    BACKUP_DIR = WORK_DIR / "persist-backup"
    STATE_JSON = P / "persist-state.json"
    PERSIST_BOOT_IMG = Path(boot_img or os.environ.get("DAND_BOOT_IMG") or (WORK_DIR / "persist-boot.img"))
    ORIG219 = Path(orig219_img or os.environ.get("DAND_ORIG219_IMG") or (WORK_DIR / "pre930-original-219.img"))
    td = text_dir or os.environ.get("DAND_TEXT_DIR")
    TEXT_DIR_OVERRIDE = Path(td) if td else None
    WIFI_DIR = Path(wifi_dir or os.environ.get("DAND_WIFI_OVERLAY_DIR") or (WORK_DIR / "wifi-overlay"))
    MODULES_DIR = Path(modules_dir or os.environ.get("DAND_MODULES_DIR") or (WORK_DIR / "modules-930"))
    KREBOOT = Path(kreboot or os.environ.get("DAND_KREBOOT") or (WORK_DIR / "kreboot" / "kreboot"))
    if adb:
        r.configure(adb)
    if serial:
        os.environ["DAND_SERIAL"] = serial
    ADB = r.ADB
    PERSIST_BOOT_SHA = hashlib.sha256(PERSIST_BOOT_IMG.read_bytes()).hexdigest() if PERSIST_BOOT_IMG.is_file() else None
    _build_tables()


configure()


def check(cond, msg):
    if not cond:
        raise RuntimeError(str(msg))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def raw_run(args, timeout=15, inp=None):
    try:
        p = sp.run([str(x) for x in args], capture_output=True, input=inp, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except sp.TimeoutExpired as e:
        return 124, e.stdout or b"", (e.stderr or b"") + b" [timeout]"


def adb_devices_l():
    rc, out, err = raw_run([ADB, "devices", "-l"], timeout=8)
    rows = []
    for ln in out.decode("utf-8", "replace").splitlines()[1:]:
        parts = ln.split()
        if len(parts) >= 2:
            rows.append((parts[0], parts[1], ln))
    return rows


def rec_transport():
    return r.rec_transport()


def find_android(serial=None):
    return r.find_android(serial)


def aadb(ser, *args, timeout=15):
    return raw_run([ADB, "-s", ser, *args], timeout=timeout)


def p41_mount_script(body):
    mnt = "/tmp/p41mpersist"
    return "\n".join([
        "set -e",
        "umask 077",
        'if grep -qE "mmcblk0p41 | /data | /dev/block/mmcblk0p41 " /proc/mounts; then echo P41_ALREADY_MOUNTED; exit 31; fi',
        f'if grep -qF " {mnt} " /proc/mounts; then echo MOUNTPOINT_BUSY; exit 32; fi',
        f"rm -rf {mnt}",
        f"mkdir -p {mnt}",
        "mounted=0",
        f'cleanup() {{ cd /; if [ "$mounted" = 1 ]; then umount {mnt} || true; fi; }}',
        "trap cleanup 0",
        "trap 'exit 76' HUP INT TERM PIPE",
        f"mount -t ext4 -o rw /dev/block/mmcblk0p41 {mnt}",
        "mounted=1",
        f"R={mnt}",
        body,
        "cd /",
        "sync",
        f"umount {mnt}",
        "mounted=0",
        "trap - 0",
        f'if grep -qF " {mnt} " /proc/mounts; then echo UMOUNT_STILL_MOUNTED; exit 33; fi',
        f"rmdir {mnt}",
        "echo P41_MOUNT_SESSION_OK",
        "",
    ])


def run_rec_script(t, script, timeout=180):
    p = sp.run([ADB, "-t", str(t), "shell", "-T", "sh", "-s"], input=(script.rstrip("\n") + "\n").encode("utf-8"),
               capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", "replace") + "\n" + p.stderr.decode("utf-8", "replace")
    if p.returncode != 0 or "P41_MOUNT_SESSION_OK" not in out:
        raise RuntimeError(f"p41 script failed rc={p.returncode}\n{out[-3500:]}")
    return out


def extract_blocks(text, prefix):
    blocks = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = re.fullmatch(rf"===({re.escape(prefix)}_[A-Z0-9_]+)_BEGIN===", lines[i].strip())
        if m:
            name = m.group(1)
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != f"==={name}_END===":
                if lines[i].strip():
                    body.append(lines[i].strip())
                i += 1
            blocks[name] = body
        i += 1
    return blocks


def rec_precheck(t):
    check(rec_transport() == t, "not sole recovery adb")
    uid = r.identity(t)
    rows = r.sh(t, "sha256sum /dev/block/mmcblk0p33 /dev/block/mmcblk0p2", timeout=60).splitlines()
    check(len(rows) == 2 and rows[1].split()[0] == REC_SHA, ("rec sha bad", rows))
    h = rows[0].split()[0]
    allowed = {ORIG219_SHA}
    if PERSIST_BOOT_SHA:
        allowed.add(PERSIST_BOOT_SHA)
    if STATE_JSON.is_file():
        try:
            v = json.loads(STATE_JSON.read_text(encoding="utf-8")).get("persist_boot_sha")
            if v:
                allowed.add(v)
        except Exception:
            pass
    check(h in allowed, ("unexpected boot sha", h, "local boot image missing? pass --boot-img"))
    check(r.sh(t, "cat /sys/class/power_supply/usb/online") == "1", "usb cable not online")
    check(int(r.sh(t, "cat /sys/class/power_supply/battery/capacity")) >= 40, "battery too low")
    return uid, h


def read_boot(t):
    raw = r.adb("-t", t, "exec-out", "cat", r.BOOT, timeout=65)
    check(len(raw) == r.SIZE and sha(raw) == ORIG219_SHA, "readback != #219")
    check(ORIG219.is_file(), f"local #219 stock boot image missing: {ORIG219} (use --orig219-img or DAND_ORIG219_IMG)")
    check(raw == ORIG219.read_bytes(), "full 64MiB readback != local #219 stock boot image")
    return raw


def flash_boot(t, local_img: Path, expected_sha: str):
    check(local_img.stat().st_size == r.SIZE and sha(local_img.read_bytes()) == expected_sha, "local boot img mismatch")
    uid, _ = rec_precheck(t)
    rem = "/tmp/persist_boot_flash.img"
    r.adb("-t", t, "push", "-Z", str(local_img), rem, timeout=95)
    sh_cmd = (
        "set -e; "
        f"h=$(sha256sum {rem} | cut -d' ' -f1); [ \"$h\" = '{expected_sha}' ] || {{ echo REM_SHA_FAIL; exit 71; }}; "
        "if grep -qE 'mmcblk0p(33|41) | /data |/by-name/(boot|userdata) ' /proc/mounts; then echo MOUNT_BUSY; exit 72; fi; "
        f"dd if={rem} of=/dev/block/mmcblk0p33 bs=65536 count=1024 conv=fsync; sync; "
        "sync; sha256sum /dev/block/mmcblk0p33; sha256sum /dev/block/mmcblk0p2; "
        f"cmp {rem} /dev/block/mmcblk0p33 && echo BOOT_CMP_IDENTICAL; "
        f"rm -f {rem}; sync"
    )
    out = r.sh(t, sh_cmd, timeout=90)
    print("flash_boot out:\n" + out, flush=True)
    check("BOOT_CMP_IDENTICAL" in out and expected_sha in out and REC_SHA in out, "boot flash verify failed")
    check(r.identity(t) == uid and r.transport() == t, "recovery session changed during boot flash")
    if expected_sha == ORIG219_SHA:
        raw = read_boot(t)
        check(len(raw) == r.SIZE and raw == ORIG219.read_bytes(), "full 64MiB readback != #219")
    print(f"BOOT_FLASH_OK sha={expected_sha}", flush=True)


def status():
    t = rec_transport()
    if t:
        uid = r.identity(t)
        out = {
            "mode": "recovery", "tid": t, "boot_id": uid,
            "boot_sha": r.sh(t, "sha256sum /dev/block/mmcblk0p33").split()[0],
            "rec_sha": r.sh(t, "sha256sum /dev/block/mmcblk0p2").split()[0],
            "capacity": r.sh(t, "cat /sys/class/power_supply/battery/capacity"),
        }
        print("STATUS", json.dumps(out), flush=True)
        return out
    ser = find_android()
    if ser:
        rc, out, _ = aadb(ser, "shell", "uname -r; uname -v; getprop sys.boot_completed; getprop ro.bootmode; cat /proc/sys/kernel/random/boot_id", timeout=10)
        print("STATUS ANDROID", ser, out.decode("utf-8", "replace").strip(), flush=True)
        return {"mode": "android", "ser": ser}
    print("STATUS NONE rows=", adb_devices_l(), flush=True)
    return {"mode": "none"}


def apply_persist():
    t = rec_transport()
    check(t, "phone not in recovery")
    uid, boot_h = rec_precheck(t)
    check(boot_h == ORIG219_SHA, f"apply expects #219 boot before starting (got {boot_h}); rollback first if partial")
    check(PERSIST_BOOT_SHA and PERSIST_BOOT_IMG.is_file(), f"local persistent boot image missing: {PERSIST_BOOT_IMG} (use --boot-img or DAND_BOOT_IMG)")
    for rel, local, *_ in P_DROPINS + P_SPECIAL_NEW:
        check(local.is_file(), f"missing local source {local}")
        if local.suffix in (".sh", ".rc") or local.name.endswith(".rc"):
            check(b"\r" not in local.read_bytes(), f"CRLF in {local}")

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    P.mkdir(parents=True, exist_ok=True)
    body_pre = [
        'sha() { sha256sum "$1" | cut -d" " -f1; }',
        f'echo "ORIG_LW_SHA $(sha "$R/{LIBWIFI_REL}")"',
        f'echo "ORIG_LW_STAT $(stat -c "%a:%u:%g" "$R/{LIBWIFI_REL}")"',
        f'echo "ORIG_SIM_SHA $(sha "$R/{SIM_RC_REL}")"',
    ]
    for rel in PROTECTED_EXISTING + ALL_NEW_FILES + [SIM_BAK_REL]:
        body_pre.append(f'if [ -e "$R/{rel}" ]; then echo "EXISTS_PRE {rel} $(sha "$R/{rel}")"; else echo "ABSENT_PRE {rel}"; fi')
    for key, d in DIR_LISTS:
        body_pre += [f"echo '===PRE_{key.upper()}_BEGIN==='", f'ls -1 "$R/{d}" | sort', f"echo '===PRE_{key.upper()}_END==='"]
    out_pre = run_rec_script(t, p41_mount_script("\n".join(body_pre)))

    check(f"ORIG_LW_SHA {ORIG_LW_SHA}" in out_pre, "original libwifi-hal.so sha mismatch")
    check(f"ORIG_SIM_SHA {ORIG_SIM_SHA}" in out_pre, "original sim.rc sha mismatch")
    m_lw = re.search(r"ORIG_LW_STAT (\d+):([\d]+:[\d]+)", out_pre)
    check(m_lw, "missing ORIG_LW_STAT")
    lw_mode, lw_owner = m_lw.group(1), m_lw.group(2)

    for rel in ALL_NEW_FILES + [SIM_BAK_REL]:
        check(f"ABSENT_PRE {rel}" in out_pre, f"new path already exists pre-apply: {rel}")
        check(f"EXISTS_PRE {rel}" not in out_pre, f"new path collision: {rel}")

    prot_shas = {}
    for ln in out_pre.splitlines():
        if ln.startswith("EXISTS_PRE ") and ln.split()[1] in PROTECTED_EXISTING:
            prot_shas[ln.split()[1]] = ln.split()[2]
    check(len(prot_shas) == len(PROTECTED_EXISTING), "missing protected shas")

    pre_lists = extract_blocks(out_pre, "PRE")
    for key, _ in DIR_LISTS:
        check(f"PRE_{key.upper()}" in pre_lists, f"missing pre list {key}")

    st_mnt = r.sh(t, "mkdir -p /tmp/p41lw && mount -t ext4 -o ro,noload /dev/block/mmcblk0p41 /tmp/p41lw && cp /tmp/p41lw/vendor/lib64/libwifi-hal.so /tmp/libwifi-hal.orig && umount /tmp/p41lw && rmdir /tmp/p41lw && sha256sum /tmp/libwifi-hal.orig && stat -c %s /tmp/libwifi-hal.orig", timeout=30)
    print("lw staging:", st_mnt.strip().replace("\n", " "), flush=True)
    lw_bytes = r.adb("-t", t, "exec-out", "cat /tmp/libwifi-hal.orig", timeout=30)
    check(sha(lw_bytes) == ORIG_LW_SHA, "pulled libwifi-hal.so sha mismatch")
    (BACKUP_DIR / "libwifi-hal.so.orig").write_bytes(lw_bytes)
    r.sh(t, "rm -f /tmp/libwifi-hal.orig", timeout=10)

    # Stage all local files into recovery /tmp/persist_files/ then write to p41 via mount
    staging_dir = "/tmp/persist_files"
    r.sh(t, f"rm -rf {staging_dir} && mkdir -p {staging_dir}", timeout=15)
    push_map = []  # (staging_name, target_rel, mode, owner, expected_sha)
    for idx, (rel, local, mode, owner) in enumerate(P_DROPINS + P_SPECIAL_NEW):
        sname = f"f{idx:02d}"
        r.adb("-t", t, "push", "-Z", str(local), f"{staging_dir}/{sname}", timeout=60)
        push_map.append((sname, rel, mode, owner, sha(local.read_bytes())))
    r.adb("-t", t, "push", "-Z", str(BACKUP_DIR / "libwifi-hal.so.orig"), f"{staging_dir}/lw_orig", timeout=60)
    push_map.append(("lw_orig", LIBWIFI_REL, lw_mode, lw_owner, ORIG_LW_SHA))
    new_lw_local = WIFI_DIR / "vendor/lib64/libwifi-hal.so"
    check(new_lw_local.is_file(), f"missing local Wi-Fi overlay libwifi-hal.so: {new_lw_local} (set DAND_WIFI_OVERLAY_DIR)")
    new_lw_bytes = new_lw_local.read_bytes()
    r.adb("-t", t, "push", "-Z", str(new_lw_local), f"{staging_dir}/lw_new", timeout=60)
    push_map.append(("lw_new", LIBWIFI_REL, lw_mode, lw_owner, sha(new_lw_bytes)))

    write_lines = [
        "set -e",
        f'for sub in { " ".join(MKDIR_ORDER) }; do mkdir -p "$R/$sub" && chmod 0755 "$R/$sub" && chown 0:0 "$R/$sub"; done',
    ]
    for d in NEW_DIRS:
        write_lines.append(f'[ "$(stat -c "%a" "$R/{d}")" = "755" ] || {{ echo BAD_DIR_MODE {d}; exit 44; }}')
    write_lines.append('echo DIRS_MODE_0755_ALL_OK')
    write_lines += [
        'sha() { sha256sum "$1" | cut -d" " -f1; }',
        f'[ ! -e "$R/{SIM_BAK_REL}" ] || {{ echo SIM_BAK_COLLISION; exit 41; }}',
        f'mv "$R/{SIM_RC_REL}" "$R/{SIM_BAK_REL}"',
        f'[ "$(sha "$R/{SIM_BAK_REL}")" = "{ORIG_SIM_SHA}" ] || {{ echo MOVED_SIM_SHA_FAIL; exit 42; }}',
    ]
    for sname, rel, mode, owner, fsha in push_map:
        write_lines += [
            f'cp {staging_dir}/{sname} "$R/{rel}.k9tmp"',
            f'chown {owner} "$R/{rel}.k9tmp"',
            f'chmod {mode} "$R/{rel}.k9tmp"',
            f'mv "$R/{rel}.k9tmp" "$R/{rel}"',
            f'[ "$(sha "$R/{rel}")" = "{fsha}" ] || {{ echo WRITE_SHA_FAIL {rel}; exit 43; }}',
            f'echo "WROTE_OK {rel} {mode} {owner}"',
        ]
    write_lines.append(f'rm -rf {staging_dir}')
    write_lines.append("sync")
    out_w = run_rec_script(t, p41_mount_script("\n".join(write_lines)), timeout=240)
    for _, rel, *_ in push_map:
        check(f"WROTE_OK {rel} " in out_w, f"missing WROTE_OK {rel}")
    check("P41_MOUNT_SESSION_OK" in out_w and "DIRS_MODE_0755_ALL_OK" in out_w, "p41 session or dir modes incomplete")
    print("PERSIST_P41_WRITE_ALL_OK files=", len(push_map), flush=True)

    state = {
        "boot_id_at_apply": uid, "lw_mode": lw_mode, "lw_owner": lw_owner,
        "prot_shas": prot_shas, "pre_lists": pre_lists, "expected_writes": push_map,
        "persist_boot_sha": PERSIST_BOOT_SHA, "orig219_sha": ORIG219_SHA,
    }
    STATE_JSON.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    # Flash persistent #930 boot to p33 and verify 64MiB byte-identical
    flash_boot(t, PERSIST_BOOT_IMG, PERSIST_BOOT_SHA)
    check(sha(STATE_JSON.read_bytes()) and r.sh(t, "sha256sum /dev/block/mmcblk0p2").split()[0] == REC_SHA, "rec sha changed")
    print("APPLY_PERSIST_COMPLETE", flush=True)


def plan_rollback_preflight(pre_blocks, sim_bak_sha, prot_got, st, all_new_files, sim_bak_rel, sim_rc_rel, dir_lists, orig_sim_sha):
    """Pure preflight model for pd.rollback(): simulate post-rollback directory contents without writing."""
    problems = []
    if sim_bak_sha is not None and sim_bak_sha != orig_sim_sha:
        problems.append(f"{sim_bak_rel} sha256 {sim_bak_sha} != expected {orig_sim_sha}")
    if prot_got != st.get("prot_shas"):
        bad = sorted(k for k in set(prot_got) | set(st.get("prot_shas", {})) if prot_got.get(k) != st.get("prot_shas", {}).get(k))
        problems.append(f"protected files SHA mismatch before writes: {bad}")
    new_names_by_dir = {}
    for rel in all_new_files:
        d, _, n = rel.rpartition("/")
        new_names_by_dir.setdefault(d, set()).add(n)
    sim_bak_name = sim_bak_rel.rpartition("/")[2]
    sim_name = sim_rc_rel.rpartition("/")[2]
    for key, d in dir_lists:
        k = key.upper()
        cur = list(pre_blocks.get(f"PREFCHK_{k}", []))
        after = {n for n in cur if n not in new_names_by_dir.get(d, set()) and n != sim_bak_name}
        if sim_rc_rel.startswith(d + "/"):
            if sim_bak_sha is not None or sim_name in cur:
                after.add(sim_name)
        want = sorted(st["pre_lists"][f"PRE_{k}"])
        got_s = sorted(after)
        if got_s != want:
            problems.append(
                f"{key} preflight post-rollback listing differs (extra={sorted(set(got_s)-set(want))}, missing={sorted(set(want)-set(got_s))})"
            )
    return problems


def rollback():
    t = rec_transport()
    check(t, "rollback requires recovery ADB")
    rec_precheck(t)
    check(STATE_JSON.exists(), "persist-state.json missing")
    st = json.loads(STATE_JSON.read_text(encoding="utf-8"))

    backup_lw = BACKUP_DIR / "libwifi-hal.so.orig"
    check(backup_lw.exists() and sha(backup_lw.read_bytes()) == ORIG_LW_SHA, "local libwifi backup bad")

    # READ-ONLY preflight on Recovery p41 BEFORE any staging/p41 write or boot flash:
    # Verify that after our planned restore/rm/mv operations the 5 DIR_LISTS directories will
    # match original pre_lists and protected SHAs match. If any unexpected foreign file remains
    # (or a protected file was modified), abort here with ZERO writes to p41 so the device stays
    # bootable on #930 instead of crashing mid-way after half of /vendor has been wiped.
    pre_lines = ['sha() { sha256sum "$1" | cut -d" " -f1; }']
    for key, d in DIR_LISTS:
        pre_lines += [f"echo '===PREFCHK_{key.upper()}_BEGIN==='", f'ls -1 "$R/{d}" | sort', f"echo '===PREFCHK_{key.upper()}_END==='"]
    pre_lines.append(f'if [ -f "$R/{SIM_BAK_REL}" ]; then echo "PRE_SIM_BAK $(sha "$R/{SIM_BAK_REL}")"; else echo PRE_SIM_BAK_ABSENT; fi')
    for rel in PROTECTED_EXISTING:
        pre_lines.append(f'echo "PRE_PROT {rel} $(sha "$R/{rel}")"')
    pre_lines.append("echo PREFLIGHT_READ_DONE")
    pout = run_rec_script(t, p41_mount_script("\n".join(pre_lines)), timeout=90)
    check("PREFLIGHT_READ_DONE" in pout and "P41_MOUNT_SESSION_OK" in pout, "rollback preflight mount session failed")
    pre_blocks = extract_blocks(pout, "PREFCHK")
    sim_bak_lines = [l for l in pout.splitlines() if l.startswith("PRE_SIM_BAK ")]
    sim_bak_present = bool(sim_bak_lines) or ("PRE_SIM_BAK_ABSENT" not in pout)
    sim_bak_sha = sim_bak_lines[0].split()[1] if sim_bak_lines else None
    sim_bak_absent_marker = "PRE_SIM_BAK_ABSENT" in pout
    prot_pre = {l.split()[1]: l.split()[2] for l in pout.splitlines() if l.startswith("PRE_PROT ")}
    probs = plan_rollback_preflight(
        pre_blocks=pre_blocks,
        sim_bak_sha=(sim_bak_sha if sim_bak_present and not sim_bak_absent_marker else None),
        prot_got=prot_pre, st=st, all_new_files=ALL_NEW_FILES,
        sim_bak_rel=SIM_BAK_REL, sim_rc_rel=SIM_RC_REL, dir_lists=DIR_LISTS,
        orig_sim_sha=ORIG_SIM_SHA,
    )
    check(not probs, f"ROLLBACK_PREFLIGHT_ABORT_ZERO_P41_WRITES: {probs}; run camera/hostapd/feature/sd drop-in cleanup first or inspect foreign files")

    staging_dir = "/tmp/rollback_files"
    r.sh(t, f"rm -rf {staging_dir} && mkdir -p {staging_dir}", timeout=15)
    r.adb("-t", t, "push", "-Z", str(backup_lw), f"{staging_dir}/lw_orig", timeout=60)

    lines = [
        "set -e",
        'sha() { sha256sum "$1" | cut -d" " -f1; }',
        f'[ ! -f {staging_dir}/lw_orig ] || [ "$(sha {staging_dir}/lw_orig)" = "{ORIG_LW_SHA}" ] || {{ echo LW_BKUP_BAD; exit 51; }}',
        f'cp {staging_dir}/lw_orig "$R/{LIBWIFI_REL}.rtmp"',
        f'chown {st["lw_owner"]} "$R/{LIBWIFI_REL}.rtmp"',
        f'chmod {st["lw_mode"]} "$R/{LIBWIFI_REL}.rtmp"',
        f'mv "$R/{LIBWIFI_REL}.rtmp" "$R/{LIBWIFI_REL}"',
        f'[ "$(sha "$R/{LIBWIFI_REL}")" = "{ORIG_LW_SHA}" ] && echo RESTORED_LW_OK',
        f'if [ -f "$R/{SIM_BAK_REL}" ]; then',
        f'    [ "$(sha "$R/{SIM_BAK_REL}")" = "{ORIG_SIM_SHA}" ] || {{ echo SIM_BAK_SHA_BAD; exit 52; }}',
        f'    mv "$R/{SIM_BAK_REL}" "$R/{SIM_RC_REL}"',
        'fi',
        f'[ -f "$R/{SIM_RC_REL}" ] || {{ echo SIM_RC_MISSING_ON_ROLLBACK; exit 53; }}',
        f'[ "$(sha "$R/{SIM_RC_REL}")" = "{ORIG_SIM_SHA}" ] && echo RESTORED_SIM_OK',
    ]
    for rel in ALL_NEW_FILES:
        lines.append(f'rm -f "$R/{rel}"')
    for d in RMDIR_ORDER:
        lines.append(f'if [ -d "$R/{d}" ]; then rmdir "$R/{d}" || {{ echo RMDIR_NOT_EMPTY {d}; ls -la "$R/{d}"; exit 54; }}; fi')
    # Clean /data runtime artifacts produced by our persistent run
    lines += [
        'if [ -d "$R/data/vendor/wifi" ]; then',
        '    rm -f "$R/data/vendor/wifi/wpa/sockets/"* "$R/data/vendor/wifi/wpa/"* 2>/dev/null || true',
        '    rmdir "$R/data/vendor/wifi/wpa/sockets" 2>/dev/null || true',
        '    rmdir "$R/data/vendor/wifi/wpa" 2>/dev/null || true',
        '    rmdir "$R/data/vendor/wifi" 2>/dev/null || echo "LEFT data/vendor/wifi nonempty"',
        "fi",
        'if [ -d "$R/data/vendor/k930hal" ]; then rm -f "$R/data/vendor/k930hal/"* 2>/dev/null || true; rmdir "$R/data/vendor/k930hal" || echo "LEFT data/vendor/k930hal nonempty"; fi',
        'rm -rf "$R/data/local/tmp/persist_out" "$R/data/local/tmp/kreboot_p" "$R/data/local/tmp/wifi_scan_persist.txt"',
        f'echo "CLEAN_SHA_LW $(sha "$R/{LIBWIFI_REL}")"',
        f'echo "CLEAN_SHA_SIM $(sha "$R/{SIM_RC_REL}")"',
    ]
    for rel in ALL_NEW_FILES + [SIM_BAK_REL] + NEW_DIRS:
        lines.append(f'[ ! -e "$R/{rel}" ] && echo "ABSENT_ROLLBACK {rel}" || {{ echo "STILL_EXISTS {rel}"; exit 55; }}')
    for rel in PROTECTED_EXISTING:
        lines.append(f'echo "PROT_ROLLBACK {rel} $(sha "$R/{rel}")"')
    for key, d in DIR_LISTS:
        lines += [f"echo '===ROLL_{key.upper()}_BEGIN==='", f'ls -1 "$R/{d}" | sort', f"echo '===ROLL_{key.upper()}_END==='"]
    out = run_rec_script(t, p41_mount_script("\n".join(lines)), timeout=180)
    check("RESTORED_LW_OK" in out and "RESTORED_SIM_OK" in out, "original file restore not confirmed")
    for rel in ALL_NEW_FILES + [SIM_BAK_REL] + NEW_DIRS:
        check(f"ABSENT_ROLLBACK {rel}" in out, f"not absent after rollback: {rel}")
    prot_got = {l.split()[1]: l.split()[2] for l in out.splitlines() if l.startswith("PROT_ROLLBACK")}
    check(prot_got == st["prot_shas"], "protected SHA mismatch after rollback")
    blocks = extract_blocks(out, "ROLL")
    for key, _ in DIR_LISTS:
        got = blocks.get(f"ROLL_{key.upper()}", [])
        want = st["pre_lists"][f"PRE_{key.upper()}"]
        check(got == want, f"dir list mismatch after rollback {key}: diff={set(got) ^ set(want)}")
    r.sh(t, f"rm -rf {staging_dir}", timeout=15)

    # Restore #219 boot and verify 64MiB byte-identical
    cur_h = r.sh(t, "sha256sum /dev/block/mmcblk0p33", timeout=60).split()[0]
    if cur_h != ORIG219_SHA:
        flash_boot(t, ORIG219, ORIG219_SHA)
    else:
        raw = r.adb("-t", t, "exec-out", "cat /dev/block/mmcblk0p33", timeout=65)
        check(len(raw) == r.SIZE and sha(raw) == ORIG219_SHA and raw == ORIG219.read_bytes(), "#219 full readback mismatch")
        check(r.identity(t) == rec_precheck(t)[0], "identity changed after readback")
    check(r.sh(t, "sha256sum /dev/block/mmcblk0p2").split()[0] == REC_SHA, "rec sha changed")
    print("ROLLBACK_FULLY_VERIFIED_OK (p41 byte/SHA/list restored + boot #219 64MiB verified + recovery untouched)", flush=True)


def rec_boot_android():
    t = rec_transport()
    check(t, "not in recovery")
    uid, _ = rec_precheck(t)
    print("Booting normal Android from persistent p33 boot ...", flush=True)
    # Run kreboot detached so adb shell drop doesn't interrupt reboot syscall
    r.sh(t, "cp /vendor/bin/true /dev/null 2>/dev/null; true", timeout=5)
    # Push kreboot to /tmp in recovery RAM
    r.adb("-t", t, "push", "-Z", str(KREBOOT), "/tmp/kreboot_rec", timeout=30)
    check(r.sh(t, "sha256sum /tmp/kreboot_rec").split()[0] == KREBOOT_SHA, "kreboot sha in ram mismatch")
    r.sh(t, "chmod 0755 /tmp/kreboot_rec", timeout=10)
    try:
        r.sh(t, "setsid /tmp/kreboot_rec </dev/null >/tmp/kreboot_rec.out 2>&1 &", timeout=8)
    except Exception as e:
        print("reboot launch note:", str(e)[:100], flush=True)
    # Wait for recovery ADB to drop then for Android to appear
    deadline = time.monotonic() + 240
    dropped = False
    while time.monotonic() < deadline:
        time.sleep(2.0)
        t_now = rec_transport()
        if not t_now or t_now != t:
            dropped = True
            break
    check(dropped, "recovery did not reboot away")


def wait_android_boot_completed(timeout_s=360):
    deadline = time.monotonic() + timeout_s
    ser = None
    bc = ""
    last_log = 0.0
    while time.monotonic() < deadline:
        s = find_android()
        if s:
            ser = s
            rc, out, _ = aadb(s, "shell", "getprop sys.boot_completed; uname -r; cat /proc/sys/kernel/random/boot_id", timeout=10)
            txt = out.decode("utf-8", "replace").strip().splitlines() if rc == 0 else []
            if txt:
                bc = txt[0].strip()
            if bc == "1" and len(txt) == 3:
                print(f"ANDROID_BOOT_COMPLETED ser={s} kernel={txt[1]} boot_id={txt[2]}", flush=True)
                time.sleep(15)  # allow t208-adb.sh & HAL settle
                return ser, txt[2]
        now = time.monotonic()
        if now - last_log > 15:
            print("  waiting android...", r.stamp(), "adb_rows=", adb_devices_l(), "bc=", bc, flush=True)
            last_log = now
        time.sleep(3.0)
    raise RuntimeError(f"Android boot_completed not reached within {timeout_s}s (ser={ser}, bc={bc})")


def run_adb_root_stdin(ser, script, timeout=90):
    # Check uid
    rc, out, _ = aadb(ser, "shell", "id -u", timeout=8)
    uid = out.decode("utf-8", "replace").strip()
    if uid == "0":
        cmd = ["sh", "-s"]
    else:
        cmd = ["su", "0", "sh", "-s"]
    p = sp.run([ADB, "-s", ser, "shell", "-T", *cmd], input=(script.rstrip("\n") + "\n").encode("utf-8"),
               capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout.decode("utf-8", "replace") + "\n" + p.stderr.decode("utf-8", "replace"))


def _sh_single(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def verify_android(label, do_bt_cycle=False, open_ap=None):
    ser, boot_id = wait_android_boot_completed(timeout_s=300)
    outdir = P / f"results-{label}"
    outdir.mkdir(parents=True, exist_ok=True)
    expected_boot = PERSIST_BOOT_SHA
    if not expected_boot and STATE_JSON.is_file():
        expected_boot = json.loads(STATE_JSON.read_text(encoding="utf-8")).get("persist_boot_sha")
    check(expected_boot, f"persistent boot SHA unknown: local boot image missing ({PERSIST_BOOT_IMG}); pass --boot-img")

    remote = r'''
export PATH=/system/bin:/vendor/bin
timeout() { command timeout -k 2 "$@"; }
echo "== BASIC =="
echo "KERNEL_REL=$(uname -r)"
echo "KERNEL_VER=$(uname -v)"
echo "BOOTMODE=$(getprop ro.bootmode)"
echo "DEV_BOOT=$(readlink -f /dev/block/by-name/boot)"
echo "P33_SHA=$(sha256sum /dev/block/mmcblk0p33 2>/dev/null | cut -d' ' -f1)"
echo "SYS_BOOT_COMPLETED=$(getprop sys.boot_completed)"
echo "SF_SVC=$(getprop init.svc.surfaceflinger)"
echo "GPU_PROCS=$(grep -E '^(pvrsrvkm|pvr7_compat) ' /proc/modules | awk '{print $1}' | tr '\n' ',')"
for m in mt6357_auxadc mtk_btif_drv wmt_drv btmtk_wmt wmt_chrdev_wifi wlan_drv_gen4m dandelion_normal_reboot; do
    if grep -q "^$m " /proc/modules; then echo "MOD_${m}=1"; else echo "MOD_${m}=0"; fi
done
echo "WMTWIFI_OWN=$(stat -c '%u:%g' /dev/wmtWifi 2>/dev/null)"
echo "WMTWIFI_LS=$(ls -ln /dev/wmtWifi 2>/dev/null)"
echo "== PREP LOG =="
cat /data/vendor/k930hal/prep.log 2>&1 || true
echo "PREP_HAS_DONE=$(grep -c PREP_DONE /data/vendor/k930hal/prep.log 2>/dev/null)"

echo "== BT INITIAL =="
echo "BT_SVC=$(getprop init.svc.vendor.bluetooth-1-1)"
BT_DUMP=$(timeout 20 dumpsys bluetooth_manager 2>&1)
echo "$BT_DUMP" | grep -E "state:|enabled:|address:|Bluetooth crashed" | head -n 10
echo "BT_TOMB_BEFORE=$(ls -1 /data/tombstones 2>/dev/null | wc -l)"

echo "== WIFI =="
timeout 20 cmd wifi set-wifi-enabled enabled 2>&1
sleep 3
timeout 15 cmd wifi start-scan 2>&1
sleep 5
SCAN=$(timeout 20 cmd wifi list-scan-results 2>&1)
echo "$SCAN" | head -n 30
echo "$SCAN" > /data/local/tmp/wifi_scan_persist.txt
SCAN_N=$(echo "$SCAN" | grep -E "([0-9a-f]{2}:){5}[0-9a-f]{2}" | wc -l)
echo "WIFI_SCAN_BSS_COUNT=$SCAN_N"
ST=$(timeout 20 cmd wifi status 2>&1)
echo "$ST" | grep -E "Wifi is |WifiInfo:" | head -n 5
EXPECT_AP=__OPEN_AP_Q__
if [ -n "$EXPECT_AP" ]; then
    if ! echo "$ST" | grep -qF "Wifi is connected to \"$EXPECT_AP\""; then
        timeout 15 cmd wifi connect-network "$EXPECT_AP" open 2>&1
    fi
    conn=0
    for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
        ST=$(timeout 20 cmd wifi status 2>&1)
        if echo "$ST" | grep -qF "Wifi is connected to \"$EXPECT_AP\"" && ip -4 addr show wlan0 2>/dev/null | grep -q 'inet '; then
            conn=1
            echo "WIFI_CONNECTED_POLL=$i"
            break
        fi
        sleep 3
    done
    echo "WIFI_CONNECTED=$conn"
else
    echo "WIFI_CONNECTED=0"
    echo "WIFI_CONNECT_SKIPPED=no --open-ap supplied"
fi
timeout 20 cmd wifi status 2>&1 | grep -E "Wifi is |WifiInfo:" | head -n 5
ip -4 addr show wlan0 2>&1 | grep inet
echo "TABLE_WLAN0_ROUTE=$(ip -4 route show table wlan0 2>/dev/null | tr '\n' ';')"
gw=$( (ip -4 route show table wlan0 2>/dev/null; ip -4 route show 2>/dev/null) | awk '/default via/ {print $3; exit}')
echo "WIFI_GW=$gw"
if [ -n "$gw" ] && [ -n "$EXPECT_AP" ]; then
    timeout 15 ping -c 3 -W 3 "$gw"
    echo "PING_GW_RC=$?"
fi

echo "== UI CAPTURES =="
input keyevent KEYCODE_WAKEUP 2>/dev/null || true
BL=/sys/class/backlight/14014000.dsi.0
if [ -d "$BL" ]; then echo $(( $(cat "$BL/max_brightness") * 90 / 100 )) > "$BL/brightness" 2>/dev/null || true; fi
wm dismiss-keyguard 2>/dev/null || true
mkdir -p /data/local/tmp/persist_out
timeout 15 am start -a android.settings.WIFI_SETTINGS 2>&1
sleep 10
timeout 15 screencap -p /data/local/tmp/persist_out/wifi.png 2>&1
chmod 0644 /data/local/tmp/persist_out/wifi.png

timeout 15 am start -a android.settings.BLUETOOTH_SETTINGS 2>&1
sleep 4
timeout 5 input tap 380 469 2>&1 || true
sleep 11
timeout 15 screencap -p /data/local/tmp/persist_out/bt.png 2>&1
timeout 20 uiautomator dump /data/local/tmp/persist_out/ui_bt.xml 2>&1
chmod 0644 /data/local/tmp/persist_out/bt.png /data/local/tmp/persist_out/ui_bt.xml 2>/dev/null || true

echo "== BT CYCLE =="
if [ "__DO_CYCLE__" = "1" ]; then
    TB0=$(ls -1 /data/tombstones 2>/dev/null | wc -l)
    timeout 20 cmd bluetooth_manager disable 2>&1
    off=0
    for i in 1 2 3 4 5 6 7 8 9 10; do
        st=$(timeout 15 dumpsys bluetooth_manager 2>&1 | grep -m1 'state:')
        if echo "$st" | grep -q 'OFF'; then off=1; break; fi
        sleep 2
    done
    echo "BT_CYCLE_OFF_OK=$off"
    timeout 20 cmd bluetooth_manager enable 2>&1
    on=0
    for i in 1 2 3 4 5 6 7 8 9 10; do
        st=$(timeout 15 dumpsys bluetooth_manager 2>&1 | grep -m1 'state:')
        if echo "$st" | grep -q 'state: ON'; then on=1; break; fi
        sleep 2
    done
    echo "BT_CYCLE_ON_OK=$on"
    TB1=$(ls -1 /data/tombstones 2>/dev/null | wc -l)
    echo "BT_TOMB_AFTER=$TB1"
fi
echo "BT_SVC_END=$(getprop init.svc.vendor.bluetooth-1-1)"
timeout 20 dumpsys bluetooth_manager 2>&1 | grep -E "state:|address:|Bluetooth crashed" | head -n 6
echo "VERIFY_SCRIPT_DONE"
'''.replace("__DO_CYCLE__", "1" if do_bt_cycle else "0").replace("__OPEN_AP_Q__", _sh_single(open_ap or ""))

    rc, out = run_adb_root_stdin(ser, remote, timeout=320)
    (outdir / "verify.log").write_bytes(out.encode("utf-8", "replace"))
    print(out[-7000:], flush=True)

    # Pull screenshots and scan file
    for remote_f, local_f in [
        ("/data/local/tmp/persist_out/wifi.png", outdir / "screen_wifi.png"),
        ("/data/local/tmp/persist_out/bt.png", outdir / "screen_bt.png"),
        ("/data/local/tmp/persist_out/ui_bt.xml", outdir / "ui_bt.xml"),
        ("/data/local/tmp/wifi_scan_persist.txt", outdir / "wifi_scan.txt"),
    ]:
        rcc, content, _ = aadb(ser, "exec-out", f"cat {remote_f}", timeout=20)
        if rcc == 0 and len(content) > 10:
            local_f.write_bytes(content)
    run_adb_root_stdin(ser, "rm -rf /data/local/tmp/persist_out /data/local/tmp/wifi_scan_persist.txt", timeout=15)

    # Assertions on parsed text
    checks = []
    def want(name, cond):
        checks.append((name, bool(cond)))

    want("verify_script_done", "VERIFY_SCRIPT_DONE" in out)
    want("kernel_7.3.8", "KERNEL_REL=7.3.8-userxd+" in out)
    want("kernel_930", "#930 " in out)
    want("not_recovery", "BOOTMODE=recovery" not in out)
    want("boot_completed", "SYS_BOOT_COMPLETED=1" in out)
    want("surfaceflinger_running", "SF_SVC=running" in out)
    want("gpu_ddk_loaded", "pvrsrvkm" in out and "pvr7_compat" in out)
    want("dev_boot_is_p33", "DEV_BOOT=/dev/block/mmcblk0p33" in out)
    want("p33_sha_matches_persistent_boot", f"P33_SHA={expected_boot}" in out)
    for m in ["mt6357_auxadc", "mtk_btif_drv", "wmt_drv", "btmtk_wmt", "wmt_chrdev_wifi", "wlan_drv_gen4m", "dandelion_normal_reboot"]:
        want(f"mod_{m}", f"MOD_{m}=1" in out)
    want("wmtwifi_perm", "WMTWIFI_OWN=1010:1010" in out)
    want("prep_done", re.search(r"PREP_HAS_DONE=[1-9]", out) is not None)
    want("bt_hal_running", re.search(r"BT_SVC_END=running", out) is not None)
    want("bt_on_at_end", "state: ON" in out)
    want("bt_crash_0", "Bluetooth crashed 0 times" in out)
    mscan = re.search(r"WIFI_SCAN_BSS_COUNT=(\d+)", out)
    want("wifi_scan_3plus", mscan and int(mscan.group(1)) >= 3)
    skipped = []
    if open_ap:
        want("wifi_connected", "WIFI_CONNECTED=1" in out)
        want("ping_gateway", "PING_GW_RC=0" in out)
    else:
        skipped += ["wifi_connected", "ping_gateway"]
        want("wifi_connect_test_skipped", "WIFI_CONNECT_SKIPPED=no --open-ap supplied" in out)
    sw = outdir / "screen_wifi.png"
    sb = outdir / "screen_bt.png"
    want("wifi_png_size", sw.exists() and sw.stat().st_size > 20000)
    want("bt_png_size", sb.exists() and sb.stat().st_size > 20000)
    if do_bt_cycle:
        want("bt_cycle_off", "BT_CYCLE_OFF_OK=1" in out)
        want("bt_cycle_on", "BT_CYCLE_ON_OK=1" in out)
        want("tombstone_zero_delta", re.search(r"BT_TOMB_BEFORE=(\d+)", out) and re.search(r"BT_TOMB_AFTER=(\d+)", out) and
             int(re.search(r"BT_TOMB_BEFORE=(\d+)", out).group(1)) == int(re.search(r"BT_TOMB_AFTER=(\d+)", out).group(1)))

    summary = {"label": label, "ser": ser, "boot_id": boot_id, "p33_sha_expected": expected_boot,
               "checks": dict(checks), "skipped": skipped, "all_pass": all(v for _, v in checks)}
    (outdir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("VERIFY_SUMMARY", label, "all_pass=", summary["all_pass"], {k: v for k, v in checks if not v}, flush=True)
    if not summary["all_pass"]:
        raise RuntimeError(f"verify_android checks failed for {label}: {[k for k, v in checks if not v]}")
    return ser, boot_id


def normal_reboot_from_android(ser):
    print("Triggering graceful warm reboot via /vendor/bin/zz930-reboot-android ...", flush=True)
    try:
        run_adb_root_stdin(ser, "sh /vendor/bin/zz930-reboot-android\n", timeout=12)
    except Exception as e:
        print("reboot trigger pipe closed/timeout (expected on reset):", type(e).__name__, flush=True)
    time.sleep(5)


def android_to_recovery(ser):
    print("Triggering graceful reboot into Recovery via /vendor/bin/zz930-reboot-recovery ...", flush=True)
    try:
        run_adb_root_stdin(ser, "rm -f /data/local/tmp/kreboot_p\nsh /vendor/bin/zz930-reboot-recovery\n", timeout=12)
    except Exception as e:
        print("recovery reboot trigger pipe closed/timeout (expected on reset):", type(e).__name__, flush=True)
    time.sleep(5)


def wait_recovery_fresh(timeout_s=180, old_uid=None):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        t = rec_transport()
        if t:
            try:
                uid = r.identity(t)
                if uid != old_uid:
                    return t, uid
            except Exception:
                pass
        time.sleep(2.5)
    raise RuntimeError("did not reach fresh r48 recovery in time")


def main():
    ap = argparse.ArgumentParser(description="Persistent #930 install / health / rollback driver (dandelion, p41 drop-ins + p33 boot only).")
    ap.add_argument("--work-dir", default=None, help="Local directory with persist/, modules-930/, payload930/, bt-hal-build/, wifi-overlay/ ... (env DAND_WORK_DIR)")
    ap.add_argument("--boot-img", default=None, help="Local persistent #930 boot image; its SHA-256 becomes PERSIST_BOOT_SHA (env DAND_BOOT_IMG)")
    ap.add_argument("--orig219-img", default=None, help="Local stock #219 64MiB boot image used for restore/readback compare (env DAND_ORIG219_IMG)")
    ap.add_argument("--text-dir", default=None, help="Override directory for the text drop-ins (env DAND_TEXT_DIR)")
    ap.add_argument("--adb", default=None, help="adb executable (env DAND_ADB, default: adb on PATH)")
    ap.add_argument("--serial", default=None, help="Android adb serial when several devices are attached (env DAND_SERIAL)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--status", action="store_true", help="Read-only state summary (recovery or Android)")
    g.add_argument("--apply", action="store_true", help="Install persistent drop-ins to p41 from stock #219, then flash #930 boot to p33")
    g.add_argument("--rollback", action="store_true", help="Remove drop-ins, restore original libwifi-hal.so / sim.rc, verify dir lists, restore #219 boot")
    g.add_argument("--boot-android", action="store_true", help="Gracefully reboot from recovery ADB into the persistent Android boot")
    g.add_argument("--verify", metavar="LABEL", help="Booted-Android health assertion run; saves text/screenshots under <work-dir>/persist/results-LABEL")
    g.add_argument("--normal-reboot", action="store_true", help="Graceful warm reboot from Android via dandelion_normal_reboot and wait for the new boot_id")
    g.add_argument("--to-recovery", action="store_true", help="Gracefully reboot Android into recovery and wait for fresh recovery boot_id")
    ap.add_argument("--cycle", action="store_true", help="With --verify: include Bluetooth off/on cycle check")
    ap.add_argument("--open-ap", default=None, metavar="SSID", help="With --verify: optional open Wi-Fi AP to connect and ping gateway for (no SSID is hardcoded)")
    args = ap.parse_args()
    configure(work_dir=args.work_dir, boot_img=args.boot_img, orig219_img=args.orig219_img,
              text_dir=args.text_dir, adb=args.adb, serial=args.serial)

    if args.status:
        status()
    elif args.apply:
        apply_persist()
    elif args.boot_android:
        rec_boot_android()
    elif args.verify:
        verify_android(args.verify, do_bt_cycle=args.cycle, open_ap=args.open_ap)
    elif args.normal_reboot:
        ser = find_android()
        check(ser, "android adb not present for normal reboot")
        _, old_uid = wait_android_boot_completed(timeout_s=30)
        normal_reboot_from_android(ser)
        disc_deadline = time.monotonic() + 90
        changed = False
        while time.monotonic() < disc_deadline:
            s = find_android()
            if not s:
                changed = True
                break
            rcc, oo, _ = aadb(s, "shell", "cat /proc/sys/kernel/random/boot_id", timeout=5)
            if rcc == 0 and oo.decode("utf-8", "replace").strip() != old_uid:
                changed = True
                break
            time.sleep(1.5)
        check(changed, "device did not disconnect or change boot_id after kreboot")
        new_ser, new_uid = wait_android_boot_completed(timeout_s=360)
        check(new_uid != old_uid, f"boot_id did not change across normal reboot: {old_uid} -> {new_uid}")
        print(f"NORMAL_REBOOT_NEW_BOOT_ID old={old_uid} new={new_uid}", flush=True)
    elif args.to_recovery:
        ser = find_android()
        check(ser, "android adb not present for to-recovery")
        _, old_uid = wait_android_boot_completed(timeout_s=30)
        android_to_recovery(ser)
        t, uid = wait_recovery_fresh(timeout_s=180, old_uid=old_uid)
        print("REACHED_FRESH_RECOVERY boot_id=", uid, flush=True)
    elif args.rollback:
        rollback()


if __name__ == "__main__":
    main()
