# pryond

`../pryond` is the service that serves Amazon's wake word engine to Kiosk Satellite from files the user
supplies. This repo ships none of Amazon's files.

The program is from [lineageos-echo-kiosk-satellite](https://github.com/jxlarrea/lineageos-echo-kiosk-satellite/tree/main/common/pryond)
(Apache-2.0, `../LICENSE-pryond`), unmodified, as is `../pryond.rc`. Its source isn't copied here: `build.sh`
downloads it, and writes the two small headers that stand in for Android-internal ones (`cutils/sockets.h`, `log/log.h`). The binary also contains [jsoncpp](https://github.com/open-source-parsers/jsoncpp) (MIT,
`../LICENSE-jsoncpp`), which `build.sh` downloads and amalgamates too.

| File | |
|---|---|
| `build.sh` | Downloads pryond and jsoncpp, builds `../pryond` |
| `../pryond` | The built program, checked in |
| `../pryond.rc` | Its init file |
| `../sepolicy.rules` | The SELinux rules it needs |

## Rebuilding

You need `curl`, `unzip`, `tar`, `python3`, and the Android NDK (r27c and r28 both build it). With the SDK
command-line tools: `sdkmanager "ndk;28.2.13676358"`.

```
cd assets/pryond/src
ANDROID_HOME=/path/to/android-sdk ./build.sh     # or NDK=/path/to/android-ndk ./build.sh
```

By default it builds the upstream commit the checked-in binary came from (`REF` in `build.sh`). To build another
commit, branch or tag: `REF=main ./build.sh`. Then check upstream's change against `../pryond.rc` (the script
warns if the init file differs), commit the new binary, and update the default `REF`. Downloads and
intermediate files go in `build/`, which is ignored.
