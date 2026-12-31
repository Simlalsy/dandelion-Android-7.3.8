#!/usr/bin/env bash
# Reproducible build of the dandelion libcamera OSS HAL from clean upstream sources.
# Run inside WSL (Ubuntu-24.04 or AOSP13-Build) with python3, git, curl/urllib network access.
# Cross-compilation needs AOSP 13 generic_arm64 out tree (set AOSP_ROOT / AOSP_OUT / NDK_SYSROOT).
set -euo pipefail
D=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
export DAND_WORK="${DAND_WORK:-$D/build-work}"
export LIBCAMERA_SRC="${LIBCAMERA_SRC:-$DAND_WORK/libcamera-src}"
export AOSP_ROOT="${AOSP_ROOT:-/home/builder/aosp}"
export AOSP_OUT="${AOSP_OUT:-/home/builder/aosp-out/aosp}"
export NDK_SYSROOT="${NDK_SYSROOT:-/opt/android-ndk/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33}"
LIBCAMERA_UPSTREAM_REV="8cc8d955265fb68243c6648cd5826dc31e5e9461"
LIBYUV_REV="3cd1e08fbb06dba5658f0d69a56eddbaddcbf627"

mkdir -p "$DAND_WORK"
cd "$DAND_WORK"

if [ ! -d "$LIBCAMERA_SRC/.git" ]; then
  git clone https://github.com/haretic/android_external_libcamera.git "$LIBCAMERA_SRC"
fi
git -C "$LIBCAMERA_SRC" checkout --detach "$LIBCAMERA_UPSTREAM_REV"
git -C "$LIBCAMERA_SRC" checkout -- src include
git -C "$LIBCAMERA_SRC" apply --whitespace=nowarn "$D/dandelion-libcamera.patch"

mkdir -p "$DAND_WORK/compat"
cp -f "$D/compat/android13_compat.h" "$DAND_WORK/compat/android13_compat.h"

mkdir -p "$DAND_WORK/third_party/libyaml-config"
if [ ! -d "$DAND_WORK/third_party/libyaml-src/src" ]; then
  git clone --depth 1 --branch 0.2.5 https://github.com/yaml/libyaml.git "$DAND_WORK/third_party/libyaml-src"
fi
cp -f "$D/libyaml-config/config.h" "$DAND_WORK/third_party/libyaml-config/config.h"

if [ ! -d "$DAND_WORK/third_party/libyuv-src/source" ]; then
  git clone https://chromium.googlesource.com/libyuv/libyuv "$DAND_WORK/third_party/libyuv-src"
fi
git -C "$DAND_WORK/third_party/libyuv-src" checkout --detach "$LIBYUV_REV"

# Fetch pure-python ply==3.11 from PyPI without pip (works on minimal WSL python3).
python3 - <<'PYEOF'
import hashlib, io, json, os, shutil, tarfile, urllib.request
work = os.environ["DAND_WORK"]
dest = os.path.join(work, "pylibs", "ply")
if not os.path.isfile(os.path.join(dest, "__init__.py")):
    with urllib.request.urlopen("https://pypi.org/pypi/ply/3.11/json", timeout=30) as r:
        meta = json.loads(r.read().decode("utf-8"))
    sdist = next(u for u in meta["urls"] if u["packagetype"] == "sdist")
    with urllib.request.urlopen(sdist["url"], timeout=60) as r:
        blob = r.read()
    got = hashlib.sha256(blob).hexdigest()
    if got != sdist["digests"]["sha256"]:
        raise SystemExit(f"ply sdist sha256 mismatch: {got}")
    os.makedirs(os.path.join(work, "pylibs"), exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        member = next(m for m in tf.getmembers() if m.name.endswith("ply/__init__.py"))
        root = member.name[:-len("ply/__init__.py")]
        for m in tf.getmembers():
            if not m.name.startswith(root + "ply/") or not m.isfile():
                continue
            rel = m.name[len(root):]
            out = os.path.join(work, "pylibs", rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            srcf = tf.extractfile(m)
            with open(out, "wb") as w:
                w.write(srcf.read())
print("ply ready")
PYEOF

bash "$D/gen_codegen.sh"
bash "$D/gen_mojom.sh"

# Upstream mojom template emits ASSERT(state_ != ProxyStopped) in these 3 callbacks.
# On libcamera simple pipeline, stream-configuration probing during camera enumeration
# runs Camera::configure() while IPA proxy is still ProxyStopped, which would SIGABRT the
# provider process. Convert to a graceful early-return (no active client to notify).
python3 - "$DAND_WORK/gen/src/libcamera/proxy/soft_ipa_proxy.cpp" <<'PYEOF'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
needle = "ASSERT(state_ != ProxyStopped);"
n = s.count(needle)
if n != 3:
    raise SystemExit(f"unexpected ProxyStopped ASSERT count ({n}) in {p}, expected 3")
s = s.replace(needle, "if (state_ == ProxyStopped) return;")
open(p, "w", encoding="utf-8", newline="\n").write(s)
print("Patched soft_ipa_proxy.cpp: 3 ProxyStopped ASSERTs -> graceful early-return")
PYEOF

export PYTHONPATH="$DAND_WORK/pylibs:${PYTHONPATH:-}"
bash "$D/build_libcamera.sh" all

echo "== Build complete =="
ls -la "$DAND_WORK/out/lib/libcamera-base.so" "$DAND_WORK/out/lib/libcamera.so" \
       "$DAND_WORK/out/lib/ipa_soft_simple.so" "$DAND_WORK/out/lib/camera.libcamera.so"
