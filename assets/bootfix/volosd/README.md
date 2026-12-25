# Volume bar (`ks-volosd.apk`)

This display's SystemUI has no volume panel, so a volume button changes the volume and nothing
shows. This small app watches `Settings.System` `volume_music_speaker` (0 to 100) and draws a
"Volume N%" bar over whatever is on screen for 1.5 seconds whenever it changes.

It doesn't care where the change came from, so it shows for a direct press of a volume button.
When Kiosk Satellite's **Volume buttons control the player** is on, the press goes to the player
and the system volume doesn't move, so no bar is shown (Kiosk Satellite's own Now Playing slider
covers that). With Sendspin's **master volume** on, the player's volume is the device's, so the
bar shows then too.

`ks-volosd.apk` is checked in. Setup's `bootfix` step (`lhk/bootfix.py`) installs it, grants the overlay
permission and starts it once, which also lets it start itself on every boot. To do the same by hand:

```
adb install -r ks-volosd.apk
adb shell appops set ks.volosd SYSTEM_ALERT_WINDOW allow
adb shell am start-foreground-service -n ks.volosd/.VolumeOsdService
```

After that it starts itself on every boot (`BootReceiver`). Test it with
`adb shell settings put system volume_music_speaker 60`.

## Files

| File | |
|---|---|
| `src/ks/volosd/VolumeOsdService.java` | Foreground service: the observer and the overlay |
| `src/ks/volosd/BootReceiver.java` | Starts the service on `BOOT_COMPLETED` |
| `AndroidManifest.xml` | Package `ks.volosd`, min and target SDK 27 (the display runs Android 8.1) |
| `build.sh` | Builds and signs the APK |
| `volosd.keystore` | Signing key, password `android` |
| `ks-volosd.apk` | The built app |

## Rebuilding

You need a JDK (17 is fine) and the Android SDK command-line tools with a platform and build
tools installed, for example `platforms;android-34` and `build-tools;34.0.0`
(`sdkmanager "platforms;android-34" "build-tools;34.0.0"`).

```
cd assets/bootfix/volosd
ANDROID_HOME=/path/to/android-sdk ./build.sh
```

`build.sh` picks the newest platform and build tools it finds. Set `PLATFORM=android-34` or
`BUILD_TOOLS=34.0.0` to choose. It writes `ks-volosd.apk` here (the intermediate files go in the
ignored `build/`). Commit the new APK with the source change.

The signing key is committed on purpose. It only has to stay the same from build to build, so a
rebuilt APK installs over the old one with `adb install -r`. It protects nothing. If you ever
replace it, uninstall first (`adb uninstall ks.volosd`), because Android refuses an update signed
with a different key.
