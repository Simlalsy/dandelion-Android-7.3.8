# Dandelion Thermal HAL (HIDL `android.hardware.thermal@2.0` / `@1.0`)

## Why

Redroid's vendor image ships AOSP's **mock** thermal service
(`/vendor/bin/hw/android.hardware.thermal@2.0-service.mock`, service
`vendor.thermal-hal-2-0-mock`). Its `Thermal.cpp` returns a hardcoded
`"test temperature sensor"` fixed at **30.8 °C** and a fake `FAN_RPM` cooling device,
so Android `ThermalService` never sees the board's real temperatures.

Meanwhile the 7.3.8 kernel exposes 5 working thermal zones and 2 `cpufreq` cooling devices:
`mt6357-battery`, `soc-thermal`, `cpu-big-thermal`, `cpu-little-thermal`, `gpu-thermal`, and
`cpufreq-cpu0` / `cpufreq-cpu4`.

## What this HAL does (`zz930_thermal_hal.cpp`)

* Discovers `/sys/class/thermal/thermal_zone*` dynamically by `type` and exposes them through
  HIDL `IThermal/default` (both 2.0 and 1.0 interfaces, VINTF XML left untouched):

| Kernel zone `type` | HAL `TemperatureType` | Unique `name` | `SEVERE` (`passive` trip) | `CRITICAL` (`critical` trip) |
|---|---|---|---|---|
| `mt6357-battery` | `BATTERY` | `battery` | `NaN` | `NaN` |
| `cpu-big-thermal` | `CPU` | `cpu_big` | `85.0` °C | `110.0` °C |
| `cpu-little-thermal` | `CPU` | `cpu_little` | `85.0` °C | `110.0` °C |
| `gpu` (`gpu-thermal`) | `GPU` | `gpu` | `85.0` °C | `110.0` °C |
| `soc-thermal` | `SKIN` | `soc_skin` | `95.0` °C | `110.0` °C |

* Trip temperatures are read directly from sysfs `trip_point_*_temp` (milli-°C / 1000.0 per Linux ABI).
* Only `hotThrottlingThresholds[SEVERE]` and `[CRITICAL]` are populated from real kernel trips;
  `EMERGENCY` and `SHUTDOWN` stay `NaN`. Android's `ThermalManagerService` only calls
  `powerManager.shutdown()` on `THROTTLING_SHUTDOWN`; leaving `SHUTDOWN` unset means the HAL
  **never triggers userspace forced shutdowns**, while the Linux thermal core's own critical
  trip still protects hardware natively.
* `CoolingDevice.value` returns the real `cur_state` (0 = not throttling per `types.hal`).
* `getCpuUsages` returns real cumulative CPU times in ms from `/proc/stat`.
* `registerThermalChangedCallback` uses `notifyThrottling`; a 2 s background thread notifies
  listeners on throttling status changes (and current values on registration) outside all locks.
  `configureRpcThreadpool(4, true)` prevents callback/RPC contention.

## Build (`build_thermal_hal.py`)

Built against AOSP 13 (`android-13.0.0_r84`) VNDK 33 with AOSP `clang-r450784d` and `hidl-gen`.
Link libraries are pulled **from the target phone itself** (read-only `adb exec-out cat`,
SHA-256 verified) so SONAMEs and symbol versions match 100%.

```bash
python3 build_thermal_hal.py --work-dir /tmp/th_build --pull-from-device auto \
    --aosp-root /home/builder/aosp --aosp-out /home/builder/aosp-out/aosp \
    --crt-dir /path/to/ndk/sysroot/usr/lib/aarch64-linux-android/33
```

Reference clean build (deterministic across build directories via `-ffile-prefix-map`):
`size=68768` `sha256=5eb6bfee404fd55c71c256ccc7811c28dc461b3a7468960dbd047b755c8fe46a`.

## Install / verify / rollback (`install_device.sh`)

No new filenames are created inside any `persist_device.py` `DIR_LISTS` directory:
* Binary goes to `vendor/bin/zz930-thermal-service` (`root:root` `0755`).
* Original mock `.rc` (`vendor/etc/init/android.hardware.thermal@2.0-service.rc`) has **only**
  its `service` line executable path changed to `/vendor/bin/zz930-thermal-service`.
  Service name `vendor.thermal-hal-2-0-mock`, all `interface` lines, `class hal`, `user system`,
  `group system` are unchanged, so `hwservicemanager` interface mapping and VINTF stay identical.
* The original mock binary (`/vendor/bin/hw/android.hardware.thermal@2.0-service.mock`) and
  VINTF XML are never modified.
* First-install manifest is saved to `/data/vendor/thermal_hal_backup/manifest.tsv` and original
  `.rc` bytes backed up in `files/f0`. Re-install is idempotent; rollback refuses modified or
  symlinked files with zero writes (fail-closed) and archives its manifest on completion.

```bash
# Push install_device.sh and built binary to phone /data/local/tmp, then as root:
sh install_device.sh install /path/to/zz930-thermal-service
/vendor/bin/zz930-reboot-android     # graceful warm reboot (~96s) so init loads updated .rc

# After reboot:
sh install_device.sh verify
dumpsys thermalservice

# Rollback on device (restores stock .rc byte-exact, removes our binary):
sh install_device.sh rollback
/vendor/bin/zz930-reboot-android
```

Full `tools/persist930/rollback_all.py` integration: `thermal_layer.py` runs in the global
zero-write preflight and restores the stock `.rc` + removes our binary before `pd.rollback()`.

## Verified on-device results

* Live non-reboot atomic swap test (under `user system`): framework `ThermalHAL 2.0 connected: yes`,
  `Thermal Status: 0`, 5 real temperatures matching kernel `temp` within 0.5 °C, real `cpufreq`
  cooling states (`0`), thresholds `85.0/110.0` & `95.0/110.0`, `notifyThrottling` callbacks
  received and applied to framework `Cached temperatures`, zero new tombstones.
