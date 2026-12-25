"""lhk: turn a stock Lenovo Smart Display 8 into a degoogled Home Assistant kiosk."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from lhk import __version__, backup, log, plan, pryond, relock
from lhk.downloads import fetch
from lhk.edl import Edl
from lhk.modes import Mode, wait_for_mode
from lhk.runner import RealRunner, Tools, platform_id
from lhk.steps import Context, Paths, run_steps


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lhk", description=__doc__)
    p.add_argument("--version", action="version", version=f"lhk {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp):
        sp.add_argument("--workdir", type=Path, default=Path.cwd(),
                        help="folder for downloads, backups, logs and progress (default: here)")
        sp.add_argument("--name", default="display",
                        help="a name for this display, so several can be done one after another")

    s = sub.add_parser("setup", help="convert a display, from stock to working kiosk")
    common(s)
    s.add_argument("--dry-run", action="store_true", help="list the steps, change nothing")
    s.add_argument("--from", dest="start_from", metavar="STEP", help="start at STEP")
    s.add_argument("--restart", action="store_true", help="forget saved progress")
    s.add_argument("--skip-backup", action="store_true", help="skip the stock backup (asks first)")
    s.add_argument("--force-model", action="store_true", help="allow an untested model (dangerous)")
    s.add_argument("--pryon", dest="pryon_dir", type=Path, metavar="FOLDER",
                   help="your own copy of Pryon's files (lib/, models/, locales.txt): adds Amazon's wake "
                        "word engine")

    r = sub.add_parser("restore", help="put a stock backup back on the display it came from")
    common(r)
    r.add_argument("backup_dir", type=Path)

    lk = sub.add_parser("lock", help="lock verified boot on a restored stock display left unlocked")
    common(lk)

    w = sub.add_parser("wifi", help="change a converted display's Wi-Fi, or give it a fixed address")
    common(w)
    w.add_argument("--force-model", action="store_true", help="allow an untested model (dangerous)")

    py = sub.add_parser("pryond", help="add Amazon's wake word engine to a converted display")
    common(py)
    py.add_argument("pryon_dir", type=Path, metavar="FOLDER",
                    help="your own copy of Pryon's files: lib/, models/ and locales.txt")
    py.add_argument("--force-model", action="store_true", help="allow an untested model (dangerous)")

    st = sub.add_parser("status", help="show which setup steps are done")
    common(st)
    return p


def _context(args) -> Context:
    from lhk.ui import UI
    paths = Paths(args.workdir)
    logger = log.setup(paths.logs / f"{args.name}.log")
    ctx = Context(runner=RealRunner(logger=logger), ui=UI(), paths=paths,
                  state={"progress_id": args.name, "log": logger})
    ctx.state["tools"] = Tools.locate(paths.cache)
    return ctx


def _status(args) -> int:
    f = Paths(args.workdir).progress / f"{args.name}.json"
    done = json.loads(f.read_text(encoding="utf-8")).get("done", []) if f.exists() else []
    for s in plan.setup_steps():
        print(f"  [{'x' if s.name in done else ' '}] {s.name:16} {s.title}")
    return 0


def _tools_and_edl(ctx) -> Edl:
    # Every tool first, so nothing downloads while the display waits in EDL.
    fetch(f"platform-tools-{platform_id()}", ctx)
    ctx.state["tools"] = Tools.locate(ctx.paths.cache)
    edl = Edl(ctx)
    with ctx.ui.busy("Setting up edl"):
        edl.prepare()
    return edl


def _lock(args) -> int:
    ctx = _context(args)
    ctx.ui.title("Lock verified boot")
    ctx.ui.say("This locks verified boot on a display restored to stock and left unlocked. It reads the "
               "display's boot images in EDL mode first, and locks only if they're stock. You'll type "
               "lock to confirm.")
    try:
        return 0 if relock.lock_only(ctx, _tools_and_edl(ctx)) else 1
    finally:
        _stop_adb(ctx)


def _restore(args) -> int:
    folder = args.backup_dir
    if not folder.exists() and folder.with_name(folder.name + ".zip").is_file():
        folder = folder.with_name(folder.name + ".zip")    # setup keeps only the zip
    if not folder.exists():
        print(f"Can't restore this backup: no backup at {folder}", file=sys.stderr)
        return 2
    ctx = _context(args)
    ctx.ui.title("Restore the stock software")
    ctx.ui.say("This puts the display back on its stock software, with Google services. It takes "
               "about 10 minutes: the display goes into EDL mode for writing, then fastboot mode to "
               "lock verified boot again. You'll type restore, then lock, to confirm.")
    if folder.is_file() and folder.suffix.lower() == ".zip":
        try:
            folder = backup.unpack(ctx, folder, ctx.paths.root / "restore")
        except Exception as e:
            print(f"Can't restore this backup: {e}", file=sys.stderr)
            return 2
    with ctx.ui.busy("Checking the backup"):
        problems = backup.verify_backup(folder) if folder.exists() else [f"no backup at {folder}"]
    if problems:
        print("Can't restore this backup: " + "; ".join(problems), file=sys.stderr)
        return 2
    try:
        return _restore_from(ctx, folder)
    finally:
        _stop_adb(ctx)


def _restore_from(ctx, folder) -> int:
    edl = _tools_and_edl(ctx)
    problems = relock.stock_problems(folder)
    if problems:
        ctx.ui.say("Note: this backup isn't plain stock (" + "; ".join(problems) + "), so the display will "
                   "be left unlocked at the end. " + relock.UNLOCKED_NOTE)
    wait_for_mode(Mode.EDL, ctx, prompt=plan.EDL_PROMPT, timeout=180)
    backup.restore(ctx, folder, edl)
    return 0 if relock.relock(ctx, folder) else 1


def _setup(args) -> int:
    ctx = _context(args)
    ctx.dry_run = args.dry_run
    ctx.state["skip_backup"] = args.skip_backup
    ctx.state["force_model"] = args.force_model
    ctx.state["pryon_dir"] = args.pryon_dir
    if args.pryon_dir is not None:
        problems = pryond.check_folder(args.pryon_dir)
        if problems:
            print("Can't use the --pryon folder: " + "; ".join(problems), file=sys.stderr)
            return 2
    fresh = args.restart or not (ctx.paths.progress / f"{ctx.state.get('progress_id')}.json").exists()
    if fresh and not args.dry_run and args.start_from is None:
        ctx.ui.intro("Setup takes 20 to 30 minutes and needs 12 GB free: about 1 GB of downloads the first "
                     "time, the unpacked firmware, and a backup of the display (about 3.5 GB). The tool tells "
                     "you each time it needs you at the display.")
    try:
        run_steps(plan.setup_steps(), ctx, start_from=args.start_from, restart=args.restart)
    finally:
        _stop_adb(ctx)
    return 0


def _wifi(args) -> int:
    from lhk import wifi
    ctx = _context(args)
    ctx.state["force_model"] = getattr(args, "force_model", False)
    ctx.ui.title("Change the display's Wi-Fi")
    ctx.ui.say("This changes the Wi-Fi of a display lhk setup converted, over USB: a new network, a fixed "
               "address, or both. A network it can't join doesn't cut it off: USB keeps working.")
    try:
        return 0 if wifi.change(ctx) else 1
    finally:
        _stop_adb(ctx)


def _pryond(args) -> int:
    from lhk.identity import check_adb_identity
    from lhk.system import SetupFailed, serial, wait_booted
    from lhk.wifi import _wait_for_display
    problems = pryond.check_folder(args.pryon_dir)
    if problems:
        print("Can't use that folder: " + "; ".join(problems), file=sys.stderr)
        return 2
    ctx = _context(args)
    ctx.state["force_model"] = getattr(args, "force_model", False)
    ctx.ui.title("Add Amazon's wake word engine")
    ctx.ui.say("This adds pryond and a few SELinux rules to a display lhk setup converted, and copies your "
               "Pryon files to it. The display restarts once.")
    try:
        fetch(f"platform-tools-{platform_id()}", ctx)
        ctx.state["tools"] = Tools.locate(ctx.paths.cache)
        fetch("magisk", ctx)
        _wait_for_display(ctx)
        wait_booted(ctx, why="the display to start")
        if not check_adb_identity(ctx, serial(ctx)).is_target_build:
            raise SetupFailed("This display isn't converted (lhk setup hasn't run on it). Nothing changed.")
        pryond.add(ctx, args.pryon_dir)
        return 0
    finally:
        _stop_adb(ctx)


def _stop_adb(ctx) -> None:
    """adb leaves a server running, which on Windows keeps the lhk folder from being
    deleted (GitHub issue 5)."""
    try:
        adb = Tools.locate(ctx.paths.cache).adb
        if adb.is_file():
            ctx.runner.run([adb, "kill-server"], check=False, timeout=30)
    except Exception:
        pass        # never hide the reason a run stopped, or fail one that worked


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        return {"setup": _setup, "restore": _restore, "lock": _lock, "wifi": _wifi,
                "pryond": _pryond, "status": _status}[args.command](args)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue where you left off.", file=sys.stderr)
        return 130
    except Exception as e:  # every failure ends in plain words, not a traceback
        print(f"\nStopped: {e}", file=sys.stderr)
        _print_log_tail(args)
        print("Run the same command again to retry this step.", file=sys.stderr)
        return 1


def _print_log_tail(args, lines: int = 12) -> None:
    """The end of the run log, so the reason is on screen. The log is already redacted;
    the home folder becomes ~ so a pasted copy doesn't carry the user's name."""
    name, workdir = getattr(args, "name", None), getattr(args, "workdir", None)
    if not name or workdir is None:
        return
    f = Paths(workdir).logs / f"{name}.log"
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    home = str(Path.home())
    tail = [l for l in text.splitlines() if l.strip()][-lines:]
    if not tail:
        return
    print("\nThe last lines of the log:", file=sys.stderr)
    for line in tail:
        print("  " + line.replace(home, "~"), file=sys.stderr)
    print("Full log: " + str(f).replace(home, "~"), file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
