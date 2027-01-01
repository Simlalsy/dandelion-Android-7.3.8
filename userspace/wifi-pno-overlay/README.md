# zz930 Wi-Fi PNO vendor static RRO

Tiny vendor static RRO (`com.dandelion.wifi.pno.overlay`) targeting
`com.android.wifi.resources` / `WifiCustomization` that sets the AOSP
overlayable bool `config_wifi_background_scan_support` to `true`.

## Why

Android 13 `WifiConnectivityManager.startConnectivityScan()` only starts a
disconnected PNO scan when the screen is off (it never falls back to a
regular single scan). The stock Wi-Fi APEX resource defaults
`config_wifi_background_scan_support` to `false`, so `WificondScannerImpl`
refuses PNO with `reason: -3 description: not supported` and retries stop
after 5 attempts — Wi-Fi stays disconnected until the screen turns on.

Our gen4m driver on 7.3.8 already compiles `CFG_SUPPORT_SCHED_SCAN=1` and
registers `.sched_scan_start = mtk_cfg80211_sched_scan_start`; `iw phy0 info`
advertises `start_sched_scan`, `max # sched scan SSIDs: 10`,
`max # match sets: 16`, `max # scan plans: 1`. The resource is declared in
`ServiceWifiResources/res/values/overlayable.xml` under
`<policy type="product|system|vendor">`, so an official vendor RRO is the
supported way to enable it without modifying any system APK or framework.

## Files

- `AndroidManifest.xml`, `res/values/config.xml`: RRO source.
- `build_overlay.py`: reproducible build using host `aapt2` + `apksigner`
  with the platform certificate and device-pulled resource tables.
- `files/zz930WifiPnoOverlay.apk`: canonical prebuilt, 8,538 bytes,
  SHA-256 `e4615b8cd52aebe273ed68de1fceb43773592fe415b74239ad9ff1f5e46a85c2`.
- `install_device.sh`: `install` / `verify` / `rollback` (fail-closed exact
  SHA preflight, sandbox `DAND_ROOT` support).

## Usage

```sh
# build (optional; requires AOSP13-Build host tools)
python3 build_overlay.py --pull-from-device DAND168VNCRAW

# on phone as root, then warm reboot to let PackageManager enable the static RRO
sh install_device.sh install --reboot
sh install_device.sh verify
sh install_device.sh rollback
```

Installed path: `/vendor/overlay/zz930WifiPnoOverlay/zz930WifiPnoOverlay.apk`.
Rollback also removes the managed directory when empty. Full rollback is
wired into `tools/persist930/rollback_all.py` via `wifi_pno_layer.py`.
