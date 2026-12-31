#!/system/bin/sh
# Grant non-audio permissions at boot and apply normal screen sleep policy.
# Do NOT wake the screen or auto-launch camera preview at boot (avoids idle battery drain).
settings put global stay_on_while_plugged_in 0 >/dev/null 2>&1
settings put system screen_off_timeout 60000 >/dev/null 2>&1
for i in 1 2 3 4 5 6 7 8 9 10; do
    pm grant com.dandelion.liveview android.permission.CAMERA >/dev/null 2>&1
    pm grant com.dandelion.liveview android.permission.ACCESS_FINE_LOCATION >/dev/null 2>&1
    pm grant com.dandelion.liveview android.permission.ACCESS_COARSE_LOCATION >/dev/null 2>&1
    G=$(dumpsys package com.dandelion.liveview | grep 'android.permission.CAMERA' | grep -c 'granted=true')
    if [ "$G" -ge 1 ]; then break; fi
    sleep 2
done
appops set com.dandelion.liveview CAMERA allow >/dev/null 2>&1
appops set com.dandelion.liveview RECORD_AUDIO deny >/dev/null 2>&1
echo 'ZZ930LIVEVIEW_PREP_DONE (non-audio grants, normal screen timeout, manual app launch)' > /dev/kmsg 2>/dev/null
