#!/bin/bash
# Build the LiveView validation app from source (no APK is shipped in this repository).
# Usage: AOSP_ROOT=/path/to/aosp13 [AOSP_OUT=...] [OUT_APK=...] ./build_apk.sh
# Requires the AOSP 13 prebuilt SDK build-tools (aapt), JDK 11, r8/d8 and apksigner.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
A=${AOSP_ROOT:-/home/builder/aosp}
AOSP_OUT=${AOSP_OUT:-$A/out}
SDK=$A/prebuilts/sdk
JDK=${AOSP_JDK:-$A/prebuilts/jdk/jdk11/linux-x86}
export JAVA_HOME=$JDK
export PATH=$JDK/bin:$SDK/tools/linux/bin:$PATH
AJAR=$SDK/33/public/android.jar
[ -f "$AJAR" ] || AJAR=$SDK/32/public/android.jar
[ -f "$AJAR" ] || AJAR=$(ls "$SDK"/*/public/android.jar | tail -n 1)
echo "AJAR=$AJAR"

B=${LV_BUILD_DIR:-/tmp/lvapk_build}
rm -rf "$B"
mkdir -p "$B/gen" "$B/classes" "$B/dex"
SRC=$HERE
OUT_APK=${OUT_APK:-$HERE/build/liveview.apk}
mkdir -p "$(dirname "$OUT_APK")"

# Signing key/cert are read from the operator's AOSP tree (or supplied explicitly).
# They are test signing material only and are deliberately NOT part of this repository.
SIGN_KEY=${APK_SIGN_KEY:-$A/build/target/product/security/platform.pk8}
SIGN_CERT=${APK_SIGN_CERT:-$A/build/target/product/security/platform.x509.pem}

# Compile resources and manifest with aapt (classic, produces complete apk skeleton + R.java)
aapt package -f -m -J "$B/gen" -M "$SRC/AndroidManifest.xml" -S "$SRC/res" -I "$AJAR"
aapt package -f -M "$SRC/AndroidManifest.xml" -S "$SRC/res" -I "$AJAR" -F "$B/base.apk"
echo "AAPT_OK"

javac -encoding UTF-8 -source 8 -target 8 -classpath "$AJAR" -d "$B/classes" $(find "$B/gen" "$SRC/src" -name "*.java")
echo "JAVAC_OK"

R8JAR=$A/prebuilts/r8/r8.jar
java -cp "$R8JAR" com.android.tools.r8.D8 --min-api 24 --lib "$AJAR" --output "$B/dex" $(find "$B/classes" -name "*.class")
echo "D8_OK"

# Insert classes.dex into base.apk via Python zipfile (avoid zip -u path prefix issues)
python3 - "$B/base.apk" "$B/dex/classes.dex" <<'PYEOF'
import sys, zipfile, shutil
src, dex = sys.argv[1], sys.argv[2]
dst = src + ".withdex"
with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        zout.writestr(item, zin.read(item.filename))
    zout.writestr("classes.dex", open(dex, "rb").read())
shutil.move(dst, src)
print("DEX_ADDED", len(open(dex, "rb").read()))
PYEOF

APKJAR=$(ls "$SDK"/tools/linux/lib/apksigner.jar 2>/dev/null | head -n 1 || true)
if [ -z "$APKJAR" ]; then APKJAR=$(ls "$AOSP_OUT"/host/linux-x86/framework/apksigner.jar "$A"/out/host/linux-x86/framework/apksigner.jar 2>/dev/null | head -n 1 || true); fi
echo "APKJAR=$APKJAR"
test -f "$APKJAR"
test -f "$SIGN_KEY" && test -f "$SIGN_CERT"
java -cp "$APKJAR" com.android.apksigner.ApkSignerTool sign --key "$SIGN_KEY" --cert "$SIGN_CERT" --v1-signing-enabled true --v2-signing-enabled true --out "$OUT_APK" "$B/base.apk"
java -cp "$APKJAR" com.android.apksigner.ApkSignerTool verify --print-certs "$OUT_APK" | head -n 5
echo "APK_BUILT $(stat -c %s "$OUT_APK")"
