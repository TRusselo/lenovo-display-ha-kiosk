#!/bin/sh
# Builds ks-volosd.apk (the volume bar) with the Android SDK command-line tools.
# Usage: ANDROID_HOME=/path/to/sdk ./build.sh   (see README.md)
set -eu
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:?set ANDROID_HOME}"
PLATFORM="${PLATFORM:-$(ls "$SDK/platforms" | sort -V | tail -1)}"
BT="${BUILD_TOOLS:-$(ls "$SDK/build-tools" | sort -V | tail -1)}"
JAR="$SDK/platforms/$PLATFORM/android.jar"
T="$SDK/build-tools/$BT"

rm -rf build && mkdir -p build/classes
javac --release 8 -cp "$JAR" -d build/classes src/ks/volosd/*.java
(cd build/classes && jar cf ../classes.jar ks)
"$T/d8" --min-api 26 --lib "$JAR" --output build build/classes.jar
"$T/aapt2" link -o build/unsigned.apk -I "$JAR" --manifest AndroidManifest.xml \
  --min-sdk-version 27 --target-sdk-version 27
(cd build && zip -q unsigned.apk classes.dex)
"$T/zipalign" -f 4 build/unsigned.apk build/aligned.apk

# The key is committed on purpose: it only has to stay the same between builds, so a rebuilt APK
# installs over the old one. It protects nothing.
KS=volosd.keystore
[ -f "$KS" ] || keytool -genkeypair -keystore "$KS" -storepass android -keypass android -alias ks \
  -dname "CN=ks-volosd" -keyalg RSA -keysize 2048 -validity 36500 >/dev/null 2>&1
"$T/apksigner" sign --ks "$KS" --ks-pass pass:android --v4-signing-enabled false --out ks-volosd.apk build/aligned.apk
echo "built ks-volosd.apk"
