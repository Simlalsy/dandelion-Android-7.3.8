#!/usr/bin/env python3
"""Unit tests for healthcheck_930 redaction and parsing (no phone required)."""
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import healthcheck_930 as hc


class HealthcheckUnitTest(unittest.TestCase):
    def test_redact_strips_sensitive_tokens(self):
        raw = (
            'mWifiInfo SSID: "HomeSecretWifi", BSSID: aa:bb:cc:dd:ee:ff, MAC: 11:22:33:44:55:66, '
            'IP: /192.168.1.55, LABEL="私人卷标", fsLabel=秘密标签 fsUuid=1234-ABCD '
            '/mnt/media_rw/1234-ABCD/photo.jpg /storage/E4FA-D683/DCIM/secret_photo_2027.jpg '
            '/sdcard/DCIM/private_selfie.png 12345678-1234-1234-1234-123456789abc'
        )
        out = hc.redact_text(raw)
        for secret in ["HomeSecretWifi", "aa:bb:cc:dd:ee:ff", "11:22:33:44:55:66", "192.168.1.55",
                       "私人卷标", "秘密标签", "1234-ABCD", "E4FA-D683", "12345678-1234", "photo.jpg",
                       "secret_photo_2027", "private_selfie", "DCIM"]:
            self.assertNotIn(secret, out, f"unredacted {secret} in {out}")
        self.assertIn("<MAC>", out)
        self.assertIn("<IP>", out)
        self.assertIn("<UUID>", out)

    def test_parse_ping(self):
        txt = "--- 192.168.1.1 ping statistics ---\n2 packets transmitted, 2 received, 0% packet loss, time 1001ms\nrtt min/avg/max/mdev = 10.1/20.5/30.9/1.0 ms"
        loss, avg = hc.parse_ping_loss_and_avg(txt)
        self.assertEqual(loss, 0.0)
        self.assertAlmostEqual(avg, 20.5)

    def test_parse_public_mount_volume(self):
        d = (
            "Volumes:\n"
            "  VolumeInfo{emulated;0}:\n"
            "    type=EMULATED state=MOUNTED fsType=null mountFlags=PRIMARY|VISIBLE_FOR_WRITE path=/storage/emulated\n"
            "  VolumeInfo{public:179,99}:\n"
            "    type=PUBLIC diskId=disk:179,96 partGuid= mountFlags=VISIBLE_FOR_WRITE mountUserId=0 state=MOUNTED \n"
            "    fsType=exfat fsUuid=E4FA-D683 fsLabel=x path=/storage/E4FA-D683 internalPath=/mnt/media_rw/E4FA-D683 \n"
        )
        vols = hc.parse_fstype_public_mount(d)
        self.assertEqual(len(vols), 1)
        self.assertEqual(vols[0]["state"], "MOUNTED")
        self.assertEqual(vols[0]["fsType"], "exfat")
        self.assertIn("VISIBLE_FOR_WRITE", vols[0]["mountFlags"])
        self.assertTrue(vols[0]["path"].startswith("/storage/"))

    def test_fake_runner_all_pass_and_missing_sd_skips(self):
        class FakeRunner:
            def root_sh(self, script):
                return (
                    f"=== BOOT_SHA ===\n{hc.DEFAULT_EXPECTED_BOOT_SHA}  boot\n"
                    f"=== REC_SHA ===\n{hc.EXPECTED_RECOVERY_SHA}  rec\n"
                    "=== GPU_MODS ===\npvrsrvkm 100 1 - Live 0\npvr7_compat 10 1 pvrsrvkm - Live 0\n"
                    "=== WLAN_STATE ===\nup\n1\n"
                    "=== WIFI_SVC ===\nWi-Fi is enabled\n"
                    "=== CONN ===\nRoutes: [ 0.0.0.0/0 -> 192.168.10.1 wlan0 mtu 0]\n"
                    "=== BT_STATE ===\n  state: ON\n"
                    "=== CAM_SVC ===\nrunning\n"
                    "=== CAM_COUNT ===\nNumber of camera devices: 2\n"
                    "=== SENSOR_PWR ===\nHI=suspended\nGC=suspended\nDAC=0\n"
                    "=== GNSS_SVC ===\nrunning\n"
                    "=== GPS_BRIDGE_PID ===\n\n"
                    "=== POWER_SETTINGS ===\nSTAYON=0\nTIMEOUT=60000\nmWakefulness=Asleep\nBRIGHT=0\n"
                    "=== AUDIO_PERM ===\nRECORD_AUDIO: deny\n"
                    "=== EXFAT_FS ===\n1\n"
                    "=== SD_BLOCK_PRESENT ===\nyes\n"
                    "=== DUMPSYS_MOUNT ===\n  VolumeInfo{public:179,99}:\n    type=PUBLIC mountFlags=VISIBLE_FOR_WRITE state=MOUNTED fsType=exfat path=/storage/E4FA-D683\n"
                    "=== TOMB_NEWEST ===\ntombstone_41\n"
                    "=== BATTERY ===\nlevel: 92\nstatus: 2\n"
                    "=== CHARGER ===\n1500000\n"
                )

            def shell_sh(self, script):
                if "cat /proc/net/route" in script:
                    return (
                        "=== ROUTE_HEX ===\n"
                        "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
                        "wlan0 00000000 010AA8C0 0003 0 0 0 00000000 0 0 0\n"
                        "=== NONROOT_SD_LS ===\nSD_LS_RC=0 SD_LS_COUNT=19\n"
                    )
                assert "ping -c 2 -W 2 192.168.10.1" in script
                return "2 packets transmitted, 2 received, 0% packet loss\nrtt min/avg/max/mdev = 10.0/20.0/30.0/1.0 ms\n"

        rep = hc.run_healthcheck(FakeRunner(), max_tombstone="tombstone_41")
        self.assertTrue(rep["ok"], rep)

        class FakeRunner2(FakeRunner):
            def root_sh(self, script):
                return super().root_sh(script).replace("tombstone_41", "tombstone_42")

        rep2 = hc.run_healthcheck(FakeRunner2(), max_tombstone="tombstone_41")
        self.assertFalse(rep2["ok"])

    def test_parse_default_gateway(self):
        t = (
            "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
            "rmnet0 00000000 01000000 0001 0 0 0 00000000 0 0 0\n"
            "wlan0 00000000 010AA8C0 0003 0 0 0 00000000 0 0 0\n"
            "wlan0 00F8C0A8 010AA8C0 0001 0 0 0 00FFFFFF 0 0 0\n"
        )
        self.assertEqual(hc.parse_default_gateway(t, "wlan0"), "192.168.10.1")
        self.assertFalse(hc.is_valid_ipv4("999.1.1.1"))
        self.assertFalse(hc.is_valid_ipv4("1.2.3.4; rm -rf /"))
        conn = "NetworkAgentInfo{... lp{{InterfaceName: wlan0 Routes: [ fe80::/64 -> :: wlan0 mtu 0,0.0.0.0/0 -> 192.168.10.1 wlan0 mtu 0 ]}}}"
        self.assertEqual(hc.parse_gateway_from_dumpsys_connectivity(conn, "wlan0"), "192.168.10.1")
        self.assertIsNone(hc.parse_gateway_from_dumpsys_connectivity("0.0.0.0/0 -> 999.999.1.1 wlan0", "wlan0"))

    def test_evaluate_hardware_feature_set(self):
        good = {
            "android.hardware.camera.flash",
            "android.hardware.camera.front",
            "android.hardware.camera.autofocus",
            "android.hardware.touchscreen.multitouch.jazzhand",
        }
        r1 = hc.evaluate_hardware_feature_set(good)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["missing"], [])
        r2 = hc.evaluate_hardware_feature_set(good | {"android.hardware.sensor.accelerometer"})
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["unwanted_present"], ["android.hardware.sensor.accelerometer"])
        r3 = hc.evaluate_hardware_feature_set(set())
        self.assertFalse(r3["ok"])
        self.assertEqual(len(r3["missing"]), 4)
        parsed = hc.evaluate_hardware_features("feature:android.hardware.camera.flash\nfeature:android.hardware.camera.front\nfeature:android.hardware.camera.autofocus\nfeature:android.hardware.touchscreen.multitouch.jazzhand\n")
        self.assertTrue(parsed["ok"])

    def test_run_healthcheck_optional_hardware_features_flag(self):
        good_pm = (
            "feature:android.hardware.camera.flash\n"
            "feature:android.hardware.camera.front\n"
            "feature:android.hardware.camera.autofocus\n"
            "feature:android.hardware.touchscreen.multitouch.jazzhand\n"
        )

        def make_runner(pm_text):
            class FakeR:
                def __init__(self):
                    self.pm_calls = 0

                def root_sh(self, script):
                    if script.startswith("pm list features"):
                        self.pm_calls += 1
                        return pm_text
                    # Minimal pass dataset for default run_healthcheck
                    return (
                        f"=== BOOT_SHA ===\n{hc.DEFAULT_EXPECTED_BOOT_SHA}  boot\n"
                        f"=== REC_SHA ===\n{hc.EXPECTED_RECOVERY_SHA}  rec\n"
                        "=== GPU_MODS ===\npvrsrvkm 1 0 - Live\npvr7_compat 1 0 pvrsrvkm - Live\n"
                        "=== WLAN_STATE ===\nup\n1\n"
                        "=== WIFI_SVC ===\nWi-Fi is enabled\n"
                        "=== CONN ===\n0.0.0.0/0 -> 192.168.10.1 wlan0\n"
                        "=== BT_STATE ===\nstate: ON\n"
                        "=== CAM_SVC ===\nrunning\n"
                        "=== CAM_COUNT ===\nNumber of camera devices: 2\n"
                        "=== GNSS_SVC ===\nrunning\n"
                        "=== POWER_SETTINGS ===\nSTAYON=0\nTIMEOUT=60000\nmWakefulness=Asleep\nBRIGHT=0\n"
                        "=== AUDIO_PERM ===\nRECORD_AUDIO: deny\n"
                        "=== SD_BLOCK_PRESENT ===\nno\n"
                        "=== TOMB_NEWEST ===\ntombstone_41\n"
                    )

                def shell_sh(self, script):
                    if "ping" in script:
                        return "2 packets transmitted, 2 received, 0% packet loss"
                    return ""

            return FakeR()

        r_default = make_runner("")
        rep0 = hc.run_healthcheck(r_default)
        self.assertTrue(rep0["ok"], rep0)
        self.assertEqual(r_default.pm_calls, 0, "pm list features should not run unless flag requested")

        r_ok = make_runner(good_pm)
        rep1 = hc.run_healthcheck(r_ok, require_hardware_features=True)
        self.assertTrue(rep1["ok"], rep1)
        self.assertEqual(r_ok.pm_calls, 1)

        r_bad = make_runner(good_pm + "feature:android.hardware.sensor.accelerometer\n")
        rep2 = hc.run_healthcheck(r_bad, require_hardware_features=True)
        self.assertFalse(rep2["ok"])



if __name__ == "__main__":
    unittest.main(verbosity=2)
