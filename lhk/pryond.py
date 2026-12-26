"""Amazon's wake word engine (Pryon) for Kiosk Satellite, from files the user supplies.

pryond is the service the Echo images of lineageos-echo-kiosk-satellite run: it loads Pryon's libraries and
models from /data/pryon and answers Kiosk Satellite on /dev/socket/pryond. Nothing of Amazon's is shipped
here: `--pryon FOLDER` names the user's own copy (lib/, models/, locales.txt).

Installed as a separate init file in /system/etc/init, as the boot fixes are; /init.rc is never touched.
pryond is labelled dumpstate_exec, so init starts it in the dumpstate domain (init may not switch to su).
That needs a few SELinux rules, which this step adds to /sepolicy, the policy init loads at boot. It checks
the patched policy loads in the running kernel first, and keeps the original on this computer.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from lhk import doc
from lhk.downloads import _repo_file, fetch
from lhk.steps import Step
from lhk.system import adb, ensure_root_rw, reboot_and_wait, shell

LABEL = "u:object_r:dumpstate_exec:s0"
RULES = "assets/pryond/sepolicy.rules"
# (asset, path on the display, mode, label or None for restorecon)
FILES = [
    ("assets/pryond/pryond", "/system/bin/pryond", "755", LABEL),
    ("assets/pryond/pryond.rc", "/system/etc/init/pryond.rc", "644", None),
]
PROPERTY = "ro.kiosk_satellite.pryon"        # Kiosk Satellite offers the engine only where this is 1
TVM = "libtvm_modelops_ww_v5_cnet.so"        # some models load it by this full path
POLICY_MARK = "/system/etc/pryond-sepolicy.sha256"
TMP = "/data/local/tmp"
POLICY_TOOL = "magisk"                       # manifest id; its libmagiskpolicy.so edits a policy file
TOOL_IN_APK = Path("lib") / "armeabi-v7a" / "libmagiskpolicy.so"
MIN_POLICY = 100_000                         # a real policy is ~335 kB; anything smaller is broken
POLICY_ERRORS = re.compile(r"cannot|does not exist|error|failed|unknown", re.IGNORECASE)


class PryondFailed(Exception):
    pass


def check_folder(folder: Path) -> list[str]:
    """What's wrong with the user's Pryon folder; empty when it looks usable."""
    folder = Path(folder)
    problems = []
    if not folder.is_dir():
        return [f"{folder} isn't a folder"]
    if not (folder / "lib" / "libpryon.so").is_file():
        problems.append("lib/libpryon.so is missing (lib/ holds Pryon's libraries)")
    models = folder / "models"
    if not models.is_dir() or not any(p.is_dir() for p in models.iterdir()):
        problems.append("models/ has no model folders (one folder per model, each with a pryon.manifest)")
    if not (folder / "locales.txt").is_file():
        problems.append("locales.txt is missing (one line per locale: the locale, then its models)")
    return problems


def rules_sha() -> str:
    return hashlib.sha256(_repo_file(RULES).read_bytes()).hexdigest()


def _lf(ctx, asset: str) -> Path:
    """A copy with LF line endings, for the text files (a CRLF .rc fails to parse on the display)."""
    src = _repo_file(asset)
    if asset.endswith("/pryond"):
        return src                      # the binary
    out = ctx.paths.cache / "pryond" / src.name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(src.read_bytes().replace(b"\r\n", b"\n"))
    return out


def _hello(ctx) -> dict | None:
    """pryond's first line, as `pryond status` prints it, or None when it doesn't answer."""
    out = shell(ctx, "/system/bin/pryond", "status", check=False).strip().splitlines()
    try:
        data = json.loads(out[-1]) if out else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("event") == "hello" else None


def _patch_policy(ctx) -> None:
    """Add this step's rules to /sepolicy. The new policy is written beside it and loaded into the
    running kernel first, so a policy the kernel refuses never gets to /sepolicy."""
    tool = fetch(POLICY_TOOL, ctx) / TOOL_IN_APK
    if not tool.is_file():
        raise PryondFailed(f"{TOOL_IN_APK} isn't in the downloaded {POLICY_TOOL} package.")
    original = ctx.paths.backup / f"{ctx.state.get('progress_id', 'display')}-sepolicy.orig"
    if not original.exists():
        original.parent.mkdir(parents=True, exist_ok=True)
        adb(ctx, "pull", "/sepolicy", str(original))
        ctx.ui.keep(f"The display's original SELinux policy is saved as {original}. Keep it: copying it back "
                    "to /sepolicy undoes what this step changed there.")
    mp, rules, new = f"{TMP}/magiskpolicy", f"{TMP}/pryond-sepolicy.rules", f"{TMP}/sepolicy.new"
    try:
        _apply_policy(ctx, tool, original, mp, rules, new)
    finally:
        shell(ctx, "rm", "-f", mp, rules, new, check=False)


def _apply_policy(ctx, tool: Path, original: Path, mp: str, rules: str, new: str) -> None:
    adb(ctx, "push", str(tool), mp)
    adb(ctx, "push", str(_lf(ctx, RULES)), rules)
    shell(ctx, "chmod", "755", mp)
    out = shell(ctx, mp, "--load", "/sepolicy", "--apply", rules, "--save", new)
    if POLICY_ERRORS.search(out):
        raise PryondFailed("The policy tool refused the rules: " + out.strip()[:300])
    size = shell(ctx, "wc", "-c", new, check=False).split()
    if not size or not size[0].isdigit() or int(size[0]) < MIN_POLICY:
        raise PryondFailed("The patched SELinux policy came out empty or too small; /sepolicy is unchanged.")
    out = shell(ctx, mp, "--load", new, "--live")
    if POLICY_ERRORS.search(out):
        raise PryondFailed("The kernel refused the patched SELinux policy; /sepolicy is unchanged: "
                           + out.strip()[:300])
    shell(ctx, f"cat {new} > /sepolicy")
    shell(ctx, f"echo {rules_sha()} > {POLICY_MARK}")
    shell(ctx, "sync")
    if shell(ctx, "cmp", "/sepolicy", new, check=False).strip():
        raise PryondFailed("/sepolicy doesn't match the patched policy after writing it. Restore the saved "
                           f"original ({original}) before restarting the display.")


def _install_files(ctx) -> None:
    for asset, remote, mode, label in FILES:
        adb(ctx, "push", str(_lf(ctx, asset)), remote)
        shell(ctx, "chmod", mode, remote)
        if label:
            shell(ctx, "chcon", label, remote)
        else:
            shell(ctx, "restorecon", remote)
    # Some models open this library by its full /system path.
    shell(ctx, "ln", "-sf", f"/data/pryon/lib/{TVM}", f"/system/lib/{TVM}")
    shell(ctx, f"grep -q '^{PROPERTY}=' /system/build.prop || echo '{PROPERTY}=1' >> /system/build.prop")


def _install_user_files(ctx, folder: Path) -> None:
    shell(ctx, "mkdir", "-p", "/data/pryon")
    shell(ctx, "rm", "-rf", "/data/pryon/lib", "/data/pryon/models", "/data/pryon/locales.txt")
    for name in ("lib", "models", "locales.txt"):
        adb(ctx, "push", str(Path(folder) / name), "/data/pryon/", timeout=900)
    shell(ctx, "chmod", "-R", "a+rX", "/data/pryon")      # pryond runs as nobody


def verify(ctx, wait: float = 90) -> dict:
    """The service is up under enforcing SELinux and answers; returns its hello."""
    end = time.monotonic() + wait
    problems = []
    hello = None
    while time.monotonic() < end:
        problems = []
        if shell(ctx, "getenforce", check=False).strip() != "Enforcing":
            problems.append("SELinux isn't enforcing")      # the install never turns it off
        if shell(ctx, "getprop", "init.svc.pryond", check=False).strip() != "running":
            problems.append("init isn't running pryond")
        ps = shell(ctx, "ps", "-A", "-o", "LABEL,ARGS", check=False)
        if not any(l.split()[-1:] in (["pryond"], ["/system/bin/pryond"]) and "u:r:dumpstate:s0" in l
                   for l in ps.splitlines()):
            problems.append("pryond isn't running in the dumpstate domain")
        hello = _hello(ctx)
        if hello is None:
            problems.append("pryond doesn't answer on /dev/socket/pryond")
        if not problems:
            return hello
        time.sleep(3)
    raise PryondFailed("After the restart: " + "; ".join(problems) + ".")


def add(ctx, folder: Path) -> None:
    """Install pryond, its SELinux rules and the user's Pryon files, restart, and check."""
    problems = check_folder(folder)
    if problems:
        raise PryondFailed("The Pryon folder can't be used: " + "; ".join(problems) + ". "
                           + doc("devices/amber/README.md", "step 17") + " says what it holds.")
    ensure_root_rw(ctx)
    if not shell(ctx, "ls", "/sepolicy", check=False).strip() == "/sepolicy":
        raise PryondFailed("/sepolicy isn't on this display, so the SELinux rules can't be added.")
    # The policy first: it's what can fail. Then the property, last of the files, so a failed install
    # never leaves Kiosk Satellite offering an engine that isn't there.
    if shell(ctx, "cat", POLICY_MARK, check=False).strip() != rules_sha():
        with ctx.ui.busy("Adding the SELinux rules for pryond"):
            _patch_policy(ctx)
    with ctx.ui.busy("Copying the Pryon files to the display"):
        _install_user_files(ctx, folder)
        _install_files(ctx)
    ctx.ui.say("Restarting the display to start pryond. This takes about a minute.")
    reboot_and_wait(ctx, why="the display to restart with pryond")
    ensure_root_rw(ctx)
    hello = verify(ctx)
    if not hello.get("available"):
        missing = ", ".join(hello.get("missing") or []) or "none"
        skipped = "; ".join(f"{s.get('model')}: {s.get('reason')}" for s in hello.get("skipped") or []) or "none"
        ctx.ui.say("pryond runs, but can't use your Pryon files yet. Missing libraries: " + missing
                   + ". Models it skipped: " + skipped + ". Fix the folder and run lhk pryond again.")
        return
    models = ", ".join(m.get("model", "?") for m in hello.get("models") or [])
    ctx.ui.ok(f"pryond runs and found these models: {models}. In Kiosk Satellite, Wake word engine now offers "
              "Amazon. Restart the display after you change the files in /data/pryon.")


class PryondStep(Step):
    name = "pryond"
    title = "Add Amazon's wake word engine (optional)"

    def again(self, ctx, saved_version) -> bool:
        """Setup finished without a Pryon folder, and this run names one."""
        folder = ctx.state.get("pryon_dir")
        if folder and ctx.state.get("pryon_added"):
            ctx.ui.say(f"Amazon's wake word engine is already added. To copy changed Pryon files: lhk pryond {folder}")
            return False
        return bool(folder)

    def run(self, ctx) -> None:
        folder = ctx.state.get("pryon_dir")
        if not folder:
            ctx.ui.say("Amazon's wake word engine isn't added: it needs your own copy of Pryon's files. "
                       "To add it later: lhk pryond FOLDER. " + doc("devices/amber/README.md", "step 17"))
            return
        add(ctx, Path(folder))
        ctx.state["pryon_added"] = True
