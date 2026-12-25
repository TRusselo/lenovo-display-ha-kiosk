#!/bin/sh
# Builds ../pryond (32-bit ARM, API 21+) from the upstream source with the Android NDK.
#
#   NDK=/path/to/android-ndk ./build.sh        # or ANDROID_HOME=/path/to/sdk (uses its newest ndk/*)
#
# pryond.cpp is not kept in this repo: it is downloaded from lineageos-echo-kiosk-satellite at REF.
# REF defaults to the commit the checked-in binary was built from; REF=main builds the newest.
# jsoncpp is downloaded too and amalgamated into one file, as it has no Android.bp here.
# The two Android-internal headers pryond includes (cutils/sockets.h, log/log.h) are written below.
set -eu
cd "$(dirname "$0")"

REF="${REF:-d75871e493fd4fd901fe994f15d22f53677a37a0}"
JSONCPP="${JSONCPP:-1.9.6}"
API="${API:-21}"

if [ -z "${NDK:-}" ] && [ -n "${ANDROID_HOME:-}" ]; then
  NDK="$ANDROID_HOME/ndk/$(ls "$ANDROID_HOME/ndk" | sort -V | tail -1)"
fi
: "${NDK:?set NDK to the Android NDK folder (or ANDROID_HOME to an SDK with an ndk/ folder)}"
HOST=$(echo "$NDK"/toolchains/llvm/prebuilt/*)
CXX="$HOST/bin/armv7a-linux-androideabi$API-clang++"
STRIP="$HOST/bin/llvm-strip"

rm -rf build && mkdir -p build
mkdir -p build/shim/cutils build/shim/log
cat > build/shim/cutils/sockets.h <<'EOF'
// The part of AOSP's <cutils/sockets.h> that pryond uses, for an NDK build.
// Same contract as libcutils: init publishes a socket it created as
// ANDROID_SOCKET_<name>, holding the fd number.
#pragma once
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

static inline int android_get_control_socket(const char* name) {
    char key[64];
    snprintf(key, sizeof(key), "ANDROID_SOCKET_%s", name);
    const char* val = getenv(key);
    if (!val) return -1;
    char* end = NULL;
    long fd = strtol(val, &end, 10);
    if (end == val || *end || fd < 0 || fd > INT32_MAX) return -1;
    int type = 0;
    socklen_t len = sizeof(type);
    if (getsockopt((int)fd, SOL_SOCKET, SO_TYPE, &type, &len) < 0) return -1;
    return (int)fd;
}
EOF
cat > build/shim/log/log.h <<'EOF'
// The part of AOSP's <log/log.h> that pryond uses, for an NDK build.
#pragma once
#include <android/log.h>
#ifndef LOG_TAG
#define LOG_TAG "pryond"
#endif
#define ALOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)
#define ALOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)
EOF

echo "fetching lineageos-echo-kiosk-satellite @ $REF"
curl -fsSL "https://github.com/jxlarrea/lineageos-echo-kiosk-satellite/archive/$REF.zip" -o build/upstream.zip
unzip -q build/upstream.zip -d build/upstream
UP=$(echo build/upstream/*/common/pryond)
[ -f "$UP/pryond.cpp" ] || { echo "no common/pryond/pryond.cpp in $REF" >&2; exit 1; }
cmp -s "$UP/pryond.rc" ../pryond.rc || echo "warning: upstream pryond.rc differs from ../pryond.rc; review it" >&2

echo "fetching jsoncpp $JSONCPP"
curl -fsSL "https://github.com/open-source-parsers/jsoncpp/archive/refs/tags/$JSONCPP.tar.gz" -o build/jsoncpp.tgz
tar -xzf build/jsoncpp.tgz -C build
(cd "build/jsoncpp-$JSONCPP" && python3 amalgamate.py >/dev/null)
JS="build/jsoncpp-$JSONCPP/dist"

"$CXX" -std=c++17 -O2 -Wall -Wno-deprecated-declarations -fPIE -I build/shim -I "$JS" \
  "$UP/pryond.cpp" "$JS/jsoncpp.cpp" -pie -static-libstdc++ -llog -ldl -Wl,--gc-sections -o build/pryond
"$STRIP" build/pryond
cp build/pryond ../pryond
echo "built ../pryond"
