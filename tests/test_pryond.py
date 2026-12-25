import json
from pathlib import Path

import pytest

from lhk import cli, pryond
from lhk.runner import Result, Tools
from lhk.steps import Context, Paths
from tests.fakes import FakeRunner, FakeUI

HELLO = {"event": "hello", "version": 2, "available": True, "missing": [], "locales": ["en-US"],
         "models": [{"model": "alexa-en-US", "locales": ["en-US"], "wake_words": ["ALEXA"],
                     "stop_words": ["STOP"], "accept_thresholds": {}}], "skipped": []}
PS = "u:r:dumpstate:s0               nobody  1 /system/bin/pryond\n"
S = ("-s", "S1", "shell")


@pytest.fixture(autouse=True)
def fast(monkeypatch, tmp_path):
    monkeypatch.setattr(pryond, "ensure_root_rw", lambda ctx: None)
    monkeypatch.setattr(pryond, "reboot_and_wait", lambda ctx, **kw: None)
    monkeypatch.setattr(pryond.time, "sleep", lambda s: None)
    tool = tmp_path / "magisk" / pryond.TOOL_IN_APK
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"ELF")
    monkeypatch.setattr(pryond, "fetch", lambda id_, ctx: tmp_path / "magisk")


def pryon_folder(tmp_path):
    f = tmp_path / "pryon"
    (f / "lib").mkdir(parents=True)
    (f / "lib" / "libpryon.so").write_bytes(b"x")
    (f / "models" / "alexa-en-US").mkdir(parents=True)
    (f / "locales.txt").write_text("en-US alexa-en-US\n")
    return f


def make(tmp_path, extra=None):
    responses = {
        S + ("ls", "/sepolicy"): Result(0, "/sepolicy\n"),
        S + ("cat", pryond.POLICY_MARK): Result(1, ""),
        S + ("wc", "-c"): Result(0, "335493 /data/local/tmp/sepolicy.new\n"),
        S + ("cmp",): Result(0, ""),
        S + ("getenforce",): Result(0, "Enforcing\n"),
        S + ("getprop", "init.svc.pryond"): Result(0, "running\n"),
        S + ("ps", "-A"): Result(0, PS),
        S + ("/system/bin/pryond", "status"): Result(0, json.dumps(HELLO) + "\n"),
        **(extra or {}),
    }
    runner = FakeRunner(responses)
    ctx = Context(runner=runner, ui=FakeUI(), paths=Paths(tmp_path / "work"))
    ctx.state.update(tools=Tools(adb=Path("adb"), fastboot=Path("fastboot")), serial="S1", progress_id="d")
    return ctx, runner


def shells(runner):
    return [" ".join(c[4:]) for c in runner.calls if c[3] == "shell"]


def test_folder_without_libpryon_or_models_or_locales_is_refused(tmp_path):
    f = tmp_path / "empty"
    f.mkdir()
    assert len(pryond.check_folder(f)) == 3
    assert pryond.check_folder(pryon_folder(tmp_path)) == []


def test_policy_is_loaded_into_the_kernel_before_it_replaces_sepolicy(tmp_path):
    ctx, runner = make(tmp_path)
    pryond.add(ctx, pryon_folder(tmp_path))
    cmds = shells(runner)
    save = next(i for i, c in enumerate(cmds) if "--save" in c and "--load /sepolicy" in c)
    live = next(i for i, c in enumerate(cmds) if "--live" in c)
    write = next(i for i, c in enumerate(cmds) if c.endswith("> /sepolicy"))
    assert save < live < write
    # the original is kept on this computer, before anything is written
    pulls = [c for c in runner.calls if c[3] == "pull"]
    assert pulls and pulls[0][4] == "/sepolicy"


def test_a_policy_the_kernel_refuses_never_reaches_sepolicy(tmp_path):
    ctx, runner = make(tmp_path)
    runner.responses[S + ("/data/local/tmp/magiskpolicy", "--load", "/data/local/tmp/sepolicy.new")] = \
        Result(0, "Cannot apply policy\n")
    with pytest.raises(pryond.PryondFailed, match="kernel refused"):
        pryond.add(ctx, pryon_folder(tmp_path))
    assert not any(c.endswith("> /sepolicy") for c in shells(runner))


def test_unchanged_rules_are_not_applied_twice(tmp_path):
    ctx, runner = make(tmp_path, {S + ("cat", pryond.POLICY_MARK): Result(0, pryond.rules_sha() + "\n")})
    pryond.add(ctx, pryon_folder(tmp_path))
    assert not any("--save" in c for c in shells(runner))


def test_files_and_property_installed(tmp_path):
    ctx, runner = make(tmp_path)
    pryond.add(ctx, pryon_folder(tmp_path))
    pushes = {(Path(c[4]).name, c[5]) for c in runner.calls if c[3] == "push"}
    assert ("pryond", "/system/bin/pryond") in pushes
    assert ("pryond.rc", "/system/etc/init/pryond.rc") in pushes
    cmds = shells(runner)
    assert f"chcon {pryond.LABEL} /system/bin/pryond" in cmds
    assert any("ro.kiosk_satellite.pryon=1" in c for c in cmds)
    assert any(c.startswith("ln -sf /data/pryon/lib/libtvm_modelops_ww_v5_cnet.so") for c in cmds)
    assert "chmod -R a+rX /data/pryon" in cmds


def test_service_must_run_in_dumpstate_under_enforcing_selinux(tmp_path):
    ctx, runner = make(tmp_path, {S + ("getenforce",): Result(0, "Permissive\n")})
    with pytest.raises(pryond.PryondFailed, match="SELinux isn't enforcing"):
        pryond.verify(ctx, wait=0.01)
    ctx, runner = make(tmp_path, {S + ("ps", "-A"): Result(0, "u:r:su:s0  root 1 /system/bin/pryond\n")})
    with pytest.raises(pryond.PryondFailed, match="dumpstate domain"):
        pryond.verify(ctx, wait=0.01)


def test_unusable_files_are_reported_not_fatal(tmp_path):
    bad = dict(HELLO, available=False, models=[], missing=["libpryon.so"])
    ctx, runner = make(tmp_path, {S + ("/system/bin/pryond", "status"): Result(0, json.dumps(bad) + "\n")})
    pryond.add(ctx, pryon_folder(tmp_path))
    assert any("libpryon.so" in l for l in ctx.ui.lines)


def test_setup_without_pryon_only_says_how_to_add_it(tmp_path):
    ctx, runner = make(tmp_path)
    pryond.PryondStep().run(ctx)
    assert runner.calls == [] and any("lhk pryond" in l for l in ctx.ui.lines)


def test_cli_refuses_a_bad_pryon_folder(tmp_path, capsys):
    assert cli.main(["setup", "--pryon", str(tmp_path), "--workdir", str(tmp_path)]) == 2
    assert "libpryon.so" in capsys.readouterr().err
