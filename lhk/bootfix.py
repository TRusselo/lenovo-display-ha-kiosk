"""Boot fixes: light sensor after boot, and the hardware volume buttons (with the volume bar
that shows when they change the volume). Also turns off 802.11k, which can freeze the display.

Installed as a separate init file in /system/etc/init, which init loads on
its own. /init.rc is never touched: editing it soft-bricked a display. The
two scripts are labelled dumpstate_exec, so init starts them in the
dumpstate domain (init may not switch to su).
"""
from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path

from lhk import __version__, doc
from lhk.downloads import _repo_file
from lhk.steps import Step
from lhk.system import adb, ensure_root_rw, reboot_and_wait, shell, wait_booted

LABEL = "u:object_r:dumpstate_exec:s0"
# (asset, path on the display, mode, label or None for restorecon)
FILES = [
    ("assets/bootfix/ks-boot-fix.sh", "/system/bin/ks-boot-fix.sh", "755", LABEL),
    ("assets/bootfix/ks-volume-keys.sh", "/system/bin/ks-volume-keys.sh", "755", LABEL),
    ("ks-volkeys.jar", "/system/framework/ks-volkeys.jar", "644", None),
    ("assets/bootfix/ks-boot-fix.rc", "/system/etc/init/ks-boot-fix.rc", "644", None),
]
# 0.2.9's speaker tuning tool. The assistant's voice sounded bad with it, so it's gone; setup removes it
# from a display set up with 0.2.9, and Lenovo's own tuning comes back with the next restart.
OLD_AMP_TOOL = "/system/bin/ks-amp-tune"
# The volume bar (assets/bootfix/volosd): this display's SystemUI has no volume panel, so the buttons
# changed the volume with nothing on screen. A normal app, started once so it gets boot broadcasts.
OSD_APK = "assets/bootfix/volosd/ks-volosd.apk"
OSD_PKG = "ks.volosd"
OSD_SERVICE = OSD_PKG + "/.VolumeOsdService"
# With 802.11k on, an access point can ask the display which others it hears. A request for every channel
# froze a 10" display inside the Wi-Fi driver, and turning it off fixed it (GitHub issue 5). It mostly helps
# devices that move between access points. The driver reads this file when it loads, so it takes a restart.
WIFI_CONFIG = "/system/etc/firmware/wlan/qca_cld/WCNSS_qcom_cfg.ini"
_RRM_ON = re.compile(r"^gRrmEnable=1[ \t]*$", re.M)


class BootFixFailed(Exception):
    pass


def _jar(ctx) -> Path:
    for p in (ctx.state.get("volkeys_jar"), _repo_file("ks-volkeys.jar"),
              _repo_file("assets/bootfix/volkeys/build/ks-volkeys.jar")):
        if p and Path(p).exists():
            return Path(p)
    raise BootFixFailed("ks-volkeys.jar is missing. It comes with each release; when running from "
                        "source, build it (" + doc("docs/PYTHON.md") + ") or download it from the "
                        "release page.")


def _volume_problems(ctx) -> list[str]:
    problems = []
    if shell(ctx, "getprop", "init.svc.ks_volume_keys", check=False).strip() != "running":
        problems.append("the volume button service isn't running")
    ps = shell(ctx, "ps", "-A", "-o", "LABEL,ARGS", check=False)
    if not any("ks.VolKeys" in l and "u:r:dumpstate:s0" in l for l in ps.splitlines()):
        problems.append("the volume button helper isn't running in the expected security domain")
    if "ServiceRecord" not in shell(ctx, "dumpsys", "activity", "services", OSD_PKG, check=False):
        problems.append("the volume bar isn't running")
    elif "allow" not in shell(ctx, "appops", "get", OSD_PKG, "SYSTEM_ALERT_WINDOW", check=False):
        problems.append("the volume bar may not draw over other apps")
    return problems


def verify(ctx, wait: float = 90) -> list[str]:
    # init starts the helpers on sys.boot_completed=1, the moment the tool sees
    # the display as booted, so everything gets up to `wait` seconds to appear.
    end = time.monotonic() + wait
    while (problems := _volume_problems(ctx)) and time.monotonic() < end:
        time.sleep(3)
    while "kiosk_satellite.LightSensor" not in shell(ctx, "dumpsys", "sensorservice", check=False):
        if time.monotonic() >= end:
            problems.append("Kiosk Satellite isn't reading the light sensor")
            break
        time.sleep(5)
    home = shell(ctx, "cmd", "package", "resolve-activity", "--brief", "-c", "android.intent.category.HOME",
                 "-a", "android.intent.action.MAIN", check=False).strip().splitlines()
    if not home or not home[-1].startswith("me.jxl.kiosk_satellite/"):
        problems.append("Kiosk Satellite isn't the home screen (its 'Act as the home screen' setting is off), "
                        "so the display starts on Google Assistant's loading dots")
    if "nav_input_consumer" in shell(ctx, "dumpsys", "input", check=False):
        problems.append("the hidden navigation bar layer is still eating taps "
                        "(Kiosk Satellite's 'Hide navigation bar' is on)")
    return problems


def _volume(ctx) -> int:
    v = shell(ctx, "settings", "get", "system", "volume_music_speaker", check=False).strip()
    return int(v) if v.isdigit() else -1


def _pressed(ctx, before: int, sign: int, wait: float) -> bool:
    end = time.monotonic() + wait
    while (_volume(ctx) - before) * sign < 3:
        if time.monotonic() > end:
            return False
        time.sleep(1)
    return True


def check_buttons(ctx, wait: float = 60) -> None:
    ctx.ui.alert("NOT DONE YET! THIS TOOL NEEDS YOU TO PRESS THE VOLUME BUTTONS ON THE DISPLAY.")
    for name, sign in (("VOLUME UP", 1), ("VOLUME DOWN", -1)):
        while True:
            before = _volume(ctx)
            ctx.ui.physical(f"Press {name} on the display once.")
            if _pressed(ctx, before, sign, wait):
                break
            # Run 9: no question to answer; the press is found whenever it comes.
            ctx.ui.redraw()
            ctx.ui.say(f"Still waiting for {name}. If the button doesn't change the volume, press Ctrl-C "
                       "and run the same command again: setup goes on without this check, and "
                       + doc("devices/amber/README.md", "step 16") + " says what to look at.")
    ctx.ui.say("Volume buttons work.")


def _lf_copy(ctx, src: Path) -> Path:
    """A copy with LF line endings. A CRLF script fails on the display: Android looks for
    an interpreter named "sh\\r" (GitHub issue 3, a Windows build)."""
    out = ctx.paths.cache / "bootfix" / src.name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(src.read_bytes().replace(b"\r\n", b"\n"))
    return out


def _wifi_config(ctx) -> str:
    return shell(ctx, "cat", WIFI_CONFIG, check=False).replace("\r\n", "\n")


def _turn_off_80211k(ctx) -> None:
    current = _wifi_config(ctx)
    if not _RRM_ON.search(current):
        return                          # already off, or this system has no such setting
    if "\ufffd" in current:
        raise BootFixFailed("The Wi-Fi config file has bytes this tool can't read safely; not changing it.")
    wanted = _RRM_ON.sub("gRrmEnable=0", current)
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "wifi.ini"
        f.write_bytes(wanted.encode("utf-8"))
        adb(ctx, "push", str(f), WIFI_CONFIG)
    shell(ctx, "chmod", "644", WIFI_CONFIG)
    shell(ctx, "restorecon", WIFI_CONFIG)
    if _wifi_config(ctx) != wanted:
        raise BootFixFailed("The Wi-Fi config file on the display doesn't match what was written.")


class BootFixStep(Step):
    name = "bootfix"
    title = "Install the light sensor and volume button fixes"

    def again(self, ctx, saved_version) -> bool:
        return saved_version != __version__     # a newer lhk may bring more fixes (the volume bar did)

    def done(self, ctx) -> bool:
        listing = shell(ctx, "ls", *[remote for _, remote, _, _ in FILES], OLD_AMP_TOOL, check=False)
        # ls names a missing file in its error too, so only a line that is exactly the path counts.
        present = {line.strip() for line in listing.splitlines()}
        if not all(remote in present for _, remote, _, _ in FILES) or OLD_AMP_TOOL in present:
            return False
        if f"package:{OSD_PKG}" not in shell(ctx, "pm", "list", "packages", OSD_PKG, check=False).split():
            return False
        if _RRM_ON.search(_wifi_config(ctx)):
            return False
        with ctx.ui.busy("Checking the light sensor and volume button fixes, please wait (up to 90 seconds)"):
            return verify(ctx, wait=90) == []   # just after a restart the helpers take a while

    def run(self, ctx) -> None:
        ensure_root_rw(ctx)
        shell(ctx, "rm", "-f", OLD_AMP_TOOL)
        for asset, remote, mode, label in FILES:
            if remote == "/init.rc":
                raise BootFixFailed("refusing to write /init.rc")
            local = _jar(ctx) if asset == "ks-volkeys.jar" else _lf_copy(ctx, _repo_file(asset))
            adb(ctx, "push", str(local), remote)
            shell(ctx, "chmod", mode, remote)
            if label:
                shell(ctx, "chcon", label, remote)
            else:
                shell(ctx, "restorecon", remote)
        adb(ctx, "install", "-r", str(_repo_file(OSD_APK)), timeout=300)
        shell(ctx, "appops", "set", OSD_PKG, "SYSTEM_ALERT_WINDOW", "allow")
        # Starting it once takes the app out of the stopped state, which otherwise blocks its boot broadcast.
        shell(ctx, "am", "start-foreground-service", "-n", OSD_SERVICE)
        _turn_off_80211k(ctx)
        ctx.ui.say("Restarting the display to check the boot fixes. This takes about a minute.")
        reboot_and_wait(ctx, why="the display to restart with the boot fixes")
        ensure_root_rw(ctx)
        problems = verify(ctx)
        if problems:
            raise BootFixFailed("After the reboot: " + "; ".join(problems) + ".")
        check_buttons(ctx)
